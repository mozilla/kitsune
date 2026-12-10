import json
import random
from datetime import timedelta
from string import ascii_letters
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core import mail
from django.core.cache import cache
from django.http import HttpResponse
from django.test import RequestFactory
from django.test.utils import override_settings
from django.utils import timezone
from pyquery import PyQuery as pq
from waffle.testutils import override_switch

from kitsune.gallery.tests import TemporaryMediaRoots
from kitsune.karma.models import Title
from kitsune.products.models import ProductSupportConfig
from kitsune.products.tests import ProductFactory, ProductSupportConfigFactory, TopicFactory
from kitsune.questions.events import QuestionReplyEvent, QuestionSolvedEvent
from kitsune.questions.models import Answer, Question, QuestionLocale, VoteMetadata
from kitsune.questions.tests import AAQConfigFactory, AnswerFactory, QuestionFactory, tags_eq
from kitsune.questions.views import NO_TAG, UNAPPROVED_TAG, question_details
from kitsune.sumo.templatetags.jinja_helpers import urlparams
from kitsune.sumo.tests import (
    TestCase,
    attrs_eq,
    emailmessage_raise_smtp,
    get,
    post,
    translated_db_strings,
)
from kitsune.sumo.urlresolvers import reverse
from kitsune.tags.models import SumoTag
from kitsune.tags.tests import TagFactory
from kitsune.tidings.models import Watch
from kitsune.upload.models import ImageAttachment
from kitsune.users.tests import ContributorFactory, UserFactory, add_permission


