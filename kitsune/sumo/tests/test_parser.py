from functools import partial
from unittest.mock import patch

from django.conf import settings
from pyquery import PyQuery as pq

from kitsune.forums.tests import PostFactory as ForumPostFactory
from kitsune.gallery.tests import ImageFactory, TemporaryMediaRoots
from kitsune.kbforums.tests import PostFactory as KBForumPostFactory
from kitsune.questions.tests import AnswerFactory, QuestionFactory
from kitsune.sumo.parser import (
    ALLOWED_ATTRIBUTES,
    BASE_ALLOWED_ATTRIBUTES,
    IMAGE_PARAM_VALUES,
    IMAGE_PARAMS,
    WIKI_HOOK_CLASSES,
    WikiParser,
    _get_wiki_link,
    build_hook_params,
    get_object_fallback,
    wiki_to_html,
)
from kitsune.sumo.templatetags.jinja_helpers import wiki_to_html_questions
from kitsune.sumo.tests import TestCase
from kitsune.wiki.models import Document
from kitsune.wiki.tests import ApprovedRevisionFactory, AudienceFactory, DocumentFactory


def pq_link(p, text):
    return pq(p.parse(text))("a")


def pq_img(p, text, selector="img", locale=settings.WIKI_DEFAULT_LANGUAGE):
    doc = pq(p.parse(text, locale=locale))
    return doc(selector)


def doc_rev_parser(content, title="Installing Firefox", parser_cls=WikiParser, **kwargs):
    p = parser_cls()
    d = DocumentFactory(title=title, **kwargs)
    r = ApprovedRevisionFactory(document=d, content=content)
    return (d, r, p)


build_hook_params_default = partial(
    build_hook_params,
    locale=settings.WIKI_DEFAULT_LANGUAGE,
    allowed_params=IMAGE_PARAMS,
    allowed_param_values=IMAGE_PARAM_VALUES,
)


class GetObjectFallbackTests(TestCase):
    def test_empty(self):
        """get_object_fallback returns message when no objects."""
        # English does not exist
        obj = get_object_fallback(Document, "A doc", "en-US", "!")
        self.assertEqual("!", obj)

    def test_english(self):
        # Create the English document
        d = DocumentFactory(title="A doc")
        # Now it exists
        obj = get_object_fallback(Document, "A doc", "en-US", "!")
        self.assertEqual(d, obj)

    def test_from_french(self):
        # Create the English document
        d = DocumentFactory(title="A doc")
        d.save()
        # Returns English document for French
        obj = get_object_fallback(Document, "A doc", "fr", "!")
        self.assertEqual(d, obj)

    def test_french(self):
        # Create English parent document
        en_d = DocumentFactory()
        ApprovedRevisionFactory(document=en_d)

        # Create the French document
        fr_d = DocumentFactory(parent=en_d, title="A doc", locale="fr")
        obj = get_object_fallback(Document, "A doc", "fr", "!")
        self.assertEqual(fr_d, obj)

        # Also works when English exists
        DocumentFactory(title="A doc")
        obj = get_object_fallback(Document, "A doc", "fr", "!")
        self.assertEqual(fr_d, obj)

    def test_translated(self):
        """If a localization of the English fallback exists, use it."""

        en_d = DocumentFactory(title="A doc")
        ApprovedRevisionFactory(document=en_d)

        fr_d = DocumentFactory(parent=en_d, title="Une doc", locale="fr")

        # Without an approved revision, the en-US doc should be returned.
        obj = get_object_fallback(Document, "A doc", "fr")
        self.assertEqual(en_d, obj)

        # Approve a revision, then fr doc should be returned.
        ApprovedRevisionFactory(document=fr_d)
        obj = get_object_fallback(Document, "A doc", "fr")
        self.assertEqual(fr_d, obj)

    def test_redirect(self):
        """Assert get_object_fallback follows wiki redirects."""
        target_rev = ApprovedRevisionFactory(document__title="target")
        translated_target_rev = ApprovedRevisionFactory(
            document__parent=target_rev.document, document__locale="de"
        )
        ApprovedRevisionFactory(document__title="redirect", content="REDIRECT [[target]]")

        self.assertEqual(
            translated_target_rev.document,
            get_object_fallback(Document, "redirect", "de"),
        )

    def test_redirect_translations_only(self):
        """Make sure get_object_fallback doesn't follow redirects when working
        purely in the default language.

        That would make it hard to navigate to redirects (to edit them, for
        example).

        """
        ApprovedRevisionFactory(document__title="target", content="O hai.")
        redirect_rev = ApprovedRevisionFactory(
            document__title="redirect", content="REDIRECT [[target]]"
        )
        self.assertEqual(
            redirect_rev.document,
            get_object_fallback(Document, "redirect", redirect_rev.document.locale),
        )


