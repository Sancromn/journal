"""The issues channel: report issues and feature requests against projects and
see who has them. Projects can be linked to a github repo to sync them both ways.

issues videoplane not working -videoplane   report an issue on a project
feature add dark mode -videoplane           request a feature on a project
list                                        open issues and features assigned to you
list -all                                   all open ones, with project and assignee
close #4 / reopen #4                        close or reopen one (synced to github)
github octocat                              set your github username
project add videoplane                      (staff) add a project
project remove videoplane                   (staff) remove it and its issues
project link videoplane owner/repo          (staff) sync it with a github repo
project unlink videoplane                   (staff) stop syncing it
assign videoplane @user                     (staff) assign a project's issues
"""

import re

import discord
from asgiref.sync import sync_to_async
from django.contrib.auth.models import User

from core.github import REPO_RE, GitHubError
from core.issue_sync import record_github_issue
from core.models import Issue, Project, UserDetail
from discord_bot.issue_sync import github_client, push_lock, push_now
from project.env import ENV

# "-videoplane" as a word of its own
PROJECT_TAG_RE = re.compile(r"(?<!\S)-([A-Za-z0-9][\w.-]*)(?!\S)")
PROJECT_NAME_RE = re.compile(r"^[a-z0-9][\w.-]{0,99}$")
MENTION_RE = re.compile(r"^<@!?(\d+)>$")
NUMBER_RE = re.compile(r"^#?(\d+)$")
LOGIN_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
# leaves room under discord's 4096 character limit for the "...and N more" line
LIST_CHAR_LIMIT = 3900

