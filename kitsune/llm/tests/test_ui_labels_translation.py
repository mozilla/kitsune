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
from kitsune.products.tests import ProductFactory
from kitsune.sumo.tests import TestCase
from kitsune.wiki.tests import ApprovedRevisionFactory, DocumentFactory

ENGLISH = (
    "Click {menu View}, then {menu Help}. In Windows, open {menu Settings}. "
    "Set {pref browser.tabs.warnOnClose} and press {button OK}. Open {menu Settings}."
)
# Firefox's strings by English text, each with its French and Korean official label.
STRINGS = {
    "view": {"menu-view": ("Affichage", "보기"), "button-view": ("Vue", "뷰")},
    "help": {"menu-help": ("Aide", "도움말")},
    "settings": {"menu-settings": ("Paramètres", "설정")},
    "show": {"menu-show": ("Vue", "표시")},
}
CONFIG = "{pref browser.tabs.warnOnClose}"
# What the LLM says at the start of its reply about the owner of each label of ENGLISH.
# View is the first of its two spots, Windows' Settings has no owner we know, and
# Firefox has no "OK". Position 3 is the config {pref}, which gets no number.
OWNERS = "0>>>>firefox>>>>s1\n1>>>>firefox\n2>>>>unknown>>>>os\n4>>>>firefox\n5>>>>firefox\n"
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
            comments={"menu-view": "The menu bar"},
        )
        for index, locale in enumerate(("fr", "ko")):
            UIStringCatalog.objects.create(
                owner="firefox",
                source=source,
                locale=locale,
                strings={
                    string_id: official[index]
                    for strings in STRINGS.values()
                    for string_id, official in strings.items()
                },
            )
        self.article = ApprovedRevisionFactory(
            document=DocumentFactory(products=[ProductFactory(slug="firefox")]),
            content=ENGLISH,
            is_ready_for_localization=True,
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
                                "places": "menu-view (The menu bar)",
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

    def test_an_earlier_official_label_settles_a_label_that_has_no_spot(self):
        for english, expected in (
            # Nothing says which "View" this is, so what the translation has is kept.
            ("{menu View}, {menu Help}.", {0: ("kept", "Vue"), 1: ("only one", "Aide")}),
            # "Vue" is also official for Show, so it can't say which of the two it stands for.
            ("{menu View}, {menu Show}.", {0: ("unclear", ""), 1: ("only one", "Vue")}),
        ):
            with self.subTest(english):
                article = ApprovedRevisionFactory(
                    content=english, is_ready_for_localization=True
                ).document
                ApprovedRevisionFactory(
                    document=DocumentFactory(locale="fr", parent=article),
                    content="{menu Vue}.",
                    based_on=article.latest_localizable_revision,
                )
                labels = TranslationLabels(article, "fr")
                labels.check("{menu Vue}.", "0>>>>firefox\n1>>>>firefox")

                self.assertEqual(
                    {position: found[:2] for position, found in labels.found.items()}, expected
                )

    def test_only_what_was_asked_for_is_read_from_the_reply(self):
        article = ApprovedRevisionFactory(
            document=DocumentFactory(products=[ProductFactory(slug="firefox")]),
            content="{menu View}, {pref Show}, {menu Help}.",
            is_ready_for_localization=True,
        ).document
        labels = TranslationLabels(article, "fr")
        unclear = {0: LabelOwner("View", "unknown", "unclear")}
        for lines, expected in (
            ("0>>>>firefox>>>>s2", {0: LabelOwner("View", "firefox", spot="Vue")}),
            ("0>>>>firefox>>>>none", {0: LabelOwner("View", "firefox", spot="")}),
            # A line ends where it ends, and an owner may be written with a capital.
            (
                "0>>>>Firefox>>>>\n2>>>>firefox",
                {0: LabelOwner("View", "firefox", spot=""), 2: LabelOwner("Help", "firefox")},
            ),
            ("0>>>>unknown>>>>website", {0: LabelOwner("View", "unknown", "website")}),
            ("0>>>>chrome", unclear),
            # Only a {pref} can hold config text.
            ("0>>>>config", unclear),
            ("1>>>>config", {1: LabelOwner("Show", "config")}),
            ("7>>>>firefox", {}),
        ):
            with self.subTest(lines):
                checked = labels.check("{menu View}, {pref Montrer}, {menu Help}.", lines)

                self.assertEqual(labels.owners, expected)
                # Config text that the LLM found is checked like the config text we know.
                self.assertEqual(
                    checked.config_changed, ["{pref Show}"] if lines == "1>>>>config" else []
                )

    def test_the_check_gives_labels_left_in_english_their_official_label(self):
        for locale, translation, expected in (
            # A number that the LLM copied from the first part of the prompt is removed.
            (
                "fr",
                "Cliquez sur ⟦0⟧{menu View}, puis {menu aide}. Dans Windows, ouvrez "
                "{menu Settings}. Réglez {pref browser.tabs.warnonclose}, {button D'accord}. "
                "Ouvrez {menu Settings}.",
                CheckedTranslation(
                    "Cliquez sur {menu Affichage}, puis {menu Aide}. Dans Windows, ouvrez "
                    "{menu Settings}. Réglez {pref browser.tabs.warnonclose}, {button D'accord}. "
                    "Ouvrez {menu Paramètres}.",
                    [
                        "{menu View} → {menu Affichage}",
                        "{menu aide} → {menu Aide}",
                        "{menu Settings} → {menu Paramètres}",
                    ],
                    [],
                    [],
                    [CONFIG],
                ),
            ),
            # "Vue" is official for another spot of View, so the spot's official label goes in.
            # A label the LLM made up, like "Assistance", can't be checked.
            (
                "fr",
                f"{{menu Vue}}, {{menu Assistance}}, {{menu Paramètres}}, {CONFIG}, {{menu Options}}.",
                CheckedTranslation(
                    "{menu Affichage}, {menu Assistance}, {menu Paramètres}, "
                    f"{CONFIG}, {{menu Options}}.",
                    ["{menu Vue} → {menu Affichage}"],
                    [],
                    ["{menu Help}"],
                    [],
                ),
            ),
            # The 를 was chosen for "Settings". 설정 would need 을.
            (
                "ko",
                f"{{menu Help}} 메뉴. {{menu Settings}}. {CONFIG}. {{menu Settings}}를 여세요.",
                CheckedTranslation(
                    f"{{menu 도움말}} 메뉴. {{menu Settings}}. {CONFIG}. {{menu Settings}}를 여세요.",
                    ["{menu Help} → {menu 도움말}"],
                    ["{menu Settings}"],
                    ["{menu View}"],
                    [],
                ),
            ),
        ):
            with self.subTest(translation):
                self.assertEqual(
                    TranslationLabels(self.article, locale).check(translation, OWNERS), expected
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

    def test_a_translation_gets_the_official_labels_only_when_the_switch_is_on(self):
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
        self.assertEqual(official["content"]["translation"], "Cliquez {menu Affichage}.")
        self.assertEqual(
            official["content"]["explanation"],
            "I translated it.\n\n"
            "UI labels: 3 of 5 have an official label.\n"
            "{menu View} → Affichage (firefox, one of 2 official labels, chosen by spot menu-view)\n"
            "{menu Help} → Aide (firefox, the only translation)\n"
            "{menu Settings} has no official label (unknown: os)\n"
            "{button OK} has no official label (firefox, no string)\n"
            "{menu Settings} → Paramètres (firefox, the only translation)\n"
            "Changed to the official label by the check: {menu View} → {menu Affichage}.\n"
            "Have an official label that the translation doesn't use: {menu Help}, {menu Settings}.\n"
            f"Config text that the translation changed: {CONFIG}.",
        )
        # Only the content's prompt asks about the labels, and only with the switch on.
        asked = [prompt for prompt in sent if "# Part 1" in prompt]
        self.assertEqual(len(asked), 1)
        self.assertIn("  if the owner is firefox → `{menu Aide}`\n", asked[0])
        self.assertIn(f"`{CONFIG}`", asked[0])