class TestWikiParser(TestCase):
    def setUp(self):
        self.d, self.r, self.p = doc_rev_parser("Test content", "Installing Firefox")

    def test_image_params_page(self):
        """build_hook_params handles wiki pages."""
        _, params = build_hook_params_default("t|page=Installing Firefox")
        self.assertEqual("/en-US/kb/installing-firefox", params["link"])
        assert params["found"]

    def test_image_params_link(self):
        """_build_image_params handles external links."""
        _, params = build_hook_params_default("t|link=http://example.com")
        self.assertEqual("http://example.com", params["link"])

    def test_image_params_page_link(self):
        """_build_image_params - wiki page overrides link."""
        text = "t|page=Installing Firefox|link=http://example.com"
        _, params = build_hook_params_default(text)
        self.assertEqual("/en-US/kb/installing-firefox", params["link"])

    def test_image_params_align(self):
        """Align valid options."""
        align_vals = ("none", "left", "center", "right")
        for align in align_vals:
            _, params = build_hook_params_default("test.jpg|align=" + align)
            self.assertEqual(align, params["align"])

    def test_image_params_align_invalid(self):
        """Align invalid options."""
        _, params = build_hook_params_default("align=zzz")
        assert "align" not in params, "Align is present in params"

    def test_image_params_valign(self):
        """Vertical align valid options."""
        valign_vals = (
            "baseline",
            "sub",
            "super",
            "top",
            "text-top",
            "middle",
            "bottom",
            "text-bottom",
        )
        for valign in valign_vals:
            _, params = build_hook_params_default("title|valign=" + valign)
            self.assertEqual(valign, params["valign"])

    def test_image_params_valign_invalid(self):
        """Vertical align invalid options."""
        _, params = build_hook_params_default("valign=zzz")
        assert "valign" not in params, "Vertical align is present in params"

    def test_image_params_alt(self):
        """Image alt override."""
        _, params = build_hook_params_default("t|alt=some alternative text")
        self.assertEqual("some alternative text", params["alt"])

    def test_image_params_frame(self):
        """Framed image."""
        _, params = build_hook_params_default("title|frame")
        assert params["frame"]

    def test_image_params_width_height(self):
        """Image width."""
        _, params = build_hook_params_default("t|width=10|height=20")
        self.assertEqual("10", params["width"])
        self.assertEqual("20", params["height"])

    def test_get_wiki_link(self):
        """Wiki links are properly built for existing pages."""
        self.assertEqual(
            {
                "found": True,
                "url": "/en-US/kb/installing-firefox",
                "text": "Installing Firefox",
            },
            _get_wiki_link("Installing Firefox", locale=settings.WIKI_DEFAULT_LANGUAGE),
        )

    def test_showfor(self):
        """<showfor> tags should be escaped, not obeyed."""
        self.assertEqual(
            "<p>&lt;showfor&gt;smoo&lt;/showfor&gt;</p>",
            self.p.parse("<showfor>smoo</showfor>").replace("\n", ""),
        )

    def test_youtube_video(self):
        """Verify youtube embeds."""
        urls = [
            "http://www.youtube.com/watch?v=oHg5SJYRHA0",
            "https://youtube.com/watch?v=oHg5SJYRHA0",
            "http://youtu.be/oHg5SJYRHA0",
            "https://youtu.be/oHg5SJYRHA0",
            "https://www.youtube.com/embed/oHg5SJYRHA0",
            "https://www.youtube.com/shorts/oHg5SJYRHA0",
            "https://www.youtube.com/live/oHg5SJYRHA0",
            "https://www.youtube-nocookie.com/embed/oHg5SJYRHA0",
        ]

        for url in urls:
            with self.subTest(url):
                doc = pq(self.p.parse("[[V:{}]]".format(url)))
                assert (
                    doc("iframe")[0]
                    .attrib["src"]
                    .startswith("//www.youtube.com/embed/oHg5SJYRHA0")
                )

    def test_youtube_video_without_id_does_not_crash(self):
        """A youtube URL with no extractable id degrades gracefully (no KeyError)."""
        urls = [
            "https://www.youtube.com/",
            "https://www.youtube.com/watch",
            "https://www.youtube.com/watch?foo=bar",
            "https://youtu.be/",
        ]

        for url in urls:
            with self.subTest(url):
                result = self.p.parse("[[V:{}]]".format(url))
                self.assertIn("does not exist", result)
                self.assertNotIn("iframe", result)

    def test_ui_component_device_migration_wizard(self):
        """Verify that the UI component hook for the device-migration wizard works."""
        dmw = '<input type="text" id="x" name="x">'
        content_template = "<p>before</p>{}<p>after</p>"
        with patch("kitsune.sumo.parser.generate_ui_component_embed", return_value=dmw):
            result = self.p.parse(content_template.format("[[UI:device_migration_wizard]]"))
            self.assertEqual(result, content_template.format(dmw))

    def test_ui_component_details_pair(self):
        """Verify that the UI component hook for the details pair works."""
        result = self.p.parse("[[UI:details_start]][[UI:details_end]]")
        self.assertIn('<section class="mzp-c-details"></section>', result)

    def test_invalid_ui_component(self):
        """Verify error message shown for invalid UI component requests."""
        content_template = "<p>before</p>{}<p>after</p>"
        result = self.p.parse(content_template.format("[[UI:undefined]]"))
        self.assertEqual(
            result,
            content_template.format('The UI component "undefined" does not exist.'),
        )

    def test_iframe_in_markup(self):
        """Verify iframe in wiki markup is escaped."""
        doc = pq(self.p.parse('<iframe src="http://example.com"></iframe>'))
        self.assertEqual(0, len(doc("iframe")))

    def test_iframe_hell_bug_898769(self):
        """Verify fix for bug 898769: the injected tags are escaped, not live.

        We assert no live opening tag survives rather than the exact escaped
        output, which shifts with justhtml's HTML5 recovery between versions.
        """
        content = r"""<iframe/src \/\/onload = prompt(1)

<iframe/onreadystatechange=alert(/@blinkms/)

<svg/onload=alert(1)"""

        result = self.p.parse(content).lower()

        for tag in ("<iframe", "<svg"):
            self.assertNotIn(tag, result, f"live {tag} survived: {result!r}")

    def test_injections(self):
        testdata = (
            # Normal image urls
            (
                '<img src="https://example.com/nursekitty.jpg">',
                '<p><img src="https://example.com/nursekitty.jpg">\n</p>',
            ),
            (
                "<img src=https://example.com/nursekitty.jpg />",
                '<p><img src="https://example.com/nursekitty.jpg">\n</p>',
            ),
            (
                '<img src="https://example.com/nursekitty.jpg" />',
                '<p><img src="https://example.com/nursekitty.jpg">\n</p>',
            ),
            (
                "<img src=https://example.com/nursekitty.jpg </img>",
                '<p><img src="https://example.com/nursekitty.jpg"></p>',
            ),
            # Script insertions from OWASP site
            ("<IMG SRC=`javascript:alert(\"'XSS'\")`>", "<p><img>\n</p>"),
            ('<IMG SRC=javascript:alert("XSS")>', "<p><img>\n</p>"),
            ("<IMG SRC=JaVaScRiPt:alert('XSS')>", "<p><img>\n</p>"),
            ("<IMG SRC=javascript:alert('XSS')>", "<p><img>\n</p>"),
            ("<IMG SRC=\"javascript:alert('XSS');\">", "<p><img>\n</p>"),
        )
        for content, expected in testdata:
            self.assertEqual(expected, self.p.parse(content))


