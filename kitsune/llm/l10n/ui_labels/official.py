"""
Find the official label for a label in a locale: the translation its owner shows.

An owner can have several translations for a label's text. Each is a spot. These
rules settle which one is the official label, in this order:

- Only one translation: that is it.
- The label's spot, which an LLM chose from the article: that is it.
- Still unclear: there is none, and we say what the choices are.
"""

import re
from collections.abc import Iterable
from typing import NamedTuple

from django.conf import settings

from kitsune.llm.l10n.ui_labels.owners import OWNERS, LabelOwner
from kitsune.llm.l10n.ui_labels.strings.catalogs import (
    get_owners_shipping,
    get_strings_with_text,
    get_translations,
)
from kitsune.llm.l10n.ui_labels.text import normalize

# A translation with any of these in it would break the label it is written into, so
# it can't be an official label.
BREAKS_MARKUP = re.compile(r"[{}\[\]<>\n]")

# Why a label has no official label.
NO_OWNER = "no owner"  # It belongs to something we don't know, or it isn't a label.
NOT_LOADED = "strings not loaded"  # We know the owner, but don't have its strings yet.
NO_STRING = "no string"  # The owner has no string with this text.
NOT_SHIPPED = "not shipped"  # The owner doesn't ship this locale.
NOT_TRANSLATED = "not translated"  # The owner ships the locale, and shows English here.

# Which rule settled it.
ONLY_ONE = "only one"
SPOT = "spot"
UNCLEAR = "unclear"


class OfficialLabel(NamedTuple):
    """
    What we found for one label in one locale.

    `outcome` is a rule, or the reason there is no official label. `label` is the
    official label, when a rule settled one. `labels` are all the official labels
    for the label's text.
    """

    outcome: str
    label: str = ""
    labels: tuple[str, ...] = ()


class OfficialLabels:
    """What the owners show in one locale for the texts of an English revision's labels."""

    def __init__(self, texts: Iterable[str], locale: str):
        self.found = get_strings_with_text(texts)
        self.loaded = get_owners_shipping(settings.WIKI_DEFAULT_LANGUAGE)
        self.shipping = get_owners_shipping(locale)
        self.string_ids = {
            owner: [string["id"] for strings in by_text.values() for string in strings]
            for owner, by_text in self.found.items()
            if owner in self.shipping
        }
        self.translated = {
            owner: get_translations(owner, locale, ids) for owner, ids in self.string_ids.items()
        }

    def spots(self, owner: str, text: str) -> dict[str, list[str]]:
        """
        Return the owner's spots for a text: each of its translations in the locale,
        with the IDs of the strings that have it.
        """
        translated = self.translated.get(owner, {})
        spots: dict[str, list[str]] = {}
        same: dict[str, str] = {}
        for string in self.found.get(owner, {}).get(text, ()):
            translation = translated.get(string["id"])
            if translation and not BREAKS_MARKUP.search(translation):
                # Translations that differ only in things like the kind of apostrophe are one.
                shown = same.setdefault(normalize(translation), translation)
                spots.setdefault(shown, []).append(string["id"])
        return spots

    def of(self, label_owner: LabelOwner) -> OfficialLabel:
        """Find the official label for a label, given what an LLM said about its owner."""
        owner, text = label_owner.owner, label_owner.text
        if owner not in OWNERS:
            return OfficialLabel(NO_OWNER)
        if owner not in self.loaded:
            return OfficialLabel(NOT_LOADED)
        if text not in self.found.get(owner, {}):
            return OfficialLabel(NO_STRING)
        if owner not in self.shipping:
            return OfficialLabel(NOT_SHIPPED)
        if not (labels := tuple(self.spots(owner, text))):
            return OfficialLabel(NOT_TRANSLATED)
        if len(labels) == 1:
            return OfficialLabel(ONLY_ONE, labels[0], labels)
        if label_owner.spot:
            return OfficialLabel(SPOT, label_owner.spot, labels)
        return OfficialLabel(UNCLEAR, labels=labels)
