"""
Find the official label for a label in a locale: the translation its owner shows.

An owner can have several translations for a label's text. Each is a spot. These
rules settle which one is the official label, in this order:

- The translated article already has one of them, and the label's spot isn't
  another one: keep it.
- Only one translation: use it.
- The label's spot, which an LLM chose from the article: use it.
- Still unclear: leave the label, and say what the choices are.

A Spanish article may have the official label of another variant of Spanish for
the same string. That is kept too.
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
from kitsune.llm.l10n.ui_labels.strings.locales import SPANISH_VARIANTS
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
KEPT = "kept"
ONLY_ONE = "only one"
SPOT = "spot"
UNCLEAR = "unclear"


class OfficialLabel(NamedTuple):
    """
    What we found for one label in one locale.

    `outcome` is a rule, or the reason there is no official label. `label` is the
    official label to write, when a rule settled one. `labels` are all the
    official labels for the label's text.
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
        string_ids = {
            owner: [string["id"] for strings in by_text.values() for string in strings]
            for owner, by_text in self.found.items()
            if owner in self.shipping
        }
        self.translated = {
            owner: get_translations(owner, locale, ids) for owner, ids in string_ids.items()
        }
        # Spanish translators also use the labels of Spanish as other countries speak it.
        self.variants = {
            owner: [get_translations(owner, variant, ids) for variant in SPANISH_VARIANTS]
            for owner, ids in string_ids.items()
            if locale == "es"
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

    def of(self, label_owner: LabelOwner, written: str | None = None) -> OfficialLabel:
        """
        Find the official label for a label, given what an LLM said about its owner.

        `written` is what the translated article has there now, if anything.
        """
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
        # The spot wins when the article has another of the locale's official labels.
        # A label of another variant of Spanish isn't one the spot could have been,
        # so it doesn't disagree with the spot.
        spot_is_another = (
            label_owner.spot
            and written is not None
            and normalize(written) != normalize(label_owner.spot)
            and normalize(written) in map(normalize, labels)
        )
        if (
            written is not None
            and not spot_is_another
            and normalize(written) in map(normalize, (*labels, *self.variant_labels(label_owner)))
        ):
            return OfficialLabel(KEPT, written, labels)
        if len(labels) == 1:
            return OfficialLabel(ONLY_ONE, labels[0], labels)
        if label_owner.spot:
            return OfficialLabel(SPOT, label_owner.spot, labels)
        return OfficialLabel(UNCLEAR, labels=labels)

    def variant_labels(self, label_owner: LabelOwner) -> set[str]:
        """
        Return the official labels that the other variants of Spanish have for a
        label. A Spanish article may have one of them.
        """
        strings = self.found.get(label_owner.owner, {}).get(label_owner.text, ())
        return {
            variant[string["id"]]
            for variant in self.variants.get(label_owner.owner, ())
            for string in strings
            if string["id"] in variant
        }