class TestWikiInternalLinks(TestCase):
    def setUp(self):
        self.d, self.r, self.p = doc_rev_parser("Test content", "Installing Firefox")

    def test_links(self):
        """Internal links to existing and missing pages, with hashes and names."""
        page = "/en-US/kb/installing-firefox"
        missing = "/en-US/kb/new?title=A+new+page"
        for markup, href, text, is_new in (
            ("[[Installing Firefox]]", page, "Installing Firefox", False),
            (
                "[[Installing Firefox#section name]]",
                f"{page}#section_name",
                "Installing Firefox",
                False,
            ),
            (
                "[[Installing Firefox#section name|section]]",
                f"{page}#section_name",
                "section",
                False,
            ),
            ("[[#section 3]]", "#section_3", "#section 3", False),
            ("[[Installing Firefox|this name]]", page, "this name", False),
            ("[[Installing Firefox|with|pipe]]", page, "with|pipe", False),
            ("[[Installing Firefox|text:text]]", page, "text:text", False),
            ("[[Installing Firefox | text:text]]", page, "text:text", False),
            ("[[Installing Firefox|:text]]", page, ":text", False),
            ("[[Installing Firefox|text:]]", page, "text:", False),
            ("[[Installing Firefox|Note: this one]]", page, "Note: this one", False),
            ("[[A new page#section 3|time 10:30]]", f"{missing}#section_3", "time 10:30", True),
            ("[[#section 3|this name]]", "#section_3", "this name", False),
            (
                "[[Installing Firefox#section 3|this name]]",
                f"{page}#section_3",
                "this name",
                False,
            ),
            ("[[A new page]]", missing, "A new page", True),
            ("[[A new page#section 3|this name]]", f"{missing}#section_3", "this name", True),
        ):
            with self.subTest(markup):
                link = pq_link(self.p, markup)
                self.assertEqual(href, link.attr("href"))
                self.assertEqual(text, link.text())
                self.assertEqual(is_new, link.hasClass("new"))

    def test_link_markup(self):
        for markup, html in (
            (
                "[[Installing Firefox]]",
                '<p><a href="/en-US/kb/installing-firefox">Installing Firefox</a>\n</p>',
            ),
            (
                "[[Installing Firefox#section 3|this name]]",
                '<p><a href="/en-US/kb/installing-firefox#section_3">this name</a>\n</p>',
            ),
        ):
            with self.subTest(markup):
                self.assertEqual(html, self.p.parse(markup))

    def test_link_with_localization(self):
        """A link to an English doc with a local translation."""
        en_d = DocumentFactory(title="A doc")
        ApprovedRevisionFactory(document=en_d)

        fr_d = DocumentFactory(parent=en_d, title="Une doc", locale="fr")

        # Without an approved revision, link should go to en-US doc.
        # The site should stay in fr locale (/<locale>/<en-US slug>).
        link = pq(self.p.parse("[[A doc]]", locale="fr"))
        self.assertEqual("/fr/kb/a-doc", link.find("a").attr("href"))
        self.assertEqual("A doc", link.find("a").text())

        # Approve a revision. Now link should go to fr doc.
        ApprovedRevisionFactory(document=fr_d)
        link = pq(self.p.parse("[[A doc]]", locale="fr"))
        self.assertEqual("/fr/kb/une-doc", link.find("a").attr("href"))
        self.assertEqual("Une doc", link.find("a").text())


