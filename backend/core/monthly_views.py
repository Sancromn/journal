"""Staff-only monthly overview: everyone's journals and absences in one month."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.db.models.functions import TruncDate
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET

from core.attendance import expected_days, missed_check_ins, working_dates
from core.journal_views import display_names, is_staff, user_tz
from core.models import Absence, CheckIn, Holiday, Journal


@dataclass(frozen=True)
class Month:
    start: date
    end: date
    previous: date
    next: date | None  # None for the current month: there is nothing after it yet

    @property
    def is_current(self) -> bool:
        return self.next is None


def selected_month(value: str | None, today: date) -> Month:
    """The month for a YYYY-MM string; the current one if missing, invalid or
    in the future."""
    current = today.replace(day=1)
    try:
        start = datetime.strptime(value or "", "%Y-%m").date()
    except ValueError:
        start = current
    if start > current or start.year < 2000:
        start = current
    following = (start + timedelta(days=32)).replace(day=1)
    return Month(
        start=start,
        end=following - timedelta(days=1),
        previous=(start - timedelta(days=1)).replace(day=1),
        next=following if start < current else None,
    )


@login_required
@require_GET
def monthly(request: HttpRequest) -> HttpResponse:
    viewer = request.user
    assert isinstance(viewer, User)
    if not is_staff(viewer):
        raise PermissionDenied

    with timezone.override(user_tz(viewer)):
        today = timezone.localdate()
        month = selected_month(request.GET.get("month"), today)
        until = min(month.end, today)
        holidays = set(
            Holiday.objects.filter(
                date__gte=month.start, date__lte=month.end
            ).values_list("date", flat=True)
        )
        sent_this_month = Q(
            date_created__date__gte=month.start, date_created__date__lte=month.end
        )

        journals: defaultdict[int, dict[date, int]] = defaultdict(dict)
        for user_id, day, n in (
            Journal.objects.filter(sent_this_month)
            .annotate(day=TruncDate("date_created"))
            .values("user_id", "day")
            .annotate(n=Count("pk"))
            .values_list("user_id", "day", "n")
        ):
            journals[user_id][day] = n

        noted: defaultdict[int, set[date]] = defaultdict(set)
        undated: defaultdict[int, int] = defaultdict(int)
        for user_id, day in (
            Absence.objects.filter(
                Q(date__gte=month.start, date__lte=month.end)
                | (Q(date=None) & sent_this_month)
            )
            .exclude(message="")
            .values_list("user_id", "date")
        ):
            if day is None:
                undated[user_id] += 1
            else:
                noted[user_id].add(day)

        # active people who had joined by then, plus anyone who has left since
        # but did something that month
        seen = (
            set(journals)
            | set(noted)
            | set(undated)
            | set(
                CheckIn.objects.filter(sent_this_month).values_list(
                    "user_id", flat=True
                )
            )
        )
        people = User.objects.filter(
            Q(is_active=True, date_joined__date__lte=month.end) | Q(pk__in=seen)
        )
        users = list(people)
        names = display_names(people)
        expected = expected_days(users, month.start, until, holidays)
        # today isn't over yet, so it can't be an absence
        missed = missed_check_ins(
            users, month.start, min(month.end, today - timedelta(days=1)), holidays
        )

        rows: list[dict[str, object]] = []
        for u in sorted(users, key=lambda u: names[u.pk].lower()):
            explained = len(missed[u.pk] & noted[u.pk])
            rows.append(
                {
                    "pk": u.pk,
                    "name": names[u.pk],
                    "username": u.username,
                    "is_active": u.is_active,
                    "journals": sum(journals[u.pk].values()),
                    "days_journaled": len(expected[u.pk] & set(journals[u.pk])),
                    "days_expected": len(expected[u.pk]),
                    "absences": len(missed[u.pk]),
                    "with_message": explained,
                    "no_message": len(missed[u.pk]) - explained,
                    "undated": undated[u.pk],
                }
            )

        return render(
            request,
            "core/monthly.html",
            {
                "month": month,
                "rows": rows,
                "working_days": len(working_dates(month.start, until, holidays)),
                "holidays": len(holidays),
            },
        )
