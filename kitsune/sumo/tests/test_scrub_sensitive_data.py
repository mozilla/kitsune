import re
from io import StringIO
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.sites.models import Site
from django.core.management import CommandError, call_command
from django.db import connection
from django.test import override_settings
from django.utils import timezone
from post_office.models import Email
from rest_framework.authtoken.models import Token

from kitsune.customercare.models import CompanyIdentity, SupportTicket
from kitsune.customercare.tests import SupportTicketFactory
from kitsune.flagit.models import FlaggedObject
from kitsune.groups.models import EnterpriseInvitation
from kitsune.groups.tests import EnterpriseInvitationFactory
from kitsune.messages.models import InboxMessage, OutboxMessage
from kitsune.notifications.models import PushNotificationRegistration, RealtimeRegistration
from kitsune.products.tests import ProductFactory
from kitsune.questions.tests import QuestionFactory
from kitsune.sumo.tests import TestCase
from kitsune.tidings.models import Watch
from kitsune.tidings.tests import WatchFactory
from kitsune.users.models import AccountEvent, EmailChange, Profile
from kitsune.users.tests import AccountEventFactory, GroupFactory, UserFactory


# Small batches, so the steps with more rows take more than one batch.
@mock.patch("kitsune.sumo.management.commands.scrub_sensitive_data.BATCH_SIZE", 2)
@override_settings(DEV=False, STAGE=True)
class ScrubSensitiveDataTests(TestCase):
    def setUp(self):
        staff_group = GroupFactory(name=settings.STAFF_GROUP)
        self.regular = UserFactory(profile__zendesk_id="1")
        self.kept = {
            "Staff group": UserFactory(groups=[staff_group], profile__zendesk_id="2"),
            "is_staff": UserFactory(is_staff=True, profile__zendesk_id="3"),
            "is_superuser": UserFactory(is_superuser=True, profile__zendesk_id="4"),
            "system account": Profile.get_sumo_bot(),
        }
        staff = self.kept["Staff group"]

        for _ in range(3):
            InboxMessage.objects.create(to=self.regular, sender=staff, message="hello")
        outbox = OutboxMessage.objects.create(sender=staff, message="hello")
        outbox.to.add(self.regular)
        outbox.to_group.add(staff_group)

        ticket = SupportTicketFactory(user=self.regular)
        FlaggedObject.objects.create(content_object=ticket, creator=staff)
        self.question = QuestionFactory()
        FlaggedObject.objects.create(content_object=self.question, creator=staff)

        welcome = Email.objects.create(
            from_email="from@example.org", to=["to@example.org"], subject="hi", message="hello"
        )
        EnterpriseInvitationFactory(user=self.regular, welcome_email=welcome)

        EmailChange.objects.create(user=self.regular, activation_key="key", email="x@example.org")
        AccountEventFactory(profile=self.regular.profile, body='{"email": "x@example.org"}')
        self.product = ProductFactory()
        WatchFactory(email="x@example.org")
        for user in (self.regular, staff):
            user.profile.products.add(self.product)
            WatchFactory(user=user)
            PushNotificationRegistration.objects.create(creator=user, push_url="https://x")
            RealtimeRegistration.objects.create(
                creator=user, endpoint="https://x", target=self.question
            )
        Token.objects.create(user=staff)

    def run_command(self, *args):
        output = StringIO()
        call_command("scrub_sensitive_data", *args, stdout=output)
        return output.getvalue()

    def get_email_and_zendesk_id(self, user):
        return Profile.all_profiles.values_list("user__email", "zendesk_id").get(user=user)

    def test_refuses_at_any_sign_of_production(self):
        before = self.get_email_and_zendesk_id(self.regular)
        production_site = Site(domain="support.mozilla.org")
        signs = {
            "no DEV or STAGE flag": override_settings(DEV=False, STAGE=False),
            "database name": mock.patch.dict(connection.settings_dict, NAME="sumo_prod"),
            "site domain": mock.patch.object(
                Site.objects, "get_current", return_value=production_site
            ),
        }
        for label, sign in signs.items():
            with self.subTest(label), sign, self.assertRaises(CommandError):
                self.run_command()
        self.assertEqual(before, self.get_email_and_zendesk_id(self.regular))
        self.assertTrue(SupportTicket.objects.exists())

    def test_dry_run_changes_nothing(self):
        before = self.get_email_and_zendesk_id(self.regular)
        self.run_command("--dry-run")
        self.assertEqual(before, self.get_email_and_zendesk_id(self.regular))
        self.assertTrue(InboxMessage.objects.exists())
        self.assertTrue(SupportTicket.objects.exists())
        self.assertTrue(Email.objects.exists())
        self.assertEqual(2, FlaggedObject.objects.count())

    def test_staff_admins_and_system_accounts_keep_email_and_zendesk_id(self):
        # A third account to scrub, so they take more than one batch.
        UserFactory(profile__zendesk_id="5")
        before = {label: self.get_email_and_zendesk_id(user) for label, user in self.kept.items()}
        self.run_command()
        for label, user in self.kept.items():
            with self.subTest(label):
                self.assertEqual(before[label], self.get_email_and_zendesk_id(user))
        others = User.objects.exclude(pk__in=[user.pk for user in self.kept.values()])
        for pk, email, zendesk_id in others.values_list("pk", "email", "profile__zendesk_id"):
            self.assertEqual((f"user{pk}@example.com", ""), (email, zendesk_id))

    def test_second_run_finds_nothing_left_to_do(self):
        self.run_command()
        counts = re.findall(r"^  .* (\d+)$", self.run_command("--dry-run"), re.MULTILINE)
        self.assertEqual({"0"}, set(counts))

    def test_clears_the_password_of_every_account(self):
        self.run_command()
        for label, user in {"regular": self.regular, **self.kept}.items():
            with self.subTest(label):
                user.refresh_from_db()
                self.assertFalse(user.has_usable_password())

    def test_deletes_only_unclaimed_invited_accounts(self):
        unclaimed = UserFactory(is_active=False, profile__zendesk_id="5")
        invitation = EnterpriseInvitationFactory(user=unclaimed, created_user=True)
        CompanyIdentity.objects.create(group_profile=invitation.company, zendesk_id="9")
        claimed = UserFactory(is_active=False, profile__fxa_uid="abc")
        EnterpriseInvitationFactory(user=claimed, created_user=True, accepted_at=timezone.now())
        invited = UserFactory(is_active=False)
        EnterpriseInvitationFactory(user=invited)
        kept = {
            "claimed, then deactivated": claimed,
            "existing account, invited, then deactivated": invited,
            "deactivated, never invited": UserFactory(is_active=False),
        }

        with self.captureOnCommitCallbacks() as callbacks:
            self.run_command()

        self.assertFalse(User.objects.filter(pk=unclaimed.pk).exists())
        for label, user in kept.items():
            with self.subTest(label):
                self.assertTrue(User.objects.filter(pk=user.pk).exists())
        # Stage shares Zendesk with production, so nothing may be queued for it.
        self.assertEqual([], callbacks)

    def test_deletes_sensitive_rows_and_keeps_the_rest(self):
        self.run_command()
        for model in (
            InboxMessage,
            OutboxMessage,
            OutboxMessage.to.through,
            OutboxMessage.to_group.through,
            SupportTicket,
            EnterpriseInvitation,
            Email,
            EmailChange,
            AccountEvent,
            Token,
        ):
            with self.subTest(model._meta.label):
                self.assertFalse(model.objects.exists())
        # Flags on other content stay.
        self.assertEqual(
            [self.question], [flag.content_object for flag in FlaggedObject.objects.all()]
        )
        # Only staff keep their product subscriptions, watches and push registrations.
        staff = self.kept["Staff group"]
        self.assertEqual([staff.profile], list(self.product.subscribed_users.all()))
        for model, owner in (
            (Watch, "user"),
            (PushNotificationRegistration, "creator"),
            (RealtimeRegistration, "creator"),
        ):
            with self.subTest(model._meta.label):
                self.assertEqual([staff.pk], list(model.objects.values_list(owner, flat=True)))
