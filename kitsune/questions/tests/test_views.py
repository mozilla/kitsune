import json
from datetime import datetime, timedelta

from django.conf import settings
from django.test.utils import override_settings
from django.utils import timezone
from pyquery import PyQuery as pq

from kitsune.flagit.models import FlaggedObject
from kitsune.products.models import ProductSupportConfig
from kitsune.products.tests import (
    OSReleaseFactory,
    ProductFactory,
    ProductSupportConfigFactory,
    TopicFactory,
    ZendeskConfigFactory,
)
from kitsune.questions.models import (
    Answer,
    AnswerVote,
    Question,
    QuestionLocale,
    QuestionVote,
)
from kitsune.questions.tests import (
    AAQConfigFactory,
    AnswerFactory,
    QuestionFactory,
    QuestionLocaleFactory,
)
from kitsune.questions.views import parse_troubleshooting
from kitsune.search.documents import QuestionDocument
from kitsune.search.tests import ElasticTestCase
from kitsune.sumo.templatetags.jinja_helpers import urlparams
from kitsune.sumo.tests import TestCase, eq_msg, get, template_used
from kitsune.sumo.urlresolvers import reverse
from kitsune.tags.tests import TagFactory
from kitsune.tidings.models import Watch
from kitsune.users.tests import UserFactory, add_permission


class AAQSearchTests(ElasticTestCase):
    search_tests = True

    def test_ratelimit(self):
        """Make sure posting new questions is ratelimited"""
        p = ProductFactory(slug="firefox")
        locale, _ = QuestionLocale.objects.get_or_create(locale=settings.LANGUAGE_CODE)
        ProductSupportConfigFactory(
            product=p,
            is_active=True,
            forum_config=AAQConfigFactory(enabled_locales=[locale]),
            default_support_type=ProductSupportConfig.SUPPORT_TYPE_FORUM,
        )
        topic = TopicFactory(slug="troubleshooting", products=[p], in_aaq=True)
        data = {
            "support_action": ProductSupportConfig.SUPPORT_TYPE_FORUM,
            "title": "A test question",
            "content": "I have this question that I hope...",
            "category": topic.id,
            "ff_version": "3.6.6",
            "os": "Intel Mac OS X 10.6",
            "plugins": "* Shockwave Flash 10.1 r53",
            "useragent": "Mozilla/5.0 (Macintosh; U; Intel Mac OS X "
            "10.6; en-US; rv:1.9.2.6) Gecko/20100625 "
            "Firefox/3.6.6",
        }
        url = urlparams(
            reverse("questions.aaq_step3", args=["firefox"]),
            search="A test question",
        )

        u = UserFactory()
        self.client.login(username=u.username, password="testpass")

        for i in range(0, 5):
            self.client.post(url, data, follow=True)

        response = self.client.post(url, data, follow=True)
        self.assertEqual(403, response.status_code)

    def test_first_step(self):
        """Make sure the first step doesn't blow up

        Oddly, none of the other tests cover this simple case.
        """
        url = reverse("questions.aaq_step1")
        res = self.client.get(url)
        self.assertEqual(200, res.status_code)

    @override_settings(WIKI_DEFAULT_LANGUAGE="fr")
    def test_no_redirect_english(self):
        """The default language should never redirect, even if it isn't an AAQ language."""
        """Non-AAQ locales should redirect."""
        url_fr = reverse("questions.aaq_step1", locale="fr")
        res = self.client.get(url_fr)
        self.assertEqual(200, res.status_code)


class AAQTests(TestCase):
    def setUp(self):
        product = ProductFactory(title="Firefox", slug="firefox")
        locale, _ = QuestionLocale.objects.get_or_create(locale=settings.LANGUAGE_CODE)
        # Create ProductSupportConfig for routing
        ProductSupportConfigFactory(
            product=product,
            is_active=True,
            forum_config=AAQConfigFactory(enabled_locales=[locale]),
            default_support_type=ProductSupportConfig.SUPPORT_TYPE_FORUM,
        )

    def test_non_authenticated_user(self):
        """
        A non-authenticated user cannot access the create question stage of the
        AAQ flow and will be redirected to auth screen
        """
        url = reverse("questions.aaq_step3", args=["desktop"])
        response = self.client.get(url, follow=True)
        assert template_used(response, "users/auth.html")

    def test_inactive_user(self):
        """
        An inactive user cannot access the create question stage of the AAQ flow
        """
        user = UserFactory(is_superuser=False)
        self.client.login(username=user.username, password="testpass")

        # After log in, set user to inactive
        user.is_active = False
        user.save()

        url = reverse("questions.aaq_step3", args=["desktop"])
        response = self.client.get(url, follow=True)
        assert not template_used(response, "questions/new_question.html")

    def test_authenticated_user(self):
        """
        An active, authenticated user can access the create question stage of the AAQ flow
        """
        user = UserFactory(is_superuser=False)
        self.client.login(username=user.username, password="testpass")
        url = reverse("questions.aaq_step3", args=["firefox"])
        response = self.client.get(url, follow=True)
        assert not template_used(response, "users/auth.html")
        assert template_used(response, "questions/new_question.html")

    def test_subscriber_is_pointed_to_their_support_team(self):
        vpn = ProductFactory(slug="mozilla-vpn")
        ProductSupportConfigFactory(
            product=vpn, zendesk_config=ZendeskConfigFactory(), subscription_only=True
        )
        user = UserFactory()
        user.profile.products.add(vpn)
        self.client.force_login(user)
        response = self.client.get(reverse("questions.aaq_step3", args=["firefox"]))
        support_form = reverse("questions.aaq_step3", args=["mozilla-vpn"])
        links = pq(response.content)(f'#question-form .info a[href="{support_form}"]')
        self.assertEqual(len(links), 1)


