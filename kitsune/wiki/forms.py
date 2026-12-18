import re
from datetime import UTC
from zoneinfo import ZoneInfo

from django import forms
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.db.models.functions import Coalesce
from django.template.defaultfilters import slugify
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy
from django.utils.translation import ngettext_lazy as _nlazy

from kitsune.gallery.models import Image
from kitsune.products.models import Product, Topic
from kitsune.sumo.form_fields import MultiUsernameField, MultiUsernameFilterField
from kitsune.wiki.config import (
    CANNED_RESPONSES_CATEGORY,
    CATEGORIES,
    DEFAULT_AUDIENCE_SLUG,
    SIGNIFICANCES,
    TEMPLATES_CATEGORY,
)
from kitsune.wiki.content_managers import ManualContentManager
from kitsune.wiki.models import (
    MAX_REVISION_COMMENT_LENGTH,
    Audience,
    Document,
    DraftRevision,
    Revision,
)
from kitsune.wiki.parser import can_include, image_sources
from kitsune.wiki.tasks import add_short_links
from kitsune.wiki.widgets import (
    AudiencesWidget,
    ProductsWidget,
    RelatedDocumentsWidget,
    TopicsWidget,
)

TITLE_REQUIRED = _lazy("Please provide a title.")
TITLE_SHORT = _lazy(
    "The title is too short (%(show_value)s characters). "
    "It must be at least %(limit_value)s characters."
)
TITLE_LONG = _lazy(
    "Please keep the length of the title to %(limit_value)s "
    "characters or less. It is currently %(show_value)s "
    "characters."
)
SLUG_REQUIRED = _lazy("Please provide a slug.")
SLUG_INVALID = _lazy("The slug provided is not valid.")
SLUG_SHORT = _lazy(
    "The slug is too short (%(show_value)s characters). "
    "It must be at least %(limit_value)s characters."
)
SLUG_LONG = _lazy(
    "Please keep the length of the slug to %(limit_value)s "
    "characters or less. It is currently %(show_value)s "
    "characters."
)
SUMMARY_REQUIRED = _lazy("Please provide a summary.")
SUMMARY_SHORT = _lazy(
    "The summary is too short (%(show_value)s characters). "
    "It must be at least %(limit_value)s characters."
)
SUMMARY_LONG = _lazy(
    "Please keep the length of the summary to "
    "%(limit_value)s characters or less. It is currently "
    "%(show_value)s characters."
)
CONTENT_REQUIRED = _lazy("Please provide content.")
CONTENT_SHORT = _lazy(
    "The content is too short (%(show_value)s characters). "
    "It must be at least %(limit_value)s characters."
)
CONTENT_LONG = _lazy(
    "Please keep the length of the content to "
    "%(limit_value)s characters or less. It is currently "
    "%(show_value)s characters."
)
COMMENT_LONG = _lazy(
    "Please keep the length of the comment to "
    "%(limit_value)s characters or less. It is currently "
    "%(show_value)s characters."
)
PRODUCT_REQUIRED = _lazy("Please select at least one product.")
TOPIC_REQUIRED = _lazy("Please select at least one topic.")
AUDIENCE_REQUIRED = _lazy("An article must belong to at least one knowledge base.")
RELATED_DOCUMENTS_DISALLOWED = _lazy(
    "Related documents are not allowed for Templates and Canned Responses."
)
PUBLISH_AT_NOT_ON_SLOT = _lazy("Choose a time on the hour or half hour.")
PUBLISH_AT_NOT_IN_FUTURE = _lazy("Choose a time in the future.")
PUBLISH_AT_DST_CHANGE = _lazy(
    "This time happens twice or not at all in your timezone because of a daylight saving "
    "change. Choose another time."
)
MAX_LISTED_TITLES = 10


def listed_titles(titles):
    """The titles, comma-separated, cut to MAX_LISTED_TITLES with a count of the rest."""
    listed = ", ".join(titles[:MAX_LISTED_TITLES])
    more = len(titles) - MAX_LISTED_TITLES
    if more <= 0:
        return listed
    # L10n: %(titles)s is a comma-separated list of titles; %(count)s is how many were left out.
    return _nlazy("%(titles)s and %(count)s more", "%(titles)s and %(count)s more", more) % {
        "titles": listed,
        "count": more,
    }


