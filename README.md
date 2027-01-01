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

**Issues channel commands**

```
issues <what's wrong> -<project>      report an issue, e.g. issues login broken -webapp
feature <what you'd like> -<project>  request a feature, e.g. feature add dark mode -webapp
list                                  issues and features assigned to you
list -all                             all of them, with their project and assignee

Staff only:
project add <project>                 add a project
project remove <project>              remove a project and its issues
assign <project> @user                assign a project's issues to someone
```

Send any other message in the channel to get this help.

### Web app

Everyone has to log in. Accounts are created in the Django admin.

- **Summary** (`/`): the whole team's check-in status for today and each
  person's latest journal. Staff can see everyone's absences this month.
  Other users only see their own.
- **My journal** (`/journal/`): a timeline of journal entries with filters.
- **Issues** (`/issues/`): a read-only list of issues and feature requests.
  You can filter it by project, and by "mine" or "all".
- **Monthly** (`/monthly/`, staff only): everyone's journals and absences
  for any month.
- **Admin** (`/admin/`): manage users, timezones (through the user details),
  check-ins, absences, journals, holidays, projects, issues, tokens and
  outgoing webhooks. It has DjangoQL search.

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
