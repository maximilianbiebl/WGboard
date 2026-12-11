from django.conf import settings
from django.core.validators import MinLengthValidator
from django.db import models


class BoardItem(models.Model):
    class Kind(models.TextChoices):
        SHOPPING = "shopping", "Einkauf"
        TODO = "todo", "To-do"
        CHORE = "chore", "Putzplan"
        MOVIE = "movie", "Filme"
        BUCKET = "bucket", "Bucket List"

    class Scope(models.TextChoices):
        SHARED = "shared", "WG"
        PERSONAL = "personal", "Persönlich"

    kind = models.CharField(max_length=16, choices=Kind.choices)
    title = models.CharField(max_length=180, validators=[MinLengthValidator(1)])
    scope = models.CharField(max_length=10, choices=Scope.choices, default=Scope.SHARED)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="board_items",
    )
    client_id = models.UUIDField(null=True, blank=True, unique=True, editable=False)
    is_suggestion = models.BooleanField(default=False)
    approved = models.BooleanField(default=False)
    completed = models.BooleanField(default=False)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["completed", "created_at"]
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(scope="shared", owner__isnull=True) | models.Q(scope="personal", owner__isnull=False)),
                name="board_item_scope_owner_consistent",
            )
        ]

    def __str__(self):
        return self.title


class CalendarEvent(models.Model):
    title = models.CharField(max_length=180)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField(null=True, blank=True)
    scope = models.CharField(max_length=10, choices=BoardItem.Scope.choices, default=BoardItem.Scope.SHARED)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="calendar_events",
    )
    source = models.CharField(max_length=40, default="wgboard")
    external_id = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["starts_at"]
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(scope="shared", owner__isnull=True) | models.Q(scope="personal", owner__isnull=False)),
                name="calendar_event_scope_owner_consistent",
            )
        ]
