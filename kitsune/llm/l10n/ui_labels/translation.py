"""
Put the official labels into a machine translation.

`TranslationLabels` knows the labels of an English article and what their owners
show for them in one locale. The translator uses it twice:

- Before the LLM translates, for the first part of the prompt: the article with a
  number in front of each label, and for each label the owners that have its text,
  with the official translation that each one leads to.
- After, to check the translation against what the LLM said about each label's
  owner. A label the LLM left in English gets its official label, and what couldn't
  be settled is listed for staff.

When a product shows several official labels for a label and nothing says which
one this label means, the one that the article's earlier translation already has is kept.
"""

import re
from collections import defaultdict
from typing import NamedTuple

from django.conf import settings

from kitsune.llm.l10n.ui_labels.labels import (
    NUMBER,
    LabelUse,
    find_label_uses,
    find_labels,
    number_labels,
)
from kitsune.llm.l10n.ui_labels.official import (
    KEPT,
    NO_OWNER,
    ONLY_ONE,
    SPOT,
    OfficialLabel,
    OfficialLabels,
)
from kitsune.llm.l10n.ui_labels.owners import (
    CONFIG,
    OWNERS,
    UNKNOWN,
    UNKNOWN_REASONS,
    LabelOwner,
)
from kitsune.llm.l10n.ui_labels.owners.prompt import OWNER_LINE
from kitsune.llm.l10n.ui_labels.strings.catalogs import get_translations
from kitsune.llm.l10n.ui_labels.text import loosen
from kitsune.wiki.models import Document

# Locales where an ending attached to a label depends on how the label sounds. The 를
# in "{menu Settings}를" would have to become 을 after 설정.
ENDING_LOCALES = {"ko", "tr", "ta", "te"}
ENDING = re.compile(r"['’-]?[^\W\d_]")
# How much of each of a label's spots the LLM is shown.
MAX_PLACES = 6
MAX_COMMENT_LENGTH = 200

# What the prompt is given for a text with no labels to say anything about.
NO_LABELS: dict = {
    "title": "",
    "products": [],
    "labels": [],
    "numbered_article": "",
    "config_prefs": [],
}

# Why a label gets its official label, in words for staff.
WHY_CHOSEN = {
    KEPT: "kept from the earlier translation",
    ONLY_ONE: "the only translation",
    SPOT: "one of {count} official labels, chosen by spot {spot}",
}

# What a check can find, in words for staff.
CHECK_FINDINGS = {
    "corrected": "Changed to the official label by the check",
    "endings": "Left as written, because an ending is attached",
    "missing": "Have an official label that the translation doesn't use",
    "config_changed": "Config text that the translation changed",
}


class CheckedTranslation(NamedTuple):
    """
    A translation after its labels were checked, and what the check found.

    `corrected` are the labels that got their official label. `endings` were left
    because an ending is attached. `missing` are English labels with an official
    label that the check finds no label for in the translation, like one written in
    other words. `config_changed` are config {pref}s that the translation no longer
    has as they were.
    """

    content: str
    corrected: list[str]
    endings: list[str]
    missing: list[str]
    config_changed: list[str]