class DocumentForm(forms.ModelForm):
    """Form to create/edit a document."""

    title = forms.CharField(
        min_length=5,
        max_length=255,
        widget=forms.TextInput(),
        label=_lazy("Title:"),
        help_text=_lazy("Title of article"),
        error_messages={
            "required": TITLE_REQUIRED,
            "min_length": TITLE_SHORT,
            "max_length": TITLE_LONG,
        },
    )

    # We don't use forms.SlugField because it is too strict in
    # what it allows (English/Roman alpha-numeric characters and dashes).
    # Instead, we do custom validation in `clean_slug` below.
    slug = forms.CharField(
        min_length=3,
        max_length=255,
        widget=forms.TextInput(),
        label=_lazy("Slug:"),
        help_text=_lazy("Article URL"),
        error_messages={
            "required": SLUG_REQUIRED,
            "min_length": SLUG_SHORT,
            "max_length": SLUG_LONG,
        },
    )

    is_localizable = forms.BooleanField(
        initial=True, label=_lazy("Allow translations:"), required=False
    )

    is_archived = forms.BooleanField(label=_lazy("Obsolete:"), required=False)

    audiences = forms.ModelMultipleChoiceField(
        queryset=Audience.objects.order_by("name"),
        widget=AudiencesWidget,
        required=True,
        error_messages={"required": AUDIENCE_REQUIRED},
        label=_lazy("Knowledge bases"),
        help_text=_lazy(
            "Readers of any selected knowledge base can read this article. "
            "A public knowledge base makes it readable by everyone."
        ),
    )

    confirm_audiences = forms.BooleanField(required=False, label=_lazy("Save anyway"))

    allow_discussion = forms.BooleanField(
        label=_lazy("Allow discussion on this article?"), initial=True, required=False
    )

    category = forms.ChoiceField(
        choices=CATEGORIES,
        # Required for non-translations, which is
        # enforced in Document.clean().
        required=False,
        label=_lazy("Category:"),
        help_text=_lazy("Type of article"),
    )

    topics = forms.MultipleChoiceField(
        label=_lazy("Select topic(s)"),
        required=False,
        widget=TopicsWidget(),
    )

    products = forms.MultipleChoiceField(
        label=_lazy("Select product(s)"),
        required=False,
        widget=ProductsWidget(),
    )

    related_documents = forms.ModelMultipleChoiceField(
        required=False,
        queryset=Document.objects.none(),
        label=_lazy("Related documents:"),
        widget=RelatedDocumentsWidget(),
    )

    locale = forms.CharField(widget=forms.HiddenInput())

    needs_change = forms.BooleanField(label=_lazy("Needs change:"), initial=False, required=False)

    needs_change_comment = forms.CharField(
        label=_lazy("Comment:"), widget=forms.Textarea(), required=False
    )

    def clean_slug(self):
        slug = self.cleaned_data["slug"]
        # Blacklist /, ?, % and +
        if not re.compile(r"^[^/^\+^\?%]+$").match(slug):
            raise forms.ValidationError(SLUG_INVALID)
        return slug

    def clean_related_documents(self):
        """Replace any children with their parent documents."""
        related_docs = self.cleaned_data.get("related_documents", Document.objects.none())

        # In the form, we'll show the translations of the related documents if they exist
        # (see kitsune.wiki.views.get_visible_related_documents), but we always store
        # related documents as parents.
        return Document.objects.filter(
            id__in=related_docs.annotate(
                root_id=Coalesce("parent_id", "id"),
            ).values_list("root_id", flat=True)
        ).distinct()

    def clean(self):
        cdata = super().clean()
        locale = cdata.get("locale")

        if int(cdata.get("category") or 0) in (TEMPLATES_CATEGORY, CANNED_RESPONSES_CATEGORY):
            if cdata.get("related_documents"):
                raise forms.ValidationError(RELATED_DOCUMENTS_DISALLOWED)
        elif self.instance.pk and "related_documents" in cdata:
            # The field lists only articles in this form's locales; keep links to the others.
            hidden_docs = self.instance.related_documents.exclude(locale__in=self.related_locales)
            cdata["related_documents"] = Document.objects.filter(
                Q(pk__in=cdata["related_documents"]) | Q(pk__in=hidden_docs)
            )

        if (
            "confirm_audiences" in self.fields
            and cdata.get("audiences")
            and not cdata.get("confirm_audiences")
        ):
            images, includes, includers = self._hidden_embeds(cdata["audiences"])
            if images:
                self.add_error(
                    "confirm_audiences",
                    # L10n: %(titles)s is a list of image titles.
                    _(
                        "These images will stop showing in this article or its translations: "
                        "%(titles)s"
                    )
                    % {"titles": listed_titles(images)},
                )
            if includes:
                self.add_error(
                    "confirm_audiences",
                    # L10n: %(titles)s is a list of article titles.
                    _(
                        "These included articles will stop showing in this article or its "
                        "translations: %(titles)s"
                    )
                    % {"titles": listed_titles(includes)},
                )
            if includers:
                self.add_error(
                    "confirm_audiences",
                    # L10n: %(titles)s is a list of article titles.
                    _("These articles include this one and will stop showing it: %(titles)s")
                    % {"titles": listed_titles(includers)},
                )

        # Products are required for en-US
        product_ids = set(map(int, cdata.get("products", [])))
        if locale == settings.WIKI_DEFAULT_LANGUAGE and (not product_ids or len(product_ids) < 1):
            raise forms.ValidationError(PRODUCT_REQUIRED)

        # Topics are required for en-US
        topic_ids = set(map(int, cdata.get("topics", [])))
        if locale == settings.WIKI_DEFAULT_LANGUAGE and (not topic_ids or len(topic_ids) < 1):
            raise forms.ValidationError(TOPIC_REQUIRED)

        invalid_topics = []
        for topic in Topic.active.filter(id__in=topic_ids):
            topic_product_ids = set(topic.products.values_list("id", flat=True))
            if not product_ids.issubset(topic_product_ids):
                invalid_topics.append(topic)

        invalid_products = []
        for product in Product.active.filter(id__in=product_ids):
            product_topic_ids = set(product.m2m_topics.values_list("id", flat=True))
            if not topic_ids.issubset(product_topic_ids):
                invalid_products.append(product)

        error_message = ""
        if invalid_topics or invalid_products:
            invalid_items = (
                invalid_products if len(invalid_topics) > len(invalid_products) else invalid_topics
            )
            invalid_item_names = ", ".join([item.title for item in invalid_items])

            error_message = _nlazy(
                (
                    f"The following {'product' if invalid_items is invalid_products else 'topic'} "
                    f"is not associated with all selected "
                    f"{'topics' if invalid_items is invalid_products else 'products'}: %(items)s"
                ),
                (
                    f"The following {'products' if invalid_items is invalid_products else 'topics'} "
                    f"are not associated with all selected "
                    f"{'topics' if invalid_items is invalid_products else 'products'}: %(items)s"
                ),
                len(invalid_items),
            ) % {"items": invalid_item_names}

            if error_message:
                raise forms.ValidationError(error_message)

        return cdata

    class Meta:
        model = Document
        fields = (
            "title",
            "slug",
            "category",
            "is_localizable",
            "products",
            "topics",
            "locale",
            "is_archived",
            "allow_discussion",
            "needs_change",
            "needs_change_comment",
            "related_documents",
            "audiences",
        )

    def __init__(self, *args, **kwargs):
        # Quasi-kwargs:
        can_archive = kwargs.pop("can_archive", False)
        can_assign_audiences = kwargs.pop("can_assign_audiences", False)
        can_edit_needs_change = kwargs.pop("can_edit_needs_change", False)
        initial_title = kwargs.pop("initial_title", "")
        locale = kwargs.pop("locale", None)

        super().__init__(*args, **kwargs)

        title_field = self.fields["title"]
        title_field.initial = initial_title

        slug_field = self.fields["slug"]
        slug_field.initial = slugify(initial_title)

        topics_field = self.fields["topics"]
        topics_field.choices = Topic.active.values_list("id", "title")

        products_field = self.fields["products"]
        products_field.choices = Product.active.values_list("id", "title")

        # Set up the queryset for the related documents field.
        related_documents_field = self.fields["related_documents"]
        queryset = Document.objects.filter(is_template=False)
        self.related_locales = [settings.WIKI_DEFAULT_LANGUAGE]
        if locale and (locale != settings.WIKI_DEFAULT_LANGUAGE):
            self.related_locales.append(locale)
        related_documents_field.queryset = queryset.filter(locale__in=self.related_locales)

        # If user hasn't permission to frob is_archived, remove the field. This
        # causes save() to skip it as well.
        if not can_archive:
            del self.fields["is_archived"]

        # If user hasn't permission to mess with needs_change*, remove the
        # fields. This causes save() to skip it as well.
        if not can_edit_needs_change:
            del self.fields["needs_change"]
            del self.fields["needs_change_comment"]

        # Without the field, save() keeps the existing assignment and ignores submitted values.
        if not can_assign_audiences:
            del self.fields["audiences"]
        elif self.instance.pk is None:
            self.fields["audiences"].initial = Audience.objects.filter(slug=DEFAULT_AUDIENCE_SLUG)
        if "audiences" not in self.fields or self.instance.pk is None:
            del self.fields["confirm_audiences"]

    def _hidden_embeds(self, audiences):
        """
        Titles of what would stop showing in these knowledge bases: the images and included
        articles the article or its translations show now, and the articles that include it or
        a translation.
        """
        old_ids = self.instance.private_audience_ids
        new_ids = (
            None if any(a.is_public for a in audiences) else frozenset(a.pk for a in audiences)
        )
        if new_ids == old_ids:
            return [], [], []

        family = Document.objects.filter(Q(pk=self.instance.pk) | Q(parent=self.instance))
        images = Image.objects.filter(documentimage__document__in=family)
        for source in image_sources(new_ids):
            images = images.exclude(pk__in=source)
        includes = (
            Document.objects.filter(
                documentlink_from_set__linked_from__in=family,
                documentlink_from_set__kind__in=("include", "template"),
            )
            .select_related("parent")
            .only("title", "parent__id")
            .prefetch_related("audiences", "parent__audiences")
            .distinct()
        )
        includers = (
            Document.objects.filter(
                documentlink_to_set__linked_to__in=family,
                documentlink_to_set__kind__in=("include", "template"),
            )
            .exclude(pk__in=family)
            .select_related("parent")
            .only("title", "parent__id")
            .prefetch_related("audiences", "parent__audiences")
            .distinct()
        )
        # Links record every include, also those already showing as missing; keep the others.
        hidden_includes = {
            doc.title
            for doc in includes
            if can_include(old_ids, doc.private_audience_ids)
            and not can_include(new_ids, doc.private_audience_ids)
        }
        hidden_from = {
            doc.title
            for doc in includers
            if can_include(doc.private_audience_ids, old_ids)
            and not can_include(doc.private_audience_ids, new_ids)
        }
        return (
            sorted(set(images.values_list("title", flat=True))),
            sorted(hidden_includes),
            sorted(hidden_from),
        )

    def save(self, parent_doc, **kwargs):
        """Persist the Document form, and return the saved Document."""
        doc = super().save(commit=False, **kwargs)
        doc.parent = parent_doc
        is_new = doc.pk is None

        # If document doesn't need change, clear out the comment.
        if not doc.needs_change:
            doc.needs_change_comment = ""

        doc.save()
        self.save_m2m()

        if is_new and not parent_doc and "audiences" not in self.fields:
            doc.audiences.add(Audience.objects.default())

        if parent_doc:
            # Products are not set on translations.
            doc.products.remove(*list(doc.products.all()))
            # A child always inherits parent topics.
            doc.topics.add(*list(parent_doc.topics.all()))

        # Create the share link if it doesn't exist and is in
        # a category it should show for.
        if doc.category in settings.IA_DEFAULT_CATEGORIES and not doc.share_link:
            # On commit, so the task reads the saved audiences.
            transaction.on_commit(lambda: add_short_links.delay([doc.pk]))

        return doc


