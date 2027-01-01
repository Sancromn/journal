"""GitHub calls /github/webhook/ when issues change in a repo linked to a project."""

import hashlib
import hmac
import json

from django.http import HttpRequest, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from core.issue_sync import apply_issue_event
from project.env import ENV


def valid_signature(body: bytes, signature: str) -> bool:
    expected = hmac.new(
        ENV.GITHUB_WEBHOOK_SECRET.encode(), body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(signature, f"sha256={expected}")


@csrf_exempt
@require_POST
def github_webhook(request: HttpRequest) -> HttpResponse:
    if not ENV.GITHUB_WEBHOOK_SECRET:
        return HttpResponse("GITHUB_WEBHOOK_SECRET isn't set.", status=503)
    if not valid_signature(
        request.body, request.headers.get("X-Hub-Signature-256", "")
    ):
        return HttpResponse("Bad signature.", status=403)

    event = request.headers.get("X-GitHub-Event", "")
    if event == "ping":
        return HttpResponse("pong")
    if event != "issues":
        return HttpResponse(status=204)

    try:
        payload = json.loads(request.body)
        action = str(payload["action"])
        repo = str(payload["repository"]["full_name"])
        issue = payload["issue"]
    except (ValueError, KeyError, TypeError):
        return HttpResponse("Not an issues event.", status=400)
    apply_issue_event(action, repo, issue)
    return HttpResponse(status=204)
