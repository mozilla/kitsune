from django.conf import settings
from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX, make_password
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.contrib.sites.models import Site
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.models import CharField, Q, Value
from django.db.models.functions import Cast, Concat
from post_office.models import Email
from rest_framework.authtoken.models import Token

from kitsune.customercare.models import SupportTicket
from kitsune.flagit.models import FlaggedObject
from kitsune.groups.models import EnterpriseInvitation
from kitsune.messages.models import InboxMessage, OutboxMessage
from kitsune.notifications.models import PushNotificationRegistration, RealtimeRegistration
from kitsune.tidings.models import Watch
from kitsune.users.models import AccountEvent, EmailChange, Profile

BATCH_SIZE = 10_000
PRODUCTION_DOMAIN = "support.mozilla.org"


def get_batches(queryset):
    """Yield the queryset in pk order, in pieces of at most BATCH_SIZE rows."""
    ordered = queryset.order_by("pk")
    pks = list(ordered.values_list("pk", flat=True)[:BATCH_SIZE])
    while pks:
        yield queryset.filter(pk__gte=pks[0], pk__lte=pks[-1])
        # Start after the last row, so rows that are done are never read again.
        pks = list(ordered.filter(pk__gt=pks[-1]).values_list("pk", flat=True)[:BATCH_SIZE])


class Command(BaseCommand):
    help = (
        "Scrub sensitive data from a copy of the production database. Run it on stage or dev "
        "right after the copy, and before rebuilding the search index. Members of the Staff "
        "group and admin users keep their email, Zendesk id, product subscriptions, watches "
        "and push registrations. It refuses to run until the database is renamed and the site "
        "domain is no longer production's. Each batch is saved as it goes, so a run that is "
        "cut off can be started again and carries on from there."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show what would be changed without changing anything",
        )

    def handle(self, *args, **options):
        database_name = connection.settings_dict["NAME"]
        site_domain = Site.objects.get_current().domain
        # Any one sign of production stops the run. The database name and site domain
        # still catch a dev or stage app that is pointed at the production database.
        signs_of_production = {
            "neither DEV nor STAGE is set": not (settings.DEV or settings.STAGE),
            f"the database is named {database_name}": "prod" in database_name.lower(),
            f"the site domain is {site_domain}": site_domain.lower() == PRODUCTION_DOMAIN,
        }
        found = [sign for sign, is_present in signs_of_production.items() if is_present]
        if found:
            raise CommandError(
                f"Refusing to run, this may be production: {', '.join(found)}. On a copy of "
                "production, rename the database and set the site domain first."
            )

        # A plain list, so this lookup is not repeated inside every batch.
        kept_ids = list(
            User.objects.filter(
                Q(groups__name=settings.STAFF_GROUP) | Q(is_staff=True) | Q(is_superuser=True)
            )
            .values_list("pk", flat=True)
            .distinct()
        )
        # User.objects already leaves out system accounts.
        users = User.objects.exclude(pk__in=kept_ids)
        scrubbed_email = Concat(Value("user"), Cast("id", CharField()), Value("@example.com"))

        updates = (
            # Rows that are already done are left out, so a second run skips them.
            (
                "user emails to replace",
                users.exclude(email=scrubbed_email),
                {"email": scrubbed_email},
            ),
            # Sign-in is through Mozilla accounts only, so no account needs a password.
            (
                "passwords to clear",
                User.all_users.exclude(password__startswith=UNUSABLE_PASSWORD_PREFIX),
                {"password": make_password(None)},
            ),
            # Stage shares Zendesk with production. Without this, saving or deleting one
            # of these users would change their real Zendesk user.
            (
                "Zendesk ids to clear",
                Profile.objects.exclude(pk__in=kept_ids).exclude(zendesk_id=""),
                {"zendesk_id": ""},
            ),
        )
        deletes = (
            ("inbox messages", InboxMessage.objects.all()),
            ("outbox messages", OutboxMessage.objects.all()),
            ("support tickets", SupportTicket.objects.all()),
            (
                "  their moderation flags",
                FlaggedObject.objects.filter(
                    content_type=ContentType.objects.get_for_model(SupportTicket)
                ),
            ),
            # These go before the invitations, which say which accounts they are.
            (
                "unclaimed invited accounts",
                users.filter(
                    is_active=False,
                    profile__fxa_uid__isnull=True,
                    enterprise_invitations__created_user=True,
                    enterprise_invitations__accepted_at__isnull=True,
                ),
            ),
            ("enterprise invitations", EnterpriseInvitation.objects.all()),
            ("sent and queued emails", Email.objects.all()),
            ("email change requests", EmailChange.objects.all()),
            ("account events", AccountEvent.objects.all()),
            # Staff and admin accounts keep their own rows in the next four.
            (
                "product subscriptions",
                Profile.products.through.objects.exclude(profile__in=kept_ids),
            ),
            ("watches", Watch.objects.exclude(user__in=kept_ids)),
            (
                "push registrations",
                PushNotificationRegistration.objects.exclude(creator__in=kept_ids),
            ),
            (
                "realtime registrations",
                RealtimeRegistration.objects.exclude(creator__in=kept_ids),
            ),
            # A copied token also works on production, so staff tokens go too.
            ("API tokens", Token.objects.all()),
        )

        self.stdout.write(f"Database: {database_name}, site domain: {site_domain}")
        self.stdout.write(f"Staff and admin accounts keeping their email: {len(kept_ids)}")
        self.stdout.write("To change:")
        for label, queryset, _ in updates:
            self.stdout.write(f"  {label:26} {queryset.count()}")
        self.stdout.write("To delete:")
        for label, queryset in deletes:
            self.stdout.write(f"  {label:26} {queryset.count()}")

        if options["dry_run"]:
            self.stdout.write(self.style.WARNING("Dry run: nothing was changed."))
            return

        # No transaction around the whole run. Each batch is saved on its own.
        for label, queryset, values in updates:
            self.stdout.write(f"Changing: {label.strip()}")
            for batch in get_batches(queryset):
                batch.update(**values)
        for label, queryset in deletes:
            self.stdout.write(f"Deleting: {label.strip()}")
            for batch in get_batches(queryset):
                batch.delete()

        self.stdout.write(self.style.SUCCESS("Done."))