class TestWikiImageTags(TestCase):
    def setUp(self):
        self.d, self.r, self.p = doc_rev_parser("Test content", "Installing Firefox")
        self.img = ImageFactory(title="test.jpg")

    def tearDown(self):
        self.img.delete()

    def test_empty(self):
        """Empty image tag markup does not change."""
        img = pq_img(self.p, "[[Image:]]", "p")
        self.assertEqual('The image "" does not exist.', img.text())

    def test_simple(self):
        """Simple image tag markup."""
        img = pq_img(self.p, "[[Image:test.jpg]]", "img")
        self.assertEqual("test.jpg", img.attr("alt"))
        self.assertEqual(self.img.file.url, img.attr("src"))

    def test_simple_fallback(self):
        """Fallback to English if current locale doesn't have the image."""
        img = pq_img(self.p, "[[Image:test.jpg]]", selector="img", locale="ja")
        self.assertEqual("test.jpg", img.attr("alt"))
        self.assertEqual(self.img.file.url, img.attr("src"))

    def test_full_fallback(self):
        """Find current locale's image, not the English one."""
        # first, pretend there is no English version
        self.img.locale = "ja"
        self.img.save()
        img = pq_img(self.p, "[[Image:test.jpg]]", selector="img", locale="ja")
        self.assertEqual("test.jpg", img.attr("alt"))
        self.assertEqual(self.img.file.url, img.attr("src"))

        # then, create an English version
        en_img = ImageFactory(title="test.jpg", locale="en-US")
        # Ensure they're not equal
        self.assertNotEqual(en_img.file.url, self.img.file.url)

        # make sure there is no fallback
        img = pq_img(self.p, "[[Image:test.jpg]]", selector="img", locale="ja")
        self.assertEqual("test.jpg", img.attr("alt"))
        self.assertEqual(self.img.file.url, img.attr("src"))

        # now delete the English version
        self.img.delete()
        self.img = en_img  # don't break tearDown
        img = pq_img(self.p, "[[Image:test.jpg]]", selector="img", locale="ja")
        self.assertEqual("test.jpg", img.attr("alt"))
        self.assertEqual(self.img.file.url, img.attr("src"))

    def test_caption(self):
        """Give the image a caption."""
        self.img.title = "img test.jpg"
        self.img.save()
        img_div = pq_img(self.p, "[[Image:img test.jpg|frame|my caption]]", "div.img")
        img = img_div("img")
        caption = img_div.text()

        self.assertEqual(self.img.file.url, img.attr("src"))
        self.assertEqual("my caption", img.attr("alt"))
        self.assertEqual("my caption", caption)

    def test_page_link(self):
        """Link to a wiki page."""
        img_a = pq_img(self.p, "[[Image:test.jpg|page=Installing Firefox]]", "a")
        img = img_a("img")

        self.assertEqual("test.jpg", img.attr("alt"))
        self.assertEqual(self.img.file.url, img.attr("src"))
        self.assertEqual("/en-US/kb/installing-firefox", img_a.attr("href"))

    def test_page_link_edit(self):
        """Link to a nonexistent wiki page."""
        img_a = pq_img(self.p, "[[Image:test.jpg|page=Article List]]", "a")
        img = img_a("img")

        self.assertEqual("test.jpg", img.attr("alt"))
        self.assertEqual(self.img.file.url, img.attr("src"))
        assert img_a.hasClass("new")
        self.assertEqual("/en-US/kb/new?title=Article+List", img_a.attr("href"))

    def test_page_link_caption(self):
        """Link to a wiki page with caption and frame."""
        img_div = pq_img(self.p, "[[Image:test.jpg|frame|page=A page|my caption]]", "div.img")
        img_a = img_div("a")
        img = img_a("img")
        caption = img_div.text()

        self.assertEqual("my caption", img.attr("alt"))
        self.assertEqual("my caption", caption)
        self.assertEqual(self.img.file.url, img.attr("src"))
        assert img_a.hasClass("new")
        self.assertEqual("/en-US/kb/new?title=A+page", img_a.attr("href"))

    def test_link(self):
        """Link to an external page."""
        img_a = pq_img(self.p, "[[Image:test.jpg|link=http://test.com]]", "a")
        img = img_a("img")

        self.assertEqual("test.jpg", img.attr("alt"))
        self.assertEqual(self.img.file.url, img.attr("src"))
        self.assertEqual("http://test.com", img_a.attr("href"))

    def test_link_caption(self):
        """Link to an external page with caption."""
        img_div = pq_img(self.p, "[[Image:test.jpg|link=http://ab.us|frame|caption]]", "div.img")
        img = img_div("img")
        img_a = img_div("a")

        self.assertEqual(self.img.file.url, img.attr("src"))
        self.assertEqual("http://ab.us", img_a.attr("href"))

    def test_link_align(self):
        """Link with align."""
        img_div = pq_img(self.p, "[[Image:test.jpg|link=http://site.com|align=left]]", "div.img")
        self.assertEqual("img align-left", img_div.attr("class"))

    def test_link_align_invalid(self):
        """Link with invalid align."""
        img = pq_img(self.p, "[[Image:test.jpg|link=http://example.ro|align=inv]]")
        assert "frameless" in img.attr("class")

    def test_link_valign(self):
        """Link with valign."""
        img = pq_img(self.p, "[[Image:test.jpg|link=http://example.com|valign=top]]")
        self.assertEqual("vertical-align: top", img.attr("style"))

    def test_link_valign_invalid(self):
        """Link with invalid valign."""
        img = pq_img(self.p, "[[Image:test.jpg|link=http://example.com|valign=off]]")
        self.assertEqual(None, img.attr("style"))

    def test_alt(self):
        """Image alt attribute is overriden but caption is not."""
        img_div = pq_img(self.p, "[[Image:test.jpg|alt=my alt|frame|my caption]]", "div.img")
        img = img_div("img")
        caption = img_div.text()

        self.assertEqual("my alt", img.attr("alt"))
        self.assertEqual("my caption", caption)

    def test_alt_empty(self):
        """Image alt attribute can be empty."""
        img = pq_img(self.p, "[[Image:test.jpg|alt=|my caption]]")

        self.assertEqual("", img.attr("alt"))

    def test_alt_unsafe(self):
        """Potentially unsafe alt content is escaped."""
        unsafe_vals = (
            (
                'an"<script>alert()</script>',
                "an&quot;&amp;lt;script&amp;gt;alert()&amp;lt;/script&amp;gt;",
            ),
            (
                "an'<script>alert()</script>",
                "an'&amp;lt;script&amp;gt;alert()&amp;lt;/script&amp;gt;",
            ),
            ("single'\"double", "single'&quot;double"),
        )
        for alt_sent, alt_expected in unsafe_vals:
            with self.subTest(f"case: {alt_sent!r}"):
                img = pq_img(self.p, f"[[Image:test.jpg|alt={alt_sent}]]")
                self.assertIn(f'alt="{alt_expected}"', str(img))

    def test_width(self):
        """Image width attribute set."""
        img = pq_img(self.p, "[[Image:test.jpg|width=10]]")

        self.assertEqual("10", img.attr("width"))

    def test_width_invalid(self):
        """Invalid image width attribute set to auto."""
        img = pq_img(self.p, "[[Image:test.jpg|width=invalid]]")

        self.assertEqual(None, img.attr("width"))

    def test_height(self):
        """Image height attribute set."""
        img = pq_img(self.p, "[[Image:test.jpg|height=10]]")

        self.assertEqual("10", img.attr("height"))

    def test_height_invalid(self):
        """Invalid image height attribute set to auto."""
        img = pq_img(self.p, "[[Image:test.jpg|height=invalid]]")

        self.assertEqual(None, img.attr("height"))

    def test_frame(self):
        """Image has frame if specified."""
        img_div = pq_img(self.p, "[[Image:test.jpg|frame|caption]]", "div.img")
        assert not img_div("img").hasClass("frameless")
        self.assertEqual("caption", img_div("img").attr("alt"))
        self.assertEqual("caption", img_div.text())
        self.assertEqual(self.img.file.url, img_div("img").attr("src"))

    def test_frameless_link(self):
        """Image has frameless class and link if specified."""
        img_a = pq_img(self.p, "[[Image:test.jpg|page=Installing Firefox]]", "a")
        img = img_a("img")
        assert "frameless" in img.attr("class")
        self.assertEqual("/en-US/kb/installing-firefox", img_a.attr("href"))


