from django.contrib import admin

from .models import BoardItem, CalendarEvent


@admin.register(BoardItem)
class BoardItemAdmin(admin.ModelAdmin):
    list_display = ("title", "kind", "scope", "owner", "completed", "updated_at")
    list_filter = ("kind", "scope", "completed")
    search_fields = ("title",)
    readonly_fields = ("version", "created_at", "updated_at")


@admin.register(CalendarEvent)
class CalendarEventAdmin(admin.ModelAdmin):
    list_display = ("title", "starts_at", "scope", "owner", "source")
    list_filter = ("scope", "source")
    search_fields = ("title",)