class AnswersTemplateTestCase(TemporaryMediaRoots, TestCase):
    """Test the Answers template."""

    def setUp(self):
        super().setUp()
        self.user = UserFactory()
        self.client.login(username=self.user.username, password="testpass")
        self.question = AnswerFactory().question
        self.answer = self.question.answers.all()[0]

    def test_answer(self):
        """Posting a valid answer inserts it."""
        num_answers = self.question.answers.count()
        content = "lorem ipsum dolor sit amet"
        response = post(
            self.client,
            "questions.reply",
            {"content": content},
            args=[self.question.id],
        )

        self.assertEqual(1, len(response.redirect_chain))
        self.assertEqual(num_answers + 1, self.question.answers.count())

        new_answer = self.question.answers.order_by("-id")[0]
        self.assertEqual(content, new_answer.content)
        # Check canonical url
        doc = pq(response.content)
        self.assertEqual(
            "{}/en-US/questions/{}".format(settings.CANONICAL_URL, self.question.id),
            doc('link[rel="canonical"]')[0].attrib["href"],
        )

    def test_answer_upload(self):
        """Posting answer attaches an existing uploaded image to the answer."""
        f = open("kitsune/upload/tests/media/test.jpg", "rb")
        post(
            self.client,
            "upload.up_image_async",
            {"image": f},
            args=["auth.User", self.user.pk],
        )
        f.close()

        content = "lorem ipsum dolor sit amet"
        response = post(
            self.client,
            "questions.reply",
            {"content": content},
            args=[self.question.id],
        )
        self.assertEqual(200, response.status_code)

        new_answer = self.question.answers.order_by("-id")[0]
        self.assertEqual(1, new_answer.images.count())
        image = new_answer.images.all()[0]
        name = "098f6b.png"
        message = 'File name "{}" does not contain "{}"'.format(image.file.name, name)
        assert name in image.file.name, message
        self.assertEqual(self.user.username, image.creator.username)

        # Clean up
        ImageAttachment.objects.all().delete()

    def test_solve_unsolve(self):
        """Test accepting a solution and undoing."""
        response = get(self.client, "questions.details", args=[self.question.id])
        doc = pq(response.content)
        self.assertEqual(0, len(doc("div.answer--solution")))

        ans = self.question.answers.all()[0]
        # Sign in as asker, solve and verify
        self.client.login(username=self.question.creator.username, password="testpass")
        response = post(self.client, "questions.solve", args=[self.question.id, ans.id])
        self.assertEqual(200, response.status_code)
        doc = pq(response.content)
        self.assertEqual(1, len(doc("div.answer--solution")))
        div = doc("h3.is-solution")[0].getparent().getparent()
        self.assertEqual("answer-{}".format(ans.id), div.attrib["id"])
        q = Question.objects.get(pk=self.question.id)
        self.assertEqual(q.solution, ans)
        self.assertEqual(q.solver, self.question.creator)

        # Try to solve again with different answer. It shouldn't blow up or
        # change the solution.
        AnswerFactory(question=q)
        response = post(self.client, "questions.solve", args=[self.question.id, ans.id])
        self.assertEqual(200, response.status_code)
        q = Question.objects.get(pk=self.question.id)
        self.assertEqual(q.solution, ans)

        # Unsolve and verify
        response = post(self.client, "questions.unsolve", args=[self.question.id, ans.id])
        q = Question.objects.get(pk=self.question.id)
        self.assertEqual(q.solution, None)
        self.assertEqual(q.solver, None)

    def test_only_owner_or_admin_can_solve_unsolve(self):
        """Make sure non-owner/non-admin can't solve/unsolve."""
        # Try as asker
        self.client.login(username=self.question.creator.username, password="testpass")
        response = get(self.client, "questions.details", args=[self.question.id])
        doc = pq(response.content)
        self.assertEqual(1, len(doc('button[name="solution"]')))
        self.client.logout()

        # Try as a nobody
        u = UserFactory()
        self.client.login(username=u.username, password="testpass")
        response = get(self.client, "questions.details", args=[self.question.id])
        doc = pq(response.content)
        self.assertEqual(0, len(doc('button[name="solution"]')))

        ans = self.question.answers.all()[0]
        # Try to solve
        response = post(self.client, "questions.solve", args=[self.question.id, ans.id])
        self.assertEqual(403, response.status_code)
        # Try to unsolve
        response = post(self.client, "questions.unsolve", args=[self.question.id, ans.id])
        self.assertEqual(403, response.status_code)

    def test_solve_unsolve_with_perm(self):
        """Test marking solve/unsolve with 'change_solution' permission."""
        u = UserFactory()
        add_permission(u, Question, "change_solution")
        self.client.login(username=u.username, password="testpass")
        ans = self.question.answers.all()[0]
        # Solve and verify
        post(self.client, "questions.solve", args=[self.question.id, ans.id])
        q = Question.objects.get(pk=self.question.id)
        self.assertEqual(q.solution, ans)
        self.assertEqual(q.solver, u)
        # Unsolve and verify
        post(self.client, "questions.unsolve", args=[self.question.id, ans.id])
        q = Question.objects.get(pk=self.question.id)
        self.assertEqual(q.solution, None)
        self.assertEqual(q.solver, None)

    def test_needs_info_checkbox(self):
        """Test that needs info checkbox is correctly shown"""
        response = get(self.client, "questions.details", args=[self.question.id])
        doc = pq(response.content)
        self.assertEqual(1, len(doc('input[name="needsinfo"]')))

        self.question.set_needs_info()

        response = get(self.client, "questions.details", args=[self.question.id])
        doc = pq(response.content)
        self.assertEqual(1, len(doc('input[name="clear_needsinfo"]')))

    def test_question_vote_GET(self):
        """Attempting to vote with HTTP GET returns a 405."""
        response = get(self.client, "questions.vote", args=[self.question.id])
        self.assertEqual(405, response.status_code)

    def common_vote(self, me_too_count=1):
        """Helper method for question vote tests."""
        # Check that there are no votes and vote form renders
        response = get(self.client, "questions.details", args=[self.question.id])
        doc = pq(response.content)
        assert "0" in doc(".thread-detail--engagement-chip--votes").text()
        self.assertEqual(me_too_count, len(doc("div.me-too form")))

        # Vote
        ua = "Mozilla/5.0 (DjangoTestClient)"
        self.client.post(
            reverse("questions.vote", args=[self.question.id]), {}, HTTP_USER_AGENT=ua
        )

        # Check that there is 1 vote and vote form doesn't render
        response = get(self.client, "questions.details", args=[self.question.id])
        doc = pq(response.content)
        assert "1" in doc(".thread-detail--engagement-chip--votes").text()
        self.assertEqual(0, len(doc("div.me-too form")))
        # Verify user agent
        vote_meta = VoteMetadata.objects.all()[0]
        self.assertEqual("ua", vote_meta.key)
        self.assertEqual(ua, vote_meta.value)

        # Voting again (same user) should not increment vote count
        post(self.client, "questions.vote", args=[self.question.id])
        response = get(self.client, "questions.details", args=[self.question.id])
        doc = pq(response.content)
        assert "1" in doc(".thread-detail--engagement-chip--votes").text()

    def test_question_authenticated_vote(self):
        """Authenticated user vote."""
        # Common vote test
        self.common_vote()

    def common_answer_vote(self):
        """Helper method for answer vote tests."""
        helpful_button_sel = '#answer-{} button[name="helpful"]'.format(self.answer.id)
        helpful_vote_sel = helpful_button_sel + " .answer-vote--count"
        unhelpful_button_sel = '#answer-{} button[name="not-helpful"]'.format(self.answer.id)
        unhelpful_vote_sel = unhelpful_button_sel + " .answer-vote--count"

        # Check that the vote buttons render and there are no votes
        response = get(self.client, "questions.details", args=[self.question.id])
        doc = pq(response.content)
        self.assertEqual(1, len(doc(helpful_button_sel)))
        self.assertEqual("0", doc(helpful_vote_sel).text())
        self.assertEqual(1, len(doc(unhelpful_button_sel)))
        self.assertEqual("0", doc(unhelpful_vote_sel).text())

        # Vote
        ua = "Mozilla/5.0 (DjangoTestClient)"
        self.client.post(
            reverse("questions.answer_vote", args=[self.question.id, self.answer.id]),
            {"helpful": "y"},
            HTTP_USER_AGENT=ua,
        )

        # Check that the vote buttons are disabled and there is 1 helpful vote
        response = get(self.client, "questions.details", args=[self.question.id])
        doc = pq(response.content)
        helpful_button = doc(helpful_button_sel)
        self.assertEqual(1, len(helpful_button))
        self.assertTrue(helpful_button.is_("[disabled]"))
        unhelpful_button = doc(unhelpful_button_sel)
        self.assertEqual(1, len(unhelpful_button))
        self.assertTrue(unhelpful_button.is_("[disabled]"))
        self.assertEqual("1", doc(helpful_vote_sel).text())
        self.assertEqual("0", doc(unhelpful_vote_sel).text())

        # Verify user agent
        vote_meta = VoteMetadata.objects.all()[0]
        self.assertEqual("ua", vote_meta.key)
        self.assertEqual(ua, vote_meta.value)

    def test_answer_authenticated_vote(self):
        """Authenticated user answer vote."""
        # log in as new user (didn't ask or answer question)
        self.client.logout()
        u = UserFactory()
        self.client.login(username=u.username, password="testpass")

        # Common vote test
        self.common_answer_vote()

    def test_answer_anonymous_vote(self):
        """Anonymous users cannot vote on answers and voting UI is hidden."""
        # Log out
        self.client.logout()

        # Check that voting form does not render for anonymous users
        response = get(self.client, "questions.details", args=[self.question.id])
        doc = pq(response.content)
        self.assertEqual(0, len(doc('form.helpful button[name="helpful"]')))

        # Attempting to vote should redirect to login
        response = self.client.post(
            reverse("questions.answer_vote", args=[self.question.id, self.answer.id]),
            {"helpful": "y"},
        )
        self.assertEqual(302, response.status_code)
        self.assertIn(settings.LOGIN_URL, response.url)

    def test_can_vote_on_asker_reply(self):
        """An answer posted by the asker can be voted on by authenticated users."""
        # Log in as a different user
        u = UserFactory()
        self.client.login(username=u.username, password="testpass")
        # Post a new answer by the asker => two votable answers
        q = self.question
        Answer.objects.create(question=q, creator=q.creator, content="test")
        response = get(self.client, "questions.details", args=[q.id])
        doc = pq(response.content)
        self.assertEqual(2, len(doc('form.helpful button[name="helpful"]')))

    def test_asker_can_vote(self):
        """The asker can vote Not/Helpful."""
        self.client.login(username=self.question.creator.username, password="testpass")
        self.common_answer_vote()

    def test_can_solve_with_answer_by_asker(self):
        """An answer posted by the asker can be the solution."""
        self.client.login(username=self.question.creator.username, password="testpass")
        # Post a new answer by the asker => two solvable answers
        q = self.question
        Answer.objects.create(question=q, creator=q.creator, content="test")
        response = get(self.client, "questions.details", args=[q.id])
        doc = pq(response.content)
        self.assertEqual(2, len(doc('form.solution button[name="solution"]')))

    def test_delete_question_without_permissions(self):
        """Deleting a question without permissions is a 403."""
        u = UserFactory()
        self.client.login(username=u.username, password="testpass")
        response = get(self.client, "questions.delete", args=[self.question.id])
        self.assertEqual(403, response.status_code)
        response = post(self.client, "questions.delete", args=[self.question.id])
        self.assertEqual(403, response.status_code)

    def test_delete_question_logged_out(self):
        """Deleting a question while logged out redirects to login."""
        self.client.logout()
        response = get(self.client, "questions.delete", args=[self.question.id])
        redirect = response.redirect_chain[0]
        self.assertEqual(302, redirect[1])
        self.assertEqual(
            "/{}{}?next=/en-US/questions/{}/delete".format(
                settings.LANGUAGE_CODE, settings.LOGIN_URL, self.question.id
            ),
            redirect[0],
        )

        response = post(self.client, "questions.delete", args=[self.question.id])
        redirect = response.redirect_chain[0]
        self.assertEqual(302, redirect[1])
        self.assertEqual(
            "/{}{}?next=/en-US/questions/{}/delete".format(
                settings.LANGUAGE_CODE, settings.LOGIN_URL, self.question.id
            ),
            redirect[0],
        )

    def test_delete_question_with_permissions(self):
        """Deleting a question with permissions."""
        u = UserFactory()
        add_permission(u, Question, "delete_question")
        self.client.login(username=u.username, password="testpass")
        response = get(self.client, "questions.delete", args=[self.question.id])
        self.assertEqual(200, response.status_code)

        response = post(self.client, "questions.delete", args=[self.question.id])
        self.assertEqual(0, Question.objects.filter(pk=self.question.id).count())

    def test_delete_answer_without_permissions(self):
        """Deleting an answer without permissions sends 403."""
        u = UserFactory()
        self.client.login(username=u.username, password="testpass")
        ans = self.question.last_answer
        response = get(self.client, "questions.delete_answer", args=[self.question.id, ans.id])
        self.assertEqual(403, response.status_code)

        response = post(self.client, "questions.delete_answer", args=[self.question.id, ans.id])
        self.assertEqual(403, response.status_code)

    def test_delete_answer_logged_out(self):
        """Deleting an answer while logged out redirects to login."""
        self.client.logout()
        q = self.question
        ans = q.last_answer
        response = get(self.client, "questions.delete_answer", args=[self.question.id, ans.id])
        redirect = response.redirect_chain[0]
        self.assertEqual(302, redirect[1])
        self.assertEqual(
            "/{}{}?next=/en-US/questions/{}/delete/{}".format(
                settings.LANGUAGE_CODE, settings.LOGIN_URL, q.id, ans.id
            ),
            redirect[0],
        )

        response = post(self.client, "questions.delete_answer", args=[self.question.id, ans.id])
        redirect = response.redirect_chain[0]
        self.assertEqual(302, redirect[1])
        self.assertEqual(
            "/{}{}?next=/en-US/questions/{}/delete/{}".format(
                settings.LANGUAGE_CODE, settings.LOGIN_URL, q.id, ans.id
            ),
            redirect[0],
        )

    def test_delete_answer_with_permissions(self):
        """Deleting an answer with permissions."""
        ans = self.question.last_answer
        u = UserFactory()
        add_permission(u, Answer, "delete_answer")
        self.client.login(username=u.username, password="testpass")
        response = get(self.client, "questions.delete_answer", args=[self.question.id, ans.id])
        self.assertEqual(200, response.status_code)

        response = post(self.client, "questions.delete_answer", args=[self.question.id, ans.id])
        self.assertEqual(0, Answer.objects.filter(pk=self.question.id).count())

    def test_edit_answer_without_permission(self):
        """Editing an answer without permissions returns a 403.

        The edit link shouldn't show up on the Answers page."""
        response = get(self.client, "questions.details", args=[self.question.id])
        doc = pq(response.content)
        self.assertEqual(0, len(doc("ol.answers li.edit")))

        answer = self.question.last_answer
        response = get(self.client, "questions.edit_answer", args=[self.question.id, answer.id])
        self.assertEqual(403, response.status_code)

        content = "New content for answer"
        response = post(
            self.client,
            "questions.edit_answer",
            {"content": content},
            args=[self.question.id, answer.id],
        )
        self.assertEqual(403, response.status_code)

    def test_edit_answer_with_permissions(self):
        """Editing an answer with permissions.

        The edit link should show up on the Answers page."""
        u = UserFactory()
        add_permission(u, Answer, "change_answer")
        self.client.login(username=u.username, password="testpass")

        response = get(self.client, "questions.details", args=[self.question.id])
        doc = pq(response.content)
        self.assertEqual(1, len(doc("li.edit")))

        answer = self.question.last_answer
        response = get(self.client, "questions.edit_answer", args=[self.question.id, answer.id])
        self.assertEqual(200, response.status_code)

        content = "New content for answer"
        response = post(
            self.client,
            "questions.edit_answer",
            {"content": content},
            args=[self.question.id, answer.id],
        )
        self.assertEqual(content, Answer.objects.get(pk=answer.id).content)

    def test_answer_creator_can_edit(self):
        """The creator of an answer can edit his/her answer."""
        u = UserFactory()
        self.client.login(username=u.username, password="testpass")

        # Initially there should be no edit links
        response = get(self.client, "questions.details", args=[self.question.id])
        doc = pq(response.content)
        self.assertEqual(0, len(doc("ul.mzp-c-menu-list-list li.edit")))

        # Add an answer and verify the edit link shows up
        content = "lorem ipsum dolor sit amet"
        response = post(
            self.client,
            "questions.reply",
            {"content": content},
            args=[self.question.id],
        )
        doc = pq(response.content)
        self.assertEqual(1, len(doc("li.edit")))
        new_answer = self.question.answers.order_by("-id")[0]
        self.assertEqual(1, len(doc("#answer-{} li.edit".format(new_answer.id))))

        # Make sure it can be edited
        content = "New content for answer"
        response = post(
            self.client,
            "questions.edit_answer",
            {"content": content},
            args=[self.question.id, new_answer.id],
        )
        self.assertEqual(200, response.status_code)

        # Now lock it and make sure it can't be edited
        self.question.is_locked = True
        self.question.save()
        response = post(
            self.client,
            "questions.edit_answer",
            {"content": content},
            args=[self.question.id, new_answer.id],
        )
        self.assertEqual(403, response.status_code)

    def test_lock_question_without_permissions(self):
        """Trying to lock a question without permission is a 403."""
        u = UserFactory()
        self.client.login(username=u.username, password="testpass")
        q = self.question
        response = post(self.client, "questions.lock", args=[q.id])
        self.assertEqual(403, response.status_code)

    def test_lock_question_logged_out(self):
        """Trying to lock a question while logged out redirects to login."""
        self.client.logout()
        q = self.question
        response = post(self.client, "questions.lock", args=[q.id])
        redirect = response.redirect_chain[0]
        self.assertEqual(302, redirect[1])
        self.assertEqual(
            "/{}{}?next=/en-US/questions/{}/lock".format(
                settings.LANGUAGE_CODE, settings.LOGIN_URL, q.id
            ),
            redirect[0],
        )

    def test_lock_question_with_permissions_GET(self):
        """Trying to lock a question via HTTP GET."""
        u = UserFactory()
        add_permission(u, Question, "lock_question")
        self.client.login(username=u.username, password="testpass")
        response = get(self.client, "questions.lock", args=[self.question.id])
        self.assertEqual(405, response.status_code)

    def test_lock_question_with_permissions_POST(self):
        """Locking questions with permissions via HTTP POST."""
        u = UserFactory()
        add_permission(u, Question, "lock_question")
        self.client.login(username=u.username, password="testpass")
        q = self.question
        response = post(self.client, "questions.lock", args=[q.id])
        self.assertEqual(200, response.status_code)
        self.assertEqual(True, Question.objects.get(pk=q.pk).is_locked)
        assert b"This thread was closed." in response.content

        # now unlock it
        response = post(self.client, "questions.lock", args=[q.id])
        self.assertEqual(200, response.status_code)
        self.assertEqual(False, Question.objects.get(pk=q.pk).is_locked)

    def test_reply_to_locked_question(self):
        """Locked questions can't be answered."""
        u = UserFactory()
        self.client.login(username=u.username, password="testpass")

        # Without add_answer permission, we should 403.
        q = self.question
        q.is_locked = True
        q.save()
        response = post(self.client, "questions.reply", {"content": "just testing"}, args=[q.id])
        self.assertEqual(403, response.status_code)

        # With add_answer permission, it should work.
        add_permission(u, Answer, "add_answer")
        response = post(self.client, "questions.reply", {"content": "just testing"}, args=[q.id])
        self.assertEqual(200, response.status_code)

    def test_edit_answer_locked_question(self):
        """Verify edit answer of a locked question only with permissions."""
        self.question.is_locked = True
        self.question.save()

        # The answer creator can't edit if question is locked
        u = self.question.last_answer.creator
        self.client.login(username=u.username, password="testpass")

        response = get(self.client, "questions.details", args=[self.question.id])
        doc = pq(response.content)
        self.assertEqual(0, len(doc("li.edit")))

        answer = self.question.last_answer
        response = get(self.client, "questions.edit_answer", args=[self.question.id, answer.id])
        self.assertEqual(403, response.status_code)

        # A user with edit_answer permission can edit.
        u = UserFactory()
        self.client.login(username=u.username, password="testpass")
        add_permission(u, Answer, "change_answer")

        response = get(self.client, "questions.details", args=[self.question.id])
        doc = pq(response.content)
        self.assertEqual(1, len(doc("li.edit")))

        answer = self.question.last_answer
        response = get(self.client, "questions.edit_answer", args=[self.question.id, answer.id])
        self.assertEqual(200, response.status_code)

        content = "New content for answer"
        response = post(
            self.client,
            "questions.edit_answer",
            {"content": content},
            args=[self.question.id, answer.id],
        )
        self.assertEqual(content, Answer.objects.get(pk=answer.id).content)

    def test_vote_locked_question_403(self):
        """Locked questions can't be voted on."""
        u = UserFactory()
        self.client.login(username=u.username, password="testpass")

        q = self.question
        q.is_locked = True
        q.save()
        response = post(self.client, "questions.vote", args=[q.id])
        self.assertEqual(403, response.status_code)

    def test_vote_answer_to_locked_question_403(self):
        """Answers to locked questions can't be voted on."""
        u = UserFactory()
        self.client.login(username=u.username, password="testpass")

        q = self.question
        q.is_locked = True
        q.save()
        response = post(
            self.client,
            "questions.answer_vote",
            {"helpful": "y"},
            args=[q.id, self.answer.id],
        )
        self.assertEqual(403, response.status_code)

    def test_watch_GET_405(self):
        """Watch replies with HTTP GET results in 405."""
        u = UserFactory()
        self.client.login(username=u.username, password="testpass")
        response = get(self.client, "questions.watch", args=[self.question.id])
        self.assertEqual(405, response.status_code)

    def test_unwatch_GET_405(self):
        """Unwatch replies with HTTP GET results in 405."""
        u = UserFactory()
        self.client.login(username=u.username, password="testpass")
        response = get(self.client, "questions.unwatch", args=[self.question.id])
        self.assertEqual(405, response.status_code)

    def test_watch_replies(self):
        """Watch a question for replies."""
        self.client.logout()

        # Delete existing watches
        Watch.objects.all().delete()

        post(
            self.client,
            "questions.watch",
            {"email": "some@bo.dy", "event_type": "reply"},
            args=[self.question.id],
        )
        assert QuestionReplyEvent.is_notifying("some@bo.dy", self.question), (
            "Watch was not created"
        )

        attrs_eq(
            mail.outbox[0],
            to=["some@bo.dy"],
            subject="Please confirm your email address",
        )
        assert "questions/confirm/" in mail.outbox[0].body
        assert "New answers" in mail.outbox[0].body

        # Now activate the watch.
        w = Watch.objects.get()
        get(self.client, "questions.activate_watch", args=[w.id, w.secret])
        assert Watch.objects.get(id=w.id).is_active

    @mock.patch.object(mail.EmailMessage, "send")
    def test_watch_replies_smtp_error(self, emailmessage_send):
        """Watch a question for replies and fail to send email."""
        emailmessage_send.side_effect = emailmessage_raise_smtp
        self.client.logout()

        r = post(
            self.client,
            "questions.watch",
            {"email": "some@bo.dy", "event_type": "reply"},
            args=[self.question.id],
        )
        assert not QuestionReplyEvent.is_notifying("some@bo.dy", self.question), (
            "Watch was created"
        )
        self.assertContains(r, "Could not send a message to that email")

    def test_watch_replies_wrong_secret(self):
        """Watch a question for replies."""
        # This also covers test_watch_solution_wrong_secret.
        self.client.logout()

        # Delete existing watches
        Watch.objects.all().delete()

        post(
            self.client,
            "questions.watch",
            {"email": "some@bo.dy", "event_type": "reply"},
            args=[self.question.id],
        )

        # Now activate the watch.
        w = Watch.objects.get()
        r = get(self.client, "questions.activate_watch", args=[w.id, "fail"])
        self.assertEqual(200, r.status_code)
        assert not Watch.objects.get(id=w.id).is_active

    def test_watch_replies_logged_in(self):
        """Watch a question for replies (logged in)."""
        u = UserFactory()
        self.client.login(username=u.username, password="testpass")
        u = User.objects.get(username=u.username)
        post(
            self.client,
            "questions.watch",
            {"event_type": "reply"},
            args=[self.question.id],
        )
        assert QuestionReplyEvent.is_notifying(u, self.question), "Watch was not created"
        return u

    def test_watch_solution(self):
        """Watch a question for solution."""
        self.client.logout()

        # Delete existing watches
        Watch.objects.all().delete()

        post(
            self.client,
            "questions.watch",
            {"email": "some@bo.dy", "event_type": "solution"},
            args=[self.question.id],
        )
        assert QuestionSolvedEvent.is_notifying("some@bo.dy", self.question), (
            "Watch was not created"
        )

        attrs_eq(
            mail.outbox[0],
            to=["some@bo.dy"],
            subject="Please confirm your email address",
        )
        assert "questions/confirm/" in mail.outbox[0].body
        assert "Solution found" in mail.outbox[0].body

        # Now activate the watch.
        w = Watch.objects.get()
        get(self.client, "questions.activate_watch", args=[w.id, w.secret])
        assert Watch.objects.get().is_active

    def test_unwatch(self):
        """Unwatch a question."""
        # First watch question.
        u = self.test_watch_replies_logged_in()
        # Then unwatch it.
        self.client.login(username=u.username, password="testpass")
        post(self.client, "questions.unwatch", args=[self.question.id])
        assert not QuestionReplyEvent.is_notifying(u, self.question), "Watch was not destroyed"

    def test_watch_solution_and_replies(self):
        """User subscribes to solution and replies: page doesn't break"""
        u = UserFactory()
        self.client.login(username=u.username, password="testpass")
        QuestionReplyEvent.notify(u, self.question)
        QuestionSolvedEvent.notify(u, self.question)
        response = get(self.client, "questions.details", args=[self.question.id])
        self.assertEqual(200, response.status_code)

    def test_preview_answer(self):
        """Preview an answer."""
        num_answers = self.question.answers.count()
        content = "Awesome answer."
        response = post(
            self.client,
            "questions.reply",
            {"content": content, "preview": "any string"},
            args=[self.question.id],
        )
        self.assertEqual(200, response.status_code)
        doc = pq(response.content)
        self.assertEqual(content, doc("#answer-preview div.content").text())
        self.assertEqual(num_answers, self.question.answers.count())

    def test_preview_answer_as_admin(self):
        """Preview an answer as admin and verify response is 200."""
        u = UserFactory(is_staff=True, is_superuser=True)
        self.client.login(username=u.username, password="testpass")
        content = "Awesome answer."
        response = post(
            self.client,
            "questions.reply",
            {"content": content, "preview": "any string"},
            args=[self.question.id],
        )
        self.assertEqual(200, response.status_code)

    def test_links_nofollow(self):
        """Links posted in questions and answers should have rel=nofollow."""
        cache.clear()  # Prevent stale locmem cache from other tests contaminating results
        q = self.question
        q.content = "lorem http://ipsum.com"
        q.save()
        a = self.answer
        a.content = "testing http://example.com"
        a.save()
        response = get(self.client, "questions.details", args=[self.question.id])
        doc = pq(response.content)
        self.assertEqual("nofollow", doc(".question .content a")[0].attrib["rel"])
        self.assertEqual("nofollow", doc(f"#answer-{a.id} .content a")[0].attrib["rel"])

    def test_robots_noindex_unsolved(self):
        """Verify noindex on unsolved questions."""
        q = QuestionFactory()

        # A brand new questions should be noindexed...
        response = get(self.client, "questions.details", args=[q.id])
        self.assertEqual(200, response.status_code)
        doc = pq(response.content)
        self.assertEqual(1, len(doc("meta[name=robots]")))

        # If it has one answer, it should still be noindexed...
        a = AnswerFactory(question=q)
        response = get(self.client, "questions.details", args=[q.id])
        self.assertEqual(200, response.status_code)
        doc = pq(response.content)
        self.assertEqual(1, len(doc("meta[name=robots]")))

        # If the answer is the solution, then it shouldn't be noindexed
        # anymore.
        q.solution = a
        q.save()
        response = get(self.client, "questions.details", args=[q.id])
        self.assertEqual(200, response.status_code)
        doc = pq(response.content)
        self.assertEqual(0, len(doc("meta[name=robots]")))