class TestWikiImageScope(TemporaryMediaRoots, TestCase):
    """Forums, questions and the rest of the markup search the default knowledge base only."""

    def test_default_knowledge_base_only(self):
        ImageFactory(title="Shot", audience=AudienceFactory())
        ImageFactory(title="Private", audience=AudienceFactory())
        shot, other = ImageFactory(title="Shot"), ImageFactory(title="Other")
        parser = WikiParser()

        html = parser.parse("[[Image:Other]] [[Image:Shot]] [[Image:Private]] [[Image:Other]]")

        self.assertEqual(
            [other.file.url, shot.file.url, other.file.url],
            [img.get("src") for img in pq(html)("img")],
        )
        self.assertIn('The image "Private" does not exist.', html)
        self.assertEqual([other, shot], parser.rendered_images)


class AllowedAttributesTests(TestCase):
    PAYLOAD = '<div id="x" class="c" data-target="#btn" data-modal="true">content</div>'

    def test_base_strips_dangerous_div_attributes(self):
        """BASE_ALLOWED_ATTRIBUTES removes id, data-target and data-modal from divs."""
        result = pq(wiki_to_html(self.PAYLOAD, attributes=BASE_ALLOWED_ATTRIBUTES))("div")
        self.assertIsNone(result.attr("id"))
        self.assertIsNone(result.attr("data-target"))
        self.assertIsNone(result.attr("data-modal"))
        self.assertEqual("c", result.attr("class"))

    def test_wiki_attributes_preserve_div_id(self):
        """ALLOWED_ATTRIBUTES (wiki) keeps id on divs."""
        result = pq(wiki_to_html(self.PAYLOAD, attributes=ALLOWED_ATTRIBUTES))("div")
        self.assertEqual("x", result.attr("id"))

    def test_base_strips_heading_ids(self):
        """BASE_ALLOWED_ATTRIBUTES removes id from headings."""
        result = pq(wiki_to_html('<h2 id="sec">Title</h2>', attributes=BASE_ALLOWED_ATTRIBUTES))(
            "h2"
        )
        self.assertIsNone(result.attr("id"))

    def test_wiki_attributes_preserve_heading_ids(self):
        """ALLOWED_ATTRIBUTES (wiki) generates anchor ids on headings."""
        result = pq(wiki_to_html('<h2 id="sec">Title</h2>', attributes=ALLOWED_ATTRIBUTES))("h2")
        self.assertIsNotNone(result.attr("id"))