class RevisionForm(forms.ModelForm):
    """Form to create new revisions."""

    keywords = forms.CharField(
        required=False,
        label=_lazy("Keywords:"),
        help_text=_lazy("Affects search results"),
    )

    summary = forms.CharField(
        min_length=5,
        max_length=1000,
        widget=forms.Textarea(),
        label=_lazy("Search result summary:"),
        help_text=_lazy("Only displayed on search results page"),
        error_messages={
            "required": SUMMARY_REQUIRED,
            "min_length": SUMMARY_SHORT,
            "max_length": SUMMARY_LONG,
        },
    )

    content = forms.CharField(
        min_length=5,
        max_length=100000,
        label=_lazy("Content:"),
        widget=forms.Textarea(),
        error_messages={
            "required": CONTENT_REQUIRED,
            "min_length": CONTENT_SHORT,
            "max_length": CONTENT_LONG,
        },
    )

    expires = forms.DateField(label=_lazy("Expiry date:"), required=False)

    comment = forms.CharField(required=False, label=_lazy("Comment:"))

    class Meta:
        model = Revision
        fields = ("keywords", "summary", "content", "comment", "based_on", "expires")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["based_on"].widget = forms.HiddenInput()
        self.fields["comment"].widget = forms.TextInput(
            attrs={"maxlength": MAX_REVISION_COMMENT_LENGTH}
        )

    def save(self, creator, document, based_on_id=None, base_rev=None, **kwargs):
        """Persist me, and return the saved Revision.

        Take several other necessary pieces of data that aren't from the
        form.

        """
        data = self.cleaned_data.copy()
        content_manager = ManualContentManager()
        return content_manager.create_revision(
            data=data,
            document=document,
            creator=creator,
            based_on_id=based_on_id,
            base_rev=base_rev,
            send_notifications=True,
        )


