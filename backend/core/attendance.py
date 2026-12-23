from collections import defaultdict
from collections.abc import Iterable
from datetime import date, datetime, timedelta

from django.contrib.auth.models import User
from django.db.models import Max, Sum
from django.utils import timezone

from core.models import Absence, CheckIn, Holiday
from project.env import ENV


def count_working_days(start: date, end: date) -> int:
    """Days from start to end (inclusive) that are not weekly days off."""
    off_days = ENV.weekly_off_days
    return sum(
        1
        for i in range((end - start).days + 1)
        if (start + timedelta(days=i)).weekday() not in off_days
    )


def working_dates(start: date, end: date, holidays: set[date]) -> set[date]:
    """Dates from start to end (inclusive) that are neither weekly days off nor holidays."""
    off_days = ENV.weekly_off_days
    return {
        d
        for i in range((end - start).days + 1)
        if (d := start + timedelta(days=i)).weekday() not in off_days
        and d not in holidays
    }


def expected_days(
    users: Iterable[User], start: date, end: date, holidays: set[date]
) -> dict[int, set[date]]:
    """Per user: working days from start to end (inclusive, in the active timezone)
    since they joined. We don't record when someone left, so a deactivated user is
    only expected up to their last check-in."""
    users = list(users)
    working = working_dates(start, end, holidays)
    last_seen: dict[int, datetime] = dict(
        CheckIn.objects.filter(user__in=[u for u in users if not u.is_active])
        .values("user_id")
        .annotate(last=Max("date_created"))
        .values_list("user_id", "last")
    )
    expected: dict[int, set[date]] = {}
    for u in users:
        days = {d for d in working if d >= timezone.localtime(u.date_joined).date()}
        if not u.is_active:
            last = last_seen.get(u.pk)
            days = {d for d in days if last and d <= timezone.localtime(last).date()}
        expected[u.pk] = days
    return expected


def missed_check_ins(
    users: Iterable[User], start: date, end: date, holidays: set[date]
) -> dict[int, set[date]]:
    """Per user: expected working days on which they didn't check in."""
    expected = expected_days(users, start, end, holidays)
    checked: defaultdict[int, set[date]] = defaultdict(set)
    for user_id, moment in CheckIn.objects.filter(
        date_created__date__gte=start, date_created__date__lte=end
    ).values_list("user_id", "date_created"):
        checked[user_id].add(timezone.localtime(moment).date())
    return {pk: days - checked[pk] for pk, days in expected.items()}


def get_days_to_cover(user: User) -> int:
    """Working days since joining not covered by holidays, check-ins or paid absences."""
    joined = timezone.localdate(user.date_joined)
    today = timezone.localdate()
    total_days = count_working_days(joined, today)
    # holidays falling on a weekly day off are already excluded above
    holidays_count = sum(
        1
        for d in Holiday.objects.filter(date__gte=joined, date__lte=today).values_list(
            "date", flat=True
        )
        if d.weekday() not in ENV.weekly_off_days
    )
    check_ins = CheckIn.objects.filter(user=user).count()
    absences = (
        Absence.objects.filter(user=user, is_paid=True).aggregate(Sum("days"))[
            "days__sum"
        ]
        or 0
    )
    return total_days - holidays_count - check_ins - absences
