# Journal

Journal is a Django app with a Discord bot. It tracks a team's attendance,
absences, holidays, daily journals, and issues. People post in Discord
channels. The bot records each post, and the web app shows the results.

![Architecture](architecture.excalidraw.png)

## Features

### Discord bot

Each kind of record has its own channel, which you set in `.env`. A message
is only accepted if its author's Discord username matches a Django username.

| Channel | What to post | What happens |
| --- | --- | --- |
| Check-ins | Any message | Records one check-in per day, using the user's own timezone. Reacts 👋. |
| Absences | A message with the date, as `YY-MM-DD` or `YYYY-MM-DD`, e.g. `26-12-05 dentist appointment` | Records an absence for that date. The first `ABSENCES_ALLOWED_PER_MONTH` absences in a month are paid (🫡). After that they are unpaid (❌). |
| Journals | Any message | Records a journal entry. Reacts 👍. |
| Holidays | A message with `today`, `tomorrow`, `day after tomorrow` or a `YYYY-MM-DD` date | Adds a holiday on that date. Send `upcoming` to list the upcoming holidays. |
| Summary | `summary` | Shows how many days each person has to cover, the holidays in the next 30 days, and your own absences. |
| Issues | See below | Tracks issues and feature requests for each project. |

If you edit or delete a message in the check-in, absence, journal or holiday
channel, the bot updates or deletes the matching record.

Tag the bot with `help` (e.g. `@journal help`) in any channel to get a guide
to every channel and command, including GitHub sync. Anyone can ask, even
without a journal account.

**Issues channel commands**

```
issues <what's wrong> -<project>      report an issue, e.g. issues login broken -webapp
feature <what you'd like> -<project>  request a feature, e.g. feature add dark mode -webapp
list                                  open issues and features assigned to you
list -all                             all open ones, with their project and assignee
close #4 / reopen #4                  close or reopen one (its reporter, the project owner or staff)
github <username>                     save your GitHub username (send github alone to see it)

Staff only:
project add <project>                 add a project
project remove <project>              remove a project and its issues
project link <project> <owner/repo>   sync a project with a GitHub repo
project unlink <project>              stop syncing it
assign <project> @user                assign a project's issues to someone
```

Send any other message in the channel to get this help.

**GitHub sync (optional)**

A project can be linked to a GitHub repository. Once it is linked, the
project stays in sync with the repo in both directions:

- `issues` and `feature` also open an issue on GitHub. Issues get the `bug`
  label and features get the `enhancement` label. The GitHub issue is
  assigned to the project owner.
- A new issue opened on GitHub is posted in the issues channel within about
  30 seconds.
- `close` and `reopen` in Discord close and reopen the issue on GitHub.
  Closing or reopening it on GitHub does the same in the journal.
- `assign` also updates the assignee on GitHub.

To set it up:

1. Set `GITHUB_TOKEN`, `GITHUB_WEBHOOK_SECRET` and `GITHUB_WEBHOOK_URL` (see
   [Configuration](#configuration)), then restart the app and the bot.
2. Everyone runs `github <their-username>` once, so GitHub issues can be
   assigned to them.
3. Staff run `project link <project> <owner/repo>`. The bot imports the
   repo's open issues and adds the webhook to the repo itself.

If the bot can't add the webhook, add it by hand in the linked repo's
**Settings → Webhooks → Add webhook**:

| Field | Value |
| --- | --- |
| Payload URL | your `GITHUB_WEBHOOK_URL`, e.g. `https://journal.example.com/github/webhook/` |
| Content type | `application/json` |
| Secret | the same value as `GITHUB_WEBHOOK_SECRET` |
| Events | **Let me select individual events** → **Issues** only |

The webhook goes on each repo you link, not on this repository. If
**Recent Deliveries** shows a `403`, the two secrets don't match.

The bot sends changes to GitHub every 30 seconds. If GitHub is unreachable,
nothing is lost: each item is saved in the journal first and sent again
later. `project unlink` stops syncing in both directions.

### Web app

Everyone has to log in. Accounts are created in the Django admin.

- **Summary** (`/`): the whole team's check-in status for today and each
  person's latest journal. Staff can see everyone's absences this month.
  Other users only see their own.
- **My journal** (`/journal/`): a timeline of journal entries with filters.
- **Issues** (`/issues/`): a read-only list of issues and feature requests.
  You can filter it by project, by open or closed, and by "mine" or "all".
  For linked projects it also shows the GitHub issue.
- **Monthly** (`/monthly/`, staff only): everyone's journals and absences
  for any month.
- **Admin** (`/admin/`): manage users, timezones (through the user details),
  check-ins, absences, journals, holidays, projects, issues, tokens and
  outgoing webhooks. It has DjangoQL search.
- **GitHub webhook** (`/github/webhook/`): receives issue events from linked
  repos. Requests without a valid signature are rejected.

Every new check-in, absence, journal or holiday is also posted to each URL
listed under **Webhooks** in the admin.

## Configuration

All settings are read from a `.env` file. Start with a copy of
[`backend/sample.env`](backend/sample.env).

| Variable | Purpose |
| --- | --- |
| `DEBUG` | `True` for development. Set it to `False` in production, which turns on secure cookies and HSTS. |
| `SECRET_KEY` | Django secret key |
| `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` | Comma-separated lists of hosts and origins |
| `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Database connection |
| `DISCORD_BOT_TOKEN` | Bot token. The bot needs the **Message Content** intent. |
| `CHECK_IN_DISCORD_CHANNEL_ID`, `ABSENCE_DISCORD_CHANNEL_ID`, `JOURNAL_DISCORD_CHANNEL_ID`, `HOLIDAY_DISCORD_CHANNEL_ID`, `SUMMARY_DISCORD_CHANNEL_ID`, `ISSUES_DISCORD_CHANNEL_ID` | The channel for each feature |
| `WEEKLY_OFF_DAYS` | Weekly days off, comma-separated, where `0` is Monday and `6` is Sunday. Default `5,6`. |
| `ABSENCES_ALLOWED_PER_MONTH` | Paid absences per month. Default `2`. |
| `HOST_PORT` | Docker only: the host port for the web app. Default `8010`. |
| `GITHUB_TOKEN` | GitHub token for the sync. Leave it empty to turn the sync off. A fine-grained token needs **Issues: read and write** and **Webhooks: read and write** on the linked repos. |
| `GITHUB_WEBHOOK_SECRET` | A random string, e.g. from `openssl rand -hex 32`. GitHub signs webhook calls with it. |
| `GITHUB_WEBHOOK_URL` | The public URL of the webhook, e.g. `https://journal.example.com/github/webhook/`. |

## Run with Docker

```sh
git clone https://github.com/Sancromn/journal.git
cd journal
cp backend/sample.env .env   # then fill it in
docker compose up --build -d # or: task up
```

This starts three containers: `postgres`, `backend` and `discord_bot`. All
of them read the same `.env` file. Inside Docker, `POSTGRES_HOST` always
points to the database container, so you can leave it as `localhost`.
Database data is kept in the `postgres_data` volume.

The app runs at <http://127.0.0.1:8010>. Create the first admin account:

```sh
docker compose exec backend python manage.py createsuperuser
```

To stop everything, run `docker compose down` (or `task down`). The
database volume is kept.

## Local development

You need Python 3.11+, [uv](https://docs.astral.sh/uv/) and a running
Postgres database.

```sh
uv sync                      # create .venv and install dependencies
uv run pre-commit install    # install the git hooks (ruff, pyright)
cp backend/sample.env .env   # point it at your Postgres

cd backend
uv run python manage.py migrate
uv run python manage.py createsuperuser
uv run python manage.py runserver   # web app
uv run python -m discord_bot        # Discord bot, in a second terminal
```

Run the tests with `uv run python manage.py test` from `backend/`.

To add or remove a dependency, run `uv add <pkg>` or `uv remove <pkg>`.
Add `--dev` for development-only tools.

Pre-commit (ruff lint and format, plus strict pyright) runs in CI for every
push and pull request to `master`.

## Deployment

Every push to `master` deploys through
[`.github/workflows/deploy.yml`](.github/workflows/deploy.yml). It runs
[`scripts/deploy.sh`](scripts/deploy.sh), which copies the code to
`~/journal/src` on the server and runs `docker compose up -d --build`
there.

One-time setup:

1. On the server, install Docker and create `~/journal/.env`, in the same
   format as above.
2. In the GitHub repository, add these Actions secrets:
   - `SSH_TARGET`, e.g. `ubuntu@1.2.3.4`
   - `SSH_PRIVATE_KEY`: a key whose public half is in the server's
     `~/.ssh/authorized_keys`
   - `SSH_PORT` (optional, default `22`)
   - `SSH_KNOWN_HOSTS`: the output of `ssh-keyscan -p <port> <server-ip>`
3. The app only listens on `127.0.0.1:8010`. Put a reverse proxy in front
   of it, e.g. nginx with `proxy_pass http://127.0.0.1:8010;`.

To deploy by hand, run `task deploy SSH_TARGET=ubuntu@1.2.3.4` or
`scripts/deploy.sh ubuntu@1.2.3.4`.

## Project layout

```
backend/
  project/       Django settings, URLs and the .env loader (env.py)
  core/          models, admin, views and templates for the web app
  discord_bot/   the bot (python -m discord_bot) and one module per channel
scripts/         deploy script
taskfile.yml     shortcuts: task up / down / deploy
```

## License

[MIT](LICENSE)