class PinnedSolutionTestCase(TestCase):
    """Tests for the pinned_solution context variable in question_details.

    Uses mock.patch on render() to capture the context dict directly, since
    Django's test client does not expose view context for Jinja2-backed views.
    """

    def setUp(self):
        super().setUp()
        self.user = UserFactory()

    def _get_pinned_solution(self, question):
        """Call the question_details view directly and return pinned_solution from context."""
        request = RequestFactory().get(
            reverse("questions.details", args=[question.id])
        )
        request.user = self.user
        request.LANGUAGE_CODE = "en-US"
        request.session = {}

        captured = {}

        def fake_render(req, template, context, **kwargs):
            captured["pinned_solution"] = context.get("pinned_solution")
            return HttpResponse("")

        with mock.patch("kitsune.questions.views.render", fake_render):
            question_details(request, question.id)

        return captured.get("pinned_solution")

    def test_no_solution(self):
        """Question with no chosen solution → pinned_solution is None."""
        q = QuestionFactory()
        AnswerFactory(question=q, created=timezone.now() - timedelta(days=3))
        AnswerFactory(question=q, created=timezone.now() - timedelta(days=2))
        AnswerFactory(question=q, created=timezone.now() - timedelta(days=1))
        self.assertIsNone(self._get_pinned_solution(q))

    def test_solution_at_position_1(self):
        """Solution is the oldest answer (position #1) → pinned_solution is None."""
        q = QuestionFactory()
        solution = AnswerFactory(question=q, created=timezone.now() - timedelta(days=3))
        AnswerFactory(question=q, created=timezone.now() - timedelta(days=2))
        AnswerFactory(question=q, created=timezone.now() - timedelta(days=1))
        q.solution = solution
        q.save()
        self.assertIsNone(self._get_pinned_solution(q))

    def test_solution_at_position_2(self):
        """Solution is at chronological position #2 → pinned_solution is None."""
        q = QuestionFactory()
        AnswerFactory(question=q, created=timezone.now() - timedelta(days=3))
        solution = AnswerFactory(question=q, created=timezone.now() - timedelta(days=2))
        AnswerFactory(question=q, created=timezone.now() - timedelta(days=1))
        q.solution = solution
        q.save()
        self.assertIsNone(self._get_pinned_solution(q))

    def test_solution_at_position_3(self):
        """Solution is at chronological position #3 → pinned_solution equals the solution."""
        q = QuestionFactory()
        AnswerFactory(question=q, created=timezone.now() - timedelta(days=3))
        AnswerFactory(question=q, created=timezone.now() - timedelta(days=2))
        solution = AnswerFactory(question=q, created=timezone.now() - timedelta(days=1))
        q.solution = solution
        q.save()
        self.assertEqual(self._get_pinned_solution(q), solution)

    def test_spam_answers_excluded_from_position_count(self):
        """Spam answers before the solution are excluded from the pin position count.

        1 non-spam older answer + 1 spam older answer + solution = older_count of 1,
        so the solution should NOT be pinned even though total older answers == 2.
        """
        q = QuestionFactory()
        AnswerFactory(question=q, created=timezone.now() - timedelta(days=3))
        AnswerFactory(question=q, created=timezone.now() - timedelta(days=2), is_spam=True)
        solution = AnswerFactory(question=q, created=timezone.now() - timedelta(days=1))
        q.solution = solution
        q.save()
        self.assertIsNone(self._get_pinned_solution(q))


