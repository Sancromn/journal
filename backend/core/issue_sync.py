"""Recording github issues in the journal: used by the webhook (as issues change
on github) and by `project link` (importing the open ones)."""

from datetime import datetime
from typing import Any

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.github import is_feature, linked_journal_id
from core.models import Issue, Project, UserDetail


def github_login(user: User | None) -> str:
    if user is None:
        return ""
    detail = UserDetail.objects.filter(user=user).first()
    return detail.github_username.strip() if detail else ""


def find_issue(repo: str, data: dict[str, Any]) -> Issue | None:
    """The journal issue for a github issue: linked by number, or by the marker
    in its body when the journal opened it and hasn't saved the number yet."""
    issue = Issue.objects.filter(
        github_repo__iexact=repo, github_number=data["number"]
    ).first()
    if issue:
        return issue
    journal_id = linked_journal_id(data.get("body"))
    if journal_id is None:
        return None
    issue = Issue.objects.filter(pk=journal_id, github_number=None).first()
    if issue:
        issue.github_repo = repo
        issue.github_number = data["number"]
        issue.save(update_fields=["github_repo", "github_number"])
    return issue


def record_github_issue(
    project: Project, repo: str, data: dict[str, Any], announce: bool
) -> Issue | None:
    """Save a github issue under `project` unless it's already in the journal;
    `announce` queues it to be posted in the discord issues channel.
    Returns the new issue, or None if it was already there."""
    if find_issue(repo, data):
        return None
    user: dict[str, Any] = data.get("user") or {}
    author = str(user.get("login", ""))
    reporter = (
        User.objects.filter(user_detail__github_username__iexact=author).first()
        if author
        else None
    )
    # like issues reported in discord, it goes to the project's owner
    assign = bool(github_login(project.assignee)) and not data.get("assignees")
    created = data.get("created_at")
    try:
        with transaction.atomic():
            return Issue.objects.create(
                project=project,
                kind=Issue.FEATURE
                if is_feature(data.get("labels") or [])
                else Issue.ISSUE,
                status=Issue.OPEN if data.get("state") == "open" else Issue.CLOSED,
                source=Issue.GITHUB,
                reported_by=reporter,
                github_author=author,
                message=str(data.get("title", "")),
                github_repo=repo,
                github_number=data["number"],
                github_pending=assign,
                discord_pending=announce,
                date_created=datetime.fromisoformat(created)
                if created
                else timezone.now(),
            )
    except IntegrityError:
        # github delivered the same event twice at once
        return None


def apply_issue_event(action: str, repo: str, data: dict[str, Any]) -> None:
    """Update the journal for an `issues` webhook event from github."""
    project = (
        Project.objects.select_related("assignee")
        .filter(github_repo__iexact=repo)
        .first()
    )
    if project is None:
        # not linked (any more): nothing from this repo reaches the journal
        return
    issue = find_issue(repo, data)

    if issue is None:
        # new to the journal: opened on github, or reopened after it was closed
        # before the project was linked
        if action in ("opened", "reopened"):
            record_github_issue(project, repo, data, announce=True)
        return

    if action == "deleted":
        issue.delete()
    elif action in ("closed", "reopened"):
        issue.status = Issue.CLOSED if action == "closed" else Issue.OPEN
        issue.save(update_fields=["status"])
    elif action == "edited" and issue.source == Issue.GITHUB:
        issue.message = str(data.get("title", ""))
        issue.save(update_fields=["message"])
    elif action in ("labeled", "unlabeled") and issue.source == Issue.GITHUB:
        issue.kind = (
            Issue.FEATURE if is_feature(data.get("labels") or []) else Issue.ISSUE
        )
        issue.save(update_fields=["kind"])
