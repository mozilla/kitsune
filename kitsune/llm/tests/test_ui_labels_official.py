from kitsune.llm.l10n.ui_labels.official import OfficialLabel, OfficialLabels
from kitsune.llm.l10n.ui_labels.owners import LabelOwner
from kitsune.llm.models import UIStringCatalog, UIStringSource
from kitsune.sumo.tests import TestCase

VIEW = ["menu:view", "a:view", "b:view"]


class OfficialLabelsTests(TestCase):
    def setUp(self):
        source = UIStringSource.objects.create(name="firefox-l10n")
        UIStringCatalog.objects.create(
            owner="firefox",
            source=source,
            locale="en-US",
            strings_by_text={
                "view": [{"id": string_id, "text": "View"} for string_id in VIEW],
                "help": [{"id": "menu:help", "text": "Help"}],
                "tools": [{"id": "menu:tools", "text": "Tools"}],
            },
        )
        for locale, strings in (
            (
                "fr",
                dict(zip(VIEW, ("Affichage", "Voir", "Voir"), strict=True))
                | {"menu:help": "Aide", "menu:tools": "Outils [T]"},
            ),
            ("de", dict.fromkeys(VIEW, "Ansicht")),
        ):
            UIStringCatalog.objects.create(
                owner="firefox", source=source, locale=locale, strings=strings
            )

    def test_the_rules_and_the_reasons_for_no_official_label(self):
        french = ("Affichage", "Voir")
        for locale, text, owner, spot, expected in (
            ("fr", "Help", "firefox", None, ("only one", "Aide", ("Aide",))),
            # Three strings with one translation are one spot.
            ("de", "View", "firefox", None, ("only one", "Ansicht", ("Ansicht",))),
            ("fr", "View", "firefox", "Voir", ("spot", "Voir", french)),
            # The LLM said that none of the spots fits.
            ("fr", "View", "firefox", "", ("unclear", "", french)),
            ("de", "Help", "firefox", None, ("not translated",)),
            # "Outils [T]" would break the label it is written into.
            ("fr", "Tools", "firefox", None, ("not translated",)),
            ("pl", "View", "firefox", None, ("not shipped",)),
            ("fr", "Bookmarks", "firefox", None, ("no string",)),
            ("fr", "View", "relay", None, ("strings not loaded",)),
            ("fr", "View", "unknown", None, ("no owner",)),
        ):
            with self.subTest(locale=locale, text=text, owner=owner, spot=spot):
                label_owner = LabelOwner(text, owner, spot=spot)
                self.assertEqual(
                    OfficialLabels([text], locale).of(label_owner), OfficialLabel(*expected)
                )
