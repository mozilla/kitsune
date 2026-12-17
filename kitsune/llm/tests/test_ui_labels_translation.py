from unittest.mock import patch

from langchain_core.exceptions import OutputParserException
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from waffle.testutils import override_switch

from kitsune.llm.l10n import translator
from kitsune.llm.l10n.translator import translate
from kitsune.llm.l10n.ui_labels.owners import LabelOwner
from kitsune.llm.l10n.ui_labels.translation import CheckedTranslation, TranslationLabels
from kitsune.llm.models import UIStringCatalog, UIStringSource
from kitsune.sumo.tests import TestCase
from kitsune.wiki.tests import ApprovedRevisionFactory

ENGLISH = (
    "Click {menu View}, then {menu Help}. In Windows, open {menu Settings}. "
    "Set {pref browser.tabs.warnOnClose} and press {button OK}. Open {menu Settings}."
)
# Firefox's strings by English text, each with its French official label.
STRINGS = {
    "view": {"menu-view": "Affichage", "button-view": "Vue", "toolbar-view": "Affichage"},
    "help": {"menu-help": "Aide"},
    "settings": {"menu-settings": "Paramètres"},
}
CONFIG = "{pref browser.tabs.warnOnClose}"
# What the LLM says at the start of its reply about each label of ENGLISH: where it is,
# and its owner. View is the first of its two spots, Windows' Settings has no owner we
# know, and Firefox has no "OK". Position 3 is the config {pref}, which gets no number.
WHERE = "the menu bar of Firefox"
OWNERS = (
    f"0>>>>{WHERE}>>>>firefox>>>>s1\n"
    f"1>>>>{WHERE}>>>>firefox\n"
    "2>>>>the Windows Settings window>>>>unknown>>>>os\n"
    f"4>>>>{WHERE}>>>>firefox\n"
    f"5>>>>{WHERE}>>>>firefox\n"
)
TRANSLATED = "Cliquez {menu View}.<<<<translation-delimiter>>>>I translated it."


def reply(prompt):
    """Stand in for the LLM. Asked about the owners of the labels, it answers that first."""
    asked = "# Part 1" in prompt.to_messages()[0].content
    return AIMessage(
        content=f"{OWNERS}<<<<label-owners-delimiter>>>>\n{TRANSLATED}" if asked else TRANSLATED
    )