class PinnedSolutionRenderTestCase(TestCase):
    """Tests verifying the pinned-copy HTML rendered by question_details."""

    def setUp(self):
        super().setUp()
        self.user = UserFactory()
        self.client.login(username=self.user.username, password="testpass")

    def _build_question_with_answers(self, solution_position):
        """Return (question, solution) with 3 answers; solution at the given 1-based position."""
        q = QuestionFactory()
        answers = [
            AnswerFactory(question=q, created=timezone.now() - timedelta(days=3 - i))
            for i in range(3)
        ]
        solution = answers[solution_position - 1]
        q.solution = solution
        q.save()
        return q, solution

    def test_pin_renders_when_solution_at_position_3(self):
        """Solution at position #3 → pinned copy at top plus chronological copy; no duplicate id."""
        q, solution = self._build_question_with_answers(solution_position=3)
        response = get(self.client, "questions.details", args=[q.id])
        self.assertEqual(200, response.status_code)
        doc = pq(response.content)

        # Two copies of the solution's "Chosen Solution" badge.
        self.assertEqual(2, len(doc("h3.is-solution")))

        # Exactly one "Pinned to top" hint.
        self.assertEqual(1, len(doc(".answer-pinned-hint")))

        # The chronological copy keeps its id; the pinned copy must not duplicate it.
        self.assertEqual(1, len(doc(f'#answer-{solution.id}')))

        # The pinned copy must appear before the chronological copy in the document.
        hint_pos = response.content.index(b"answer-pinned-hint")
        chron_id_pos = response.content.index(f'id="answer-{solution.id}"'.encode())
        self.assertLess(hint_pos, chron_id_pos, "Pinned copy must appear before chronological copy")

    def test_no_pin_when_solution_at_position_1(self):
        """Solution at position #1 → no pinned copy, id present on the single chronological copy."""
        q, solution = self._build_question_with_answers(solution_position=1)
        response = get(self.client, "questions.details", args=[q.id])
        self.assertEqual(200, response.status_code)
        doc = pq(response.content)

        # Only one "Chosen Solution" badge.
        self.assertEqual(1, len(doc("h3.is-solution")))

        # No "Pinned to top" hint.
        self.assertEqual(0, len(doc(".answer-pinned-hint")))

        # The single copy keeps its id.
        self.assertEqual(1, len(doc(f'#answer-{solution.id}')))

    def test_pinned_copy_has_aria_label(self):
        """Pinned copy has aria-label; chronological copy does not."""
        q, solution = self._build_question_with_answers(solution_position=3)
        response = get(self.client, "questions.details", args=[q.id])
        self.assertEqual(200, response.status_code)
        doc = pq(response.content)

        pinned_wrapper = doc(f".answer:not(#answer-{solution.id})")
        self.assertEqual(
            "Pinned chosen solution",
            pinned_wrapper.attr("aria-label"),
        )

        chron_wrapper = doc(f"#answer-{solution.id}")
        self.assertIsNone(chron_wrapper.attr("aria-label"))

    def test_pin_renders_on_page_2(self):
        """Pinned copy appears on every page, not just page 1.

        Creates enough answers to push the solution onto page 2, then checks
        that the pinned hint is still rendered when navigating to ?page=2.
        """
        q = QuestionFactory()
        # Create 21 answers so the solution lands on page 2 (page size is 20).
        answers = [
            AnswerFactory(question=q, created=timezone.now() - timedelta(days=25 - i))
            for i in range(21)
        ]
        # The third oldest answer is the solution (position #3), satisfying the T2 pin rule.
        solution = answers[2]
        q.solution = solution
        q.save()

        url = reverse("questions.details", args=[q.id]) + "?page=2"
        response = self.client.get(url)
        self.assertEqual(200, response.status_code)
        doc = pq(response.content)
        self.assertEqual(1, len(doc(".answer-pinned-hint")))


