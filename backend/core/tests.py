from datetime import date, datetime, time, timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.attendance import working_dates
from core.models import Absence, CheckIn, Holiday, Issue, Journal, Project
from core.monthly_views import selected_month
from discord_bot.utils import parse_absence_date
from project.env import ENV

HX = {"HX-Request": "true"}


class JournalPageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user("alice", password="pw")
        cls.bob = User.objects.create_user("bob", password="pw")
        cls.boss = User.objects.create_user("boss", password="pw", is_staff=True)
        Journal.objects.create(user=cls.alice, message="alice fixed the bug")
        Journal.objects.create(user=cls.bob, message="bob wrote docs")

    def test_requires_login(self):
        r = self.client.get(reverse("journal"))
        self.assertEqual(r.status_code, 302)

    def test_defaults_to_own_entries(self):
        self.client.force_login(self.alice)
        r = self.client.get(reverse("journal"))
        self.assertContains(r, "alice fixed the bug")
        self.assertNotContains(r, "bob wrote docs")

    def test_user_can_read_others_entries(self):
        self.client.force_login(self.alice)
        r = self.client.get(reverse("journal"), {"user": self.bob.pk})
        self.assertContains(r, "bob wrote docs")
        self.assertNotContains(r, "alice fixed the bug")

    def test_staff_can_view_everyone(self):
        self.client.force_login(self.boss)
        r = self.client.get(reverse("journal"), {"user": "all"})
        self.assertContains(r, "alice fixed the bug")
        self.assertContains(r, "bob wrote docs")

    def test_page_is_read_only(self):
        self.client.force_login(self.alice)
        r = self.client.post(reverse("journal"), {"message": "hi"})
        self.assertEqual(r.status_code, 405)
        self.assertEqual(Journal.objects.count(), 2)

    def test_filters_and_htmx_partial(self):
        Journal.objects.create(
            user=self.alice,
            message="old entry",
            date_created=timezone.now() - timedelta(days=30),
        )
        self.client.force_login(self.alice)
        start = (timezone.localdate() - timedelta(days=1)).isoformat()
        r = self.client.get(reverse("journal"), {"start": start}, headers=HX)
        self.assertContains(r, "alice fixed the bug")
        self.assertNotContains(r, "old entry")
        self.assertNotContains(r, "<html")
        r = self.client.get(reverse("journal"), {"q": "OLD"}, headers=HX)
        self.assertContains(r, "old entry")
        self.assertNotContains(r, "alice fixed the bug")

    def test_pagination_load_more(self):
        for i in range(25):
            Journal.objects.create(user=self.alice, message=f"entry {i}")
        self.client.force_login(self.alice)
        r = self.client.get(reverse("journal"))
        self.assertContains(r, "Load more")
        r = self.client.get(reverse("journal"), {"page": 2}, headers=HX)
        self.assertContains(r, 'class="entry"', count=6)


class DashboardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user("alice", password="pw")
        cls.bob = User.objects.create_user("bob", password="pw")
        cls.boss = User.objects.create_user("boss", password="pw", is_staff=True)
        CheckIn.objects.create(user=cls.alice)
        Journal.objects.create(
            user=cls.alice,
            message="old alice note",
            date_created=timezone.now() - timedelta(days=10),
        )
        Journal.objects.create(user=cls.alice, message="alice is fixing the bug")
        Journal.objects.create(user=cls.bob, message="bob is writing docs")
        Absence.objects.create(user=cls.bob, days=3, message="SECRET-ABSENCE")

    def test_requires_login(self):
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 302)

    def test_regular_user_sees_team_but_not_absences(self):
        self.client.force_login(self.alice)
        r = self.client.get(reverse("dashboard"))
        self.assertContains(r, "bob is writing docs")
        self.assertContains(r, "alice is fixing the bug")
        self.assertNotContains(r, "old alice note")  # only the latest one
        self.assertNotContains(r, "Absence (")  # no column of everyone's absences
        self.assertContains(r, "Your absence (")
        self.assertFalse(any(row["absence_days"] for row in r.context["rows"]))
        self.assertNotContains(r, reverse("absences", args=[self.bob.pk]))

    def test_staff_sees_missed_check_ins_this_month(self):
        today = timezone.localdate()
        month_start = today.replace(day=1)
        User.objects.filter(pk=self.bob.pk).update(
            date_joined=timezone.now() - timedelta(days=40)
        )
        # bob checks in on the first working day of the month (if it's past)
        expected = working_dates(month_start, today - timedelta(days=1), set())
        if expected:
            first = min(expected)
            CheckIn.objects.create(
                user=self.bob,
                date_created=timezone.make_aware(datetime.combine(first, time(12))),
            )
        self.client.force_login(self.boss)
        r = self.client.get(reverse("dashboard"))
        self.assertContains(r, "Absence (")
        bob = next(row for row in r.context["rows"] if row["username"] == "bob")
        self.assertEqual(bob["absence_days"], max(len(expected) - 1, 0))

    def test_today_counts_and_journal_link(self):
        self.client.force_login(self.boss)
        r = self.client.get(reverse("dashboard"))
        tiles = r.context["tiles"]
        self.assertEqual(tiles["checked_in"], 1)
        self.assertEqual(tiles["journals"], 2)
        self.assertEqual(tiles["journal_authors"], 2)
        today = timezone.localdate().isoformat()
        self.assertContains(
            r, f"?user={self.alice.pk}&amp;start={today}&amp;end={today}"
        )


