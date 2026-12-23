import json

from django import forms
from django.template import engines as template_engines
from django.template.loader import render_to_string
from django.test import override_settings
from django.test.client import RequestFactory
from django.utils import translation
from django.utils.translation import trans_real
from jinja2 import UndefinedError
from parameterized import parameterized
from pyquery import PyQuery as pq

from kitsune.announcements.tests import AnnouncementFactory
from kitsune.gallery.tests import PRIVATE_UPLOADS_OFF, PrivateKnowledgeBases
from kitsune.sumo.tests import TestCase
from kitsune.users.tests import UserFactory

# def test_breadcrumb():
#     """Make sure breadcrumb links start with /."""
#     c = Client()
#     response = c.get(reverse('search'))
#
#     doc = pq(response.content)
#     href = doc('.breadcrumbs a')[0]
#     self.assertEqual('/', href.attrib['href'][0])


class MockRequestTests(TestCase):
    """Base class for tests that need a mock request"""

    def setUp(self):
        super().setUp()
        request = RequestFactory()
        request.GET = {}
        request.LANGUAGE_CODE = "en-US"
        request.META = {"csrf_token": "NOTPROVIDED"}
        self.request = request


class BaseTemplateTests(MockRequestTests):
    """Tests for base.html"""

    def setUp(self):
        super().setUp()
        self.template = "base.html"

    def test_dir_ltr(self):
        """Make sure dir attr is set to 'ltr' for LTR language."""
        self.request.user = UserFactory()
        html = render_to_string(self.template, request=self.request)
        self.assertEqual("ltr", pq(html)("html").attr["dir"])

    def test_dir_rtl(self):
        """Make sure dir attr is set to 'rtl' for RTL language."""
        translation.activate("he")
        self.request.LANGUAGE_CODE = "he"
        self.request.user = UserFactory()
        html = render_to_string(self.template, request=self.request)
        self.assertEqual("rtl", pq(html)("html").attr["dir"])
        translation.deactivate()

    def test_logo_alt_text_is_localized(self):
        """The alt text of the logo in the navbar can be translated."""
        self.addCleanup(trans_real._translations.pop, "de", None)
        trans_real.translation("de")._catalog["Mozilla Support Logo"] = "Das Mozilla-Support-Logo"
        self.request.LANGUAGE_CODE = "de"
        self.request.user = UserFactory()
        with translation.override("de"):
            html = render_to_string(self.template, request=self.request)
        self.assertEqual("Das Mozilla-Support-Logo", pq(html)(".sumo-nav--logo img").attr["alt"])

    def test_multi_feeds(self):
        """Ensure that multiple feeds are put into the page when set."""

        self.request.user = UserFactory()
        feed_urls = (
            ("/feed_one", "First Feed"),
            ("/feed_two", "Second Feed"),
        )

        doc = pq(render_to_string(self.template, {"feeds": feed_urls}, request=self.request))
        feeds = doc('link[type="application/atom+xml"]')
        self.assertEqual(2, len(feeds))
        self.assertEqual("First Feed", feeds[0].attrib["title"])
        self.assertEqual("Second Feed", feeds[1].attrib["title"])

    def test_readonly_attr(self):
        self.request.user = UserFactory()
        html = render_to_string(self.template, request=self.request)
        doc = pq(html)
        self.assertEqual("false", doc("body")[0].attrib["data-readonly"])

    def test_announcement_bar_no_empty_paragraphs(self):
        """
        Announcement content is already block-level HTML, so it must not be
        re-wrapped in a <p>, and check that trailing blank lines in the source
        are stripped.
        """
        self.request.user = UserFactory()
        # Two real paragraphs plus a trailing blank line, exercising both the
        # double-wrap and the trailing-empty-paragraph failure modes.
        announcement = AnnouncementFactory(content="First line.\n\nSecond line.\n\n")
        html = render_to_string(self.template, request=self.request)
        paragraphs = pq(html)("#announce-{} p".format(announcement.id))
        # Exactly the two authored paragraphs (no extra empty ones).
        self.assertEqual(2, len(paragraphs))

    @override_settings(READ_ONLY=True)
    def test_readonly_login_link_disabled(self):
        """Ensure that login/register links are hidden in READ_ONLY."""
        self.request.user = UserFactory()
        html = render_to_string(self.template, request=self.request)
        doc = pq(html)
        self.assertEqual(0, len(doc("a.sign-out, a.sign-in")))

    # TODO: Enable this test after the redesign is complete.
    # @override_settings(READ_ONLY=False)
    # def test_not_readonly_login_link_enabled(self):
    #   """Ensure that login/register links are visible in not READ_ONLY."""
    #    html = render_to_string(self.template, request=self.request)
    #    doc = pq(html)
    #    assert len(doc('a.sign-out, a.register')) > 0


