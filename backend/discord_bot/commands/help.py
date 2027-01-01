"""`@journal help` in any channel: a guide to every channel and command."""

import re

import discord

from project.env import ENV

# <@123>, <@!123> (users) and <@&123> (roles)
MENTION_TOKEN_RE = re.compile(r"<@[!&]?(\d+)>")


def is_help_request(message: discord.Message, bot_user: discord.abc.User) -> bool:
    """True for "@journal help": the bot tagged, and the rest of the text is "help"."""
    mentioned = any(m.id == bot_user.id for m in message.mentions) or any(
        # tagging the bot's own role (discord offers it next to the bot)
        role.tags is not None and role.tags.bot_id == bot_user.id
        for role in message.role_mentions
    )
    text = MENTION_TOKEN_RE.sub("", message.content).strip().lower()
    return mentioned and text == "help"


def channel(channel_id: int, name: str) -> str:
    """A clickable #channel link, or the plain name if the channel isn't set."""
    return f"<#{channel_id}>" if channel_id else f"#{name}"


def help_embed() -> discord.Embed:
    embed = discord.Embed(
        title="📖 How to use Journal",
        description=(
            "Post in the channel for what you want to record. Your Discord"
            " username must match your journal account."
        ),
        color=discord.Color.blurple(),
    )
    embed.add_field(
        name="👋 Check in",
        value=(
            f"Post any message in {channel(ENV.CHECK_IN_DISCORD_CHANNEL_ID, 'check-ins')}"
            " once a day."
        ),
        inline=False,
    )
    embed.add_field(
        name="📝 Journal",
        value=(
            f"Post what you worked on in {channel(ENV.JOURNAL_DISCORD_CHANNEL_ID, 'journal')}."
        ),
        inline=False,
    )
    embed.add_field(
        name="🏖️ Absence",
        value=(
            f"In {channel(ENV.ABSENCE_DISCORD_CHANNEL_ID, 'absences')}, post the date"
            " as `YY-MM-DD` and a reason, e.g. `26-12-05 dentist appointment`."
            f" The first {ENV.ABSENCES_ALLOWED_PER_MONTH} a month are paid (🫡),"
            " the rest unpaid (❌)."
        ),
        inline=False,
    )
    embed.add_field(
        name="📅 Holidays",
        value=(
            f"In {channel(ENV.HOLIDAY_DISCORD_CHANNEL_ID, 'holidays')}, post a holiday"
            " with `today`, `tomorrow`, `day after tomorrow` or a `YYYY-MM-DD` date."
            " Send `upcoming` to see the next ones."
        ),
        inline=False,
    )
    embed.add_field(
        name="📊 Summary",
        value=(
            f"Send `summary` in {channel(ENV.SUMMARY_DISCORD_CHANNEL_ID, 'summary')}"
            " for days to cover, upcoming holidays and your absences."
        ),
        inline=False,
    )
    embed.add_field(
        name="🐛 Issues and features",
        value=(
            f"In {channel(ENV.ISSUES_DISCORD_CHANNEL_ID, 'issues')}:\n"
            "`issues <what's wrong> -<project>` report an issue\n"
            "`feature <what you'd like> -<project>` request a feature\n"
            "`list` yours · `list -all` everyone's open ones\n"
            "`close #4` / `reopen #4` close or reopen one"
        ),
        inline=False,
    )
    embed.add_field(
        name="🐙 GitHub",
        value=(
            "`github <username>` once, so GitHub issues can be assigned to you.\n"
            "On projects linked to a repo, new issues and features also open on"
            " GitHub, issues opened on GitHub show up here within about 30"
            " seconds, and closing or reopening on either side syncs to the other."
        ),
        inline=False,
    )
    embed.add_field(
        name="🔧 Staff",
        value=(
            "`project add <project>` / `project remove <project>`\n"
            "`project link <project> <owner/repo>` / `project unlink <project>`\n"
            "`assign <project> @user`"
        ),
        inline=False,
    )
    embed.set_footer(
        text=(
            "Editing or deleting a check-in, journal, absence or holiday message"
            " updates or removes it."
        )
    )
    return embed


async def send_help(message: discord.Message):
    await message.reply(embed=help_embed(), mention_author=False)
