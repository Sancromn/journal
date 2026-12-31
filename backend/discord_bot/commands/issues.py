"""The issues channel: report issues and feature requests against projects and
see who has them.

issues videoplane not working -videoplane   report an issue on a project
feature add dark mode -videoplane           request a feature on a project
project add videoplane                      (staff) add a project
project remove videoplane                   (staff) remove it and its issues
assign videoplane @user                     (staff) assign a project's issues
list                                        issues and features assigned to you
list -all                                   all of them, with project and assignee
"""

import re

import discord
from django.contrib.auth.models import User

from core.models import Issue, Project

# "-videoplane" as a word of its own
PROJECT_TAG_RE = re.compile(r"(?<!\S)-([A-Za-z0-9][\w.-]*)(?!\S)")
PROJECT_NAME_RE = re.compile(r"^[a-z0-9][\w.-]{0,99}$")
MENTION_RE = re.compile(r"^<@!?(\d+)>$")
# leaves room under discord's 4096 character limit for the "...and N more" line
LIST_CHAR_LIMIT = 3900

HELP_TEXT = """\
`issues <what's wrong> -<project>` report an issue,\
 e.g. `issues videoplane not working -videoplane`
`feature <what you'd like> -<project>` request a feature,\
 e.g. `feature add dark mode -videoplane`
`list` issues and features assigned to you
`list -all` all issues and features, with their project and assignee

Staff only:
`project add <project>` add a project
`project remove <project>` remove a project and its issues and features
`assign <project> @user` assign a project's issues to someone"""


class CommandError(Exception):
    """A command can't be run; the message is shown to the user."""


async def reply(message: discord.Message, title: str, description: str):
    await message.channel.send(
        embed=discord.Embed(
            title=title, description=description, color=discord.Color.green()
        )
    )


async def reply_error(message: discord.Message, reason: str):
    await message.channel.send(
        embed=discord.Embed(
            title="❌ Oops!", description=reason, color=discord.Color.orange()
        )
    )


def project_name(token: str) -> str:
    name = token.lstrip("-").lower()
    if not PROJECT_NAME_RE.match(name):
        raise CommandError(
            f"`{token}` isn't a valid project name: use letters, numbers, `-`,"
            " `_` or `.`."
        )
    return name


async def get_project(name: str) -> Project:
    project = (
        await Project.objects.select_related("assignee").filter(name=name).afirst()
    )
    if project is None:
        names = [p.name async for p in Project.objects.order_by("name")]
        known = ", ".join(f"`{n}`" for n in names) or "none yet"
        raise CommandError(f"There's no project `{name}`. Projects: {known}.")
    return project


def require_staff(user: User):
    if not user.is_staff:
        raise CommandError("Only staff can manage projects.")


# per kind: the command word, a word for it and an example
KINDS = {
    Issue.ISSUE: ("issues", "issue", "issues videoplane not working -videoplane"),
    Issue.FEATURE: ("feature", "feature", "feature add dark mode -videoplane"),
}


async def report_issue(user: User, message: discord.Message, text: str, kind: str):
    _, noun, example = KINDS[kind]
    tags = list(PROJECT_TAG_RE.finditer(text))
    if not tags:
        raise CommandError(f"Add the project at the end, e.g. `{example}`.")
    tag = tags[-1]
    project = await get_project(project_name(tag.group(1)))
    description = " ".join((text[: tag.start()] + text[tag.end() :]).split())
    if not description:
        raise CommandError(f"Describe the {noun}, e.g. `{example}`.")

    await Issue.objects.acreate(
        project=project, reported_by=user, message=description, kind=kind
    )
    await message.add_reaction("👍")
    if project.assignee is None:
        await reply(
            message,
            f"📝 {noun.capitalize()} added",
            f"No one is assigned to `{project.name}` yet. Staff can run"
            f" `assign {project.name} @user`.",
        )


async def manage_project(user: User, message: discord.Message, args: list[str]):
    if len(args) != 2 or args[0].lower() not in ("add", "remove"):
        raise CommandError("Use `project add <project>` or `project remove <project>`.")
    require_staff(user)
    action, name = args[0].lower(), project_name(args[1])

    if action == "add":
        if await Project.objects.filter(name=name).aexists():
            raise CommandError(f"The project `{name}` already exists.")
        await Project.objects.acreate(name=name)
    else:
        project = await get_project(name)
        await project.adelete()
    await message.add_reaction("👍")


async def assign_project(user: User, message: discord.Message, args: list[str]):
    if len(args) != 2 or not MENTION_RE.match(args[1]):
        raise CommandError("Use `assign <project> @user`.")
    require_staff(user)
    project = await get_project(project_name(args[0]))

    match = MENTION_RE.match(args[1])
    discord_id = int(match.group(1)) if match else 0
    member = next((m for m in message.mentions if m.id == discord_id), None)
    if member is None:
        raise CommandError(f"Couldn't find the member {args[1]}.")
    assignee = await User.objects.filter(username=member.name).afirst()
    if assignee is None:
        raise CommandError(f"{member.name} isn't registered in the journal.")

    project.assignee = assignee
    await project.asave()
    await message.add_reaction("👍")


def join_lines(lines: list[str]) -> str:
    if not lines:
        return "No issues or features."
    shown: list[str] = []
    length = 0
    for line in lines:
        if length + len(line) + 1 > LIST_CHAR_LIMIT:
            break
        shown.append(line)
        length += len(line) + 1
    if len(shown) < len(lines):
        shown.append(f"…and {len(lines) - len(shown)} more.")
    return "\n".join(shown)


async def list_issues(user: User, message: discord.Message, args: list[str]):
    show_all = [a.lower() for a in args] == ["-all"]
    if args and not show_all:
        raise CommandError(
            "Use `list` for your issues and features or `list -all` for all of them."
        )

    issues = Issue.objects.select_related("project__assignee").order_by("-date_created")
    if not show_all:
        issues = issues.filter(project__assignee=user)

    lines: list[str] = []
    async for issue in issues:
        text = discord.utils.escape_markdown(issue.message)
        line = f"#{issue.pk} · {issue.kind} · `{issue.project.name}`"
        if show_all:
            assignee = issue.project.assignee
            line += f" · {assignee.username if assignee else 'unassigned'}"
        lines.append(f"{line} · {text}")

    title = "🐛 All issues and features" if show_all else "🐛 Your issues and features"
    await reply(message, title, join_lines(lines))


async def handle_issue_command(user: User, message: discord.Message):
    words = message.content.split()
    command, args = (words[0].lower(), words[1:]) if words else ("", [])
    try:
        kind = next((k for k, (word, *_) in KINDS.items() if word == command), None)
        if kind:
            # keep the text after the command word as typed
            text = message.content.strip()[len(words[0]) :]
            return await report_issue(user, message, text, kind)
        if command == "project":
            return await manage_project(user, message, args)
        if command == "assign":
            return await assign_project(user, message, args)
        if command == "list":
            return await list_issues(user, message, args)
        return await reply(message, "🐛 Issues channel", HELP_TEXT)
    except CommandError as e:
        return await reply_error(message, str(e))
