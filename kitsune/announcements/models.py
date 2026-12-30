from collections.abc import Iterable
from datetime import datetime

from django.contrib.auth.models import Group, User
from django.db import models
from django.db.models import Q
from django.db.models.functions import Now
from django.db.models.signals import m2m_changed, post_delete, pre_delete
from django.dispatch import receiver
from django.utils import timezone

from kitsune.sumo.models import ModelBase
from kitsune.sumo.templatetags.jinja_helpers import wiki_to_html
from kitsune.wiki.models import Locale


class Announcement(ModelBase):
    created = models.DateTimeField(default=timezone.now)
    creator = models.ForeignKey(User, on_delete=models.CASCADE)
    show_after = models.DateTimeField(
        default=timezone.now,
        db_index=True,
        verbose_name="Start displaying",
        help_text=("When this announcement will start appearing. (US/Pacific)"),
    )
    show_until = models.DateTimeField(
        db_index=True,
        null=True,
        blank=True,
        verbose_name="Stop displaying",
        help_text=(
            "When this announcement will stop appearing. Leave blank for indefinite. (US/Pacific)"
        ),
    )
    content = models.TextField(
        max_length=10000,
        help_text=("Use wiki syntax or HTML. It will display similar to a document's content."),
    )
    groups = models.ManyToManyField(Group, related_name="announcements", blank=True, null=True)
    locale = models.ForeignKey(Locale, on_delete=models.CASCADE, null=True, blank=True)
    platforms = models.ManyToManyField(
        "products.Platform", related_name="announcements", blank=True
    )
    product = models.ForeignKey(
        "products.Product",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="announcements",
        help_text="If set, this announcement will only display on this product's landing page.",
    )
    send_email = models.BooleanField(
        default=False,
        help_text=(
            "Send an email to all users in the groups. If no groups are selected, this is ignored."
        ),
    )

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return f"{self.content[:50]}"

    def is_visible(self):
        now = timezone.now()
        if now > self.show_after and (not self.show_until or now < self.show_until):
            return True
        return False

    @property
    def content_parsed(self):
        return wiki_to_html(self.content.strip())

    @classmethod
    def get_site_wide(
        cls,
        platform_slugs: Iterable[str] | None = None,
        group_ids: Iterable[int] | None = None,
        locale_name: str | None = None,
        product_slug: str | None = None,
    ):
        """Returns all visible announcements that satisfy the given filters."""
        return cls._visible_query(
            platforms=platform_slugs, groups=group_ids, locale=locale_name, product=product_slug
        )

    @classmethod
    def _visible_query(cls, **query_kwargs):
        """Return visible announcements given query parameters."""
        query = Announcement.objects.filter(
            # Show if interval is specified and current or show_until is None
            Q(show_after__range=(datetime.min, Now()))
            & (Q(show_until__range=(Now(), datetime.max)) | Q(show_until__isnull=True))
        )

        # Handle platform filtering
        platforms = query_kwargs.pop("platforms", None)
        groups = query_kwargs.pop("groups", None)
        locale = query_kwargs.pop("locale", None)
        product = query_kwargs.pop("product", None)

        if platforms and "web" not in platforms:
            has_web_announcements = query.filter(platforms__slug="web").exists()
            if not has_web_announcements:
                query = query.filter(Q(platforms__isnull=True) | Q(platforms__slug__in=platforms))

        if groups:
            query = query.filter(Q(groups__isnull=True) | Q(groups__id__in=groups))
        else:
            query = query.filter(groups__isnull=True)

        if locale:
            query = query.filter(Q(locale__isnull=True) | Q(locale__locale=locale))
        else:
            query = query.filter(locale__isnull=True)

        if product:
            query = query.filter(
                Q(product__isnull=True) | Q(product__slug=product, product__is_archived=False)
            )
        else:
            query = query.filter(product__isnull=True)

        if query_kwargs:
            query = query.filter(**query_kwargs)

        return query.distinct()


@receiver(m2m_changed, sender=Announcement.groups.through)
def connector(sender, **kw):
    if kw.get("action", "") == "post_add":
        instance = kw["instance"]
        if instance.send_email:
            from kitsune.announcements.tasks import send_group_email

            now = timezone.now()
            if instance.is_visible():
                send_group_email.delay(instance.pk)
            elif now < instance.show_after:
                send_group_email.delay(instance.pk, eta=instance.show_after)


@receiver(pre_delete, sender=Group, dispatch_uid="announcements.remember_announcements")
def remember_announcements(sender, instance, using, **kwargs):
    instance._announcement_ids = list(
        Announcement.objects.using(using).filter(groups=instance).values_list("pk", flat=True)
    )


@receiver(post_delete, sender=Group, dispatch_uid="announcements.end_without_groups")
def end_announcements_without_groups(sender, instance, using, **kwargs):
    """End announcements that lost their last group, since having no groups means site-wide."""
    now = timezone.now()
    Announcement.objects.using(using).filter(
        Q(show_until__isnull=True) | Q(show_until__gt=now),
        pk__in=instance._announcement_ids,
        groups__isnull=True,
    ).update(show_until=now)