HELP_TEXT = """\
`issues <what's wrong> -<project>` report an issue,\
 e.g. `issues videoplane not working -videoplane`
`feature <what you'd like> -<project>` request a feature,\
 e.g. `feature add dark mode -videoplane`
`list` open issues and features assigned to you
`list -all` all open issues and features, with their project and assignee
`close #4` / `reopen #4` close or reopen one (its reporter, owner or staff)
`github <username>` set your GitHub username, so GitHub issues can be assigned to you

Staff only:
`project add <project>` add a project
`project remove <project>` remove a project and its issues and features
`project link <project> <owner/repo>` sync a project with a GitHub repo
`project unlink <project>` stop syncing it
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


def require_github():
    if not ENV.GITHUB_TOKEN:
        raise CommandError("GitHub sync isn't set up: GITHUB_TOKEN is missing.")


async def resync_open_issues(project: Project):
    """Queue the project's open, linked issues to be sent to github again
    (e.g. so github shows the new owner)."""
    if not project.github_repo:
        return
    async with push_lock:
        await Issue.objects.filter(
            project=project, status=Issue.OPEN, github_number__isnull=False
        ).aupdate(github_pending=True)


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

    issue = await Issue.objects.acreate(
        project=project,
        reported_by=user,
        message=description,
        kind=kind,
        github_pending=bool(project.github_repo),
    )
    await message.add_reaction("👍")
    if project.assignee is None:
        await reply(
            message,
            f"📝 {noun.capitalize()} added",
            f"No one is assigned to `{project.name}` yet. Staff can run"
            f" `assign {project.name} @user`.",
        )
    if project.github_repo:
        await push_now(issue.pk)
        await issue.arefresh_from_db()
        if issue.github_number:
            await reply(
                message,
                f"🔗 #{issue.pk} is on GitHub",
                f"[GH #{issue.github_number}]({issue.github_url})",
            )
        else:
            reason = issue.github_error or "GitHub sync isn't set up yet."
            await reply_error(
                message,
                f"#{issue.pk} is saved, but isn't on GitHub yet: {reason}"
                " It will be sent as soon as it can.",
            )


async def link_project(message: discord.Message, project: Project, repo: str):
    require_github()
    if not REPO_RE.match(repo):
        raise CommandError(f"`{repo}` isn't a repo: use `owner/repo`.")
    taken = (
        await Project.objects.filter(github_repo__iexact=repo)
        .exclude(pk=project.pk)
        .afirst()
    )
    if taken:
        raise CommandError(f"`{repo}` is already linked to `{taken.name}`.")

    notes: list[str] = []
    try:
        async with github_client() as gh:
            repo = str((await gh.get_repo(repo))["full_name"])
            open_issues = await gh.open_issues(repo)
            if ENV.GITHUB_WEBHOOK_URL and ENV.GITHUB_WEBHOOK_SECRET:
                try:
                    if await gh.ensure_webhook(
                        repo, ENV.GITHUB_WEBHOOK_URL, ENV.GITHUB_WEBHOOK_SECRET
                    ):
                        notes.append("Added the webhook to the repo.")
                except GitHubError as e:
                    notes.append(
                        f"Couldn't add the webhook ({e}) Add it by hand so new"
                        " GitHub issues come in."
                    )
            else:
                notes.append(
                    "No webhook was added (GITHUB_WEBHOOK_URL isn't set): add one"
                    " to the repo so new GitHub issues come in."
                )
    except GitHubError as e:
        raise CommandError(f"Couldn't link `{repo}`: {e}") from e

    project.github_repo = repo
    await project.asave(update_fields=["github_repo"])
    imported = 0
    for data in open_issues:
        if await sync_to_async(record_github_issue)(project, repo, data, False):
            imported += 1
    # send the project's open issues that aren't on github yet
    async with push_lock:
        sent = await Issue.objects.filter(
            project=project, status=Issue.OPEN, github_number=None
        ).aupdate(github_pending=True)

    await reply(
        message,
        f"🔗 `{project.name}` is linked to {repo}",
        "\n".join(
            [
                f"Imported {imported} open GitHub issue{'s' if imported != 1 else ''}.",
                f"{sent} open journal issue{'s' if sent != 1 else ''} will be"
                " opened on GitHub.",
                *notes,
            ]
        ),
    )


async def manage_project(user: User, message: discord.Message, args: list[str]):
    action = args[0].lower() if args else ""
    expected = {"add": 2, "remove": 2, "link": 3, "unlink": 2}
    if expected.get(action) != len(args):
        raise CommandError(
            "Use `project add <project>`, `project remove <project>`,"
            " `project link <project> <owner/repo>` or `project unlink <project>`."
        )
    require_staff(user)
    name = project_name(args[1])

    if action == "add":
        if await Project.objects.filter(name=name).aexists():
            raise CommandError(f"The project `{name}` already exists.")
        await Project.objects.acreate(name=name)
    elif action == "remove":
        project = await get_project(name)
        await project.adelete()
    elif action == "link":
        return await link_project(message, await get_project(name), args[2])
    else:
        project = await get_project(name)
        if not project.github_repo:
            raise CommandError(f"`{name}` isn't linked to a GitHub repo.")
        project.github_repo = ""
        await project.asave(update_fields=["github_repo"])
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
    await resync_open_issues(project)
    await message.add_reaction("👍")


async def set_status(
    user: User, message: discord.Message, args: list[str], status: str
):
    verb = "close" if status == Issue.CLOSED else "reopen"
    match = NUMBER_RE.match(args[0]) if len(args) == 1 else None
    if match is None:
        raise CommandError(f"Which one? e.g. `{verb} #4`.")
    issue = (
        await Issue.objects.select_related("project")
        .filter(pk=int(match.group(1)))
        .afirst()
    )
    if issue is None:
        raise CommandError(f"There's no issue or feature #{match.group(1)}.")
    if not (
        user.is_staff
        or user.pk == issue.project.assignee_id  # type: ignore[attr-defined]
        or user.pk == issue.reported_by_id  # type: ignore[attr-defined]
    ):
        raise CommandError(
            f"Only its reporter, the owner of `{issue.project.name}` or staff can"
            f" {verb} #{issue.pk}."
        )
    if issue.status == status:
        raise CommandError(f"#{issue.pk} is already {status}.")

    linked = bool(issue.project.github_repo)
    async with push_lock:
        await Issue.objects.filter(pk=issue.pk).aupdate(
            status=status, github_pending=linked
        )
    await message.add_reaction("👍")
    if linked:
        await push_now(issue.pk)


async def set_github_username(user: User, message: discord.Message, args: list[str]):
    if not args:
        detail = await UserDetail.objects.filter(user=user).afirst()
        current = (detail.github_username if detail else "") or "not set"
        return await reply(
            message,
            "🐙 Your GitHub username",
            f"{current}. Set it with `github <username>`.",
        )
    login = args[0].lstrip("@")
    if len(args) != 1 or not LOGIN_RE.match(login):
        raise CommandError("Use `github <username>`, e.g. `github octocat`.")
    detail, _ = await UserDetail.objects.aget_or_create(user=user)
    detail.github_username = login
    await detail.asave(update_fields=["github_username"])
    # github should show them on the issues of the projects they own
    async for project in Project.objects.filter(assignee=user):
        await resync_open_issues(project)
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

    issues = (
        Issue.objects.select_related("project__assignee")
        .filter(status=Issue.OPEN)
        .order_by("-date_created")
    )
    if not show_all:
        issues = issues.filter(project__assignee=user)

    lines: list[str] = []
    async for issue in issues:
        text = discord.utils.escape_markdown(issue.message)
        line = f"#{issue.pk}"
        if issue.github_number:
            line += f" · [GH #{issue.github_number}]({issue.github_url})"
        line += f" · {issue.kind} · `{issue.project.name}`"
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
        if command in ("close", "reopen"):
            status = Issue.CLOSED if command == "close" else Issue.OPEN
            return await set_status(user, message, args, status)
        if command == "github":
            return await set_github_username(user, message, args)
        return await reply(message, "🐛 Issues channel", HELP_TEXT)
    except CommandError as e:
        return await reply_error(message, str(e))