class AAQZendeskRedirectLocaleTests(TestCase):
    """Tests that the Zendesk redirect preserves the original locale for the community switcher."""

    def setUp(self):
        self.product = ProductFactory(title="Firefox", slug="firefox")
        en_locale, _ = QuestionLocale.objects.get_or_create(locale="en-US")
        fr_locale, _ = QuestionLocale.objects.get_or_create(locale="fr")
        ProductSupportConfigFactory(
            is_active=True,
            product=self.product,
            zendesk_config=ZendeskConfigFactory(),
            forum_config=AAQConfigFactory(enabled_locales=[en_locale, fr_locale]),
            default_support_type=ProductSupportConfig.SUPPORT_TYPE_ZENDESK,
        )
        self.user = UserFactory(is_superuser=False)
        self.client.login(username=self.user.username, password="testpass")

    def test_zendesk_redirect_includes_from_locale(self):
        """When a non-English user hits the Zendesk form, the redirect includes from_locale."""
        url = reverse("questions.aaq_step3", locale="fr", args=["firefox"])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("from_locale=fr", response["Location"])

    def test_localized_forum_link_set_when_forum_enabled(self):
        """When from_locale differs from current locale and the forum supports it,
        a localized forum link appears in the switcher widget."""
        url = reverse("questions.aaq_step3", locale="en-US", args=["firefox"])
        response = self.client.get(url, {"from_locale": "fr"})
        self.assertEqual(response.status_code, 200)
        doc = pq(response.content)
        # The widget is rendered twice (sidebar + inline), so expect 2 links.
        links = doc(".switcher-actions a:not(.sumo-button)")
        self.assertEqual(len(links), 2)
        for link in links.items():
            self.assertIn("/fr/questions/new/firefox/form", link.attr("href"))
            self.assertIn(settings.LANGUAGES_DICT["fr"], link.text())

    def test_no_localized_forum_link_without_from_locale(self):
        """When from_locale is absent, no localized forum link appears."""
        url = reverse("questions.aaq_step3", locale="en-US", args=["firefox"])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        doc = pq(response.content)
        links = doc(".switcher-actions a:not(.sumo-button)")
        self.assertEqual(len(links), 0)

    def test_no_localized_forum_link_for_unsupported_locale(self):
        """When from_locale is a locale the forum doesn't support, no localized link appears."""
        url = reverse("questions.aaq_step3", locale="en-US", args=["firefox"])
        response = self.client.get(url, {"from_locale": "de"})
        self.assertEqual(response.status_code, 200)
        doc = pq(response.content)
        links = doc(".switcher-actions a:not(.sumo-button)")
        self.assertEqual(len(links), 0)

    def test_country_field_populated_from_geo_header(self):
        """The hidden country field is pre-populated from the Fastly geo header."""
        url = reverse("questions.aaq_step3", locale="en-US", args=["firefox"])
        response = self.client.get(
            url,
            HTTP_X_CLIENT_GEO_COUNTRY_NAME="Germany",
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="Germany"')


class AAQZendeskFormTests(TestCase):
    def test_zendesk_form_renders_os_fields(self):
        product = ProductFactory(title="Mozilla VPN", slug="mozilla-vpn", codename="vpn")
        ProductSupportConfigFactory(
            product=product,
            zendesk_config=ZendeskConfigFactory(enable_os_field=True),
            default_support_type=ProductSupportConfig.SUPPORT_TYPE_ZENDESK,
        )
        OSReleaseFactory(
            family="linux", slug="ubuntu-24.04", name="Ubuntu 24.04 LTS", keywords="noble"
        )
        user = UserFactory()
        self.client.login(username=user.username, password="testpass")

        response = self.client.get(
            reverse("questions.aaq_step3", locale="en-US", args=["mozilla-vpn"])
        )

        self.assertEqual(response.status_code, 200)
        doc = pq(response.content)
        group = doc("li.os-fields[data-os-fields]")
        self.assertEqual(len(group), 1)
        for part in (
            "input[type=radio][name=os_family]",
            "select#id_os_release",
            "input#id_os_other",
        ):
            self.assertTrue(group(part), part)
        self.assertEqual(len(group("[data-os-part][hidden]")), 0)


class TestQuestionUpdates(TestCase):
    """Tests that questions are only updated in the right cases."""

    date_format = "%Y%M%d%H%m%S"

    def setUp(self):
        super().setUp()
        self.u = UserFactory(is_superuser=True)
        self.client.login(username=self.u.username, password="testpass")

        self.q = QuestionFactory(updated=datetime(2012, 7, 9, 9, 0, 0))
        self.a = AnswerFactory(question=self.q)

        # Get the question from the database so we have a consistent level of
        # precision during the test.
        self.q = Question.objects.get(pk=self.q.id)

    def tearDown(self):
        self.client.logout()
        self.u.delete()
        self.q.delete()

    def _request_and_no_update(self, url, req_type="POST", data=None):
        if data is None:
            data = {}
        updated = self.q.updated

        if req_type == "POST":
            self.client.post(url, data, follow=True)
        elif req_type == "GET":
            self.client.get(url, data, follow=True)
        else:
            raise ValueError('req_type must be either "GET" or "POST"')

        self.q = Question.objects.get(pk=self.q.id)
        self.assertEqual(
            updated.strftime(self.date_format),
            self.q.updated.strftime(self.date_format),
        )

    def test_no_update_solve(self):
        url = urlparams(reverse("questions.solve", args=[self.q.id, self.a.id]))
        self._request_and_no_update(url)

    def test_no_update_unsolve(self):
        url = urlparams(reverse("questions.unsolve", args=[self.q.id, self.a.id]))
        self._request_and_no_update(url)

    def test_no_update_vote(self):
        url = urlparams(reverse("questions.vote", args=[self.q.id]))
        self._request_and_no_update(url, req_type="POST")

    def test_no_update_lock(self):
        url = urlparams(reverse("questions.lock", args=[self.q.id]))
        self._request_and_no_update(url, req_type="POST")
        # Now unlock
        self._request_and_no_update(url, req_type="POST")

    def test_no_update_tagging(self):
        url = urlparams(reverse("questions.add_tag", args=[self.q.id]))
        self._request_and_no_update(url, req_type="POST", data={"tag-name": "foo"})

        url = urlparams(reverse("questions.remove_tag", args=[self.q.id]))
        self._request_and_no_update(url, req_type="POST", data={"remove-tag-foo": 1})


class TroubleshootingParsingTests(TestCase):
    def test_empty_troubleshooting_info(self):
        """Test a troubleshooting value that is valid JSON, but junk.
        This should trigger the parser to return None, which should not
        cause a 500.
        """
        q = QuestionFactory()
        q.add_metadata(troubleshooting='{"foo": "bar"}')

        # This case should not raise an error.
        response = get(self.client, "questions.details", args=[q.id])
        self.assertEqual(200, response.status_code)

    def test_weird_list_troubleshooting_info(self):
        """Test the corner case in which 'modifiedPReferences' is in a
        list in troubleshooting data. This is weird, but caused a bug."""
        q = QuestionFactory()
        q.add_metadata(troubleshooting='["modifiedPreferences"]')

        # This case should not raise an error.
        response = get(self.client, "questions.details", args=[q.id])
        self.assertEqual(200, response.status_code)

    def test_string_keys_troubleshooting(self):
        """Test something that looks like troubleshooting data, but
        isn't formatted quite right. The parser should return None to
        indicate that something isn't right."""
        troubleshooting = """{
            "accessibility": {
                "isActive": true
            },
            "application": {
                "name": "Firefox",
                "supportURL": "Some random url.",
                "userAgent": "A user agent.",
                "version": "42.2"
            },
            "extensions": [],
            "graphics": "This really should not be a string."
            "javaScript": {},
            "modifiedPreferences": {},
            "userJS": {
                "exists": False
            }
        }"""

        assert parse_troubleshooting(troubleshooting) is None

    def test_troubleshooting_parser(self):
        """Test that the troubleshooting parser likes good data."""
        troubleshooting = """
            {
                "accessibility": {
                    "isActive": true
                },
                "application": {
                    "name": "Firefox",
                    "supportURL": "Some random url.",
                    "userAgent": "A user agent.",
                    "version": "42.2"
                },
                "extensions": [],
                "graphics": {},
                "javaScript": {},
                "modifiedPreferences": {},
                "userJS": {
                    "exists": false
                }
            }"""

        assert parse_troubleshooting(troubleshooting) is not None


@override_settings(CELERY_TASK_ALWAYS_EAGER=True)
class TestQuestionTags(ElasticTestCase):
    """Tests for the question_tags view (tag sidebar) filter alignment."""

    def setUp(self):
        self.product = ProductFactory(slug="firefox")
        locale, _ = QuestionLocale.objects.get_or_create(locale=settings.LANGUAGE_CODE)
        ProductSupportConfigFactory(
            product=self.product,
            is_active=True,
            forum_config=AAQConfigFactory(enabled_locales=[locale]),
            default_support_type=ProductSupportConfig.SUPPORT_TYPE_FORUM,
        )
        self.tag = TagFactory(name="crash", slug="crash")

    def _get_tags(self, **params):
        """Helper to call the question_tags endpoint and return {name: count} dict."""
        url = reverse("questions.tags")
        response = self.client.get(url, params)
        self.assertEqual(response.status_code, 200)
        if not response.content.strip():
            return {}
        doc = pq(response.content)
        tags = {}
        for el in doc(".sidebar-tags--list li"):
            name = pq(el).attr("data-name")
            count = int(pq(el).find(".sidebar-tags--count").text())
            tags[name] = count
        return tags

    def _refresh_es(self):
        QuestionDocument._index.refresh()

    def test_90_day_unanswered_exclusion(self):
        """Tags on old unanswered questions should not appear in the sidebar."""
        QuestionFactory(
            product=self.product,
            created=timezone.now() - timedelta(days=100),
            updated=timezone.now() - timedelta(days=1),
            tags=[self.tag],
        )
        self._refresh_es()

        tags = self._get_tags(product_slug="firefox", show="all")
        self.assertNotIn("crash", tags)

        # But a recent unanswered question's tags should appear.
        QuestionFactory(
            product=self.product,
            tags=[self.tag],
        )
        self._refresh_es()

        tags = self._get_tags(product_slug="firefox", show="all")
        self.assertIn("crash", tags)

    def test_90_day_exclusion_does_not_apply_when_has_answers(self):
        """Old questions WITH answers should not be excluded."""
        old_question = QuestionFactory(
            product=self.product,
            created=timezone.now() - timedelta(days=100),
            updated=timezone.now() - timedelta(days=1),
            tags=[self.tag],
        )
        AnswerFactory(question=old_question)
        self._refresh_es()

        tags = self._get_tags(product_slug="firefox", show="all")
        self.assertIn("crash", tags)

    def test_subfilter_new(self):
        """The 'new' sub-filter should only count unanswered questions from the last 7 days."""
        tag_new = TagFactory(name="newtag", slug="newtag")
        tag_old = TagFactory(name="oldtag", slug="oldtag")
        # A new unanswered question — should be counted
        QuestionFactory(product=self.product, tags=[tag_new])
        # An old unanswered question — should not be counted under 'new'
        QuestionFactory(
            product=self.product,
            created=timezone.now() - timedelta(days=10),
            tags=[tag_old],
        )
        self._refresh_es()

        tags = self._get_tags(product_slug="firefox", show="needs-attention", filter="new")
        self.assertIn("newtag", tags)
        self.assertNotIn("oldtag", tags)

    def test_subfilter_recently_unanswered(self):
        """The 'recently-unanswered' sub-filter should only count unanswered questions
        from the last 24 hours."""
        tag_recent = TagFactory(name="recent", slug="recent")
        tag_stale = TagFactory(name="stale", slug="stale")
        # Recent unanswered question
        QuestionFactory(product=self.product, tags=[tag_recent])
        # 2-day old unanswered question — should not be counted
        QuestionFactory(
            product=self.product,
            created=timezone.now() - timedelta(hours=48),
            tags=[tag_stale],
        )
        self._refresh_es()

        tags = self._get_tags(product_slug="firefox", show="all", filter="recently-unanswered")
        self.assertIn("recent", tags)
        self.assertNotIn("stale", tags)

    def test_subfilter_solved(self):
        """The 'solved' sub-filter should only count questions with a solution."""
        tag_solved = TagFactory(name="solved", slug="solved")
        tag_unsolved = TagFactory(name="unsolved", slug="unsolved")
        q_solved = QuestionFactory(product=self.product, tags=[tag_solved])
        q_solved.solution = AnswerFactory(question=q_solved)
        q_solved.save()
        QuestionFactory(product=self.product, tags=[tag_unsolved])
        self._refresh_es()

        tags = self._get_tags(product_slug="firefox", show="done", filter="solved")
        self.assertIn("solved", tags)
        self.assertNotIn("unsolved", tags)

    def test_subfilter_locked(self):
        """The 'locked' sub-filter should only count locked questions."""
        tag_locked = TagFactory(name="locked", slug="locked")
        tag_unlocked = TagFactory(name="unlocked", slug="unlocked")
        QuestionFactory(product=self.product, is_locked=True, tags=[tag_locked])
        QuestionFactory(product=self.product, tags=[tag_unlocked])
        self._refresh_es()

        tags = self._get_tags(product_slug="firefox", show="done", filter="locked")
        self.assertIn("locked", tags)
        self.assertNotIn("unlocked", tags)

    def test_q_matches_by_slug(self):
        """The 'q' param matches against tag slug."""
        matching_tag = TagFactory(name="Firefox Startup", slug="firefox-startup")
        other_tag = TagFactory(name="Performance", slug="performance")
        QuestionFactory(product=self.product, tags=[matching_tag])
        QuestionFactory(product=self.product, tags=[other_tag])
        self._refresh_es()

        tags = self._get_tags(product_slug="firefox", show="all", q="firefox-startup")
        self.assertIn("firefox startup", tags)
        self.assertNotIn("performance", tags)

    def test_q_matches_by_name(self):
        """The 'q' param matches against tag display name when it differs from the slug."""
        matching_tag = TagFactory(name="hohoho", slug="foo")
        other_tag = TagFactory(name="Bar baz", slug="bar-baz")
        QuestionFactory(product=self.product, tags=[matching_tag])
        QuestionFactory(product=self.product, tags=[other_tag])
        self._refresh_es()

        tags = self._get_tags(product_slug="firefox", show="all", q="hoho")
        self.assertIn("hohoho", tags)
        self.assertNotIn("bar baz", tags)

    def test_q_is_case_insensitive(self):
        """The 'q' param matches regardless of casing."""
        tag = TagFactory(name="Firefox Startup", slug="firefox-startup")
        QuestionFactory(product=self.product, tags=[tag])
        self._refresh_es()

        tags = self._get_tags(product_slug="firefox", show="all", q="STARTUP")
        self.assertIn("firefox startup", tags)

    def test_q_empty_returns_all(self):
        """An empty 'q' behaves identically to the no-query path."""
        QuestionFactory(product=self.product, tags=[self.tag])
        self._refresh_es()

        default_tags = self._get_tags(product_slug="firefox", show="all")
        empty_q_tags = self._get_tags(product_slug="firefox", show="all", q="")
        self.assertEqual(default_tags, empty_q_tags)
        self.assertIn("crash", default_tags)

    def test_q_with_no_matches(self):
        """Query with no matching slug or name returns no tags."""
        QuestionFactory(product=self.product, tags=[self.tag])
        self._refresh_es()

        tags = self._get_tags(product_slug="firefox", show="all", q="nonexistent")
        self.assertEqual(tags, {})

    def test_q_renders_display_name(self):
        """The rendered name preserves the original tag name casing."""
        tag = TagFactory(name="Firefox Startup", slug="firefox-startup")
        QuestionFactory(product=self.product, tags=[tag])
        self._refresh_es()

        url = reverse("questions.tags")
        response = self.client.get(url, {"product_slug": "firefox", "show": "all", "q": "startup"})
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Firefox Startup", response.content)

    def test_owner_mine_filters_tag_counts_to_user_contributions(self):
        """owner=mine narrows tag counts to questions the user created or answered."""
        user = UserFactory()
        other = UserFactory()
        tag_authored = TagFactory(name="authored", slug="authored")
        tag_answered = TagFactory(name="answered", slug="answered")
        tag_unrelated = TagFactory(name="unrelated", slug="unrelated")

        QuestionFactory(creator=user, product=self.product, tags=[tag_authored])
        q_answered = QuestionFactory(creator=other, product=self.product, tags=[tag_answered])
        AnswerFactory(question=q_answered, creator=user)
        QuestionFactory(creator=other, product=self.product, tags=[tag_unrelated])
        self._refresh_es()

        # Anonymous: owner=mine is ignored, all three tags appear.
        anon_tags = self._get_tags(product_slug="firefox", show="all", owner="mine")
        self.assertIn("authored", anon_tags)
        self.assertIn("answered", anon_tags)
        self.assertIn("unrelated", anon_tags)

        # Authenticated: only the user's contributions are counted.
        self.client.force_login(user)
        tags = self._get_tags(product_slug="firefox", show="all", owner="mine")
        self.assertEqual(tags.get("authored"), 1)
        self.assertEqual(tags.get("answered"), 1)
        self.assertNotIn("unrelated", tags)

    def test_owner_mine_with_no_contributions_returns_empty(self):
        """A user with no contributions sees no tags when owner=mine."""
        user = UserFactory()
        QuestionFactory(product=self.product, tags=[self.tag])
        self._refresh_es()

        self.client.force_login(user)
        tags = self._get_tags(product_slug="firefox", show="all", owner="mine")
        self.assertEqual(tags, {})

    def test_owner_mine_does_not_double_count(self):
        """A question the user both created and answered counts once."""
        user = UserFactory()
        q = QuestionFactory(creator=user, product=self.product, tags=[self.tag])
        AnswerFactory(question=q, creator=user)
        self._refresh_es()

        self.client.force_login(user)
        tags = self._get_tags(product_slug="firefox", show="all", owner="mine")
        self.assertEqual(tags.get("crash"), 1)


class TestQuestionList(TestCase):
    def test_locale_filter(self):
        """Only questions for the current locale should be shown on the
        questions front page for AAQ locales."""

        for locale in (settings.LANGUAGE_CODE, "pt-BR"):
            QuestionLocale.objects.get_or_create(locale=locale)
        self.assertEqual(Question.objects.count(), 0)
        p = ProductFactory(slug="firefox")
        TopicFactory(title="Fix problems", slug="fix-problems", products=[p])
        ProductSupportConfigFactory(
            product=p,
            is_active=True,
            forum_config=AAQConfigFactory(enabled_locales=QuestionLocale.objects.all()),
            default_support_type=ProductSupportConfig.SUPPORT_TYPE_FORUM,
        )

        QuestionFactory(title="question cupcakes?", product=p, locale="en-US")
        QuestionFactory(title="question donuts?", product=p, locale="en-US")
        QuestionFactory(title="question pies?", product=p, locale="pt-BR")
        QuestionFactory(title="question pastries?", product=p, locale="de")

        def sub_test(locale, *titles):
            url = urlparams(reverse("questions.list", args=["all"], locale=locale))
            response = self.client.get(url, follow=True)
            doc = pq(response.content)
            eq_msg(
                len(doc("article[id^=question]")),
                len(titles),
                "Wrong number of results for {}".format(locale),
            )
            for substr in titles:
                assert substr in doc(".question-entry--title-link").text()

        # en-US and pt-BR are both in AAQ_LANGUAGES, so should be filtered.
        sub_test("en-US", "cupcakes?", "donuts?")
        sub_test("pt-BR", "pies?")
        # de is not in AAQ_LANGUAGES, so should show en-US, but not pt-BR
        sub_test("de", "cupcakes?", "donuts?", "pastries?")


class TestQuestionReply(TestCase):
    def setUp(self):
        u = UserFactory()
        self.client.login(username=u.username, password="testpass")
        self.question = QuestionFactory()

    def test_reply_to_spam_question(self):
        self.question.is_spam = True
        self.question.save()

        res = self.client.post(
            reverse("questions.reply", args=[self.question.id]),
            {"content": "The best reply evar!"},
        )
        self.assertEqual(res.status_code, 404)

    def test_needs_info(self):
        self.assertEqual(self.question.needs_info, False)

        res = self.client.post(
            reverse("questions.reply", args=[self.question.id]),
            {"content": "More info please", "needsinfo": ""},
        )
        self.assertEqual(res.status_code, 302)

        q = Question.objects.get(id=self.question.id)
        self.assertEqual(q.needs_info, True)

    def test_clear_needs_info(self):
        self.question.set_needs_info()
        self.assertEqual(self.question.needs_info, True)

        res = self.client.post(
            reverse("questions.reply", args=[self.question.id]),
            {"content": "More info please", "clear_needsinfo": ""},
        )
        self.assertEqual(res.status_code, 302)

        q = Question.objects.get(id=self.question.id)
        self.assertEqual(q.needs_info, False)


class TestMarkingSolved(TestCase):
    def setUp(self):
        u = UserFactory()
        self.client.login(username=u.username, password="testpass")
        self.question = QuestionFactory(creator=u)
        self.answer = AnswerFactory(question=self.question)

    def test_cannot_mark_spam_answer(self):
        self.answer.is_spam = True
        self.answer.save()

        res = self.client.post(reverse("questions.solve", args=[self.question.id, self.answer.id]))
        self.assertEqual(res.status_code, 404)

    def test_cannot_mark_answers_on_spam_question(self):
        self.question.is_spam = True
        self.question.save()

        res = self.client.post(reverse("questions.solve", args=[self.question.id, self.answer.id]))
        self.assertEqual(res.status_code, 404)

    def test_cannot_mark_answer_from_another_question(self):
        """An answer posted on someone else's question can't be used as the solution."""
        foreign_answer = AnswerFactory()

        res = self.client.post(
            reverse("questions.solve", args=[self.question.id, foreign_answer.id])
        )

        self.assertEqual(res.status_code, 404)
        self.question.refresh_from_db()
        self.assertIsNone(self.question.solution)

    def test_cannot_mark_answer_from_another_question_via_watch_secret(self):
        """The same check applies to the solve link we email to the asker."""
        self.client.logout()

        watch = Watch.objects.create(
            secret="abcdefghjk", event_type="question reply", user=self.question.creator
        )
        foreign_answer = AnswerFactory()

        url = urlparams(
            reverse("questions.solve", args=[self.question.id, foreign_answer.id]),
            watch=watch.secret,
        )

        res = self.client.get(url)

        self.assertEqual(res.status_code, 404)
        self.question.refresh_from_db()
        self.assertIsNone(self.question.solution)

    def test_mark_as_solved_via_watch_secret(self):
        self.client.logout()

        watch = Watch.objects.create(
            secret="abcdefghjk", event_type="question reply", user=self.question.creator
        )

        url = urlparams(
            reverse("questions.solve", args=[self.question.id, self.answer.id]),
            watch=watch.secret,
        )

        self.assertIsNone(self.question.solution)

        res = self.client.get(url)

        self.assertEqual(res.status_code, 302)
        self.question.refresh_from_db()
        self.assertEqual(self.question.solution, self.answer)
        # Ensure that the secret has been changed.
        watch.refresh_from_db()
        self.assertNotEqual(watch.secret, "abcdefghjk")

    def test_mark_as_solved_with_invalid_watch_secret(self):
        self.client.logout()

        watch = Watch.objects.create(
            secret="abcdefghjk", event_type="question reply", user=self.question.creator
        )

        url = urlparams(
            reverse("questions.solve", args=[self.question.id, self.answer.id]),
            watch="PQRTUVWXYZ",
        )

        self.assertIsNone(self.question.solution)

        res = self.client.get(url)

        self.assertEqual(res.status_code, 403)
        # Ensure that the question hasn't been solved and the watch secret hasn't changed.
        self.question.refresh_from_db()
        self.assertIsNone(self.question.solution)
        watch.refresh_from_db()
        self.assertEqual(watch.secret, "abcdefghjk")

    def test_mark_as_solved_with_no_watch_secret(self):
        self.client.logout()

        url = reverse("questions.solve", args=[self.question.id, self.answer.id])

        self.assertIsNone(self.question.solution)

        res = self.client.get(url)

        self.assertEqual(res.status_code, 403)
        self.question.refresh_from_db()
        self.assertIsNone(self.question.solution)


class TestVoteAnswers(TestCase):
    def setUp(self):
        u = UserFactory()
        self.client.login(username=u.username, password="testpass")
        self.question = QuestionFactory()
        self.answer = AnswerFactory(question=self.question)

    def test_cannot_vote_for_answers_on_spam_question(self):
        self.question.is_spam = True
        self.question.save()

        res = self.client.post(
            reverse("questions.answer_vote", args=[self.question.id, self.answer.id])
        )
        self.assertEqual(res.status_code, 404)

    def test_cannot_vote_for_answers_marked_spam(self):
        self.answer.is_spam = True
        self.answer.save()

        res = self.client.post(
            reverse("questions.answer_vote", args=[self.question.id, self.answer.id])
        )
        self.assertEqual(res.status_code, 404)

    def test_anonymous_user_cannot_vote_on_answer(self):
        """Anonymous users cannot vote on answers and are redirected to login."""
        self.client.logout()

        res = self.client.post(
            reverse("questions.answer_vote", args=[self.question.id, self.answer.id]),
            {"helpful": "y"},
        )

        # Should redirect to login page
        self.assertEqual(res.status_code, 302)
        self.assertIn(settings.LOGIN_URL, res.url)

    def test_authenticated_user_can_vote_on_answer(self):
        """Authenticated users can vote on answers."""
        res = self.client.post(
            reverse("questions.answer_vote", args=[self.question.id, self.answer.id]),
            {"helpful": "y"},
        )

        # Should redirect to answer (successful vote)
        self.assertEqual(res.status_code, 302)

        # Verify vote was created
        self.assertEqual(AnswerVote.objects.filter(answer=self.answer).count(), 1)
        vote = AnswerVote.objects.get(answer=self.answer)
        self.assertTrue(vote.helpful)


class TestVoteQuestions(TestCase):
    def setUp(self):
        u = UserFactory()
        self.client.login(username=u.username, password="testpass")
        self.question = QuestionFactory()

    def test_cannot_vote_on_spam_question(self):
        self.question.is_spam = True
        self.question.save()

        res = self.client.post(reverse("questions.vote", args=[self.question.id]))
        self.assertEqual(res.status_code, 404)


class TestQuestionDetails(TestCase):
    def setUp(self):
        self.question = QuestionFactory()

    def test_mods_can_see_spam_details(self):
        self.question.is_spam = True
        self.question.save()

        res = get(self.client, "questions.details", args=[self.question.id])
        self.assertEqual(404, res.status_code)

        u = UserFactory()
        add_permission(u, FlaggedObject, "can_moderate")
        self.client.login(username=u.username, password="testpass")

        res = get(self.client, "questions.details", args=[self.question.id])
        self.assertEqual(200, res.status_code)


class TestRateLimiting(TestCase):
    def _check_question_vote(self, q, ignored):
        """Try and vote on `q`. If `ignored` is false, assert the
        request worked. If `ignored` is True, assert the request didn't
        do anything."""
        url = reverse("questions.vote", args=[q.id], locale="en-US")
        votes = QuestionVote.objects.filter(question=q).count()

        res = self.client.post(url, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(res.status_code, 200)

        data = json.loads(res.content)
        self.assertEqual(data.get("ignored", False), ignored)

        if ignored:
            self.assertEqual(QuestionVote.objects.filter(question=q).count(), votes)
        else:
            self.assertEqual(QuestionVote.objects.filter(question=q).count(), votes + 1)

    def _check_answer_vote(self, q, a, ignored):
        """Try and vote on `a`. If `ignored` is false, assert the
        request worked. If `ignored` is True, assert the request didn't
        do anything."""
        url = reverse("questions.answer_vote", args=[q.id, a.id], locale="en-US")
        votes = AnswerVote.objects.filter(answer=a).count()

        res = self.client.post(url, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(res.status_code, 200)

        data = json.loads(res.content)
        self.assertEqual(data.get("ignored", False), ignored)

        if ignored:
            self.assertEqual(AnswerVote.objects.filter(answer=a).count(), votes)
        else:
            self.assertEqual(AnswerVote.objects.filter(answer=a).count(), votes + 1)

    @override_settings(ANON_VOTE_RATELIMITS=["2/m"])
    def test_question_vote_limit(self):
        """An anonymous user's votes are ignored once their limit is exceeded."""
        questions = [QuestionFactory() for _ in range(3)]

        self._check_question_vote(questions[0], False)
        self._check_question_vote(questions[1], False)

        # The third vote exceeds the anonymous limit.
        self._check_question_vote(questions[2], True)

    @override_settings(ANON_VOTE_RATELIMITS=["1/m"], VOTE_RATELIMITS=["2/m"])
    def test_question_vote_logged_in(self):
        """Anonymous and authenticated users have independent vote limits."""
        questions = [QuestionFactory() for _ in range(6)]
        u = UserFactory(password="testpass")

        # Anonymous: limited to 1.
        self._check_question_vote(questions[0], False)
        self._check_question_vote(questions[1], True)

        # Logging in starts a fresh, more generous bucket.
        self.client.login(username=u.username, password="testpass")
        self._check_question_vote(questions[2], False)
        self._check_question_vote(questions[3], False)
        self._check_question_vote(questions[4], True)

        # Logging out returns to the exhausted anonymous bucket.
        self.client.logout()
        self._check_question_vote(questions[5], True)

    @override_settings(VOTE_RATELIMITS=["2/m"])
    def test_answer_vote_logged_in(self):
        """Each authenticated user can burst up to their limit, tracked separately."""
        q = QuestionFactory()
        answers = [AnswerFactory(question=q) for _ in range(6)]
        u1 = UserFactory(password="testpass")
        u2 = UserFactory(password="testpass")

        # First user bursts up to their limit, then is blocked.
        self.client.login(username=u1.username, password="testpass")
        self._check_answer_vote(q, answers[0], False)
        self._check_answer_vote(q, answers[1], False)
        self._check_answer_vote(q, answers[2], True)

        # A different user has their own separate limit.
        self.client.login(username=u2.username, password="testpass")
        self._check_answer_vote(q, answers[3], False)
        self._check_answer_vote(q, answers[4], False)
        self._check_answer_vote(q, answers[5], True)

    def test_answers_limit(self):
        """Only four answers per minute can be posted."""
        # Login
        u = UserFactory(password="testpass")
        self.client.login(username=u.username, password="testpass")

        q = QuestionFactory()
        content = "lorem ipsum dolor sit amet"
        url = reverse("questions.reply", args=[q.id])
        for i in range(7):
            self.client.post(url, {"content": content})

        self.assertEqual(4, Answer.objects.count())

    def test_question_watch_limit(self):
        """Test limit of watches on questions per day."""
        q = QuestionFactory()
        url = reverse("questions.watch", args=[q.id], locale="en-US")
        for i in range(15):
            self.client.post(url, {"event_type": "solution", "email": f"ringo{i}@beatles.com"})

        self.assertEqual(Watch.objects.filter(object_id=q.id).count(), 10)


class TestEditDetails(TestCase):
    def setUp(self):
        u = UserFactory()
        add_permission(u, Question, "change_question")
        assert u.has_perm("questions.change_question")
        self.user = u

        self.aaq_config = AAQConfigFactory(
            enabled_locales=[
                QuestionLocaleFactory(locale=settings.LANGUAGE_CODE),
                QuestionLocaleFactory(locale="hu"),
            ]
        )

        self.product = ProductFactory()
        self.product2 = ProductFactory()
        for product in [self.product, self.product2]:
            ProductSupportConfigFactory(
                is_active=True,
                product=product,
                forum_config=self.aaq_config,
                default_support_type=ProductSupportConfig.SUPPORT_TYPE_FORUM,
            )
        self.topic = TopicFactory(products=[self.product])
        self.question = QuestionFactory(product=self.product, topic=self.topic)

    def _request(self, user=None, data=None):
        """Make a request to edit details"""
        if user is None:
            user = self.user
        self.client.login(username=user.username, password="testpass")
        url = reverse("questions.edit_details", kwargs={"question_id": self.question.id})
        return self.client.post(url, data=data)

    def test_permissions(self):
        """Test that the new permission works"""
        data = {
            "product": self.product.id,
            "topic": self.topic.id,
            "locale": self.question.locale,
        }

        u = UserFactory()
        response = self._request(u, data=data)
        self.assertEqual(403, response.status_code)

        response = self._request(data=data)
        self.assertEqual(302, response.status_code)

    def test_missing_data(self):
        """Test for missing data"""
        data = {"product": self.product.id, "locale": self.question.locale}
        response = self._request(data=data)
        self.assertEqual(400, response.status_code)

        data = {"topic": self.topic.id, "locale": self.question.locale}
        response = self._request(data=data)
        self.assertEqual(400, response.status_code)

        data = {"product": self.product.id, "topic": self.topic.id}
        response = self._request(data=data)
        self.assertEqual(400, response.status_code)

    def test_bad_data(self):
        """Test for bad data"""
        data = {
            "product": ProductFactory().id,
            "topic": TopicFactory().id,
            "locale": self.question.locale,
        }
        response = self._request(data=data)
        self.assertEqual(400, response.status_code)

        data = {"product": self.product.id, "topic": self.topic.id, "locale": "de"}
        response = self._request(data=data)
        self.assertEqual(400, response.status_code)

    def test_change_topic(self):
        """Test changing the topic"""
        t_new = TopicFactory(products=[self.product])

        data = {
            "product": self.product.id,
            "topic": t_new.id,
            "locale": self.question.locale,
        }

        assert t_new.id != self.topic.id

        response = self._request(data=data)
        self.assertEqual(302, response.status_code)

        q = Question.objects.get(id=self.question.id)

        self.assertEqual(t_new.id, q.topic.id)

    def test_change_product(self):
        """Test changing the product"""
        p_new = self.product2
        t_new = TopicFactory(products=[p_new])

        assert self.topic.id != t_new.id
        assert self.product.id != p_new.id

        data = {"product": p_new.id, "topic": t_new.id, "locale": self.question.locale}

        response = self._request(data=data)
        self.assertEqual(302, response.status_code)

        q = Question.objects.get(id=self.question.id)
        self.assertEqual(p_new.id, q.product.id)
        self.assertEqual(t_new.id, q.topic.id)

    def test_change_to_unsupported_product(self):
        """Test changing to an unsupported product"""
        p_new = ProductFactory()
        t_new = TopicFactory(products=[p_new])

        assert self.topic.id != t_new.id
        assert self.product.id != p_new.id

        data = {"product": p_new.id, "topic": t_new.id, "locale": self.question.locale}

        response = self._request(data=data)
        # The new product has no associated ProductSupportConfig.
        self.assertEqual(400, response.status_code)

    def test_change_locale(self):
        locale = "hu"

        assert locale in ProductSupportConfig.objects.locales_list()
        assert locale != self.question.locale

        data = {"product": self.product.id, "topic": self.topic.id, "locale": locale}

        response = self._request(data=data)
        self.assertEqual(302, response.status_code)

        q = Question.objects.get(id=self.question.id)
        self.assertEqual(q.locale, locale)

    def test_change_to_unsupported_locale(self):
        locale = "fr"

        assert locale != self.question.locale

        data = {"product": self.product.id, "topic": self.topic.id, "locale": locale}

        response = self._request(data=data)
        # The French locale is not supported.
        self.assertEqual(400, response.status_code)
