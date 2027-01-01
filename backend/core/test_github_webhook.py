import hashlib
import hmac
import json
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from core.models import Issue, Project, UserDetail
from project.env import ENV

SECRET = "webhook-secret"
REPO = "acme/app"


def gh_issue(number: int, **extra: Any) -> dict[str, Any]:
    return {
        "number": number,
        "title": f"GitHub issue {number}",
        "body": "details",
        "state": "open",
        "user": {"login": "octocat"},
        "labels": [],
        "assignees": [],
        "created_at": "2026-12-30T10:00:00Z",
        **extra,
    }


@patch.object(ENV, "GITHUB_WEBHOOK_SECRET", SECRET)
class GitHubWebhookTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user("alice", password="pw")
        cls.bob = User.objects.create_user("bob", password="pw")
        UserDetail.objects.create(user=cls.alice, github_username="alice-gh")
        UserDetail.objects.create(user=cls.bob, github_username="OctoCat")
        cls.project = Project.objects.create(
            name="app", github_repo=REPO, assignee=cls.alice
        )

    def send(
        self,
        action: str,
        issue: dict[str, Any],
        repo: str = REPO,
        event: str = "issues",
        secret: str = SECRET,
    ):
        body = json.dumps(
            {"action": action, "issue": issue, "repository": {"full_name": repo}}
        ).encode()
        signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        return self.client.post(
            reverse("github_webhook"),
            body,
            content_type="application/json",
            headers={
                "X-GitHub-Event": event,
                "X-Hub-Signature-256": f"sha256={signature}",
            },
        )

    def test_rejects_bad_signature(self):
        r = self.send("opened", gh_issue(1), secret="wrong")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(Issue.objects.count(), 0)

    def test_needs_secret_configured(self):
        with patch.object(ENV, "GITHUB_WEBHOOK_SECRET", ""):
            r = self.send("opened", gh_issue(1))
        self.assertEqual(r.status_code, 503)

    def test_ping_and_other_events(self):
        self.assertContains(self.send("", {}, event="ping"), "pong")
        self.assertEqual(self.send("opened", {}, event="push").status_code, 204)

    def test_opened_is_recorded_and_queued_for_discord(self):
        r = self.send("opened", gh_issue(7))
        self.assertEqual(r.status_code, 204)
        issue = Issue.objects.get()
        self.assertEqual(issue.project, self.project)
        self.assertEqual(issue.source, Issue.GITHUB)
        self.assertEqual(issue.kind, Issue.ISSUE)
        self.assertEqual(issue.message, "GitHub issue 7")
        self.assertEqual((issue.github_repo, issue.github_number), (REPO, 7))
        # matched on the github username, case ignored
        self.assertEqual(issue.reported_by, self.bob)
        self.assertTrue(issue.discord_pending)
        # unassigned on github, so it'll be assigned to the project owner there
        self.assertTrue(issue.github_pending)

    def test_feature_label_and_existing_assignee(self):
        self.send(
            "opened",
            gh_issue(
                8,
                labels=[{"name": "Enhancement"}],
                assignees=[{"login": "someone"}],
                user={"login": "stranger"},
            ),
        )
        issue = Issue.objects.get()
        self.assertEqual(issue.kind, Issue.FEATURE)
        self.assertIsNone(issue.reported_by)
        self.assertEqual(issue.reporter_name, "stranger (GitHub)")
        self.assertFalse(issue.github_pending)

    def test_redelivered_event_is_recorded_once(self):
        self.send("opened", gh_issue(7))
        self.send("opened", gh_issue(7))
        self.assertEqual(Issue.objects.count(), 1)

    def test_issue_opened_from_journal_is_linked_not_copied(self):
        mine = Issue.objects.create(
            project=self.project, reported_by=self.alice, message="from discord"
        )
        body = f"from discord\n\n<!-- journal-issue:{mine.pk} -->"
        self.send("opened", gh_issue(9, body=body))
        self.assertEqual(Issue.objects.count(), 1)
        mine.refresh_from_db()
        self.assertEqual(mine.github_number, 9)
        self.assertFalse(mine.discord_pending)

    def test_close_reopen_edit_delete(self):
        self.send("opened", gh_issue(7))
        self.send("closed", gh_issue(7, state="closed"))
        self.assertEqual(Issue.objects.get().status, Issue.CLOSED)
        self.send("reopened", gh_issue(7))
        self.assertEqual(Issue.objects.get().status, Issue.OPEN)
        self.send("edited", gh_issue(7, title="new title"))
        self.assertEqual(Issue.objects.get().message, "new title")
        self.send("labeled", gh_issue(7, labels=[{"name": "enhancement"}]))
        self.assertEqual(Issue.objects.get().kind, Issue.FEATURE)
        self.send("deleted", gh_issue(7))
        self.assertEqual(Issue.objects.count(), 0)

    def test_edit_on_github_keeps_discord_text(self):
        mine = Issue.objects.create(
            project=self.project,
            reported_by=self.alice,
            message="the full text from discord",
            github_repo=REPO,
            github_number=5,
        )
        self.send("edited", gh_issue(5, title="short title"))
        mine.refresh_from_db()
        self.assertEqual(mine.message, "the full text from discord")

    def test_unlinked_repo_is_ignored(self):
        self.send("opened", gh_issue(1), repo="acme/other")
        self.assertEqual(Issue.objects.count(), 0)

    def test_events_stop_after_unlink(self):
        self.send("opened", gh_issue(7))
        Project.objects.filter(pk=self.project.pk).update(github_repo="")
        self.send("closed", gh_issue(7, state="closed"))
        self.assertEqual(Issue.objects.get().status, Issue.OPEN)

    def test_closed_unknown_issue_is_ignored(self):
        self.send("closed", gh_issue(3, state="closed"))
        self.assertEqual(Issue.objects.count(), 0)