class ErrorListTests(MockRequestTests):
    """Tests for errorlist.html, which renders form validation errors."""

    def test_escaping(self):
        """Make sure we escape HTML entities, lest we court XSS errors."""

        class MockForm:
            errors = True
            auto_id = "id_"

            def visible_fields(self):
                return [{"errors": ['<"evil&ness-field">']}]

            def non_field_errors(self):
                return ['<"evil&ness-non-field">']

        source = (
            """{% from "layout/errorlist.html" import errorlist %}""" """{{ errorlist(form) }}"""
        )
        template = template_engines["jinja2"].from_string(source)
        html = template.render({"form": MockForm()})
        assert '<"evil&ness' not in html
        assert "&lt;&#34;evil&amp;ness-field&#34;&gt;" in html
        assert "&lt;&#34;evil&amp;ness-non-field&#34;&gt;" in html


class IconMacroTests(TestCase):
    @parameterized.expand(
        [
            (
                "labeled",
                "close",
                'a"b<c',
                None,
                {"role": "img", "aria-label": 'a"b<c', "aria-hidden": None},
            ),
            (
                "titled",
                "lockbox",
                None,
                'd"e<f',
                {"role": "img", "aria-label": None, "aria-hidden": None},
            ),
            (
                "decorative",
                "close",
                None,
                None,
                {"role": None, "aria-label": None, "aria-hidden": "true"},
            ),
            ("unknown", "no-such-icon", None, None, None),
        ]
    )
    def test_icon(self, _case, name, label, title, attributes):
        source = "{% from 'includes/icons.html' import icon %}{{ icon(name, label=label, title=title) }}"
        template = template_engines["jinja2"].from_string(source)
        context = {"name": name, "label": label, "title": title}

        if attributes is None:
            with self.assertRaises(UndefinedError):
                template.render(context)
            return

        svg = pq(template.render(context), parser="html")("svg")

        self.assertEqual(1, len(svg))
        for attribute, value in attributes.items():
            self.assertEqual(value, svg.attr(attribute))
        self.assertEqual(title or "", svg("title").text())


class ContentEditorKnowledgeBasesTests(PrivateKnowledgeBases, TestCase):
    """The editor lists only the knowledge bases whose images show in what is being edited."""

    # Columns: case, viewer, the edited article's private knowledge bases (None when it has
    # none: public articles, forums, questions), whether it is a new article whose knowledge
    # bases are still being chosen, settings, the knowledge bases listed (None: no attribute).
    @parameterized.expand(
        [
            ("one_private_kb", "staff", ["foo"], False, {}, ["foo"]),
            ("several_private_kbs", "staff", ["foo", "bar"], False, {}, None),
            ("no_private_kb", "staff", None, False, {}, None),
            ("new_article_staff", "staff", None, True, {}, ["bar", "foo"]),
            ("new_article_member", "foo_member", None, True, {}, ["foo"]),
            ("no_private_access", "no_access", None, True, {}, None),
            ("private_images_off", "staff", ["foo"], False, PRIVATE_UPLOADS_OFF, None),
        ]
    )
    def test_knowledge_bases_attribute(
        self, _case, viewer, article_kbs, new_article, settings_overrides, knowledge_bases
    ):
        class EditorForm(forms.Form):
            content = forms.CharField(widget=forms.Textarea)

        request = RequestFactory().get("/")
        request.LANGUAGE_CODE = "en-US"
        request.user = self.users[viewer]
        source = (
            "{% from 'includes/common_macros.html' import content_editor with context %}"
            "{{ content_editor(field, private_audience_ids=private_audience_ids,"
            " all_knowledge_bases=all_knowledge_bases) }}"
        )
        template = template_engines["jinja2"].from_string(source)
        private_audience_ids = None
        if article_kbs is not None:
            private_audience_ids = frozenset(getattr(self, name).pk for name in article_kbs)
        context = {
            "field": EditorForm()["content"],
            "private_audience_ids": private_audience_ids,
            "all_knowledge_bases": new_article,
        }

        with self.settings(**settings_overrides):
            html = template.render(context, request=request)

        editor = pq(html)("div.editor")
        self.assertEqual(1, len(editor))
        attribute = editor.attr("data-media-knowledge-bases")
        if knowledge_bases is None:
            self.assertIsNone(attribute)
        else:
            # Parsing the attribute back also shows the JSON's quotes were escaped.
            expected = [
                {"id": getattr(self, name).pk, "name": getattr(self, name).name}
                for name in knowledge_bases
            ]
            self.assertEqual(expected, json.loads(attribute))
