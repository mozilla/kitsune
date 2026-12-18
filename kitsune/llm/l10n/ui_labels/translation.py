"""
What a machine translation needs to know about the labels of the article.

`TranslationLabels` knows the labels of an English article and what their owners
show for them in one locale. The translator uses it twice:

- Before the LLM translates, for the first part of the prompt: the article with a
  number in front of each label, and for each label the owners that have its text,
  with the official translation that each one leads to.
- After, to read what the LLM said about each label's owner, and to find the labels
  whose official label the translation doesn't have. Those are recorded in the
  explanation that is saved with the translation. The words of the translation stay
  as the LLM wrote them.
"""

import re
from collections import Counter
from typing import NamedTuple

from django.conf import settings

from kitsune.llm.l10n.ui_labels.labels import (
    LABEL,
    NUMBER,
    PATH,
    find_label_uses,
    find_labels,
    number_labels,
)
from kitsune.llm.l10n.ui_labels.official import (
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
from kitsune.llm.l10n.ui_labels.owners.prompt import OWNER_LINE_DELIMITER
from kitsune.llm.l10n.ui_labels.strings.catalogs import get_translations
from kitsune.llm.l10n.ui_labels.text import normalize
from kitsune.wiki.models import Document

# What the prompt is given for a text with no labels to say anything about.
NO_LABELS: dict = {
    "title": "",
    "products": [],
    "labels": [],
    "numbered_article": "",
    "config_prefs": [],
}

# Why a label has its official label, as the saved explanation says it.
WHY_CHOSEN = {
    ONLY_ONE: "the only translation",
    SPOT: "one of {count} official labels, chosen by spot {spot}",
}

# What a check can find, as the saved explanation says it. A search of the explanations
# for these words counts how often it happens, so they should stay as they are.
CHECK_FINDINGS = {
    "missing": "Have an official label that the translation doesn't use",
    "config_changed": "Config text that the translation changed",
}


class CheckedTranslation(NamedTuple):
    """
    A translation after its labels were checked, and what the check found.

    `missing` are English labels whose official label no label of the translation
    has, like one left in English or written in other words. `config_changed` are
    config {pref}s that the translation no longer has as they were.
    """

    content: str
    missing: list[str]
    config_changed: list[str]


class TranslationLabels:
    """What one machine translation of an English article needs to know about its labels."""

    def __init__(self, article: Document, locale: str):
        english = article.latest_localizable_revision

        self.uses = find_labels(english.content)
        self.official_labels = OfficialLabels((use.text for use in self.uses.values()), locale)
        # The translators' notes of an owner's strings, once its spots are listed.
        self.comments: dict[str, dict[str, str]] = {}
        self.config_prefs = list(
            dict.fromkeys(
                use.markup for use in find_label_uses(english.content) if use.category == "config"
            )
        )
        self.for_prompt = {
            "title": article.title,
            "products": sorted(article.products.values_list("slug", flat=True)),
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
        if len(translations) < 2:
            return {}
        return {f"s{number}": translation for number, translation in enumerate(translations, 1)}

    def _places(self, owner: str, string_ids: list[str]) -> str:
        """
        Return the places that have a spot's translation, as the LLM reads them:
        each string's file and name, and its translators' note if it has one.
        """
        if owner not in self.comments:
            self.comments[owner] = get_translations(
                owner,
                settings.WIKI_DEFAULT_LANGUAGE,
                self.official_labels.string_ids[owner],
                field="comments",
            )
        places = []
        for string_id in string_ids:
            comment = " ".join(self.comments[owner].get(string_id, "").split())
            places.append(f"{string_id} ({comment})" if comment else string_id)
        return "; ".join(places)

    def _read_owners(self, label_owners: str) -> dict[int, LabelOwner]:
        """
        Read the lines at the start of the LLM's reply: the owner of each label, by
        the label's position. Only what we asked for is kept: an owner we know, a
        reason we know, a spot we listed.
        """
        owners = {}
        for line in label_owners.splitlines():
            parts = line.split(OWNER_LINE_DELIMITER)
            if len(parts) < 3:
                continue
            # The reason or the spot may be left out.
            parts.append("")
            # Marks around a number or a name don't count, like a bullet, bold or backticks.
            number, owner, extra = (
                re.sub(r"^\W+|\W+$", "", part).lower() for part in (parts[0], parts[2], parts[3])
            )
            if not number.isdecimal() or int(number) not in self.uses:
                continue
            position = int(number)
            use, reason, spot = self.uses[position], "", None
            if owner in OWNERS:
                if spots := self._named_spots(owner, use.text):
                    spot = spots.get(extra, "")
            elif not (owner == CONFIG and use.kind == "pref"):
                owner, reason = UNKNOWN, extra if extra in UNKNOWN_REASONS else "unclear"
            owners[position] = LabelOwner(use.text, owner, reason, spot, parts[1].strip(" `"))
        return dict(sorted(owners.items()))

    def check(self, translation: str, label_owners: str) -> CheckedTranslation:
        """
        Find the labels whose official label the translation doesn't have.

        `label_owners` are the lines at the start of the LLM's reply, which say whose
        screen each label is on. The official labels follow from them.
        """
        self.owners = self._read_owners(label_owners)
        self.found = {
            position: self.official_labels.of(label_owner)
            for position, label_owner in self.owners.items()
        }
        config_prefs = self.config_prefs + [
            self.uses[position].markup
            for position, label_owner in self.owners.items()
            if label_owner.owner == CONFIG
        ]

        # A number belongs to the first part of the prompt, never to the translation.
        content = NUMBER.sub("", translation)
        # A label counts wherever the translator put it: in a comment, or as a part of a path.
        written = Counter(
            normalize(part)
            for label in LABEL.finditer(content)
            for part in PATH.split(label["text"])
        )
        missing = []
        for position, found in self.found.items():
            official = normalize(found.label)
            if not official:
                continue
            # One label of the translation can stand for one English label.
            if written[official]:
                written[official] -= 1
            else:
                missing.append(self.uses[position].markup)
        return CheckedTranslation(
            content,
            missing,
            [pref for pref in dict.fromkeys(config_prefs) if pref not in content],
        )

    def explain(self, checked: CheckedTranslation) -> str:
        """
        Say which official label each label has and why, and what the check found,
        for the explanation that is saved with the translation.
        """
        official = sum(bool(found.label) for found in self.found.values())
        lines = [f"UI labels: {official} of {len(self.uses)} have an official label."]
        if unanswered := len(self.uses.keys() - self.owners.keys()):
            lines.append(f"{unanswered} got no answer about their owner and were not checked.")
        lines += dict.fromkeys(self._reason(position) for position in self.owners)
        for name, meaning in CHECK_FINDINGS.items():
            if labels := getattr(checked, name):
                lines.append(f"{meaning}: {', '.join(dict.fromkeys(labels))}.")
        return "\n".join(lines)

    def _reason(self, position: int) -> str:
        """
        Say in a line which official label a label has and why, or why it has none,
        and where the LLM said the label is.
        """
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
            reason = f"{markup} → {found.label} ({owner}, {why})"
        elif found.outcome == NO_OWNER:
            reason = f"{markup} has no official label ({owner})"
        else:
            choices = f": {' | '.join(found.labels)}" if found.labels else ""
            reason = f"{markup} has no official label ({owner}, {found.outcome}{choices})"
        return f"{reason} — {label_owner.where}" if label_owner.where else reason
