from types import SimpleNamespace
from typing import cast

import discord
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase

from core.models import Issue, Project
from discord_bot.commands.help import help_embed, is_help_request
from discord_bot.commands.issues import handle_issue_command


class FakeChannel:
    def __init__(self):
        self.sent: list[discord.Embed] = []

    async def send(self, *, embed: discord.Embed):
        self.sent.append(embed)


class FakeMember:
    def __init__(self, id: int, name: str):
        self.id = id
        self.name = name


class FakeMessage:
    def __init__(self, content: str, mentions: list[FakeMember] | None = None):
        self.content = content
        self.mentions = mentions or []
        self.channel = FakeChannel()
        self.reactions: list[str] = []

    async def add_reaction(self, emoji: str):
        self.reactions.append(emoji)


class IssueCommandTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user("alice", password="pw")
        cls.bob = User.objects.create_user("bob", password="pw")
        cls.boss = User.objects.create_user("boss", password="pw", is_staff=True)
        cls.videoplane = Project.objects.create(name="videoplane", assignee=cls.alice)
        cls.website = Project.objects.create(name="website")

    async def run_command(
        self, user: User, content: str, mentions: list[FakeMember] | None = None
    ) -> FakeMessage:
        message = FakeMessage(content, mentions)
        await handle_issue_command(user, cast(discord.Message, message))
        return message

    def reply_text(self, message: FakeMessage) -> str:
        self.assertEqual(len(message.channel.sent), 1)
        return message.channel.sent[0].description or ""

    async def test_report_issue(self):
        message = await self.run_command(
            self.bob, "issues videoplane not working -videoplane"
        )
        self.assertEqual(message.reactions, ["👍"])
        self.assertEqual(message.channel.sent, [])
        issue = await Issue.objects.select_related("project", "reported_by").aget()
        self.assertEqual(issue.message, "videoplane not working")
        self.assertEqual(issue.project.name, "videoplane")
        self.assertEqual(issue.reported_by, self.bob)

    async def test_report_issue_project_anywhere_any_case(self):
        await self.run_command(self.bob, "issues -VideoPlane video won't load")
        issue = await Issue.objects.select_related("project").aget()
        self.assertEqual(issue.message, "video won't load")
        self.assertEqual(issue.project, self.videoplane)

    async def test_report_issue_on_unassigned_project(self):
        message = await self.run_command(self.bob, "issues login fails -website")
        self.assertEqual(message.reactions, ["👍"])
        self.assertIn("No one is assigned to `website`", self.reply_text(message))
        self.assertEqual(await Issue.objects.acount(), 1)

    async def test_report_issue_errors(self):
        cases = {
            "issues videoplane not working": "Add the project",
            "issues broken -nope": "There's no project `nope`",
            "issues -videoplane": "Describe the issue",
        }
        for content, error in cases.items():
            message = await self.run_command(self.bob, content)
            self.assertIn(error, self.reply_text(message), content)
            self.assertEqual(message.reactions, [])
        self.assertEqual(await Issue.objects.acount(), 0)

    async def test_staff_adds_and_removes_project(self):
        message = await self.run_command(self.boss, "project add Mobile")
        self.assertEqual(message.reactions, ["👍"])
        self.assertTrue(await Project.objects.filter(name="mobile").aexists())

        message = await self.run_command(self.boss, "project add mobile")
        self.assertIn("already exists", self.reply_text(message))

        await Issue.objects.acreate(
            project=self.website, reported_by=self.bob, message="down"
        )
        message = await self.run_command(self.boss, "project remove website")
        self.assertEqual(message.reactions, ["👍"])
        self.assertFalse(await Project.objects.filter(name="website").aexists())
        self.assertEqual(await Issue.objects.acount(), 0)

        message = await self.run_command(self.boss, "project remove website")
        self.assertIn("There's no project `website`", self.reply_text(message))

    async def test_staff_assigns_project(self):
        message = await self.run_command(
            self.boss, "assign website <@2>", [FakeMember(2, "bob")]
        )
        self.assertEqual(message.reactions, ["👍"])
        project = await Project.objects.select_related("assignee").aget(name="website")
        self.assertEqual(project.assignee, self.bob)

    async def test_assign_errors(self):
        cases = [
            ("assign website", "Use `assign <project> @user`"),
            ("assign website bob", "Use `assign <project> @user`"),
            ("assign nope <@2>", "There's no project `nope`"),
            ("assign website <@9>", "stranger isn't registered"),
        ]
        for content, error in cases:
            message = await self.run_command(
                self.boss, content, [FakeMember(2, "bob"), FakeMember(9, "stranger")]
            )
            self.assertIn(error, self.reply_text(message), content)

    async def test_only_staff_manage_projects(self):
        for content in (
            "project add mobile",
            "project remove videoplane",
            "assign videoplane <@2>",
        ):
            message = await self.run_command(
                self.alice, content, [FakeMember(2, "bob")]
            )
            self.assertIn("Only staff", self.reply_text(message), content)
        self.assertEqual(await Project.objects.acount(), 2)
        project = await Project.objects.select_related("assignee").aget(
            name="videoplane"
        )
        self.assertEqual(project.assignee, self.alice)

    async def test_list_shows_issues_assigned_to_sender(self):
        await Issue.objects.acreate(
            project=self.videoplane, reported_by=self.bob, message="no audio"
        )
        await Issue.objects.acreate(
            project=self.website, reported_by=self.bob, message="404 page"
        )
        text = self.reply_text(await self.run_command(self.alice, "list"))
        self.assertIn("issue · `videoplane` · no audio", text)
        self.assertNotIn("404 page", text)

        text = self.reply_text(await self.run_command(self.bob, "list"))
        self.assertEqual(text, "No issues or features.")

    async def test_list_all(self):
        await Issue.objects.acreate(
            project=self.videoplane, reported_by=self.bob, message="no audio"
        )
        await Issue.objects.acreate(
            project=self.website, reported_by=self.bob, message="404 page"
        )
        text = self.reply_text(await self.run_command(self.bob, "list -all"))
        self.assertIn("issue · `videoplane` · alice · no audio", text)
        self.assertIn("issue · `website` · unassigned · 404 page", text)

    async def test_request_feature(self):
        message = await self.run_command(self.bob, "feature add dark mode -videoplane")
        self.assertEqual(message.reactions, ["👍"])
        issue = await Issue.objects.aget()
        self.assertEqual(issue.kind, Issue.FEATURE)
        self.assertEqual(issue.message, "add dark mode")

        message = await self.run_command(self.bob, "feature offline mode -website")
        self.assertIn("No one is assigned to `website`", self.reply_text(message))
        self.assertEqual(message.channel.sent[0].title, "📝 Feature added")

    async def test_feature_errors(self):
        cases = {
            "feature add dark mode": "`feature add dark mode -videoplane`",
            "feature -videoplane": "Describe the feature",
            "feature dark mode -nope": "There's no project `nope`",
        }
        for content, error in cases.items():
            message = await self.run_command(self.bob, content)
            self.assertIn(error, self.reply_text(message), content)
        self.assertEqual(await Issue.objects.acount(), 0)

    async def test_issues_still_report_issues(self):
        await self.run_command(self.bob, "issues no audio -videoplane")
        issue = await Issue.objects.aget()
        self.assertEqual(issue.kind, Issue.ISSUE)

    async def test_list_shows_issues_and_features(self):
        await Issue.objects.acreate(
            project=self.videoplane, reported_by=self.bob, message="no audio"
        )
        await Issue.objects.acreate(
            project=self.videoplane,
            reported_by=self.bob,
            message="dark mode",
            kind=Issue.FEATURE,
        )
        await Issue.objects.acreate(
            project=self.website,
            reported_by=self.bob,
            message="search box",
            kind=Issue.FEATURE,
        )
        message = await self.run_command(self.alice, "list")
        text = self.reply_text(message)
        self.assertEqual(message.channel.sent[0].title, "🐛 Your issues and features")
        self.assertIn("issue · `videoplane` · no audio", text)
        self.assertIn("feature · `videoplane` · dark mode", text)
        self.assertNotIn("search box", text)

        message = await self.run_command(self.bob, "list -all")
        text = self.reply_text(message)
        self.assertEqual(message.channel.sent[0].title, "🐛 All issues and features")
        self.assertIn("feature · `videoplane` · alice · dark mode", text)
        self.assertIn("feature · `website` · unassigned · search box", text)

    async def test_long_list_is_cut(self):
        await Issue.objects.abulk_create(
            [
                Issue(project=self.videoplane, reported_by=self.bob, message="x" * 100)
                for _ in range(60)
            ]
        )
        text = self.reply_text(await self.run_command(self.alice, "list"))
        self.assertLessEqual(len(text), 4096)
        self.assertRegex(text, r"…and \d+ more\.$")

    async def test_anything_else_shows_help(self):
        for content in ("hello", "", "list everything"):
            message = await self.run_command(self.bob, content)
            self.assertEqual(len(message.channel.sent), 1, content)
        message = await self.run_command(self.bob, "hello")
        self.assertIn("issues <what's wrong> -<project>", self.reply_text(message))