class WorkingDatesTests(TestCase):
    def test_skips_days_off_and_holidays(self):
        # 2026-12-01 is a Tuesday; one week is 7 days
        start, end = date(2026, 12, 1), date(2026, 12, 7)
        days = working_dates(start, end, {date(2026, 12, 2)})
        self.assertNotIn(date(2026, 12, 2), days)
        week = {start + timedelta(days=i) for i in range(7)}
        expected = {
            d
            for d in week
            if d.weekday() not in ENV.weekly_off_days and d != date(2026, 12, 2)
        }
        self.assertEqual(days, expected)


class AbsenceDateParsingTests(TestCase):
    def test_accepts_short_and_long_dates(self):
        self.assertEqual(parse_absence_date("off 26-12-05 dentist"), date(2026, 12, 5))
        self.assertEqual(parse_absence_date("2026-12-05: sick"), date(2026, 12, 5))

    def test_rejects_missing_or_invalid_dates(self):
        self.assertIsNone(parse_absence_date("sick today"))
        self.assertIsNone(parse_absence_date("off 26-13-05"))
        self.assertIsNone(parse_absence_date("call 555-12-05-99"))


class AbsencePageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user("alice", password="pw")
        cls.boss = User.objects.create_user("boss", password="pw", is_staff=True)
        Absence.objects.create(
            user=cls.alice, date=timezone.localdate(), message="ALICE-AT-DENTIST"
        )

    def test_staff_sees_absence_messages(self):
        self.client.force_login(self.boss)
        r = self.client.get(reverse("absences", args=[self.alice.pk]))
        self.assertContains(r, "ALICE-AT-DENTIST")

    def test_regular_user_sees_own_absences_only(self):
        self.client.force_login(self.alice)
        r = self.client.get(reverse("absences", args=[self.alice.pk]))
        self.assertContains(r, "ALICE-AT-DENTIST")
        r = self.client.get(reverse("absences", args=[self.boss.pk]))
        self.assertEqual(r.status_code, 403)

    def test_dashboard_links_to_own_absences(self):
        url = reverse("absences", args=[self.alice.pk])
        self.client.force_login(self.boss)
        self.assertContains(self.client.get(reverse("dashboard")), url)
        self.client.force_login(self.alice)
        r = self.client.get(reverse("dashboard"))
        self.assertContains(r, url)
        self.assertNotContains(r, reverse("absences", args=[self.boss.pk]))


class PasswordChangeTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user("alice", password="old-pass-123")
        self.client.force_login(self.alice)

    def test_nav_links_to_password_change(self):
        r = self.client.get(reverse("dashboard"))
        self.assertContains(r, reverse("password_change"))

    def test_changes_password_and_stays_logged_in(self):
        r = self.client.post(
            reverse("password_change"),
            {
                "old_password": "old-pass-123",
                "new_password1": "brand-new-pass-456",
                "new_password2": "brand-new-pass-456",
            },
        )
        self.assertRedirects(r, reverse("password_change_done"))
        self.alice.refresh_from_db()
        self.assertTrue(self.alice.check_password("brand-new-pass-456"))
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 200)

    def test_wrong_old_password_is_rejected(self):
        r = self.client.post(
            reverse("password_change"),
            {
                "old_password": "nope",
                "new_password1": "brand-new-pass-456",
                "new_password2": "brand-new-pass-456",
            },
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'class="error"')
        self.alice.refresh_from_db()
        self.assertTrue(self.alice.check_password("old-pass-123"))


