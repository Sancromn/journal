"""Web issues: a read-only list of the issues and feature requests reported in the
Discord issues channel.

Issues, projects and assignments are only managed through the Discord bot; this
page just shows them. Like `list` in the channel it shows the issues assigned to
you by default, and like `list -all` everyone's with ?show=all.
"""

from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET

from core.journal_views import display_names, user_tz
from core.models import Issue, Project


@login_required
@require_GET
def issues(request: HttpRequest) -> HttpResponse:
    viewer = request.user
    assert isinstance(viewer, User)

    show = "all" if request.GET.get("show") == "all" else "mine"
    # open by default, like `list` in the channel
    status = request.GET.get("status", Issue.OPEN)
    if status not in (Issue.OPEN, Issue.CLOSED, "all"):
        status = Issue.OPEN
    projects = list(Project.objects.order_by("name"))
    wanted = request.GET.get("project", "")
    project = next((p for p in projects if p.name == wanted), None)

    qs = Issue.objects.select_related(
        "project", "project__assignee", "reported_by"
    ).order_by("-date_created", "-pk")
    if show == "mine":
        qs = qs.filter(project__assignee=viewer)
    if project:
        qs = qs.filter(project=project)
    if status != "all":
        qs = qs.filter(status=status)
    found = list(qs)

    people = {i.reported_by.pk for i in found if i.reported_by} | {
        i.project.assignee.pk for i in found if i.project.assignee
    }
    names = display_names(User.objects.filter(pk__in=people))
    rows = [
        {
            "issue": i,
            "assignee": names[i.project.assignee.pk] if i.project.assignee else "",
            "reported_by": names[i.reported_by.pk]
            if i.reported_by
            else i.reporter_name,
        }
        for i in found
    ]

    with timezone.override(user_tz(viewer)):
        return render(
            request,
            "core/issues.html",
            {
                "rows": rows,
                "counts": {
                    "issue": sum(i.kind == Issue.ISSUE for i in found),
                    "feature": sum(i.kind == Issue.FEATURE for i in found),
                },
                "projects": projects,
                "filters": {
                    "show": show,
                    "project": project.name if project else "",
                    "status": status,
                },
            },
        )