class FakeRole:
    def __init__(self, bot_id: int | None):
        self.tags = SimpleNamespace(bot_id=bot_id) if bot_id else None


class HelpTests(SimpleTestCase):
    bot = FakeMember(99, "journal")

    def is_help(
        self,
        content: str,
        mentions: list[FakeMember] | None = None,
        roles: list[FakeRole] | None = None,
    ) -> bool:
        message = SimpleNamespace(
            content=content, mentions=mentions or [], role_mentions=roles or []
        )
        return is_help_request(
            cast(discord.Message, message), cast(discord.abc.User, self.bot)
        )

    def test_tagging_the_bot_with_help(self):
        self.assertTrue(self.is_help("<@99> help", [self.bot]))
        self.assertTrue(self.is_help("<@!99>   HELP ", [self.bot]))
        self.assertTrue(self.is_help("help <@99>", [self.bot]))

    def test_tagging_the_bots_role_with_help(self):
        self.assertTrue(self.is_help("<@&5> help", roles=[FakeRole(bot_id=99)]))
        self.assertFalse(self.is_help("<@&5> help", roles=[FakeRole(bot_id=None)]))

    def test_not_help(self):
        self.assertFalse(self.is_help("help"))
        self.assertFalse(self.is_help("<@7> help", [FakeMember(7, "alice")]))
        self.assertFalse(self.is_help("<@99>", [self.bot]))
        self.assertFalse(self.is_help("<@99> help me with the login", [self.bot]))

    def test_help_fits_discord_limits(self):
        embed = help_embed()
        self.assertLessEqual(len(embed), 6000)
        self.assertLessEqual(len(embed.fields), 25)
        for field in embed.fields:
            self.assertLessEqual(len(field.value or ""), 1024)
        self.assertIn("github <username>", str(embed.to_dict()))
