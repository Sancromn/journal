import secrets

import pytz
from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone


def get_default_token():
    return secrets.token_hex(20)


class UserDetail(models.Model):
    TIMEZONE_CHOICES = [(tz, tz) for tz in pytz.all_timezones]
    user = models.OneToOneField(
        User, on_delete=models.CASCADE, related_name="user_detail"
    )
    name = models.CharField(max_length=255, default="", blank=True)
    timezone = models.CharField(
        max_length=50, choices=TIMEZONE_CHOICES, default="Asia/Kathmandu"
    )
    # set with the `github <username>` command; used to assign github issues
    github_username = models.CharField(max_length=39, default="", blank=True)

    def __str__(self):
        return f"{self.user.username} detail"


class CheckIn(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    date_created = models.DateTimeField(default=timezone.now)
    message = models.TextField(default="", blank=True)

    def __str__(self):
        return f"CheckIn #{self.pk}"


class Absence(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    days = models.PositiveSmallIntegerField(default=1)
    # the day the person is away; required for new absences (taken from the message)
    date = models.DateField(null=True, blank=True)
    date_created = models.DateTimeField(default=timezone.now)
    message = models.TextField(default="", blank=True)
    is_paid = models.BooleanField(default=True)

    def __str__(self):
        return f"Absence #{self.pk}"


class Journal(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    date_created = models.DateTimeField(default=timezone.now)
    message = models.TextField(default="", blank=True)

    def __str__(self):
        return f"Journal #{self.pk}"


class Holiday(models.Model):
    created_by = models.ForeignKey(User, on_delete=models.CASCADE)
    date_created = models.DateTimeField(default=timezone.now)
    date = models.DateField()
    description = models.TextField(default="", blank=True)

    def __str__(self):
        return self.description


class Project(models.Model):
    # lowercase, used as "-name" when reporting an issue
    name = models.CharField(max_length=100, unique=True)
    # the issues of the project are assigned to this user
    assignee = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        related_name="assigned_projects",
        null=True,
        blank=True,
    )
    # "owner/repo" whose issues are synced with this project, if any
    github_repo = models.CharField(max_length=140, default="", blank=True)
    date_created = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return self.name


class Issue(models.Model):
    ISSUE = "issue"
    FEATURE = "feature"
    KIND_CHOICES = [(ISSUE, "Issue"), (FEATURE, "Feature request")]

    project = models.ForeignKey(
        Project, on_delete=models.CASCADE, related_name="issues"
    )
    OPEN = "open"
    CLOSED = "closed"
    STATUS_CHOICES = [(OPEN, "Open"), (CLOSED, "Closed")]

    DISCORD = "discord"
    GITHUB = "github"
    SOURCE_CHOICES = [(DISCORD, "Discord"), (GITHUB, "GitHub")]

    project = models.ForeignKey(
        Project, on_delete=models.CASCADE, related_name="issues"
    )
    # issues and feature requests share one table, so they share one numbering
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default=ISSUE)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=OPEN)
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default=DISCORD)
    # empty for issues opened on github by someone without a journal account
    reported_by = models.ForeignKey(
        User, on_delete=models.CASCADE, null=True, blank=True
    )
    # github login of whoever opened it on github
    github_author = models.CharField(max_length=39, default="", blank=True)
    date_created = models.DateTimeField(default=timezone.now)
    message = models.TextField(default="", blank=True)

    # the github issue this is linked to, if any
    github_repo = models.CharField(max_length=140, default="", blank=True)
    github_number = models.PositiveIntegerField(null=True, blank=True)
    # changes made here (created, closed, reassigned) not yet sent to github
    github_pending = models.BooleanField(default=False)
    # why the last attempt to send it to github failed, and when that was
    github_error = models.TextField(default="", blank=True)
    github_failed_at = models.DateTimeField(null=True, blank=True)
    # opened on github and not yet posted in the discord issues channel
    discord_pending = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["github_repo", "github_number"],
                condition=models.Q(github_number__isnull=False),
                name="unique_github_issue",
            )
        ]

    def __str__(self):
        return f"Issue #{self.pk}"

    @property
    def github_url(self) -> str:
        if not self.github_number:
            return ""
        return f"https://github.com/{self.github_repo}/issues/{self.github_number}"

    @property
    def reporter_name(self) -> str:
        if self.reported_by:
            return self.reported_by.username
        return f"{self.github_author} (GitHub)" if self.github_author else "unknown"


class Message(models.Model):
    id = models.BigIntegerField(primary_key=True)
    journal = models.ForeignKey(
        Journal,
        on_delete=models.CASCADE,
        related_name="message_journal",
        null=True,
        blank=True,
    )
    absence = models.ForeignKey(
        Absence,
        on_delete=models.CASCADE,
        related_name="message_absence",
        null=True,
        blank=True,
    )
    check_in = models.ForeignKey(
        CheckIn,
        on_delete=models.CASCADE,
        related_name="message_check_in",
        null=True,
        blank=True,
    )
    holiday = models.ForeignKey(
        Holiday,
        on_delete=models.CASCADE,
        null=True,
        related_name="message_holiday",
        blank=True,
    )


class Token(models.Model):
    key = models.CharField(max_length=255, unique=True, default=get_default_token)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    date_created = models.DateTimeField(default=timezone.now)


class Webhook(models.Model):
    webhook_url = models.URLField(default="")
    date_created = models.DateTimeField(default=timezone.now)