class TranslationLabels:
    """What one machine translation of an English article needs to know about its labels."""

    def __init__(self, article: Document, locale: str):
        english = article.latest_localizable_revision
        translation = article.translated_to(locale)
        earlier = translation.current_revision if translation else None
        products = sorted(article.products.values_list("slug", flat=True))

        self.locale = locale
        self.earlier = earlier.content if earlier else ""
        self.uses = find_labels(english.content)
        self.official_labels = OfficialLabels((use.text for use in self.uses.values()), locale)
        # Spots are only listed for the owners that the article's products usually point to.
        self.spot_owners = {
            owner.name for owner in OWNERS.values() if set(owner.products) & set(products)
        }
        self.config_prefs = list(
            dict.fromkeys(
                use.markup for use in find_label_uses(english.content) if use.category == "config"
            )
        )
        self.for_prompt = {
            "title": article.title,
            "products": products,
            "labels": self._entries(),
            "numbered_article": number_labels(english.content, self.uses),
            "config_prefs": self.config_prefs,
        }
        # What the LLM says about each label's owner, and the official label that follows.
        self.owners: dict[int, LabelOwner] = {}
        self.found: dict[int, OfficialLabel] = {}

    def _entries(self) -> list[dict]:
        """
        Return what the prompt lists for each label: the owners that have its text,
        and the official translation that each owner, or each of its spots, leads to.
        """
        by_label: dict[tuple[str, str], dict] = {}
        for use in self.uses.values():
            if (use.kind, use.text) in by_label:
                continue
            entry: dict = {"markup": use.markup, "found_in": [], "official": {}, "spots": {}}
            for owner, by_text in sorted(self.official_labels.found.items()):
                if use.text not in by_text:
                    continue
                entry["found_in"].append(owner)
                translations = self.official_labels.spots(owner, use.text)
                if spots := self._named_spots(owner, use.text):
                    entry["spots"][owner] = {
                        name: {
                            "places": self._places(owner, translations[translation]),
                            "official": f"{{{use.kind} {translation}}}",
                        }
                        for name, translation in spots.items()
                    }
                elif len(translations) == 1:
                    entry["official"][owner] = f"{{{use.kind} {next(iter(translations))}}}"
            by_label[use.kind, use.text] = entry
        return [
            {"number": position, **by_label[use.kind, use.text]}
            for position, use in self.uses.items()
        ]

    def _named_spots(self, owner: str, text: str) -> dict[str, str]:
        """
        Return the spots the LLM chooses from when it names an owner for a text: the
        owner's translations of it, each by the name the LLM knows it by.
        """
        translations = self.official_labels.spots(owner, text)
        if len(translations) < 2 or owner not in self.spot_owners:
            return {}
        return {f"s{number}": translation for number, translation in enumerate(translations, 1)}

    def _places(self, owner: str, string_ids: list[str]) -> str:
        """
        Return a few of the places that have a spot's translation, as the LLM reads
        them: each string's file and name, and its translators' note if it has one.
        """
        comments = get_translations(
            owner, settings.WIKI_DEFAULT_LANGUAGE, string_ids[:MAX_PLACES], field="comments"
        )
        places = []
        for string_id in string_ids[:MAX_PLACES]:
            comment = " ".join(comments.get(string_id, "").split())[:MAX_COMMENT_LENGTH]
            places.append(f"{string_id} ({comment})" if comment else string_id)
        more = len(string_ids) - len(places)
        return "; ".join(places) + (f" … and {more} more" if more else "")

    def _read_owners(self, label_owners: str) -> dict[int, LabelOwner]:
        """
        Read the lines at the start of the LLM's reply: the owner of each label, by
        the label's position. Only what we asked for is kept: an owner we know, a
        reason we know, a spot we listed.
        """
        owners = {}
        for line in OWNER_LINE.finditer(label_owners):
            position, owner = int(line["number"]), line["owner"].lower()
            extra = (line["extra"] or "").lower()
            if position not in self.uses:
                continue
            use, reason, spot = self.uses[position], "", None
            if owner in OWNERS:
                if spots := self._named_spots(owner, use.text):
                    spot = spots.get(extra, "")
            elif not (owner == CONFIG and use.kind == "pref"):
                owner, reason = UNKNOWN, extra if extra in UNKNOWN_REASONS else "unclear"
            owners[position] = LabelOwner(use.text, owner, reason, spot)
        return dict(sorted(owners.items()))

    def check(self, translation: str, label_owners: str) -> CheckedTranslation:
        """
        Give its official label to each label that the translation has in English,
        or with the official label of another spot.

        `label_owners` are the lines at the start of the LLM's reply, which say whose
        screen each label is on.
        """
        self.owners = self._read_owners(label_owners)
        written = self._written()
        self.found = {
            position: self.official_labels.of(label_owner, written.get(position))
            for position, label_owner in self.owners.items()
        }
        config_prefs = self.config_prefs + [
            self.uses[position].markup
            for position, label_owner in self.owners.items()
            if label_owner.owner == CONFIG
        ]

        # A number belongs to the first part of the prompt, never to the translation.
        content = NUMBER.sub("", translation)
        translated = find_labels(content)
        pairs = self._text_pairs(translated)
        corrected, endings = [], []
        # From the last label to the first, so the places of the earlier ones still hold.
        for position, english in sorted(pairs.items(), reverse=True):
            use, official = translated[position], self.found[english].label
            if (
                not official
                or self.official_labels.of(self.owners[english], use.text).outcome == KEPT
            ):
                continue
            if self.locale in ENDING_LOCALES and ENDING.match(
                content, content.index("}", use.end) + 1
            ):
                endings.append(use.markup)
                continue
            content = content[: use.start] + official + content[use.end :]
            corrected.append(f"{use.markup} → {{{use.kind} {official}}}")
        paired = set(pairs.values())
        return CheckedTranslation(
            content,
            corrected[::-1],
            endings[::-1],
            [
                self.uses[position].markup
                for position, found in self.found.items()
                if found.label and position not in paired
            ],
            [pref for pref in dict.fromkeys(config_prefs) if pref not in content],
        )

    def explain(self, checked: CheckedTranslation) -> str:
        """
        Say where each official label came from and what the check did, for the
        explanation that staff can read.
        """
        official = sum(bool(found.label) for found in self.found.values())
        lines = [f"UI labels: {official} of {len(self.uses)} have an official label."]
        if unanswered := len(self.uses.keys() - self.owners.keys()):
            lines.append(f"{unanswered} got no answer about their owner and were left alone.")
        lines += dict.fromkeys(self._reason(position) for position in self.owners)
        for name, meaning in CHECK_FINDINGS.items():
            if labels := getattr(checked, name):
                lines.append(f"{meaning}: {', '.join(dict.fromkeys(labels))}.")
        return "\n".join(lines)

    def _reason(self, position: int) -> str:
        """Say in a line which official label a label gets and why, or why it gets none."""
        label_owner, found = self.owners[position], self.found[position]
        markup = self.uses[position].markup
        owner = label_owner.owner + (
            f": {label_owner.unknown_reason}" if label_owner.unknown_reason else ""
        )
        if found.label:
            # A spot is named by the first of the places that have its translation.
            spots = self.official_labels.spots(label_owner.owner, label_owner.text)
            why = WHY_CHOSEN[found.outcome].format(
                count=len(found.labels), spot=spots.get(found.label, [""])[0]
            )
            return f"{markup} → {found.label} ({owner}, {why})"
        if found.outcome == NO_OWNER:
            return f"{markup} has no official label ({owner})"
        choices = f": {' | '.join(found.labels)}" if found.labels else ""
        return f"{markup} has no official label ({owner}, {found.outcome}{choices})"

    def _text_pairs(self, translated: dict[int, LabelUse]) -> dict[int, int]:
        """
        Return the position of the English label that each label of a translation
        stands for, going by their text: the translated label is still the English
        text, or it's one of the English label's official labels. Labels that share
        a text pair up in the order they appear.
        """
        waiting = defaultdict(list)
        for position, label_owner in self.owners.items():
            official = (
                *self.official_labels.of(label_owner).labels,
                *self.official_labels.variant_labels(label_owner),
            )
            for text in {loosen(text) for text in (label_owner.text, *official)}:
                waiting[text].append(position)
        pairs: dict[int, int] = {}
        paired: set[int] = set()
        for position, use in translated.items():
            for english in waiting.get(loosen(use.text), ()):
                if english not in paired:
                    pairs[position] = english
                    paired.add(english)
                    break
        return pairs

    def _written(self) -> dict[int, str]:
        """
        Return what the earlier translation has for each English label that pairs by text.

        An official label that two different English labels share, like "Erweiterungen" for
        "Add-ons" and "Extensions" in German, is left out. We can't tell whose it is.
        """
        shared_by = defaultdict(set)
        for label_owner in self.owners.values():
            for official in self.official_labels.of(label_owner).labels:
                shared_by[loosen(official)].add(loosen(label_owner.text))
        translated = find_labels(self.earlier)
        return {
            english: translated[position].text
            for position, english in self._text_pairs(translated).items()
            if len(shared_by[loosen(translated[position].text)]) < 2
        }
