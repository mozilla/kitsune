"""Show in the admin the sources of product UI strings, with how each one's last sync went."""

from django.contrib import admin

from kitsune.llm.models import UIStringSource


@admin.register(UIStringSource)
class UIStringSourceAdmin(admin.ModelAdmin):
    list_display = ("name", "commit", "synced_at", "error")
    readonly_fields = ("name", "commit", "fingerprint", "synced_at", "error")

    def has_add_permission(self, request):
        return False