class TaggingViewTestsAsTagger(TestCase):
    """Tests for views that add and remove tags, logged in as someone who can
    add and remove but not create tags

    Also hits the tag-related parts of the answer template.

    """

    def setUp(self):
        super().setUp()

        u = UserFactory()
        add_permission(u, Question, "tag_question")
        self.client.login(username=u.username, password="testpass")

        self.question = QuestionFactory()

    # add_tag view:

    def test_add_tag_get_method(self):
        """Assert GETting the add_tag view redirects to the answers page."""
        response = self.client.get(_add_tag_url(self.question.id))
        url = reverse(
            "questions.details",
            kwargs={"question_id": self.question.id},
        )
        self.assertRedirects(response, url)

    def test_add_nonexistent_tag(self):
        """Assert adding a nonexistent tag sychronously shows an error."""
        response = self.client.post(
            _add_tag_url(self.question.id), data={"tag-name": "nonexistent tag"}
        )
        self.assertContains(response, UNAPPROVED_TAG)

    def test_add_existent_tag(self):
        """Test adding a tag, case insensitivity, and space stripping."""
        TagFactory(name="PURplepurplepurple", slug="purplepurplepurple")
        response = self.client.post(
            _add_tag_url(self.question.id),
            data={"tag-name": " PURplepurplepurple "},
            follow=True,
        )
        self.assertContains(response, "purplepurplepurple")

    def test_add_no_tag(self):
        """Make sure adding a blank tag shows an error message."""
        response = self.client.post(_add_tag_url(self.question.id), data={"tag-name": ""})
        self.assertContains(response, NO_TAG)

    # add_tag_async view:

    def test_add_async_nonexistent_tag(self):
        """Assert adding an nonexistent tag yields an AJAX error."""
        response = self.client.post(
            _add_async_tag_url(self.question.id),
            data={"tag-name": "nonexistent tag"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertContains(response, UNAPPROVED_TAG, status_code=400)

    def test_add_async_existent_tag(self):
        """Assert adding an unapplied tag."""
        TagFactory(name="purplepurplepurple", slug="purplepurplepurple")
        response = self.client.post(
            _add_async_tag_url(self.question.id),
            data={"tag-name": " PURplepurplepurple "},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertContains(response, "canonicalName")
        tags = Question.objects.get(id=self.question.id).tags.all()

        # Test the backend since we don't have a newly rendered page to
        # rely on.
        self.assertEqual([t.name for t in tags], ["purplepurplepurple"])

    def test_add_async_no_tag(self):
        """Assert adding an empty tag asynchronously yields an AJAX error."""
        response = self.client.post(
            _add_async_tag_url(self.question.id),
            data={"tag-name": ""},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertContains(response, NO_TAG, status_code=400)

    # remove_tag view:

    def test_remove_applied_tag(self):
        """Assert removing an applied tag succeeds."""
        self.question.tags.add("green")
        self.question.tags.add("colorless")
        response = self.client.post(
            _remove_tag_url(self.question.id), data={"remove-tag-colorless": "dummy"}
        )
        self._assert_redirects_to_question(response, self.question.id)
        tags = Question.objects.get(pk=self.question.id).tags.all()
        self.assertEqual([t.name for t in tags], ["green"])

    def test_remove_unapplied_tag(self):
        """Test removing an unapplied tag fails silently."""
        response = self.client.post(
            _remove_tag_url(self.question.id), data={"remove-tag-lemon": "dummy"}
        )
        self._assert_redirects_to_question(response, self.question.id)

    def test_remove_no_tag(self):
        """Make sure removing with no params provided redirects harmlessly."""
        response = self.client.post(_remove_tag_url(self.question.id), data={})
        self._assert_redirects_to_question(response, self.question.id)

    def _assert_redirects_to_question(self, response, question_id):
        url = reverse("questions.details", kwargs={"question_id": question_id})
        self.assertRedirects(response, url)

    # remove_tag_async view:

    def test_remove_async_applied_tag(self):
        """Assert taking a tag off a question works."""
        self.question.tags.add("green")
        self.question.tags.add("colorless")
        response = self.client.post(
            _remove_async_tag_url(self.question.id),
            data={"name": "colorless"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        tags = Question.objects.get(pk=self.question.id).tags.all()
        self.assertEqual([t.name for t in tags], ["green"])

    def test_remove_async_unapplied_tag(self):
        """Assert trying to remove a tag that isn't there succeeds."""
        response = self.client.post(
            _remove_async_tag_url(self.question.id),
            data={"name": "lemon"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)

    def test_remove_async_no_tag(self):
        """Assert calling the remove handler with no param fails."""
        response = self.client.post(
            _remove_async_tag_url(self.question.id),
            data={},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertContains(response, NO_TAG, status_code=400)


class TaggingViewTestsAsAdmin(TestCase):
    """Tests for views that create new tags, logged in as someone who can"""

    def setUp(self):
        super().setUp()

        u = UserFactory()
        add_permission(u, Question, "tag_question")
        add_permission(u, SumoTag, "add_tag")
        self.client.login(username=u.username, password="testpass")

        self.question = QuestionFactory()
        TagFactory(name="red", slug="red")

    def test_add_async_new_tag_permission_error(self):
        """Assert adding an nonexistent tag returns a permission error."""
        response = self.client.post(
            _add_async_tag_url(self.question.id),
            data={"tag-name": "nonexistent tag"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 400)

    def test_add_new_case_insensitive(self):
        """Adding a tag differing only in case from existing ones shouldn't
        create a new tag."""
        self.client.post(
            _add_async_tag_url(self.question.id),
            data={"tag-name": "RED"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        tags_eq(Question.objects.get(id=self.question.id), ["red"])

    def test_add_new_canonicalizes(self):
        """Adding a new tag as an admin should still canonicalize case."""
        response = self.client.post(
            _add_async_tag_url(self.question.id),
            data={"tag-name": "RED"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(json.loads(response.content)["canonicalName"], "red")


def _add_tag_url(question_id):
    """Return the URL to add_tag for question 1, an untagged question."""
    return reverse("questions.add_tag", kwargs={"question_id": question_id})


def _add_async_tag_url(question_id):
    """Return the URL to add_tag_async for question 1, an untagged question."""
    return reverse("questions.add_tag_async", kwargs={"question_id": question_id})


def _remove_tag_url(question_id):
    """Return  URL to remove_tag for question 2, tagged {colorless, green}."""
    return reverse("questions.remove_tag", kwargs={"question_id": question_id})


def _remove_async_tag_url(question_id):
    """Return URL to remove_tag_async on q. 2, tagged {colorless, green}."""
    return reverse("questions.remove_tag_async", kwargs={"question_id": question_id})


class QuestionsTemplateTestCase(TestCase):
    def test_tagged(self):
        u = UserFactory()
        add_permission(u, Question, "tag_question")
        tagname = "mobile"
        TagFactory(name=tagname, slug=tagname)
        self.client.login(username=u.username, password="testpass")
        tagged = urlparams(reverse("questions.list", args=["all"]), tagged=tagname, show="all")

        # First there should be no questions tagged 'mobile'
        response = self.client.get(tagged)
        doc = pq(response.content)
        self.assertEqual(0, len(doc(".forum--question-item")))

        # Tag a question 'mobile'
        q = QuestionFactory()
        response = post(self.client, "questions.add_tag", {"tag-name": tagname}, args=[q.id])
        self.assertEqual(200, response.status_code)

        # Add an answer
        AnswerFactory(question=q)

        # Now there should be 1 question tagged 'mobile'
        response = self.client.get(tagged)
        doc = pq(response.content)
        self.assertEqual(1, len(doc(".question-entry")))
        self.assertEqual(
            "{}/en-US/questions/all?tagged=mobile&show=all".format(settings.CANONICAL_URL),
            doc('link[rel="canonical"]')[0].attrib["href"],
        )

        # Test a tag that doesn't exist. It shouldnt blow up.
        url = urlparams(
            reverse("questions.list", args=["all"]), tagged="garbage-plate", show="all"
        )
        response = self.client.get(url)
        self.assertEqual(200, response.status_code)

    def test_owner_tab_selected_in_list(self):
        # Test one tab is selected for no show arg specified
        questions_list = urlparams(reverse("questions.list", args=["all"]))
        response = self.client.get(questions_list)
        doc = pq(response.content)
        self.assertEqual(1, len(doc("#owner-tabs .selected")))

        # Test one tab is selected for all show args
        show_args = ["needs-attention", "responded", "done", "all"]
        for show_arg in show_args:
            questions_list = urlparams(reverse("questions.list", args=["all"]), show=show_arg)
            response = self.client.get(questions_list)
            doc = pq(response.content)
            self.assertEqual(1, len(doc("#owner-tabs .selected")))

    def test_product_filter(self):
        p1 = ProductFactory()
        p2 = ProductFactory()
        p3 = ProductFactory()

        q1 = QuestionFactory()
        q2 = QuestionFactory(product=p1)
        q2.save()
        q3 = QuestionFactory(product=p2)
        q3.save()

        def check(product, expected):
            url = reverse("questions.list", args=[product])
            response = self.client.get(url)
            doc = pq(response.content)
            # Make sure all questions are there.

            # This won't work, because the test case base adds more tests than
            # we expect in it's setUp(). TODO: Fix that.
            self.assertEqual(len(expected), len(doc(".question-entry")))

            for q in expected:
                self.assertEqual(1, len(doc(".question-entry[id=question-{}]".format(q.id))))

        # No filtering -> All questions.
        check("all", [q1, q2, q3])
        # Filter on p1 -> only q2
        check(p1.slug, [q2])
        # Filter on p2 -> only q3
        check(p2.slug, [q3])
        # Filter on p3 -> No results
        check(p3.slug, [])
        # Filter on p1,p2
        check("{},{}".format(p1.slug, p2.slug), [q2, q3])
        # Filter on p1,p3
        check("{},{}".format(p1.slug, p3.slug), [q2])
        # Filter on p2,p3
        check("{},{}".format(p2.slug, p3.slug), [q3])

    def test_topic_filter(self):
        p = ProductFactory()
        t1 = TopicFactory()
        t2 = TopicFactory()
        t3 = TopicFactory()
        t1.products.add(p)
        t2.products.add(p)
        t3.products.add(p)

        q1 = QuestionFactory(product=p)
        q2 = QuestionFactory(topic=t1, product=p)
        q3 = QuestionFactory(topic=t2, product=p)

        url = reverse("questions.list", args=["all"])

        def check(filter, expected):
            response = self.client.get(urlparams(url, **filter))
            doc = pq(response.content)
            # Make sure all questions are there.

            # This won't work, because the test case base adds more tests than
            # we expect in it's setUp(). TODO: Fix that.
            # self.assertEqual(len(expected), len(doc('.forum--question-item')))

            for q in expected:
                self.assertEqual(1, len(doc(".question-entry[id=question-{}]".format(q.id))))

        # No filtering -> All questions.
        check({}, [q1, q2, q3])
        # Filter on p1 -> only q2
        check({"topic": t1.slug}, [q2])
        # Filter on p2 -> only q3
        check({"topic": t2.slug}, [q3])
        # Filter on p3 -> No results
        check({"topic": t3.slug}, [])

    def test_question_entry_localizes_product_and_topic(self):
        product = ProductFactory(title="Firefox Focus", slug="focus")
        topic = TopicFactory(title="Battery life", slug="battery-life", products=[product])
        QuestionFactory(product=product, topic=topic)

        with translated_db_strings(
            "de",
            {
                ("DB: products.Product.title", "Firefox Focus"): "Feuerfuchs Fokus",
                ("DB: products.Topic.title", "Battery life"): "Akkulaufzeit",
            },
        ):
            response = self.client.get(reverse("questions.list", args=["all"], locale="de"))

        self.assertEqual(200, response.status_code)
        meta = pq(response.content)(".question-entry--meta-primary").text()
        self.assertIn("Feuerfuchs Fokus", meta)
        self.assertNotIn("Firefox Focus", meta)
        self.assertIn("Akkulaufzeit", meta)
        self.assertNotIn("Battery life", meta)

    def test_question_entry_escapes_localized_labels_and_tooltips(self):
        product = ProductFactory(title="Firefox Focus", slug="focus")
        topic = TopicFactory(title="Battery life", slug="battery-life", products=[product])
        QuestionFactory(product=product, topic=topic)
        product_title = "<img src=x onerror=alert(1)> & Focus"
        topic_title = 'Battery "life" & <em>help</em>'

        with translated_db_strings(
            "de",
            {
                ("DB: products.Product.title", "Firefox Focus"): product_title,
                ("DB: products.Topic.title", "Battery life"): topic_title,
            },
        ):
            response = self.client.get(reverse("questions.list", args=["all"], locale="de"))

        self.assertEqual(200, response.status_code)
        meta = pq(response.content)(".question-entry--meta-primary")
        links = meta.find("a.question-entry--meta-item")
        self.assertEqual(product_title, links.eq(0).text())
        self.assertEqual(topic_title, links.eq(1).text())
        self.assertIn(product_title, links.eq(0).attr("title"))
        self.assertIn(topic_title, links.eq(1).attr("title"))
        self.assertEqual(0, len(meta.find("img, em")))

    def test_question_topic_dropdown_renders_nested_title_as_text(self):
        product = ProductFactory()
        parent = TopicFactory(title="Parent", products=[product])
        title = "<img src=x onerror=alert(1)> & recovery"
        topic = TopicFactory(title=title, parent=parent, products=[product])
        question = QuestionFactory(product=product, topic=topic)
        editor = UserFactory()
        add_permission(editor, Question, "change_question")
        staff_group, _ = Group.objects.get_or_create(name=settings.STAFF_GROUP)
        editor.groups.add(staff_group)
        self.client.login(username=editor.username, password="testpass")

        response = get(self.client, "questions.details", args=[question.id])

        self.assertEqual(200, response.status_code)
        option = pq(response.content)(f'#details-topic option[value="{topic.id}"]')
        self.assertEqual(title, option.text().strip())
        self.assertEqual(0, len(option.find("img")))
        self.assertIn(b"&nbsp;&nbsp;&nbsp;&nbsp;&lt;img src=x", response.content)

    def test_question_answer_escapes_karma_title_with_and_without_translation(self):
        answer = AnswerFactory()
        raw_title = "<img src=x onerror=alert(1)> & helper"
        title = Title.objects.create(name=raw_title)
        title.users.add(answer.creator)

        response = get(self.client, "questions.details", args=[answer.question.id])
        self.assertEqual(200, response.status_code)
        label = pq(response.content)(".answer .karma-titles li")
        self.assertEqual(raw_title, label.text())
        self.assertEqual(0, len(label.find("img")))

        translated_title = "<svg onload=alert(1)> & Helfer"
        with translated_db_strings("de", {("DB: karma.Title.name", raw_title): translated_title}):
            response = self.client.get(
                reverse("questions.details", args=[answer.question.id], locale="de"),
                follow=True,
            )

        self.assertEqual(200, response.status_code)
        label = pq(response.content)(".answer .karma-titles li")
        self.assertEqual(translated_title, label.text())
        self.assertEqual(0, len(label.find("svg")))

    def test_topic_notification_absent_without_filter(self):
        response = self.client.get(reverse("questions.list", args=["all"]))
        self.assertEqual(200, response.status_code)
        doc = pq(response.content)
        self.assertEqual(0, len(doc(".topic-notification")))

    def test_topic_notification_query_param(self):
        p = ProductFactory()
        topic = TopicFactory(title="Battery life", slug="battery-life", products=[p])
        QuestionFactory(topic=topic, product=p)

        url = urlparams(reverse("questions.list", args=["all"]), topic=topic.slug)
        response = self.client.get(url)
        self.assertEqual(200, response.status_code)
        doc = pq(response.content)

        banners = doc(".topic-notification")
        self.assertEqual(1, len(banners))
        self.assertIn("Battery life", banners.text())

        clear = banners.find(".topic-notification--clear")
        self.assertEqual(1, len(clear))
        # Clear link drops the topic param but stays on the list view.
        self.assertNotIn("topic=", clear.attr("href"))
        self.assertIn("/questions/all", clear.attr("href"))

    def test_topic_notification_for_topic_not_in_dropdown(self):
        """A topic with in_aaq=False/in_nav=False is not in the dropdown but the
        banner must still render so the user can clear the filter."""
        p = ProductFactory()
        topic = TopicFactory(
            title="Hidden topic",
            slug="hidden-topic",
            in_aaq=False,
            products=[p],
        )
        QuestionFactory(topic=topic, product=p)

        url = urlparams(reverse("questions.list", args=["all"]), topic=topic.slug)
        response = self.client.get(url)
        self.assertEqual(200, response.status_code)
        doc = pq(response.content)

        self.assertEqual(1, len(doc(".topic-notification")))
        # Dropdown should not list this topic as an option.
        option_values = [opt.get("value", "") for opt in doc("#products-topics-dropdown option")]
        self.assertFalse(any(f"topic={topic.slug}" in v for v in option_values))

    def test_topic_notification_list_by_topic_clears_to_all(self):
        topic = TopicFactory(title="Notifications", slug="notifications")
        QuestionFactory(topic=topic)

        url = reverse("questions.list_by_topic", args=[topic.slug])
        response = self.client.get(url)
        self.assertEqual(200, response.status_code)
        doc = pq(response.content)

        banners = doc(".topic-notification")
        self.assertEqual(1, len(banners))
        clear_href = banners.find(".topic-notification--clear").attr("href")
        # Clear redirects to the all-products list so we don't stay on /topic/<slug>.
        self.assertEqual(reverse("questions.list", args=["all"]), clear_href)

    def test_robots_noindex(self):
        """Verify the page is set for noindex by robots."""
        response = self.client.get(reverse("questions.list", args=["all"]))
        self.assertEqual(200, response.status_code)
        doc = pq(response.content)
        self.assertEqual(1, len(doc("meta[name=robots]")))

    def test_select_in_question(self):
        """Verify we properly escape <select/>."""
        QuestionFactory(
            title="test question lorem ipsum <select></select>",
            content="test question content lorem ipsum <select></select>",
        )
        response = self.client.get(reverse("questions.list", args=["all"]))
        assert b"test question lorem ipsum" in response.content
        assert b"test question content lorem ipsum" in response.content
        doc = pq(response.content)
        self.assertEqual(0, len(doc("article.questions select")))

    def test_truncated_text_is_stripped(self):
        """Verify we escape html from truncated content in the question list."""
        long_str = "".join(random.choice(ascii_letters) for x in range(170))
        QuestionFactory(content="<p>{}</p>".format(long_str))
        response = self.client.get(reverse("questions.list", args=["all"]))

        # Verify that the <p> tags from content are escaped, not injected as raw HTML
        assert b'<p class="question-entry--excerpt"><p>' not in response.content
        assert long_str[:5].encode() in response.content

    def test_views(self):
        """View counts are not displayed in the question list."""
        q = QuestionFactory()
        q.questionvisits_set.create(visits=1007)
        response = self.client.get(reverse("questions.list", args=["all"]))
        self.assertEqual(200, response.status_code)

    def test_no_unarchive_on_old_questions(self):
        ques = QuestionFactory(created=(timezone.now() - timedelta(days=200)), is_archived=True)
        response = get(self.client, "questions.details", args=[ques.id])
        assert b"Archive this post" not in response.content

    def test_show_is_empty_string_doesnt_500(self):
        QuestionFactory()
        response = self.client.get(urlparams(reverse("questions.list", args=["all"]), show=""))
        self.assertEqual(200, response.status_code)

    def test_default_show_depends_on_contributor_status(self):
        QuestionFactory()
        list_url = reverse("questions.list", args=["all"])

        # Anonymous user → default "all".
        response = self.client.get(list_url)
        doc = pq(response.content)
        self.assertEqual(1, len(doc('#owner-tabs a.selected[href*="show=all"]')))

        # Authenticated non-contributor → default "all".
        non_contributor = UserFactory()
        self.client.login(username=non_contributor.username, password="testpass")
        response = self.client.get(list_url)
        doc = pq(response.content)
        self.assertEqual(1, len(doc('#owner-tabs a.selected[href*="show=all"]')))
        self.client.logout()

        # Contributor → default "needs-attention".
        contributor = ContributorFactory()
        self.client.login(username=contributor.username, password="testpass")
        response = self.client.get(list_url)
        doc = pq(response.content)
        self.assertEqual(1, len(doc('#owner-tabs a.selected[href*="show=needs-attention"]')))


class QuestionsTemplateTestCaseNoFixtures(TestCase):
    def test_locked_questions_dont_appear(self):
        """Locked questions are not listed on the no-replies list."""
        p = ProductFactory()
        QuestionFactory(product=p)
        QuestionFactory(product=p)
        QuestionFactory(product=p, is_locked=True)

        url = reverse("questions.list", args=["all"])
        url = urlparams(url, filter="recently-unanswered")
        response = self.client.get(url)
        doc = pq(response.content)
        self.assertEqual(2, len(doc(".question-entry")))


class QuestionEditingTests(TestCase):
    """Tests for the question-editing view and templates"""

    def setUp(self):
        super().setUp()

        self.user = UserFactory()
        add_permission(self.user, Question, "change_question")
        self.client.login(username=self.user.username, password="testpass")

    def test_extra_fields(self):
        """The edit-question form should show appropriate metadata fields."""
        product = ProductFactory()
        question_id = QuestionFactory(product=product).id
        aaq_config = AAQConfigFactory()
        ProductSupportConfigFactory(
            product=product,
            forum_config=aaq_config,
            is_active=True,
            default_support_type=ProductSupportConfig.SUPPORT_TYPE_FORUM,
        )
        response = get(self.client, "questions.edit_question", kwargs={"question_id": question_id})
        self.assertEqual(response.status_code, 200)

        # Make sure each extra metadata field is in the form:
        doc = pq(response.content)
        q = Question.objects.get(pk=question_id)
        extra_fields = q.product_config.extra_fields
        for field in extra_fields:
            assert doc("input[name={}]".format(field)) or doc("textarea[name={}]".format(field)), (
                "The {} field is missing from the edit page.".format(field)
            )

    def test_no_extra_fields(self):
        """The edit-question form shouldn't show inappropriate metadata."""
        question_id = QuestionFactory().id
        response = get(self.client, "questions.edit_question", kwargs={"question_id": question_id})
        self.assertEqual(response.status_code, 200)

        # Take the "os" field as representative. Make sure it doesn't show up:
        doc = pq(response.content)
        assert not doc("input[name=os]")

    def test_post(self):
        """Posting a valid edit form should save the question."""
        p = ProductFactory(slug="firefox")
        q = QuestionFactory(product=p)
        aaq_config = AAQConfigFactory()
        ProductSupportConfigFactory(
            product=p,
            forum_config=aaq_config,
            is_active=True,
            default_support_type=ProductSupportConfig.SUPPORT_TYPE_FORUM,
        )
        response = post(
            self.client,
            "questions.edit_question",
            {
                "title": "New title",
                "content": "New content",
                "ff_version": "New version",
            },
            kwargs={"question_id": q.id},
        )

        # Make sure the form redirects and thus appears to succeed:
        url = reverse("questions.details", kwargs={"question_id": q.id})
        self.assertRedirects(response, url)

        # Make sure the static fields, the metadata, and the updated_by field
        # changed:
        q = Question.objects.get(pk=q.id)
        self.assertEqual(q.title, "New title")
        self.assertEqual(q.content, "New content")
        self.assertEqual(q.updated_by, self.user)


class AAQTemplateTestCase(TestCase):
    """Test the AAQ template."""

    data = {
        "support_action": ProductSupportConfig.SUPPORT_TYPE_FORUM,
        "title": "A test question",
        "content": "I have this question that I hope...",
        "category": "troubleshooting",
        "ff_version": "3.6.6",
        "os": "Intel Mac OS X 10.6",
        "plugins": "* Shockwave Flash 10.1 r53",
        "useragent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.8.3) Gecko/20120221 Firefox/18.0",
        "troubleshooting": """{
                "accessibility": {
                    "isActive": true
                },
                "application": {
                    "name": "Firefox",
                    "supportURL": "Some random url.",
                    "userAgent": "A user agent.",
                    "version": "18.0.2"
                },
                "extensions": [],
                "graphics": {},
                "javaScript": {},
                "modifiedPreferences": {
                    "print.macosx.pagesetup": "QWERTY",
                    "print.macosx.pagesetup-2": "POIUYT"
                },
                "userJS": {
                    "exists": false
                }
            }""",
    }

    def setUp(self):
        super().setUp()

        self.user = UserFactory()
        self.product = ProductFactory(title="Firefox", slug="firefox")
        self.aaq_config = AAQConfigFactory()
        # Create ProductSupportConfig for routing
        ProductSupportConfigFactory(
            product=self.product,
            forum_config=self.aaq_config,
            is_active=True,
            default_support_type=ProductSupportConfig.SUPPORT_TYPE_FORUM,
        )
        self.client.login(username=self.user.username, password="testpass")

    def _post_new_question(self, locale=None):
        """Post a new question and return the response."""
        for loc_code in (settings.LANGUAGE_CODE, "pt-BR"):
            loc, _ = QuestionLocale.objects.get_or_create(locale=loc_code)
            self.aaq_config.enabled_locales.add(loc)
        topic = TopicFactory(
            title="Troubleshooting", slug="troubleshooting", products=[self.product], in_aaq=True
        )
        self.data["category"] = topic.id
        extra = {}
        if locale is not None:
            q_loc, _ = QuestionLocale.objects.get_or_create(locale=locale)
            self.aaq_config.enabled_locales.add(q_loc)
            extra["locale"] = locale
        url = urlparams(reverse("questions.aaq_step3", args=["firefox"], **extra))

        # Set 'in-aaq' for the session. It isn't already set because this
        # test doesn't do a GET of the form first.
        self.client.session["in-aaq"] = True
        self.client.session.save()

        return self.client.post(url, self.data, follow=True)

    def test_full_workflow(self):
        self.aaq_config.extra_fields = ["troubleshooting"]
        self.aaq_config.save()
        response = self._post_new_question()
        self.assertEqual(200, response.status_code)
        assert "Done!" in pq(response.content)("ul.user-messages li").text()

        # Verify question is in db now
        question = Question.objects.filter(title="A test question")[0]

        # Make sure question is in questions list
        response = self.client.get(reverse("questions.list", args=["all"]))
        doc = pq(response.content)
        self.assertEqual(1, len(doc("#question-{}".format(question.id))))
        # And no email was sent
        self.assertEqual(0, len(mail.outbox))

        # Verify product and topic assigned to question.
        self.assertEqual("troubleshooting", question.topic.slug)
        self.assertEqual("firefox", question.product.slug)

        # Verify troubleshooting information
        troubleshooting = question.metadata["troubleshooting"]
        assert "modifiedPreferences" in troubleshooting
        assert "print.macosx" not in troubleshooting

        # Verify firefox version
        version = question.metadata["ff_version"]
        self.assertEqual("18.0.2", version)

    def test_full_workflow_inactive(self):
        """
        Test that an inactive user cannot create a new question
        """
        u = self.user
        u.is_active = False
        u.save()
        self._post_new_question()
        self.assertEqual(0, Question.objects.count())

    def test_localized_creation(self):
        response = self._post_new_question(locale="pt-BR")
        self.assertEqual(200, response.status_code)
        assert "Pronto!" in pq(response.content)("ul.user-messages li").text()

        # Verify question is in db now
        question = Question.objects.filter(title="A test question")[0]
        self.assertEqual(question.locale, "pt-BR")

    def test_invalid_product_404(self):
        url = reverse("questions.aaq_step2", args=["lipsum"])
        response = self.client.get(url)
        self.assertEqual(404, response.status_code)


class ProductForumTemplateTestCase(TestCase):
    def test_product_forum_listing(self):
        firefox = ProductFactory(title="Firefox", slug="firefox")
        android = ProductFactory(title="Firefox for Android", slug="mobile")
        mza = ProductFactory(title="Mozilla Account", slug="mozilla-account")

        lcl, _ = QuestionLocale.objects.get_or_create(locale=settings.LANGUAGE_CODE)
        firefox_forum_config = AAQConfigFactory(enabled_locales=[lcl])
        android_forum_config = AAQConfigFactory(enabled_locales=[lcl])

        ProductSupportConfigFactory(product=firefox, forum_config=firefox_forum_config)
        ProductSupportConfigFactory(product=android, forum_config=android_forum_config)

        response = self.client.get(reverse("questions.home"))
        self.assertEqual(200, response.status_code)
        doc = pq(response.content)
        self.assertEqual(2, len(doc(".product-list .product")))
        product_list_html = doc(".product-list").html()
        assert firefox.title in product_list_html
        assert android.title in product_list_html
        assert mza.title not in product_list_html


_MZLA_SLUGS = ["thunderbird", "thunderbird-android"]
_MATOMO_MARKER = "data-matomo-site-id"


@override_switch("matomo-mzla", active=True)
@override_settings(MATOMO_MZLA_PRODUCT_SLUGS=_MZLA_SLUGS)
class MatomoMzlaQuestionListTests(TestCase):
    """Matomo snippet appears on question list for MZLA products only."""

    def test_matomo_present_for_mzla_product(self):
        p = ProductFactory(slug="thunderbird")
        QuestionFactory(product=p)
        url = reverse("questions.list", args=[p.slug])
        response = self.client.get(url)
        self.assertEqual(200, response.status_code)
        self.assertContains(response, _MATOMO_MARKER)

    def test_matomo_absent_for_non_mzla_product(self):
        p = ProductFactory(slug="firefox")
        QuestionFactory(product=p)
        url = reverse("questions.list", args=[p.slug])
        response = self.client.get(url)
        self.assertEqual(200, response.status_code)
        self.assertNotContains(response, _MATOMO_MARKER)

    def test_matomo_absent_for_multiple_products(self):
        tb = ProductFactory(slug="thunderbird")
        ff = ProductFactory(slug="firefox")
        QuestionFactory(product=tb)
        url = reverse("questions.list", args=["{},{}".format(tb.slug, ff.slug)])
        response = self.client.get(url)
        self.assertEqual(200, response.status_code)
        self.assertNotContains(response, _MATOMO_MARKER)


@override_switch("matomo-mzla", active=True)
@override_settings(MATOMO_MZLA_PRODUCT_SLUGS=_MZLA_SLUGS)
class MatomoMzlaQuestionDetailTests(TestCase):
    """Matomo snippet appears on question detail page for MZLA products only."""

    def test_matomo_present_for_mzla_product(self):
        p = ProductFactory(slug="thunderbird")
        q = AnswerFactory(question=QuestionFactory(product=p)).question
        response = self.client.get(
            reverse("questions.details", args=[q.id]), follow=True
        )
        self.assertEqual(200, response.status_code)
        self.assertContains(response, _MATOMO_MARKER)

    def test_matomo_absent_for_non_mzla_product(self):
        p = ProductFactory(slug="firefox")
        q = AnswerFactory(question=QuestionFactory(product=p)).question
        response = self.client.get(
            reverse("questions.details", args=[q.id]), follow=True
        )
        self.assertEqual(200, response.status_code)
        self.assertNotContains(response, _MATOMO_MARKER)