class DraftRevisionForm(forms.ModelForm):
    class Meta:
        model = DraftRevision
        fields = ("keywords", "summary", "content", "slug", "title", "based_on")

    def save(self, request):
        """save the draft revision and return the draft revision"""
        creator = request.user
        doc_data = self.cleaned_data
        parent_doc = doc_data["based_on"].document
        locale = request.LANGUAGE_CODE

        return ManualContentManager().save_draft(creator, parent_doc, locale, doc_data)


class WallClockDateTimeField(forms.DateTimeField):
    """A DateTimeField whose value stays naive, for the form to place in the user's timezone."""

    def to_python(self, value):
        if value in self.empty_values:
            return None
        # Skip DateTimeField's ISO parsing (offsets included) and its use of the site's timezone.
        return super(forms.DateTimeField, self).to_python(value)


class ReviewForm(forms.Form):
    comment = forms.CharField(
        max_length=2000,
        widget=forms.Textarea(),
        required=False,
        label=_lazy("Comment:"),
        error_messages={"max_length": COMMENT_LONG},
    )

    _widget = forms.RadioSelect()
    significance = forms.TypedChoiceField(
        label=_lazy("Significance:"),
        choices=SIGNIFICANCES,
        initial=SIGNIFICANCES[1][0],
        required=False,
        widget=_widget,
        coerce=int,
        empty_value=SIGNIFICANCES[1][0],
    )

    is_ready_for_localization = forms.BooleanField(
        initial=False, label=_lazy("Ready for localization"), required=False
    )

    needs_change = forms.BooleanField(label=_lazy("Needs change"), initial=False, required=False)

    needs_change_comment = forms.CharField(
        label=_lazy("Comment:"), widget=forms.Textarea(), required=False
    )

    publish_at = WallClockDateTimeField(
        label=_lazy("Publish at"),
        required=False,
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"],
        widget=forms.DateTimeInput(
            format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local", "step": "1800"}
        ),
    )

    def __init__(self, *args, timezone: ZoneInfo, **kwargs):
        super().__init__(*args, **kwargs)
        self.timezone = timezone
        # L10n: {timezone} is a timezone name, such as Europe/Berlin.
        self.fields["publish_at"].help_text = _(
            "Leave empty to publish now. Times are in {timezone}; articles go live on the hour "
            "and half hour."
        ).format(timezone=timezone)

    def clean_publish_at(self):
        naive = self.cleaned_data["publish_at"]
        if naive is None:
            return None

        if naive.minute not in (0, 30) or naive.second or naive.microsecond:
            raise forms.ValidationError(PUBLISH_AT_NOT_ON_SLOT)

        try:
            publish_at = naive.replace(tzinfo=self.timezone).astimezone(UTC)
        except OverflowError:
            raise forms.ValidationError(self.fields["publish_at"].error_messages["invalid"])

        is_ambiguous = (
            naive.replace(tzinfo=self.timezone, fold=0).utcoffset()
            != naive.replace(tzinfo=self.timezone, fold=1).utcoffset()
        )
        is_nonexistent = publish_at.astimezone(self.timezone).replace(tzinfo=None) != naive
        if is_ambiguous or is_nonexistent:
            raise forms.ValidationError(PUBLISH_AT_DST_CHANGE)

        if publish_at <= timezone.now():
            raise forms.ValidationError(PUBLISH_AT_NOT_IN_FUTURE)

        return publish_at


class AddContributorForm(forms.Form):
    """Form to add contributors to a document."""

    users = MultiUsernameField(
        widget=forms.TextInput(
            attrs={"placeholder": _lazy("username"), "class": "user-autocomplete"}
        )
    )


languages = [("", "Any")] + [
    (lang[0], "{1} ({0})".format(*lang)) for lang in settings.LANGUAGE_CHOICES
]


class RevisionFilterForm(forms.Form):
    """Form to filter a list of revisions."""

    locale = forms.ChoiceField(label=_lazy("Locale:"), choices=languages, required=False)
    users = MultiUsernameFilterField(label=_lazy("Users:"), required=False)
    include_bots = forms.BooleanField(label=_lazy("Bots:"), required=False)
    start = forms.DateField(label=_lazy("Start:"), required=False)
    end = forms.DateField(label=_lazy("End:"), required=False)
