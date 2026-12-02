"""What the UI labels feature saves: the products' strings."""

from django.db import models

from kitsune.sumo.models import ModelBase


class UIStringSource(ModelBase):
    """A repository of product UI strings, and how its last sync went."""

    name = models.CharField(max_length=64, unique=True)
    commit = models.CharField(max_length=40, blank=True)
    fingerprint = models.CharField(
        max_length=64,
        blank=True,
        help_text="Changes when the strings must be read again: a new commit, a new "
        "version of our parsers, or a change in the locales an owner ships.",
    )
    synced_at = models.DateTimeField(
        null=True, blank=True, help_text="When the last sync that succeeded finished."
    )
    error = models.TextField(
        blank=True,
        help_text="Why the last sync failed, or where it found no strings but expected some.",
    )

    class Meta:
        verbose_name = "UI string source"
        verbose_name_plural = "UI string sources"

    def __str__(self):
        return self.name


class UIStringCatalog(ModelBase):
    """
    The UI strings one owner shows in one locale, as its users see them.

    A row exists only for English and for the locales the owner ships. An owner
    whose strings come from several sources has one row per source.
    """

    owner = models.CharField(max_length=32)
    source = models.ForeignKey(UIStringSource, on_delete=models.CASCADE, related_name="+")
    locale = models.CharField(
        max_length=16,
        help_text="A SUMO locale, or the owner's own code for an extra variant like es-MX.",
    )
    strings = models.JSONField(default=dict, help_text="Map of string ID to text.")
    comments = models.JSONField(
        default=dict, help_text="Map of string ID to its source comment. English only."
    )
    strings_by_text = models.JSONField(
        default=dict,
        help_text="Map of a text, without its case and trailing punctuation, to the strings "
        "that have it: each with its ID and its exact text. English only.",
    )
    terms = models.TextField(
        blank=True,
        help_text="The Fluent terms these files define, like brand names, for reading "
        "the owner's strings in other sources.",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["owner", "locale", "source"], name="unique_ui_string_catalog"
            )
        ]

    def __str__(self):
        return f"{self.owner} [{self.locale}]"