class NavRoleTests(TestCase):
    def test_role_badge_only_for_staff_and_admins(self):
        cases: list[tuple[User, str | None]] = [
            (User.objects.create_user("reg", password="pw"), None),
            (User.objects.create_user("st", password="pw", is_staff=True), "staff"),
            (
                User.objects.create_user(
                    "su", password="pw", is_staff=True, is_superuser=True
                ),
                "staff",
            ),
        ]
        for user, role in cases:
            self.client.force_login(user)
            r = self.client.get(reverse("dashboard"))
            if role:
                self.assertContains(r, f'<span class="role">{role}</span>')
            else:
                self.assertNotContains(r, 'class="role"')


def at_noon(day: date) -> datetime:
    return timezone.make_aware(datetime.combine(day, time(12)))


class SelectedMonthTests(TestCase):
    def test_past_month_and_year_boundary(self):
        month = selected_month("2025-12", date(2026, 3, 15))
        self.assertEqual(month.start, date(2025, 12, 1))
        self.assertEqual(month.end, date(2025, 12, 31))
        self.assertEqual(month.previous, date(2025, 11, 1))
        self.assertEqual(month.next, date(2026, 1, 1))

    def test_falls_back_to_current_month(self):
        for value in (None, "", "nope", "2026-13", "2026-04", "0001-01"):
            month = selected_month(value, date(2026, 3, 15))
            self.assertEqual(month.start, date(2026, 3, 1), value)
            self.assertTrue(month.is_current)


class MonthlyPageTests(TestCase):
    """June 2026: the 1st is a Monday; 2 June is a holiday."""

    @classmethod
    def setUpTestData(cls):
        joined = at_noon(date(2026, 1, 1))
        cls.boss = User.objects.create_user(
            "boss", password="pw", is_staff=True, date_joined=joined
        )
        cls.alice = User.objects.create_user("alice", password="pw", date_joined=joined)
        cls.gone = User.objects.create_user(
            "gone", password="pw", date_joined=joined, is_active=False
        )
        cls.new = User.objects.create_user(
            "newbie", password="pw", date_joined=at_noon(date(2026, 7, 5))
        )
        Holiday.objects.create(
            created_by=cls.boss, date=date(2026, 6, 2), description="holiday"
        )
        cls.working = sorted(
            working_dates(date(2026, 6, 1), date(2026, 6, 30), {date(2026, 6, 2)})
        )
        # alice is away on the last two working days
        for day in cls.working[:-2]:
            CheckIn.objects.create(user=cls.alice, date_created=at_noon(day))
        Absence.objects.create(user=cls.alice, date=cls.working[-1], message="DENTIST")
        Absence.objects.create(
            user=cls.alice, date_created=at_noon(date(2026, 6, 10)), message="OLD-STYLE"
        )
        # two journals on one day, one on the holiday, one in another month
        for day in (cls.working[0], cls.working[0], date(2026, 6, 2)):
            Journal.objects.create(
                user=cls.alice, message="JUNE", date_created=at_noon(day)
            )
        Journal.objects.create(
            user=cls.alice, message="JULY", date_created=at_noon(date(2026, 7, 1))
        )
        # left after the third working day, having missed the second
        for day in (cls.working[0], cls.working[2]):
            CheckIn.objects.create(user=cls.gone, date_created=at_noon(day))

    def rows(self, month: str):
        self.client.force_login(self.boss)
        r = self.client.get(reverse("monthly"), {"month": month})
        self.assertEqual(r.status_code, 200)
        return r, {row["username"]: row for row in r.context["rows"]}

    def test_staff_only(self):
        self.assertEqual(self.client.get(reverse("monthly")).status_code, 302)
        self.client.force_login(self.alice)
        self.assertEqual(self.client.get(reverse("monthly")).status_code, 403)
        r = self.client.get(reverse("dashboard"))
        self.assertNotContains(r, reverse("monthly"))
        self.client.force_login(self.boss)
        r = self.client.get(reverse("dashboard"))
        self.assertContains(r, reverse("monthly"))

    def test_counts_journals_and_absences(self):
        r, rows = self.rows("2026-06")
        alice = rows["alice"]
        self.assertEqual(alice["journals"], 3)
        self.assertEqual(alice["absences"], 2)
        self.assertContains(
            r, f"?user={self.alice.pk}&amp;start=2026-06-01&amp;end=2026-06-30"
        )
        self.assertContains(
            r, reverse("absences", args=[self.alice.pk]) + "?month=2026-06"
        )

    def test_people_who_left_or_had_not_joined(self):
        _, rows = self.rows("2026-06")
        self.assertNotIn("newbie", rows)
        self.assertEqual(rows["gone"]["absences"], 1)  # nothing after they left
        _, rows = self.rows("2026-05")
        self.assertNotIn("gone", rows)

    def test_absences_page_shows_the_chosen_month(self):
        self.client.force_login(self.boss)
        url = reverse("absences", args=[self.alice.pk])
        r = self.client.get(url, {"month": "2026-06"})
        self.assertEqual(r.context["missed"], 2)
        self.assertContains(r, "DENTIST")
        self.assertContains(r, "OLD-STYLE")
        r = self.client.get(url, {"month": "2026-05"})
        self.assertNotContains(r, "DENTIST")
        self.assertNotContains(r, "OLD-STYLE")


class IssuePageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user("alice", password="pw")
        cls.bob = User.objects.create_user("bob", password="pw")
        videoplane = Project.objects.create(name="videoplane", assignee=cls.alice)
        website = Project.objects.create(name="website")
        Issue.objects.create(
            project=videoplane, reported_by=cls.bob, message="videoplane not working"
        )
        Issue.objects.create(project=website, reported_by=cls.alice, message="404 page")
        Issue.objects.create(
            project=website,
            reported_by=cls.bob,
            message="dark mode please",
            kind=Issue.FEATURE,
        )

    def test_requires_login(self):
        r = self.client.get(reverse("issues"))
        self.assertEqual(r.status_code, 302)

    def test_defaults_to_issues_assigned_to_me(self):
        self.client.force_login(self.alice)
        r = self.client.get(reverse("issues"))
        self.assertContains(r, "videoplane not working")
        self.assertNotContains(r, "404 page")
        self.assertContains(r, "1 issue · 0 features<")

        self.client.force_login(self.bob)
        r = self.client.get(reverse("issues"))
        self.assertContains(r, "No open issues or features are assigned to you.")

    def test_everyone_and_project_filter(self):
        self.client.force_login(self.bob)
        r = self.client.get(reverse("issues"), {"show": "all"})
        self.assertContains(r, "videoplane not working")
        self.assertContains(r, "404 page")
        self.assertContains(r, "Unassigned")

        self.assertContains(r, "2 issues · 1 feature<")

        r = self.client.get(reverse("issues"), {"show": "all", "project": "website"})
        self.assertContains(r, "1 issue · 1 feature<")
        self.assertNotContains(r, "videoplane not working")
        self.assertContains(r, "404 page")
        self.assertContains(r, "dark mode please")
        self.assertContains(r, '<span class="pill pill-in">Feature</span>')

    def test_page_is_read_only(self):
        self.client.force_login(self.alice)
        r = self.client.post(reverse("issues"), {"message": "hi"})
        self.assertEqual(r.status_code, 405)
        self.assertEqual(Issue.objects.count(), 3)

    def test_nav_links_to_issues(self):
        self.client.force_login(self.bob)
        r = self.client.get(reverse("dashboard"))
        self.assertContains(r, f'href="{reverse("issues")}"')

    def test_admin_lists_projects_and_issues(self):
        admin = User.objects.create_superuser("root", "root@example.com", "pw")
        self.client.force_login(admin)
        for name in ("project", "issue"):
            r = self.client.get(reverse(f"admin:core_{name}_changelist"))
            self.assertEqual(r.status_code, 200, name)
