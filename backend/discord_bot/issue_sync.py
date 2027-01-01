"""The bot's half of the github sync, run every SYNC_SECONDS and right after a
command changes an issue:

- issues with `github_pending` are sent to github (opened there, or their state
  and assignee updated); on failure the error is kept and it's retried next time
- issues opened on github (`discord_pending`) are posted in the issues channel

Anything that changes `github_pending` holds `push_lock`, so a change made while
an issue is being sent isn't lost, and no issue is opened on github twice.
"""

import asyncio
import logging
from datetime import timedelta
from typing import Any

import discord
import httpx
from asgiref.sync import sync_to_async
from django.contrib.auth.models import User
from django.db.models import F, Q
from django.utils import timezone

from core.github import FEATURE_LABEL, ISSUE_LABEL, MARKER, GitHub, GitHubError
from core.issue_sync import github_login
from core.models import Issue
from project.env import ENV

logger = logging.getLogger("discord")

SYNC_SECONDS = 30
BATCH = 25
# after a failed send, wait this long before trying that issue again
RETRY_AFTER = timedelta(minutes=5)
push_lock = asyncio.Lock()
# tests swap in a fake github here
TRANSPORT: httpx.AsyncBaseTransport | None = None


def github_client() -> GitHub:
    return GitHub(ENV.GITHUB_TOKEN, TRANSPORT)


def github_title(message: str) -> str:
    first_line = message.strip().splitlines()[0] if message.strip() else "Untitled"
    return first_line if len(first_line) <= 100 else first_line[:99] + "…"


def github_body(issue: Issue) -> str:
    reporter = issue.reported_by.username if issue.reported_by else "someone"
    return (
        f"{issue.message}\n\n---\n"
        f"Reported by **{reporter}** in the Discord issues channel"
        f" (journal #{issue.pk}).\n{MARKER.format(issue.pk)}"
    )


async def login_of(user: User | None) -> str:
    return await sync_to_async(github_login)(user)


async def push_issue(gh: GitHub, issue_id: int) -> Issue | None:
    """Send one pending issue to github. Returns it, or None if nothing was pending."""
    async with push_lock:
        issue = (
            await Issue.objects.select_related("project__assignee", "reported_by")
            .filter(pk=issue_id, github_pending=True)
            .afirst()
        )
        if issue is None:
            return None
        repo = issue.project.github_repo
        if not repo or (
            issue.github_repo and issue.github_repo.lower() != repo.lower()
        ):
            # the project was unlinked, or linked to another repo, since
            issue.github_pending = False
            await issue.asave(update_fields=["github_pending"])
            return issue

        login = await login_of(issue.project.assignee)
        try:
            if issue.github_number is None:
                data: dict[str, Any] = await gh.create_issue(
                    repo,
                    github_title(issue.message),
                    github_body(issue),
                    FEATURE_LABEL if issue.kind == Issue.FEATURE else ISSUE_LABEL,
                    [login] if login else [],
                )
                number = int(data["number"])
                issue.github_repo, issue.github_number = repo, number
                if issue.status == Issue.CLOSED:
                    await gh.update_issue(repo, number, "closed", None)
            else:
                await gh.update_issue(
                    repo, issue.github_number, issue.status, [login] if login else None
                )
            issue.github_pending, issue.github_error = False, ""
            issue.github_failed_at = None
        except GitHubError as e:
            logger.warning(f"GitHub sync of issue #{issue.pk} failed: {e}")
            issue.github_error, issue.github_failed_at = str(e), timezone.now()
        await issue.asave(
            update_fields=[
                "github_repo",
                "github_number",
                "github_pending",
                "github_error",
                "github_failed_at",
            ]
        )
        return issue


async def push_now(issue_id: int) -> Issue | None:
    """Send an issue to github straight away, if github sync is on."""
    if not ENV.GITHUB_TOKEN:
        return None
    async with github_client() as gh:
        return await push_issue(gh, issue_id)


async def push_pending(gh: GitHub) -> None:
    # ones that failed recently wait; ones that never failed go first
    due = Q(github_failed_at=None) | Q(
        github_failed_at__lte=timezone.now() - RETRY_AFTER
    )
    pending = Issue.objects.filter(due, github_pending=True).order_by(
        F("github_failed_at").asc(nulls_first=True), "pk"
    )
    for issue_id in [pk async for pk in pending.values_list("pk", flat=True)[:BATCH]]:
        await push_issue(gh, issue_id)


def announcement(issue: Issue) -> discord.Embed:
    kind = "feature request" if issue.kind == Issue.FEATURE else "issue"
    owner = issue.project.assignee
    title = discord.utils.escape_markdown(issue.message)
    return discord.Embed(
        title=f"🐙 New GitHub {kind} in {issue.project.name}",
        description=(
            f"[GH #{issue.github_number}]({issue.github_url}) {title}\n"
            f"Journal #{issue.pk} · opened by {issue.reporter_name}"
            f" · assigned to {owner.username if owner else 'no one yet'}"
        ),
        color=discord.Color.green(),
    )


async def post_pending(channel: discord.abc.Messageable) -> None:
    pending = (
        Issue.objects.select_related("project__assignee", "reported_by")
        .filter(discord_pending=True)
        .order_by("pk")
    )
    async for issue in pending[:BATCH]:
        await channel.send(embed=announcement(issue))
        issue.discord_pending = False
        await issue.asave(update_fields=["discord_pending"])


async def run_sync(channel: discord.abc.Messageable | None) -> None:
    """One round of the sync; errors are logged and retried next round."""
    if ENV.GITHUB_TOKEN:
        try:
            async with github_client() as gh:
                await push_pending(gh)
        except Exception:
            logger.exception("Sending issues to GitHub failed.")
    if channel is not None:
        try:
            await post_pending(channel)
        except Exception:
            logger.exception("Posting GitHub issues in Discord failed.")
