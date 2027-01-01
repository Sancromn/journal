from django.contrib import admin
from djangoql.admin import DjangoQLSearchMixin  # type: ignore

from .models import (
    Absence,
    CheckIn,
    Holiday,
    Issue,
    Journal,
    Message,
    Project,
    Token,
    UserDetail,
    Webhook,
)


@admin.register(UserDetail)
class UserDetailAdmin(DjangoQLSearchMixin, admin.ModelAdmin[UserDetail]):
    list_display = ("id", "user", "name", "timezone", "github_username")
    autocomplete_fields = ("user",)


@admin.register(CheckIn)
class CheckInAdmin(DjangoQLSearchMixin, admin.ModelAdmin[CheckIn]):
    list_display = (
        "id",
        "user",
        "message",
        "date_created",
    )
    list_filter = ("date_created",)


@admin.register(Absence)
class AbsenceAdmin(DjangoQLSearchMixin, admin.ModelAdmin[Absence]):
    list_display = (
        "id",
        "user",
        "message",
        "date",
        "days",
        "is_paid",
        "date_created",
    )
    list_filter = ("date_created",)


@admin.register(Journal)
class JournalAdmin(DjangoQLSearchMixin, admin.ModelAdmin[Journal]):
    list_display = (
        "id",
        "user",
        "message",
        "date_created",
    )
    list_filter = ("date_created",)


@admin.register(Holiday)
class HolidayAdmin(DjangoQLSearchMixin, admin.ModelAdmin[Holiday]):
    list_display = (
        "id",
        "description",
        "date",
        "created_by",
        "date_created",
    )
    list_filter = ("date_created",)


@admin.register(Message)
class MessageAdmin(DjangoQLSearchMixin, admin.ModelAdmin[Message]):
    list_display = (
        "id",
        "check_in",
        "absence",
        "holiday",
        "journal",
    )


@admin.register(Token)
class TokenAdmin(DjangoQLSearchMixin, admin.ModelAdmin[Token]):
    list_display = ["key", "user", "date_created"]
    fields = ("user",)
    autocomplete_fields = ["user"]


@admin.register(Webhook)
class WebhookAdmin(DjangoQLSearchMixin, admin.ModelAdmin[Webhook]):
    list_display = ["webhook_url", "date_created"]


@admin.register(Project)
class ProjectAdmin(DjangoQLSearchMixin, admin.ModelAdmin[Project]):
    list_display = ("id", "name", "assignee", "github_repo", "date_created")
    search_fields = ("name",)
    autocomplete_fields = ("assignee",)


@admin.register(Issue)
class IssueAdmin(DjangoQLSearchMixin, admin.ModelAdmin[Issue]):
    list_display = (
        "id",
        "kind",
        "status",
        "project",
        "message",
        "reported_by",
        "github_number",
        "github_pending",
        "date_created",
    )
    list_filter = (
        "kind",
        "status",
        "source",
        "github_pending",
        "discord_pending",
        "project",
        "date_created",
    )
    autocomplete_fields = ("project", "reported_by")
