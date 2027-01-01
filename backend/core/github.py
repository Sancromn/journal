"""GitHub side of the issues sync: an async API client and the conventions both
directions share (labels for issues and features, the marker that links a github
issue to the journal issue it came from)."""

import re
from typing import Any

import httpx

API_URL = "https://api.github.com"
REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+$")
# put in the body of github issues opened from the journal, so the webhook github
# sends back for them links them instead of importing a copy
MARKER = "<!-- journal-issue:{} -->"
MARKER_RE = re.compile(r"<!-- journal-issue:(\d+) -->")
ISSUE_LABEL = "bug"
FEATURE_LABEL = "enhancement"
FEATURE_LABELS = {FEATURE_LABEL, "feature", "feature request"}
# most open issues imported when a project is linked
IMPORT_LIMIT = 500


def is_feature(labels: list[dict[str, Any]]) -> bool:
    return any(str(label.get("name", "")).lower() in FEATURE_LABELS for label in labels)


def linked_journal_id(body: str | None) -> int | None:
    match = MARKER_RE.search(body or "")
    return int(match.group(1)) if match else None


class GitHubError(Exception):
    """A GitHub request failed; the message is safe to show in Discord."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


def describe_error(response: httpx.Response) -> str:
    try:
        detail = str(response.json().get("message", ""))
    except ValueError:
        detail = ""
    status = response.status_code
    if status == 401:
        return "GitHub rejected the token. Check GITHUB_TOKEN."
    if status == 404:
        return "Not found on GitHub, or the token has no access to it."
    return f"GitHub request failed ({status}): {detail or response.reason_phrase}."


class GitHub:
    def __init__(self, token: str, transport: httpx.AsyncBaseTransport | None = None):
        self.client = httpx.AsyncClient(
            base_url=API_URL,
            transport=transport,
            timeout=20,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )

    async def __aenter__(self) -> "GitHub":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.client.aclose()

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = await self.client.request(method, path, **kwargs)
        except httpx.RequestError as e:
            raise GitHubError(f"Couldn't reach GitHub: {e}") from e
        if response.is_error:
            raise GitHubError(describe_error(response), response.status_code)
        return response.json() if response.content else None

    async def get_repo(self, repo: str) -> dict[str, Any]:
        return await self.request("GET", f"/repos/{repo}")

    async def open_issues(self, repo: str) -> list[dict[str, Any]]:
        """Open issues (not pull requests), oldest first, up to IMPORT_LIMIT."""
        issues: list[dict[str, Any]] = []
        page = 1
        while len(issues) < IMPORT_LIMIT:
            batch: list[dict[str, Any]] = await self.request(
                "GET",
                f"/repos/{repo}/issues",
                params={
                    "state": "open",
                    "sort": "created",
                    "direction": "asc",
                    "per_page": 100,
                    "page": page,
                },
            )
            issues += [i for i in batch if "pull_request" not in i]
            if len(batch) < 100:
                break
            page += 1
        return issues[:IMPORT_LIMIT]

    async def create_issue(
        self, repo: str, title: str, body: str, label: str, assignees: list[str]
    ) -> dict[str, Any]:
        data: dict[str, Any] = {"title": title, "body": body, "labels": [label]}
        try:
            return await self.request(
                "POST", f"/repos/{repo}/issues", json={**data, "assignees": assignees}
            )
        except GitHubError as e:
            # 422: an assignee without access to the repo; open it unassigned
            if e.status != 422 or not assignees:
                raise
            return await self.request("POST", f"/repos/{repo}/issues", json=data)

    async def update_issue(
        self, repo: str, number: int, state: str, assignees: list[str] | None
    ) -> dict[str, Any]:
        """Set the state, and the assignees unless None."""
        path = f"/repos/{repo}/issues/{number}"
        data: dict[str, Any] = {"state": state}
        if assignees is None:
            return await self.request("PATCH", path, json=data)
        try:
            return await self.request(
                "PATCH", path, json={**data, "assignees": assignees}
            )
        except GitHubError as e:
            if e.status != 422:
                raise
            return await self.request("PATCH", path, json=data)

    async def ensure_webhook(self, repo: str, url: str, secret: str) -> bool:
        """Add an issues webhook for `url` unless the repo has one; True if added."""
        hooks: list[dict[str, Any]] = await self.request("GET", f"/repos/{repo}/hooks")
        if any(h.get("config", {}).get("url") == url for h in hooks):
            return False
        await self.request(
            "POST",
            f"/repos/{repo}/hooks",
            json={
                "name": "web",
                "active": True,
                "events": ["issues"],
                "config": {"url": url, "content_type": "json", "secret": secret},
            },
        )
        return True