class WikiHookClassesTests(TemporaryMediaRoots, TestCase):
    """Questions, forum posts and KB discussions keep only the classes our hooks write."""

    def test_list_matches_what_the_hooks_write(self):
        """Fails when a hook writes a class that is missing from WIKI_HOOK_CLASSES."""
        ImageFactory(title="shot.png")
        markup = "\n\n".join(
            [
                "[[Image:shot.png]]",
                "[[Image:shot.png|align=none]]",
                "[[Image:shot.png|align=left]]",
                "[[Image:shot.png|align=center]]",
                "[[Image:shot.png|align=right]]",
                "[[Image:shot.png|page=No such page]]",
                "[[No such page]]",
                "[[Button:refresh]]",
                "[[Button:preferences]]",
            ]
        )

        unfiltered = wiki_to_html(markup, attributes=BASE_ALLOWED_ATTRIBUTES)
        filtered = wiki_to_html(
            markup, attributes=BASE_ALLOWED_ATTRIBUTES, classes=WIKI_HOOK_CLASSES
        )

        written = set()
        for element in pq(f"<div>{unfiltered}</div>")("[class]"):
            written.update(element.get("class").split())
        self.assertEqual(WIKI_HOOK_CLASSES, written)
        self.assertEqual(unfiltered, filtered)

    def test_user_content_drops_other_classes(self):
        """Every place that shows user-written wiki text applies the filter."""
        content = '[https://attacker.com/ "<img src="x.png" class="mzp-c-modal wiki-image">]'
        rendered = {
            "question": QuestionFactory(content=content).content_parsed,
            "answer": AnswerFactory(content=content).content_parsed,
            "forum post": ForumPostFactory(content=content).content_parsed,
            "kb discussion post": KBForumPostFactory(content=content).content_parsed,
            "wiki_to_html_questions": wiki_to_html_questions(content),
        }
        for name, html in rendered.items():
            with self.subTest(name):
                self.assertEqual("wiki-image", pq(html)("img").attr("class"))
