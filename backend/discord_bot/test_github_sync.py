import json
from datetime import timedelta
from typing import Any, cast
from unittest.mock import patch

import discord
import httpx
from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from core.models import Issue, Project, UserDetail
from discord_bot import issue_sync
from discord_bot.commands.issues import handle_issue_command
from discord_bot.issue_sync import run_sync
from discord_bot.tests import FakeChannel, FakeMember, FakeMessage
from project.env import ENV

REPO = "acme/app"
ISSUES_PATH = f"/repos/{REPO}/issues"
HOOK_URL = "https://journal.example.com/github/webhook/"


class FakeGitHub:
    """Answers like the GitHub API and records what was asked of it."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.next_number = 12
        self.down = False
        self.open_issues: list[dict[str, Any]] = []
        self.hooks: list[dict[str, Any]] = []
        self.transport = httpx.MockTransport(self.handle)

    def calls(self, method: str, path: str) -> list[dict[str, Any]]:
        return [
            json.loads(r.content) if r.content else {}
            for r in self.requests
            if r.method == method and r.url.path == path
        ]

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            return httpx.Response(502, json={"message": "Bad gateway"})
        method, path = request.method, request.url.path
        # repo names aren't case sensitive on github
        if method == "GET" and path.lower() == f"/repos/{REPO}":
            return httpx.Response(200, json={"full_name": REPO})
        if method == "GET" and path == ISSUES_PATH:
            return httpx.Response(200, json=self.open_issues)
        if method == "POST" and path == ISSUES_PATH:
            self.next_number += 1
            return httpx.Response(201, json={"number": self.next_number - 1})
        if method == "PATCH" and path.startswith(f"{ISSUES_PATH}/"):
            return httpx.Response(200, json={})
        if method == "GET" and path == f"/repos/{REPO}/hooks":
            return httpx.Response(200, json=self.hooks)
        if method == "POST" and path == f"/repos/{REPO}/hooks":
            return httpx.Response(201, json={})
        return httpx.Response(404, json={"message": "Not Found"})


@patch.object(ENV, "GITHUB_TOKEN", "test-token")
@patch.object(ENV, "GITHUB_WEBHOOK_SECRET", "secret")
@patch.object(ENV, "GITHUB_WEBHOOK_URL", "")
class GitHubSyncTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user("alice", password="pw")
        cls.bob = User.objects.create_user("bob", password="pw")
        cls.carol = User.objects.create_user("carol", password="pw")
        cls.boss = User.objects.create_user("boss", password="pw", is_staff=True)
        UserDetail.objects.create(user=cls.alice, github_username="alice-gh")
        cls.app = Project.objects.create(
            name="app", github_repo=REPO, assignee=cls.alice
        )
        cls.local = Project.objects.create(name="local", assignee=cls.alice)

    def setUp(self):
        self.github = FakeGitHub()
        transport = patch.object(issue_sync, "TRANSPORT", self.github.transport)
        transport.start()
        self.addCleanup(transport.stop)

    async def run_command(
        self, user: User, content: str, mentions: list[FakeMember] | None = None
    ) -> FakeMessage:
        message = FakeMessage(content, mentions)
        await handle_issue_command(user, cast(discord.Message, message))
        return message

    def texts(self, message: FakeMessage) -> str:
        return "\n".join(f"{e.title} {e.description}" for e in message.channel.sent)

    async def test_reported_issue_is_opened_on_github(self):
        message = await self.run_command(self.bob, "issues video freezes -app")
        self.assertEqual(message.reactions, ["👍"])
        [sent] = self.github.calls("POST", ISSUES_PATH)
        self.assertEqual(sent["title"], "video freezes")
        self.assertEqual(sent["labels"], ["bug"])
        self.assertEqual(sent["assignees"], ["alice-gh"])
        self.assertIn("Reported by **bob**", sent["body"])
        issue = await Issue.objects.aget()
        self.assertIn(f"<!-- journal-issue:{issue.pk} -->", sent["body"])
        self.assertEqual((issue.github_repo, issue.github_number), (REPO, 12))
        self.assertFalse(issue.github_pending)
        self.assertIn(f"https://github.com/{REPO}/issues/12", self.texts(message))

    async def test_feature_gets_enhancement_label(self):
        await self.run_command(self.bob, "feature dark mode -app")
        [sent] = self.github.calls("POST", ISSUES_PATH)
        self.assertEqual(sent["labels"], ["enhancement"])

    async def test_unlinked_project_stays_local(self):
        message = await self.run_command(self.bob, "issues broken -local")
        self.assertEqual(self.github.requests, [])
        self.assertEqual(message.channel.sent, [])
        self.assertFalse((await Issue.objects.aget()).github_pending)

    async def test_failed_send_is_retried(self):
        self.github.down = True
        message = await self.run_command(self.bob, "issues video freezes -app")
        self.assertIn("isn't on GitHub yet", self.texts(message))
        issue = await Issue.objects.aget()
        self.assertTrue(issue.github_pending)
        self.assertIn("502", issue.github_error)

        self.github.down = False
        # waits a few minutes after a failure before trying again
        await run_sync(None)
        self.assertEqual(len(self.github.calls("POST", ISSUES_PATH)), 1)
        await Issue.objects.aupdate(
            github_failed_at=timezone.now() - timedelta(minutes=6)
        )
        await run_sync(None)
        issue = await Issue.objects.aget()
        self.assertEqual(issue.github_number, 12)
        self.assertIsNone(issue.github_failed_at)
        self.assertFalse(issue.github_pending)
        self.assertEqual(issue.github_error, "")

    async def test_nothing_is_opened_twice(self):
        await self.run_command(self.bob, "issues video freezes -app")
        await run_sync(None)
        await run_sync(None)
        self.assertEqual(len(self.github.calls("POST", ISSUES_PATH)), 1)

    async def test_close_and_reopen_sync_to_github(self):
        issue = await Issue.objects.acreate(
            project=self.app,
            reported_by=self.bob,
            message="x",
            github_repo=REPO,
            github_number=40,
        )
        message = await self.run_command(self.bob, f"close #{issue.pk}")
        self.assertEqual(message.reactions, ["👍"])
        self.assertEqual(
            self.github.calls("PATCH", f"{ISSUES_PATH}/40"),
            [{"state": "closed", "assignees": ["alice-gh"]}],
        )
        issue = await Issue.objects.aget()
        self.assertEqual(issue.status, Issue.CLOSED)
        self.assertFalse(issue.github_pending)

        await self.run_command(self.alice, f"reopen {issue.pk}")
        self.assertEqual(
            self.github.calls("PATCH", f"{ISSUES_PATH}/40")[-1]["state"], "open"
        )

    async def test_close_permissions_and_errors(self):
        issue = await Issue.objects.acreate(
            project=self.local, reported_by=self.bob, message="x"
        )
        message = await self.run_command(self.carol, f"close #{issue.pk}")
        self.assertIn("Only its reporter", self.texts(message))
        message = await self.run_command(self.carol, "close #999")
        self.assertIn("no issue or feature #999", self.texts(message))
        message = await self.run_command(self.carol, "close")
        self.assertIn("Which one?", self.texts(message))

        # staff can; an unlinked issue is closed without touching github
        await self.run_command(self.boss, f"close #{issue.pk}")
        self.assertEqual((await Issue.objects.aget()).status, Issue.CLOSED)
        self.assertEqual(self.github.requests, [])
        message = await self.run_command(self.boss, f"close #{issue.pk}")
        self.assertIn("already closed", self.texts(message))

    async def test_list_shows_open_only_with_github_number(self):
        await Issue.objects.acreate(
            project=self.app,
            reported_by=self.bob,
            message="synced one",
            github_repo=REPO,
            github_number=7,
        )
        await Issue.objects.acreate(
            project=self.app,
            reported_by=self.bob,
            message="done one",
            status=Issue.CLOSED,
        )
        text = self.texts(await self.run_command(self.alice, "list"))
        self.assertIn(f"[GH #7](https://github.com/{REPO}/issues/7)", text)
        self.assertIn("synced one", text)
        self.assertNotIn("done one", text)

    async def test_link_imports_open_issues_and_queues_local_ones(self):
        await Project.objects.filter(name="app").aupdate(github_repo="")
        self.github.open_issues = [
            {
                "number": 1,
                "title": "old bug",
                "state": "open",
                "user": {"login": "x"},
                "labels": [],
                "assignees": [{"login": "x"}],
                "body": "",
            },
            {
                "number": 2,
                "title": "a feature",
                "state": "open",
                "user": {"login": "x"},
                "labels": [{"name": "enhancement"}],
                "assignees": [{"login": "x"}],
                "body": "",
            },
        ]
        await Issue.objects.acreate(
            project=self.local, reported_by=self.bob, message="local bug"
        )
        await Issue.objects.acreate(
            project=self.local,
            reported_by=self.bob,
            message="closed",
            status=Issue.CLOSED,
        )
        message = await self.run_command(
            self.boss, f"project link local {REPO.upper()}"
        )
        text = self.texts(message)
        self.assertIn(f"linked to {REPO}", text)
        self.assertIn("Imported 2 open GitHub issues", text)
        self.assertIn("1 open journal issue will be opened on GitHub", text)
        self.assertIn("No webhook was added", text)

        project = await Project.objects.aget(name="local")
        self.assertEqual(project.github_repo, REPO)
        imported = [
            i
            async for i in Issue.objects.filter(source=Issue.GITHUB).order_by(
                "github_number"
            )
        ]
        self.assertEqual(
            [(i.github_number, i.kind) for i in imported],
            [(1, "issue"), (2, "feature")],
        )
        self.assertFalse(any(i.discord_pending for i in imported))

        await run_sync(None)
        [sent] = self.github.calls("POST", ISSUES_PATH)
        self.assertEqual(sent["title"], "local bug")

    async def test_link_adds_webhook_when_url_is_set(self):
        await Project.objects.filter(name="app").aupdate(github_repo="")
        with patch.object(ENV, "GITHUB_WEBHOOK_URL", HOOK_URL):
            message = await self.run_command(self.boss, f"project link local {REPO}")
        [hook] = self.github.calls("POST", f"/repos/{REPO}/hooks")
        self.assertEqual(hook["events"], ["issues"])
        self.assertEqual(hook["config"]["url"], HOOK_URL)
        self.assertEqual(hook["config"]["secret"], "secret")
        self.assertIn("Added the webhook", self.texts(message))

    async def test_link_errors(self):
        await Project.objects.filter(name="app").aupdate(github_repo="")
        message = await self.run_command(self.boss, f"project link local {REPO}")
        self.assertNotIn("Oops", self.texts(message))
        await Project.objects.acreate(name="other")
        message = await self.run_command(self.boss, f"project link other {REPO}")
        self.assertIn("already linked to `local`", self.texts(message))
        message = await self.run_command(self.boss, "project link other not-a-repo")
        self.assertIn("isn't a repo", self.texts(message))
        message = await self.run_command(self.alice, f"project link other {REPO}")
        self.assertIn("Only staff", self.texts(message))
        with patch.object(ENV, "GITHUB_TOKEN", ""):
            message = await self.run_command(self.boss, f"project link other {REPO}")
        self.assertIn("GITHUB_TOKEN is missing", self.texts(message))

    async def test_unlinked_project_stops_syncing(self):
        issue = await Issue.objects.acreate(
            project=self.app,
            reported_by=self.bob,
            message="x",
            github_repo=REPO,
            github_number=40,
        )
        await self.run_command(self.boss, "project unlink app")
        await self.run_command(self.bob, f"close #{issue.pk}")
        await self.run_command(self.boss, "assign app <@2>", [FakeMember(2, "bob")])
        await run_sync(None)
        self.assertEqual(self.github.requests, [])
        self.assertEqual((await Issue.objects.aget()).status, Issue.CLOSED)

    async def test_unlink(self):
        message = await self.run_command(self.boss, "project unlink app")
        self.assertEqual(message.reactions, ["👍"])
        self.assertEqual((await Project.objects.aget(name="app")).github_repo, "")
        message = await self.run_command(self.boss, "project unlink app")
        self.assertIn("isn't linked", self.texts(message))

    async def test_assign_updates_github_assignee(self):
        await Issue.objects.acreate(
            project=self.app,
            reported_by=self.bob,
            message="x",
            github_repo=REPO,
            github_number=40,
        )
        await self.run_command(self.bob, "github bob-gh")
        self.assertEqual(self.github.requests, [])
        await self.run_command(self.boss, "assign app <@2>", [FakeMember(2, "bob")])
        await run_sync(None)
        self.assertEqual(
            self.github.calls("PATCH", f"{ISSUES_PATH}/40"),
            [{"state": "open", "assignees": ["bob-gh"]}],
        )

    async def test_github_username_command(self):
        message = await self.run_command(self.carol, "github")
        self.assertIn("not set", self.texts(message))
        self.assertFalse(await UserDetail.objects.filter(user=self.carol).aexists())
        message = await self.run_command(self.carol, "github @carol-gh")
        self.assertEqual(message.reactions, ["👍"])
        detail = await UserDetail.objects.aget(user=self.carol)
        self.assertEqual(detail.github_username, "carol-gh")
        message = await self.run_command(self.carol, "github not/valid")
        self.assertIn("Use `github <username>`", self.texts(message))

    async def test_new_github_issues_are_posted_once(self):
        await Issue.objects.acreate(
            project=self.app,
            source=Issue.GITHUB,
            github_author="octocat",
            message="crash on start",
            github_repo=REPO,
            github_number=50,
            discord_pending=True,
        )
        channel = FakeChannel()
        await run_sync(cast(discord.abc.Messageable, channel))
        await run_sync(cast(discord.abc.Messageable, channel))
        [embed] = channel.sent
        self.assertEqual(embed.title, "🐙 New GitHub issue in app")
        self.assertIn(
            f"[GH #50](https://github.com/{REPO}/issues/50)", embed.description or ""
        )
        self.assertIn(
            "opened by octocat (GitHub) · assigned to alice", embed.description or ""
        )