class MachineTranslationTests(TestCase):
    def setUp(self):
        source = UIStringSource.objects.create(name="firefox-l10n")
        UIStringCatalog.objects.create(
            owner="firefox",
            source=source,
            locale="en-US",
            strings_by_text={
                text: [{"id": string_id, "text": text.title()} for string_id in strings]
                for text, strings in STRINGS.items()
            },
            comments={"menu-view": "The menu bar", "toolbar-view": "The\n  toolbar"},
        )
        UIStringCatalog.objects.create(
            owner="firefox",
            source=source,
            locale="fr",
            strings={
                string_id: official
                for strings in STRINGS.values()
                for string_id, official in strings.items()
            },
        )
        self.article = ApprovedRevisionFactory(
            content=ENGLISH, is_ready_for_localization=True
        ).document

    def test_the_llm_is_shown_each_label_with_what_its_owners_translate_it_to(self):
        shown = TranslationLabels(self.article, "fr").for_prompt

        self.assertEqual(
            shown["numbered_article"],
            "Click ⟦0⟧{menu View}, then ⟦1⟧{menu Help}. In Windows, open ⟦2⟧{menu Settings}. "
            "Set {pref browser.tabs.warnOnClose} and press ⟦4⟧{button OK}. "
            "Open ⟦5⟧{menu Settings}.",
        )
        self.assertEqual(shown["config_prefs"], [CONFIG])
        settings = {
            "markup": "{menu Settings}",
            "found_in": ["firefox"],
            "official": {"firefox": "{menu Paramètres}"},
            "spots": {},
        }
        self.assertEqual(
            shown["labels"],
            [
                {
                    "number": 0,
                    "markup": "{menu View}",
                    "found_in": ["firefox"],
                    "official": {},
                    "spots": {
                        "firefox": {
                            "s1": {
                                # Every place is listed, and a note is put on one line.
                                "places": "menu-view (The menu bar); toolbar-view (The toolbar)",
                                "official": "{menu Affichage}",
                            },
                            "s2": {"places": "button-view", "official": "{menu Vue}"},
                        }
                    },
                },
                {
                    "number": 1,
                    "markup": "{menu Help}",
                    "found_in": ["firefox"],
                    "official": {"firefox": "{menu Aide}"},
                    "spots": {},
                },
                {"number": 2, **settings},
                {
                    "number": 4,
                    "markup": "{button OK}",
                    "found_in": [],
                    "official": {},
                    "spots": {},
                },
                {"number": 5, **settings},
            ],
        )

    def test_only_what_was_asked_for_is_read_from_the_reply(self):
        article = ApprovedRevisionFactory(
            content="{menu View}, {pref Show}, {menu Help}.", is_ready_for_localization=True
        ).document
        labels = TranslationLabels(article, "fr")
        unclear = {0: LabelOwner("View", "unknown", "unclear", where=WHERE)}
        for lines, expected in (
            (
                f"0>>>>{WHERE}>>>>firefox>>>>s2",
                {0: LabelOwner("View", "firefox", spot="Vue", where=WHERE)},
            ),
            (
                f"0>>>>{WHERE}>>>>firefox>>>>none",
                {0: LabelOwner("View", "firefox", spot="", where=WHERE)},
            ),
            # A line ends where it ends, and an owner may be written with a capital.
            (
                f"0>>>>{WHERE}>>>>Firefox>>>>\n2>>>>{WHERE}>>>>firefox",
                {
                    0: LabelOwner("View", "firefox", spot="", where=WHERE),
                    2: LabelOwner("Help", "firefox", where=WHERE),
                },
            ),
            (
                f"0>>>>{WHERE}>>>>unknown>>>>website",
                {0: LabelOwner("View", "unknown", "website", where=WHERE)},
            ),
            (f"0>>>>{WHERE}>>>>chrome", unclear),
            # Only a {pref} can hold config text.
            (f"0>>>>{WHERE}>>>>config", unclear),
            (f"1>>>>{WHERE}>>>>config", {1: LabelOwner("Show", "config", where=WHERE)}),
            (f"7>>>>{WHERE}>>>>firefox", {}),
            # Only an owner's whole name counts.
            (f"0>>>>{WHERE}>>>>Firefox for Android>>>>s2", unclear),
            # Marks around a number or a name don't count.
            (
                f"- **0** >>>>{WHERE}>>>> `firefox` >>>> `s2`",
                {0: LabelOwner("View", "firefox", spot="Vue", where=WHERE)},
            ),
            # The place may be left empty.
            ("0>>>>>>>>firefox>>>>s2", {0: LabelOwner("View", "firefox", spot="Vue")}),
            # A line in the old format, with no place, is read as unclear.
            ("0>>>>firefox>>>>s2", {0: LabelOwner("View", "unknown", "unclear", where="firefox")}),
        ):
            with self.subTest(lines):
                checked = labels.check("{menu View}, {pref Montrer}, {menu Help}.", lines)

                self.assertEqual(labels.owners, expected)
                # Config text that the LLM found is checked like the config text we know.
                self.assertEqual(
                    checked.config_changed, ["{pref Show}"] if lines.startswith("1") else []
                )

    def test_the_check_lists_the_labels_without_their_official_label(self):
        for owners, translation, missing, config_changed in (
            # A label left in English or written with other letters is listed, not changed.
            (
                OWNERS,
                "Cliquez sur ⟦0⟧{menu View}, puis {menu aide}. Dans Windows, ouvrez "
                "{menu Settings}. Réglez {pref browser.tabs.warnonclose}, {button D'accord}. "
                "Ouvrez {menu Settings}.",
                ["{menu View}", "{menu Help}", "{menu Settings}"],
                [CONFIG],
            ),
            # "Vue" is the official label of another spot of View, and "Assistance" is made up.
            (
                OWNERS,
                f"{{menu Vue}}, {{menu Assistance}}, {{menu Paramètres}}, {CONFIG}, {{menu Options}}.",
                ["{menu View}", "{menu Help}"],
                [],
            ),
            # A label counts in a comment, and as a part of a path.
            (
                OWNERS,
                f"<!-- {{menu Affichage}} --> {{menu Aide > Paramètres}}, {CONFIG}.",
                [],
                [],
            ),
            # With no spot chosen, View has no official label to miss. One "Paramètres"
            # can't stand for both uses of Settings.
            (
                f"0>>>>{WHERE}>>>>firefox>>>>none\n2>>>>{WHERE}>>>>firefox\n5>>>>{WHERE}>>>>firefox\n",
                f"{{menu View}}, {{menu Paramètres}}, {CONFIG}, {{menu Settings}}.",
                ["{menu Settings}"],
                [],
            ),
        ):
            with self.subTest(translation):
                # Only a number that the LLM copied from the first part of the prompt is removed.
                self.assertEqual(
                    TranslationLabels(self.article, "fr").check(translation, owners),
                    CheckedTranslation(translation.replace("⟦0⟧", ""), missing, config_changed),
                )

    def test_a_problem_with_the_labels_does_not_stop_the_translation(self):
        # Before the translation, and after it.
        for broken in ("__init__", "check"):
            with (
                self.subTest(broken),
                patch.object(translator, "get_llm", return_value=RunnableLambda(reply)),
                patch.object(TranslationLabels, broken, side_effect=RuntimeError("no strings")),
                override_switch("official-ui-labels", active=True),
                patch.object(translator, "capture_exception") as capture_exception,
            ):
                content = translate(self.article, "fr")["content"]

                capture_exception.assert_called_once()
                self.assertEqual(
                    content,
                    {"translation": "Cliquez {menu View}.", "explanation": "I translated it."},
                )

    def test_a_reply_that_says_nothing_about_the_owners_is_not_used(self):
        plain = RunnableLambda(lambda prompt: AIMessage(content=TRANSLATED))

        # An article with config text and no labels isn't asked about owners.
        config_only = ApprovedRevisionFactory(
            content=f"Set {CONFIG}.", is_ready_for_localization=True
        ).document

        with (
            patch.object(translator, "get_llm", return_value=plain),
            override_switch("official-ui-labels", active=True),
        ):
            with self.assertRaises(OutputParserException):
                translate(self.article, "fr")
            content = translate(config_only, "fr")["content"]

        self.assertEqual(content["translation"], "Cliquez {menu View}.")

    def test_the_llm_is_asked_about_the_labels_only_when_the_switch_is_on(self):
        sent = []

        def llm(prompt):
            sent.append("".join(message.content for message in prompt.to_messages()))
            return reply(prompt)

        with patch.object(translator, "get_llm", return_value=RunnableLambda(llm)):
            today = translate(self.article, "fr")
            with override_switch("official-ui-labels", active=True):
                official = translate(self.article, "fr")

        self.assertEqual(today["content"]["translation"], "Cliquez {menu View}.")
        # With nothing to say about labels, the prompt is today's, to the last space. These
        # are the places where the text about labels would go in.
        self.assertTrue(sent[0].startswith("\n# Role and task\n"))
        for seam in (
            "over everything else**.\n- Your task is to translate",
            "set to an empty `dict`.\n\n# Rules for translating",
            "preserved unchanged.\n\n3. **CRITICAL RULE**: For **every** wiki element",
            "Always prefer the map value.\n\n# Task Instructions\n1. **Build",
            'of the "prior translation".\n4. For each part that is different',
            "(per Rule #3) before translating",
            "must use their map values.\n5. **Combine**",
            "into a final translation.\n6. In your response",
            "extra text of any kind**.\n# Prior translation\n",
        ):
            self.assertIn(seam, sent[0])
        # The translation stays as the LLM wrote it. What it lacks goes into the explanation.
        self.assertEqual(official["content"]["translation"], "Cliquez {menu View}.")
        self.assertEqual(
            official["content"]["explanation"],
            "I translated it.\n\n"
            "UI labels: 3 of 5 have an official label.\n"
            "{menu View} → Affichage (firefox, one of 2 official labels, chosen by spot menu-view)"
            f" — {WHERE}\n"
            f"{{menu Help}} → Aide (firefox, the only translation) — {WHERE}\n"
            "{menu Settings} has no official label (unknown: os) — the Windows Settings window\n"
            f"{{button OK}} has no official label (firefox, no string) — {WHERE}\n"
            f"{{menu Settings}} → Paramètres (firefox, the only translation) — {WHERE}\n"
            "Have an official label that the translation doesn't use: "
            "{menu View}, {menu Help}, {menu Settings}.\n"
            f"Config text that the translation changed: {CONFIG}.",
        )
        # Only the content's prompt asks about the labels, and only with the switch on.
        asked = [prompt for prompt in sent if "# Part 1" in prompt]
        self.assertEqual(len(asked), 1)
        self.assertIn("  if the owner is firefox → `{menu Aide}`\n", asked[0])
        self.assertIn(f"`{CONFIG}`", asked[0])
