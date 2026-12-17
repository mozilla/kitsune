import json
import logging
import random
from collections import OrderedDict
from datetime import date, datetime, timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.contrib.contenttypes.models import ContentType
from django.contrib.sites.models import Site
from django.core.exceptions import PermissionDenied
from django.core.paginator import EmptyPage, PageNotAnInteger
from django.db.models import Exists, F, OuterRef, Q
from django.db.models.functions import Now
from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseForbidden,
    HttpResponsePermanentRedirect,
    HttpResponseRedirect,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone, translation
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy
from django.utils.translation import pgettext, pgettext_lazy
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django_user_agents.utils import get_user_agent
from elasticsearch.dsl import A as DSLA
from elasticsearch.dsl import Q as DSLQ
from elasticsearch.exceptions import TransportError

from kitsune.access.decorators import login_required, permission_required
from kitsune.customercare.forms import ZendeskForm
from kitsune.flagit.models import FlaggedObject
from kitsune.flagit.views import get_hierarchical_topics
from kitsune.products import get_product_redirect_response
from kitsune.products.models import Product, ProductSupportConfig, Topic, TopicSlugHistory
from kitsune.products.routing import (
    ENTERPRISE_SUPPORT,
    SupportAction,
    get_subscriber_support_products,
    route_support,
)
from kitsune.products.utils import get_professional_support_products
from kitsune.questions import config
from kitsune.questions.events import QuestionReplyEvent, QuestionSolvedEvent
from kitsune.questions.feeds import AnswersFeed, QuestionsFeed, TaggedQuestionsFeed
from kitsune.questions.forms import (
    CRASH_ID_LABEL,
    FREQUENCY_CHOICES,
    FREQUENCY_LABEL,
    PLUGINS_LABEL,
    STARTED_LABEL,
    AnswerForm,
    EditQuestionForm,
    NewQuestionForm,
    WatchQuestionForm,
)
from kitsune.questions.models import Answer, AnswerVote, Question, QuestionVote
from kitsune.questions.utils import (
    get_ga_submit_event_parameters_as_json,
    get_mobile_product_from_ua,
)
from kitsune.search.documents import QuestionDocument
from kitsune.sumo.decorators import ratelimit
from kitsune.sumo.templatetags.jinja_helpers import urlparams
from kitsune.sumo.urlresolvers import reverse
from kitsune.sumo.utils import (
    build_paged_url,
    get_aaq_context,
    get_next_url,
    has_support_action,
    is_ratelimited,
    paginate,
    set_aaq_context,
    simple_paginate,
)
from kitsune.tags.models import SumoTag, SumoTaggedItem
from kitsune.tags.utils import add_existing_tag
from kitsune.tidings.events import ActivationRequestFailed
from kitsune.tidings.models import Watch
from kitsune.upload.models import ImageAttachment
from kitsune.users.models import Setting
from kitsune.users.utils import user_is_contributor
from kitsune.wiki.facets import topics_for
from kitsune.wiki.utils import build_topics_data, get_featured_articles, get_kb_visited

log = logging.getLogger("k.questions")


UNAPPROVED_TAG = _lazy("That tag does not exist.")
NO_TAG = _lazy("Please provide a tag.")
IMG_LIMIT = settings.IMAGE_ATTACHMENT_USER_LIMIT

FILTER_GROUPS = {
    "all": OrderedDict(
        [
            # L10n: This is a question filter option for the All tab.
            ("recently-unanswered", _lazy("Recently unanswered")),
        ]
    ),
    "needs-attention": OrderedDict(
        [
            # L10n: This is a question filter option for the Attention needed tab.
            ("new", pgettext_lazy("question-filter", "New")),
            # L10n: This is a question filter option for the Attention needed tab.
            ("unhelpful-answers", _lazy("Answers didn't help")),
        ]
    ),
    "responded": OrderedDict(
        [
            # L10n: This is a question filter option for the Responded tab.
            ("needsinfo", _lazy("Needs info")),
        ]
    ),
    "done": OrderedDict(
        [
            # L10n: This is a question filter option for the Done tab.
            ("solved", pgettext_lazy("question-filter", "Solved")),
            # L10n: This is a question filter option for the Done tab.
            ("locked", pgettext_lazy("question-filter", "Locked")),
        ]
    ),
    "spam": OrderedDict(
        [
            # L10n: This is a question filter option for the Spam tab, thus "marked" refers to "marked as spam".
            ("detected-spam", _lazy("Marked automatically")),
            # L10n: This is a question filter option for the Spam tab, thus "marked" refers to "marked as spam".
            ("undetected-spam", _lazy("Marked manually")),
        ]
    ),
}

ORDER_BY = OrderedDict(
    [
        # L10n: This is a question sort option. It is a part of a drop-down menu with no heading.
        ("updated", ("updated", _lazy("Updated"))),
        # L10n: This is a question sort option. It is a part of a drop-down menu with no heading.
        ("views", ("questionvisits__visits", _lazy("Views"))),
        # L10n: This is a question sort option. It is a part of a drop-down menu with no heading.
        ("votes", ("num_votes_past_week", _lazy("Votes"))),
        # L10n: This is a question sort option. It is a part of a drop-down menu with no heading.
        ("replies", ("num_answers", pgettext_lazy("question-sort", "Replies"))),
    ]
)


def product_list(request):
    """View to select a product to see related questions."""
    return render(
        request,
        "questions/product_list.html",
        {"products": Product.active.with_question_forums(request.LANGUAGE_CODE)},
    )


def question_list(request, product_slug=None, topic_slug=None):
    """View the list of questions."""
    redirect_response = get_product_redirect_response(
        product_slug, question_list, topic_slug=topic_slug
    )
    if redirect_response:
        return redirect_response

    if settings.DISABLE_QUESTIONS_LIST_GLOBAL:
        messages.add_message(request, messages.WARNING, "You cannot list questions at this time.")
        return HttpResponseRedirect("/")

    topic_navigation = any(
        [
            request.resolver_match.url_name == "questions.list_by_topic",
            topic_slug and not product_slug,
        ]
    )
    filter_ = request.GET.get("filter")
    owner = request.GET.get("owner", request.session.get("questions_owner", "all"))
    show = request.GET.get("show")
    if show not in FILTER_GROUPS:
        show = "needs-attention" if user_is_contributor(request.user) else "all"

    tagged = request.GET.get("tagged")
    tags = None
    topic_slug = request.GET.get("topic", "") or topic_slug

    order = request.GET.get("order", "updated")
    if order not in ORDER_BY:
        order = "updated"
    sort = request.GET.get("sort", "desc")

    product_slugs = product_slug.split(",") if product_slug else []
    products = []

    if product_slugs and ("all" not in product_slugs):
        for slug in product_slugs:
            products.append(get_object_or_404(Product, slug=slug))
    else:
        # We want all products (no product filtering at all).
        if settings.DISABLE_QUESTIONS_LIST_ALL:
            messages.add_message(
                request, messages.WARNING, "You cannot list all questions at this time."
            )
            return HttpResponseRedirect("/")
        products = Product.active.with_question_forums(request.LANGUAGE_CODE)

    multiple = (len(products) > 1) or ("all" in product_slugs)
    aaq_context = get_aaq_context(request, products[0]) if products and not multiple else {}

    topics = []

    if topic_slug:
        try:
            topic_history = TopicSlugHistory.objects.get(slug=topic_slug)

            return redirect(question_list, topic_slug=topic_history.topic.slug)
        except TopicSlugHistory.DoesNotExist:
            ...
        topics = Topic.active.filter(visible=True, slug=topic_slug)
        if not topics:
            raise Http404()

    question_qs = Question.objects

    if filter_ not in FILTER_GROUPS[show]:
        filter_ = None

    match filter_:
        case "new":
            question_qs = question_qs.new()
        case "unhelpful-answers":
            question_qs = question_qs.unhelpful_answers()
        case "needsinfo":
            question_qs = question_qs.needs_info()
        case "solved":
            question_qs = question_qs.solved()
        case "locked":
            question_qs = question_qs.locked()
        case "recently-unanswered":
            question_qs = question_qs.recently_unanswered()
        case "detected-spam":
            question_qs = question_qs.detected_spam()
        case "undetected-spam":
            question_qs = question_qs.undetected_spam()
        case _:
            if show == "needs-attention":
                question_qs = question_qs.needs_attention()
            if show == "responded":
                question_qs = question_qs.responded()
            if show == "done":
                question_qs = question_qs.done()
            if show == "spam":
                question_qs = question_qs.spam()

    question_qs = question_qs.select_related(
        "creator",
        "last_answer",
        "last_answer__creator",
        "solution",
        "solution__creator",
        "topic",
        "product",
    )
    question_qs = question_qs.prefetch_related("metadata_set")
    today = date.today()
    question_qs = (
        question_qs.exclude(
            created__range=(datetime.min, today - timedelta(days=90)), num_answers=0
        )
        .filter(creator__is_active=True)
        .filter(updated__range=(today - timedelta(days=365 * 2), Now()))
    )

    # Annotate with visit counts to avoid N+1 queries
    question_qs = question_qs.annotate(visits_count=F("questionvisits__visits"))

    if not request.user.has_perm("flagit.can_moderate") or show != "spam":
        question_qs = question_qs.filter(is_spam=False)

    if owner == "mine" and request.user.is_authenticated:
        criteria = Q(answers__creator=request.user) | Q(creator=request.user)
        question_qs = question_qs.filter(criteria).distinct()
    else:
        owner = None

    # Annotate with is_contributor for authenticated users to avoid N+1 queries
    if request.user.is_authenticated:
        contributor_subquery = Answer.objects.filter(question=OuterRef("pk"), creator=request.user)
        question_qs = question_qs.annotate(
            user_is_contributor=Exists(contributor_subquery) | Q(creator=request.user)
        )

    feed_urls = (
        (
            urlparams(reverse("questions.feed"), product=product_slug, topic=topic_slug),
            QuestionsFeed().title(),
        ),
    )

    # Filter by products.
    if products:
        question_qs = question_qs.filter(product__in=products)

    # Filter by topic.
    if topics:
        # This filter will match if any of the topics on a question have the
        # correct id.
        question_qs = question_qs.filter(topic__in=topics)

    # Filter by locale for AAQ locales, and by locale + default for others.
    if request.LANGUAGE_CODE in ProductSupportConfig.objects.locales_list():
        locale_query = Q(locale=request.LANGUAGE_CODE)
    else:
        locale_query = Q(locale=request.LANGUAGE_CODE)
        locale_query |= Q(locale=settings.WIKI_DEFAULT_LANGUAGE)

    question_qs = question_qs.filter(locale_query)

    # Apply tag filter.
    if tagged:
        tag_slugs = tagged.split(",")[:10]
        tags = SumoTag.objects.active().filter(slug__in=tag_slugs)
        if tags:
            ct = ContentType.objects.get_for_model(Question)
            for t in tags:
                question_qs = question_qs.filter(
                    Exists(
                        SumoTaggedItem.objects.filter(
                            object_id=OuterRef("pk"),
                            content_type=ct,
                            tag=t,
                        )
                    )
                )
            if len(tags) == 1:
                feed_urls += (
                    (
                        reverse("questions.tagged_feed", args=[tags[0].slug]),
                        TaggedQuestionsFeed().title(tags[0]),
                    ),
                )
        else:
            question_qs = Question.objects.none()

    # Tags are loaded asynchronously via HTMX from the question_tags view.
    available_tags = []
    tagged_set = set(tagged.split(",")) if tagged else set()

    # Set the order.
    # Set a default value if a user requested a non existing order parameter
    order_by = ORDER_BY.get(order, ["updated"])[0]

    # Use Django's built-in NULL sorting features
    if sort == "asc":
        order_by_expression = F(order_by).asc(nulls_first=True)
    else:
        order_by_expression = F(order_by).desc(nulls_last=True)

    question_qs = question_qs.order_by(order_by_expression)

    try:
        questions_page = simple_paginate(request, question_qs, per_page=config.QUESTIONS_PER_PAGE)
    except PageNotAnInteger, EmptyPage:
        # If we aren't on page 1, redirect there.
        # TODO: Is 404 more appropriate?
        if request.GET.get("page", "1") != "1":
            url = build_paged_url(request)
            return HttpResponseRedirect(urlparams(url, page=1))

    # Recent answered stats.
    extra_filters = locale_query

    if products:
        extra_filters &= Q(product__in=products)

    recent_asked_count = Question.recent_asked_count(extra_filters)
    recent_unanswered_count = Question.recent_unanswered_count(extra_filters)

    if recent_asked_count:
        recent_answered_percent = int(
            (float(recent_asked_count - recent_unanswered_count) / recent_asked_count) * 100
        )
    else:
        recent_answered_percent = 0

    # List of products to fill the selector.
    product_list = Product.active.filter(visible=True)

    # List of topics to fill the selector.
    topic_list = Topic.active.filter(in_aaq=True, visible=True)
    if product_slugs:
        topic_list = topic_list.filter(products__in=products).distinct()
    else:
        topic_list = topic_list.filter(in_nav=True)

    # Store current filters in the session
    if request.user.is_authenticated:
        request.session["questions_owner"] = owner

    data = {
        "questions": questions_page,
        "feeds": feed_urls,
        "filter": filter_,
        "owner": owner,
        "show": show,
        "filters": FILTER_GROUPS[show],
        "order": order,
        "orders": ORDER_BY,
        "sort": sort,
        "tags": tags,
        "tagged": tagged,
        "tagged_set": tagged_set,
        "available_tags": available_tags,
        "recent_asked_count": recent_asked_count,
        "recent_unanswered_count": recent_unanswered_count,
        "recent_answered_percent": recent_answered_percent,
        "product_list": product_list,
        "products": products,
        "topic_slug": topic_slug,
        "multiple_products": multiple,
        "all_products": product_slug == "all" or topic_navigation,
        "topic_list": topic_list,
        "topics": topics,
        "selected_topic_slug": topics[0].slug if topics else None,
        "product_slug": product_slug,
        "topic_navigation": topic_navigation,
        "has_support_action": has_support_action(aaq_context),
        "offers_ticket": (
            aaq_context.get("current_support_type") == ProductSupportConfig.SUPPORT_TYPE_ZENDESK
        ),
    }

    if products:
        data["ga_products"] = f"/{'/'.join(product.slug for product in products)}/"

    if show != "spam":
        tags_url = urlparams(
            reverse("questions.tags"),
            product_slug=product_slug or None,
            topic_slug=topic_slug or None,
            topic_navigation="1" if topic_navigation else None,
            show=show,
            filter=filter_ or None,
            tagged=tagged or None,
            owner=owner or None,
            order=order if order != "updated" else None,
            sort=sort if sort != "desc" else None,
        )
        data["tags_url"] = tags_url

    return render(request, "questions/question_list.html", data)


TAG_QUERY_MAX_LENGTH = 64


def _escape_wildcard(value):
    """Escape characters that have special meaning in an ES wildcard query."""
    return value.replace("\\", "\\\\").replace("*", "\\*").replace("?", "\\?")


def _apply_question_filters(search, **kwargs):
    RANGE_FIELDS = {"created", "updated"}

    for key, value in kwargs.items():
        if value is None:
            continue

        filter_type = "range" if key in RANGE_FIELDS else "term"
        field_name = f"question_{key}"
        search = search.filter(filter_type, **{field_name: value})

    return search


@require_GET
@ratelimit("question-tags", "30/m", method="GET")
def question_tags(request):
    """Return tag filter HTML for the sidebar, populated from Elasticsearch."""
    if request.limited:
        return HttpResponse(status=429)

    show = request.GET.get("show", "needs-attention")
    if show not in FILTER_GROUPS or show == "spam":
        return HttpResponse("")

    tagged = request.GET.get("tagged", "")
    locale = request.LANGUAGE_CODE
    product_slug = request.GET.get("product_slug", "")
    topic_slug = request.GET.get("topic_slug", "")
    topic_navigation = request.GET.get("topic_navigation") == "1"
    owner = request.GET.get("owner", "")

    product_ids = []
    if product_slug and product_slug != "all":
        product_ids = list(
            Product.objects.filter(slug__in=product_slug.split(",")).values_list("id", flat=True)
        )

    topic_id = None
    if topic_slug:
        topic = Topic.active.filter(slug=topic_slug).first()
        if topic:
            topic_id = topic.id

    if topic_navigation and topic_slug:
        base_list_url = reverse("questions.list_by_topic", kwargs={"topic_slug": topic_slug})
    elif product_slug:
        base_list_url = reverse("questions.list", kwargs={"product_slug": product_slug})
    else:
        base_list_url = reverse("questions.list", kwargs={"product_slug": "all"})

    preserve_params = {
        k: v
        for k, v in request.GET.items()
        if k not in ("product_slug", "topic_slug", "topic_navigation", "tagged", "page")
    }
    # When the topic was selected via ?topic= (not the /by-topic/<slug>/ route),
    # re-expose it under its list-page name so tag hrefs keep the topic filter.
    if topic_slug and not topic_navigation:
        preserve_params["topic"] = topic_slug
    base_list_url_with_params = urlparams(base_list_url, **preserve_params)

    filter_ = request.GET.get("filter", "")
    if filter_ not in FILTER_GROUPS.get(show, {}):
        filter_ = None

    now = timezone.now()

    FILTER_PRESETS = {
        "new": {
            "is_locked": False,
            "has_answers": False,
            "created": {"gte": now - timedelta(days=7)},
        },
        "unhelpful-answers": {
            "is_locked": False,
            "has_solution": False,
            "last_answer_is_by_creator": True,
            "created": {"gte": now - timedelta(days=7)},
        },
        "needsinfo": {
            "is_locked": False,
            "has_answers": True,
            "has_solution": False,
            "last_answer_is_by_creator": False,
            "tag_slugs": config.NEEDS_INFO_TAG_NAME,
        },
        "solved": {
            "has_solution": True,
        },
        "locked": {
            "is_locked": True,
        },
        "recently-unanswered": {
            "is_locked": False,
            "has_answers": False,
            "created": {"gte": now - timedelta(hours=24)},
        },
    }

    available_tags = []
    try:
        search = QuestionDocument.search()
        search = search.exclude("exists", field="creator_id")

        if product_ids:
            search = search.filter("terms", question_product_id=product_ids)

        if locale in ProductSupportConfig.objects.locales_list():
            search = search.filter("term", locale=locale)
        else:
            search = search.filter(
                DSLQ("term", locale=locale) | DSLQ("term", locale=settings.WIKI_DEFAULT_LANGUAGE)
            )

        if topic_id:
            search = search.filter("term", question_topic_id=topic_id)

        # Base filters matching question_list view:
        # 2-year window
        search = search.filter("range", question_updated={"gte": now - timedelta(days=365 * 2)})
        # Exclude questions older than 90 days with no answers
        search = search.exclude(
            DSLQ("range", question_created={"lt": now - timedelta(days=90)})
            & DSLQ("term", question_has_answers=False)
        )
        if owner == "mine" and request.user.is_authenticated:
            user_id = str(request.user.id)
            search = search.filter(
                DSLQ("term", question_creator_id=user_id)
                | DSLQ("term", question_answer_creator_ids=user_id)
            )
        # Apply sub-filter if present, otherwise fall back to the show-level filter.
        if filter_ in FILTER_PRESETS:
            search = _apply_question_filters(search, **FILTER_PRESETS[filter_])
        elif show == "needs-attention":
            search = _apply_question_filters(
                search,
                is_locked=False,
                is_archived=False,
                has_solution=False,
                updated={"gte": now - timedelta(days=7)},
            )
            search = search.filter(
                DSLQ("term", question_last_answer_is_by_creator=True)
                | DSLQ("term", question_has_answers=False)
            )
        elif show == "responded":
            search = _apply_question_filters(
                search,
                is_locked=False,
                is_archived=False,
                has_solution=False,
                has_answers=True,
                last_answer_is_by_creator=False,
            )
        elif show == "done":
            search = search.filter(
                DSLQ("term", question_has_solution=True) | DSLQ("term", question_is_locked=True)
            )

        TAG_AGGREGATION_SIZE = 50
        search = search.extra(size=0)

        q = request.GET.get("q", "").strip().lower()[:TAG_QUERY_MAX_LENGTH]

        nested_agg = search.aggs.bucket("nested_tags", DSLA("nested", path="question_tags"))

        if q:
            pattern = f"*{_escape_wildcard(q)}*"
            tag_agg_parent = nested_agg.bucket(
                "matched",
                DSLA(
                    "filter",
                    filter={
                        "bool": {
                            "should": [
                                {"wildcard": {"question_tags.slug": {"value": pattern}}},
                                {"wildcard": {"question_tags.name": {"value": pattern}}},
                            ]
                        }
                    },
                ),
            )
        else:
            tag_agg_parent = nested_agg

        slug_agg = tag_agg_parent.bucket(
            "slugs", DSLA("terms", field="question_tags.slug", size=TAG_AGGREGATION_SIZE)
        )
        slug_agg.bucket("display_names", DSLA("terms", field="question_tags.display_name", size=1))

        result = search.execute()
        if q:
            slug_buckets = result.aggregations.nested_tags.matched.slugs.buckets
        else:
            slug_buckets = result.aggregations.nested_tags.slugs.buckets

        for b in slug_buckets:
            display_buckets = b.display_names.buckets
            display_name = display_buckets[0].key if display_buckets else b.key
            available_tags.append({"slug": b.key, "name": display_name, "count": b.doc_count})
    except TransportError:
        pass

    tags = None
    if tagged:
        tag_slugs = tagged.split(",")[:10]
        tags = list(SumoTag.objects.active().filter(slug__in=tag_slugs))

    tagged_set = set(tagged.split(",")) if tagged else set()

    return render(
        request,
        "questions/includes/tag_filter.html",
        {
            "available_tags": available_tags,
            "tagged": tagged,
            "tagged_set": tagged_set,
            "tags": tags,
            "base_list_url_with_params": base_list_url_with_params,
        },
    )


def parse_troubleshooting(troubleshooting_json):
    """Normalizes the troubleshooting data from `question`.

    Returns a normalized version, or `None` if something was wrong.
    This does not try very hard to fix bad data.
    """
    if not troubleshooting_json:
        return None
    try:
        parsed = json.loads(troubleshooting_json)
    except ValueError:
        return None

    # This is a spec of what is expected to be in the parsed
    # troubleshooting data. The format here is a list of tuples. The
    # first item in the tuple is a list of keys to access to get to the
    # item in question. The second item in the tuple is the type the
    # referenced item should be. For example, this line
    #
    #   (('application', 'name'), basestring),
    #
    # means that parse['application']['name'] must be a basestring.
    #
    # An empty path means the parsed json.
    spec = (
        ((), dict),
        (("accessibility",), dict),
        (("accessibility", "isActive"), bool),
        (("application",), dict),
        (("application", "name"), str),
        (("application", "supportURL"), str),
        (("application", "userAgent"), str),
        (("application", "version"), str),
        (("extensions",), list),
        (("graphics",), dict),
        (("javaScript",), dict),
        (("modifiedPreferences",), dict),
        (("userJS",), dict),
        (("userJS", "exists"), bool),
    )

    for path, type_ in spec:
        item = parsed
        for piece in path:
            item = item.get(piece)
            if item is None:
                return None

        if not isinstance(item, type_):
            return None

    # The data has been inspected, and should be in the right format.
    # Now remove all the printing preferences, because they are noisy.
    # TODO: If the UI for this gets better, we can include these prefs
    # and just make them collapsible.

    parsed["modifiedPreferences"] = {
        key: val
        for (key, val) in list(parsed["modifiedPreferences"].items())
        if not key.startswith("print")
    }

    return parsed


def question_details(
    request, question_id, form=None, watch_form=None, answer_preview=None, **extra_kwargs
):
    """View the answers to a question."""
    ans_ = _answers_data(request, question_id, form, watch_form, answer_preview)
    question = ans_["question"]
    set_aaq_context(request, question.product)

    if question.is_spam and not request.user.has_perm("flagit.can_moderate"):
        raise Http404("No question matches the given query.")

    # Try to parse troubleshooting data as JSON.
    troubleshooting_json = question.metadata.get("troubleshooting")
    question.metadata["troubleshooting_parsed"] = parse_troubleshooting(troubleshooting_json)

    if request.user.is_authenticated:
        ct = ContentType.objects.get_for_model(request.user)
        ans_["images"] = list(
            ImageAttachment.objects.filter(creator=request.user, content_type=ct)
            .only("id", "creator_id", "file", "thumbnail")
            .order_by("-id")[:IMG_LIMIT]
        )

    extra_kwargs.update(ans_)

    products = Product.active.with_question_forums(request.LANGUAGE_CODE)
    # Use get_hierarchical_topics instead of topics_for to match the moderate view
    topics = get_hierarchical_topics(question.product) if question.product else []

    related_documents = question.related_documents
    related_questions = question.related_questions
    question_images = question.get_images()

    extra_kwargs.update(
        {
            "all_products": products,
            "all_topics": topics,
            "all_tags": SumoTag.objects.active(),
            "related_documents": related_documents,
            "related_questions": related_questions,
            "question_images": question_images,
        }
    )

    pinned_solution = None
    if question.solution_id:
        older_count = question.answers.filter(
            created__lt=question.solution.created, is_spam=False
        ).count()
        # T2 rule: pin only when the solution sits at chronological position #3 or later.
        if older_count >= 2:
            pinned_solution = question.solution
    extra_kwargs["pinned_solution"] = pinned_solution

    # Add noindex to questions without a solution.
    if not question.solution_id:
        extra_kwargs.update(robots_noindex=True)

    if request.session.pop("aaq-final-step", False):
        extra_kwargs.update({"aaq_final_step": True})

    return render(request, "questions/question_details.html", extra_kwargs)


@require_POST
@permission_required("questions.change_question")
def edit_details(request, question_id):
    try:
        product = Product.active.get(id=request.POST.get("product"))
        topic = Topic.active.get(id=request.POST.get("topic"), products=product)
        locale = request.POST.get("locale")

        # Ensure that questions are enabled for this product and locale.
        if not (locale and product.questions_enabled(locale)):
            raise ValueError
    except Product.DoesNotExist, Topic.DoesNotExist, ValueError:
        return HttpResponseBadRequest()

    question = get_object_or_404(Question, pk=question_id)
    existing_tags = SumoTag.objects.active().filter(
        Q(name=question.topic.slug) | Q(name=question.product.slug)
    )
    question.tags.remove(*existing_tags)
    question.product = product
    question.topic = topic
    question.locale = locale
    question.save()
    question.auto_tag()
    return redirect(reverse("questions.details", kwargs={"question_id": question_id}))


def aaq(request, product_slug=None, step=1, is_loginless=False):
    """Ask a new question."""
    # After the migration to a DB based AAQ, we need to account for
    # product slugs that were not present in the questions config.
    should_redirect = True
    match product_slug:
        case "desktop":
            product_slug = "firefox"
        case "focus":
            product_slug = "focus-firefox"
        case _:
            should_redirect = False

    if should_redirect:
        return HttpResponsePermanentRedirect(reverse("questions.aaq_step2", args=[product_slug]))

    template = "questions/new_question.html"

    # Check if the user is using a mobile device,
    # render step 2 if they are
    product_slug = product_slug or request.GET.get("product")
    if product_slug is None:
        change_product = False
        if request.GET.get("q") == "change_product":
            change_product = True

        is_mobile_device = get_user_agent(request).is_mobile

        if is_mobile_device and not change_product:
            user_agent = request.META.get("HTTP_USER_AGENT", "")
            if product_slug := get_mobile_product_from_ua(user_agent):
                # redirect needed for InAAQMiddleware
                step_2 = reverse("questions.aaq_step2", args=[product_slug])
                return HttpResponseRedirect(step_2)

    # Return 404 if the products does not have an AAQ form or if it is archived
    product = None
    products_with_support = Product.active.filter(support_configs__is_active=True).filter(
        Q(support_configs__forum_config__isnull=False)
        | Q(support_configs__zendesk_config__isnull=False)
    )
    if product_slug:
        product = get_object_or_404(Product.active, slug=product_slug)

    selected = SupportAction()
    if step > 1:
        route = route_support(request, product)
        if step == 3 or request.method == "GET":
            selected = route.aaq_action
        if step == 3 and request.method == "POST":
            action = request.POST.get("support_action")
            if not route.allows(action, request.POST.get("coverage")):
                if action == ENTERPRISE_SUPPORT and not route.enterprise_support.eligible:
                    return render(
                        request,
                        "questions/enterprise_support_unavailable.html",
                        {
                            "current_product": product,
                            "product_url": reverse("products.product", args=[product.slug]),
                        },
                        status=403,
                    )
                messages.error(request, _("This form changed. Review it and submit again."))
                return HttpResponseRedirect(request.get_full_path())
            selected = route.select(action)

    if product and not selected.action and product not in products_with_support:
        raise Http404

    context = {
        "products": products_with_support,
        "current_product": product,
        "current_step": step,
        "host": Site.objects.get_current().domain,
        "is_loginless": is_loginless,
        "ga_content_group": f"aaq-step-{step}",
    }
    if step == 1:
        covered_products = get_professional_support_products(request)
        if covered_products:
            # Enterprise coverage needs no product support config.
            context["products"] = Product.active.filter(
                Q(pk__in=products_with_support.values("pk"))
                | Q(pk__in=[covered.pk for covered in covered_products])
            )
    if step > 1:
        aaq_context = set_aaq_context(request, product)

        support_type = selected.support_type or aaq_context.get("current_support_type")
        if selected.action:
            # A posted action can differ from the default that get_aaq_context presents.
            aaq_context["current_support_type"] = support_type

        # Handle missing config
        if support_type is None:
            messages.add_message(
                request,
                messages.ERROR,
                _(
                    "Support is not configured for {product}. Please contact an administrator."
                ).format(product=product.title),
            )
            return HttpResponseRedirect(reverse("products.product", args=[product.slug]))

        # Handle subscription-gated products
        if support_type == ProductSupportConfig.SUPPORT_TYPE_REQUIRE_LOGIN:
            return redirect_to_login(next=request.path, login_url=reverse("users.login"))

        if support_type == ProductSupportConfig.SUPPORT_TYPE_REDIRECT:
            redirect_product = route.product_support.config.unsubscribed_redirect_product
            messages.add_message(
                request,
                messages.WARNING,
                _(
                    "We couldn't find a {product} subscription on this account, so we've "
                    "redirected you to the {redirect_product} community forum instead. If "
                    "you subscribed with a different account, sign in with that one to "
                    "contact our support team."
                ).format(product=product.title, redirect_product=redirect_product.title),
            )
            return HttpResponseRedirect(aaq_context["redirect_url"])

        if support_type == ProductSupportConfig.SUPPORT_TYPE_HIDE:
            messages.add_message(
                request,
                messages.WARNING,
                _(
                    "We couldn't find a {product} subscription on this account. If you "
                    "subscribed with a different account, sign in with that one to contact "
                    "our support team."
                ).format(product=product.title),
            )
            return HttpResponseRedirect(reverse("products.product", args=[product.slug]))

        has_public_forum = aaq_context.get("has_public_forum", False)

        context["ga_products"] = f"/{product_slug}/"
        context["current_support_type"] = support_type
        context["can_switch"] = aaq_context.get("can_switch", False)
        context["SUPPORT_TYPE_FORUM"] = ProductSupportConfig.SUPPORT_TYPE_FORUM
        context["SUPPORT_TYPE_ZENDESK"] = ProductSupportConfig.SUPPORT_TYPE_ZENDESK
        context["support_action"] = selected.action
        context["coverage"] = selected.coverage

    if step == 2:
        topics = topics_for(request.user, product, parent=None)

        context["featured"] = get_featured_articles(
            product=product, locale=request.LANGUAGE_CODE, fetch_for_aaq=True
        )
        context["topics"] = build_topics_data(request, product, topics)

    elif step == 3:
        # First, check for redirection cases.
        if (
            (support_type == ProductSupportConfig.SUPPORT_TYPE_FORUM) and not has_public_forum
        ) or (
            (support_type == ProductSupportConfig.SUPPORT_TYPE_ZENDESK)
            and (request.LANGUAGE_CODE != settings.WIKI_DEFAULT_LANGUAGE)
            and not (
                selected.coverage and request.LANGUAGE_CODE in selected.coverage.contract.languages
            )
        ):
            if support_type == ProductSupportConfig.SUPPORT_TYPE_FORUM:
                message = _(
                    "The questions forum isn't available for {product} in {old_lang}, we "
                    "have redirected you to the {new_lang} questions forum."
                )
            else:
                message = _(
                    "Mozilla Support isn't available for {product} in {old_lang}, we "
                    "have redirected you to Mozilla Support in {new_lang}."
                )
            messages.add_message(
                request,
                messages.WARNING,
                message.format(
                    product=product.title,
                    old_lang=settings.LANGUAGES_DICT[request.LANGUAGE_CODE.lower()],
                    new_lang=settings.LANGUAGES_DICT[settings.WIKI_DEFAULT_LANGUAGE.lower()],
                ),
            )
            params = request.GET.copy()
            params["from_locale"] = request.LANGUAGE_CODE
            return HttpResponseRedirect(
                reverse(
                    "questions.aaq_step3",
                    locale=settings.WIKI_DEFAULT_LANGUAGE,
                    args=[product.slug],
                )
                + f"?{params.urlencode()}"
            )

        if (
            (from_locale := request.GET.get("from_locale"))
            and from_locale != request.LANGUAGE_CODE
            and product.questions_enabled(locale=from_locale)
        ):
            language = settings.LANGUAGES_DICT[from_locale.lower()]
            with translation.override(from_locale):
                context["localized_forum_link"] = {
                    "locale": from_locale,
                    "text": _("Continue in {language}").format(language=language),
                }

        context["next_url"] = next_url = get_next_url(request)

        context["cancel_url"] = next_url or (
            reverse("products.product", args=[product.slug])
            if is_loginless
            else reverse("questions.aaq_step2", args=[product_slug])
        )

        if support_type == ProductSupportConfig.SUPPORT_TYPE_ZENDESK:
            return zendesk_ticket(request, product, selected, context)

        form = NewQuestionForm(
            product=product,
            data=request.POST or None,
        )
        context["form"] = form
        # A subscriber may be asking here about a product that has its own support team.
        context["subscriber_support_products"] = [
            subscribed
            for subscribed in get_subscriber_support_products(request.user)
            if subscribed != product
        ]

        if form.is_valid() and not is_ratelimited(request, "aaq-day", "5/d"):
            question = form.save(
                user=request.user,
                locale=request.LANGUAGE_CODE,
                product=product,
            )

            if visits := get_kb_visited(request.session, product, question.topic):
                question.add_metadata(kb_visits_prior=json.dumps(visits))

            if form.cleaned_data.get("is_spam"):
                _add_to_moderation_queue(request, question)

            # Submitting the question counts as a vote
            question_vote(request, question.id)

            my_questions_url = reverse("users.questions", args=[request.user.username])
            messages.add_message(
                request,
                messages.SUCCESS,
                _(
                    "Done! Your question is now posted on the Mozilla community support forum. "
                    + "You can see your post anytime by visiting the {a_open}My Questions"
                    + "{a_close} page in your profile."
                ).format(a_open="<a href='" + my_questions_url + "'>", a_close="</a>"),
                extra_tags="safe",
            )

            request.session["aaq-final-step"] = True

            url = reverse("questions.details", kwargs={"question_id": question.id})
            return HttpResponseRedirect(url)

        if getattr(request, "limited", False):
            raise PermissionDenied

        user_ct = ContentType.objects.get_for_model(request.user)
        context["images"] = ImageAttachment.objects.filter(
            creator=request.user,
            content_type=user_ct,
        ).order_by("-id")[:IMG_LIMIT]

        if form.is_bound and (topic := form.cleaned_data.get("category")):
            # We've got invalid POST data, but the topic has been provided.
            # Let's set the proper GA4 event parameters on the submit button.
            context["submit_event_parameters"] = get_ga_submit_event_parameters_as_json(
                request.session, product, topic=topic
            )
        else:
            # We don't know the topic yet, since that's set via the form, so let's
            # start by providing default GA4 event parameters for the submit button.
            context["submit_event_parameters"] = get_ga_submit_event_parameters_as_json()

    return render(request, template, context)


def zendesk_ticket(request, product, selected, context):
    form = ZendeskForm(
        request.POST or None,
        product=product,
        zendesk_config=selected.zendesk_config,
        coverage=selected.coverage,
        user=request.user,
        initial={"country": request.headers.get("X-Client-Geo-Country-Name", "")},
    )
    group, rate = ("enterprise-ticket", "20/d") if selected.coverage else ("loginless", "3/d")
    if form.is_valid() and not is_ratelimited(request, group, rate):
        form.send(request.user)
        messages.add_message(
            request,
            messages.SUCCESS,
            _(
                "Thank you for reaching out to Mozilla Support. "
                "We're reviewing your submission and will send a confirmation email to {email} shortly."
            ).format(email=form.cleaned_data["email"]),
        )
        product_url = reverse("products.product", args=[product.slug])
        return HttpResponseRedirect(f"{product_url}#user-messages")

    if getattr(request, "limited", False):
        messages.add_message(
            request,
            messages.ERROR,
            _("You've exceeded the number of submissions for today."),
        )

    context.update(
        form=form,
        submit_event_parameters=get_ga_submit_event_parameters_as_json(request.session, product),
    )
    return render(request, "questions/new_question.html", context)


def aaq_step2(request, product_slug):
    """Step 2: The product is selected."""
    redirect_response = get_product_redirect_response(product_slug, aaq_step2)
    if redirect_response:
        return redirect_response

    return aaq(request, product_slug=product_slug, step=2)


def aaq_step3(request, product_slug):
    """Step 3: Show full question form."""
    redirect_response = get_product_redirect_response(product_slug, aaq_step3)
    if redirect_response:
        return redirect_response

    # This view can be called by htmx to set the GA4 event parameters on the submit
    # button of the new-question form whenever the category (topic) menu is changed.
    if ("hx-request" in request.headers) and (
        request.headers.get("hx-trigger-name") == "category"
    ):
        topic_id = request.GET.get("category")
        product = get_object_or_404(Product.active, slug=product_slug)
        topic = get_object_or_404(Topic.active.filter(products=product, in_aaq=True), pk=topic_id)
        response = HttpResponse(status=204)
        response["HX-Trigger"] = json.dumps(
            {
                "setQuestionSubmitEventParameters": {
                    "eventParameters": get_ga_submit_event_parameters_as_json(
                        request.session, product, topic=topic
                    )
                }
            }
        )
        return response

    # Since removing the @login_required decorator for MA form
    # need to catch unauthenticated, non-MA users here """
    referer = request.META.get("HTTP_REFERER", "")
    is_loginless = (product_slug in settings.LOGIN_EXCEPTIONS) and any(
        uri in referer
        for uri in settings.MOZILLA_ACCOUNT_ARTICLES
        + [
            path.removeprefix(f"/{request.LANGUAGE_CODE}")
            for path in (
                reverse("users.auth"),
                reverse("questions.aaq_step3", args=[product_slug]),
            )
        ]
    )

    if not (is_loginless or request.user.is_authenticated):
        return redirect_to_login(next=request.path, login_url=reverse("users.login"))

    return aaq(
        request,
        is_loginless=is_loginless,
        product_slug=product_slug,
        step=3,
    )


@require_http_methods(["GET", "POST"])
@login_required
def edit_question(request, question_id):
    """Edit a question."""
    question = get_object_or_404(Question, pk=question_id)
    user = request.user

    if not question.allows_edit(user):
        raise PermissionDenied

    ct = ContentType.objects.get_for_model(question)
    images = ImageAttachment.objects.filter(content_type=ct, object_id=question.pk)

    if request.headers.get("x-requested-with") == "XMLHttpRequest" and request.method == "POST":
        data = json.loads(request.body)
        new_topic_id = data.get("topic")
        try:
            new_topic = Topic.objects.get(id=new_topic_id)
        except Topic.DoesNotExist:
            return JsonResponse({"error": "Topic not found"}, status=404)

        if new_topic != question.topic:
            existing_tags = SumoTag.objects.active().filter(name=question.topic.slug)
            question.tags.remove(*existing_tags)
            question.topic = new_topic
            question.update_topic_counter += 1
            question.save()
            question.auto_tag()

        return JsonResponse(
            {"updated_topic": pgettext("DB: products.Topic.title", new_topic.title)}
        )

    initial_data = {
        "title": question.title,
        "content": question.content,
        **question.metadata,
    }

    form = EditQuestionForm(
        data=request.POST or None,
        product=question.product,
        initial=initial_data,
    )

    if form.is_valid():
        question.remove_auto_tags()

        question.title = form.cleaned_data["title"]
        question.content = form.cleaned_data["content"]
        question.updated_by = user
        question.save(update=True)

        if form.cleaned_data.get("is_spam"):
            _add_to_moderation_queue(request, question)

        # TODO: Factor all this stuff up from here and new_question into
        # the form, which should probably become a ModelForm.
        question.clear_mutable_metadata()
        question.add_metadata(**form.cleaned_metadata)

        question.auto_tag()

        return HttpResponseRedirect(
            reverse("questions.details", kwargs={"question_id": question.id})
        )

    context = {
        "question": question,
        "form": form,
        "images": images,
        "current_product": question.product,
    }

    return render(request, "questions/edit_question.html", context)


@require_POST
@login_required
@ratelimit("answer-min", "4/m")
@ratelimit("answer-day", "100/d")
def reply(request, question_id):
    """Post a new answer to a question."""
    question = get_object_or_404(Question, pk=question_id, is_spam=False)
    answer_preview = None

    if not question.allows_new_answer(request.user):
        raise PermissionDenied

    form = AnswerForm(request.POST, **{"user": request.user, "question": question})

    if form.is_valid() and not request.limited:
        answer = Answer(
            question=question,
            creator=request.user,
            content=form.cleaned_data["content"],
        )
        if "preview" in request.POST:
            answer_preview = answer
        else:
            if form.cleaned_data.get("is_spam"):
                _add_to_moderation_queue(request, answer)
            else:
                answer.save()

            ans_ct = ContentType.objects.get_for_model(answer)
            # Move over to the answer all of the images I added to the
            # reply form
            user_ct = ContentType.objects.get_for_model(request.user)
            up_images = ImageAttachment.objects.filter(creator=request.user, content_type=user_ct)
            up_images.update(content_type=ans_ct, object_id=answer.id)

            # Handle needsinfo tag
            if "needsinfo" in request.POST:
                question.set_needs_info()
            elif "clear_needsinfo" in request.POST:
                question.unset_needs_info()

            if Setting.get_for_user(request.user, "questions_watch_after_reply"):
                QuestionReplyEvent.notify(request.user, question)

            return HttpResponseRedirect(answer.get_absolute_url())

    return question_details(
        request, question_id=question_id, form=form, answer_preview=answer_preview
    )


@require_http_methods(["GET", "POST"])
def solve(request, question_id, answer_id):
    """Accept an answer as the solution to the question."""

    if not (
        ((request.method == "GET") and (watch_secret := request.GET.get("watch", None)))
        or (
            (request.method == "POST")
            and (request.user.is_authenticated and request.user.is_active)
        )
    ):
        return HttpResponseForbidden()

    question = get_object_or_404(Question, pk=question_id, is_spam=False)

    if request.method == "GET":
        # This was clicked from an email.
        try:
            watch = Watch.objects.get(
                secret=watch_secret, event_type="question reply", user=question.creator
            )
            # Create a new secret.
            distinguishable_letters = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRTUVWXYZ"
            new_secret = "".join(random.choice(distinguishable_letters) for x in range(10))
            watch.update(secret=new_secret)
            request.user = question.creator
        except Watch.DoesNotExist:
            # The provided watch secret is invalid.
            return HttpResponseForbidden()

    answer = get_object_or_404(Answer, pk=answer_id, question=question, is_spam=False)

    if not question.allows_solve(request.user):
        raise PermissionDenied

    if question.creator != request.user and not request.user.has_perm("questions.change_solution"):
        return HttpResponseForbidden()

    if not question.solution:
        question.set_solution(answer, request.user)

        messages.add_message(request, messages.SUCCESS, _("Thank you for choosing a solution!"))
    else:
        # The question was already solved.
        messages.add_message(request, messages.ERROR, _("This question already has a solution."))

    return HttpResponseRedirect(question.get_absolute_url())


@require_POST
@login_required
def unsolve(request, question_id, answer_id):
    """Accept an answer as the solution to the question."""
    question = get_object_or_404(Question, pk=question_id)
    get_object_or_404(Answer, pk=answer_id)

    if not question.allows_unsolve(request.user):
        raise PermissionDenied

    if question.creator != request.user and not request.user.has_perm("questions.change_solution"):
        return HttpResponseForbidden()

    question.solution = None
    question.save()

    messages.add_message(request, messages.SUCCESS, _("The solution was undone successfully."))

    return HttpResponseRedirect(question.get_absolute_url())


def vote_is_ratelimited(request, action):
    """Apply the multi-window vote limits; return True if any window is exceeded."""
    rates = (
        settings.VOTE_RATELIMITS
        if request.user.is_authenticated
        else settings.ANON_VOTE_RATELIMITS
    )
    limited = False
    for rate in rates:
        if is_ratelimited(request, action, rate):
            limited = True
    return limited


@require_POST
def question_vote(request, question_id):
    """I have this problem too."""
    question = get_object_or_404(Question, pk=question_id, is_spam=False)

    if not question.editable:
        raise PermissionDenied

    if not question.has_voted(request):
        if vote_is_ratelimited(request, "question-vote"):
            msg = _("You've hit your voting limit for now. Please try again later.")
            if request.headers.get("x-requested-with") == "XMLHttpRequest":
                return HttpResponse(json.dumps({"message": str(msg), "ignored": True}))
            messages.add_message(request, messages.WARNING, msg)
            return HttpResponseRedirect(question.get_absolute_url())

        vote = QuestionVote(question=question)

        if request.user.is_authenticated:
            vote.creator = request.user
        else:
            vote.anonymous_id = request.anonymous.anonymous_id

        vote.save()

        if "referrer" in request.GET:
            referrer = request.GET.get("referrer")
            vote.add_metadata("referrer", referrer)

            if referrer == "search" and "query" in request.GET:
                vote.add_metadata("query", request.GET.get("query"))

        ua = request.META.get("HTTP_USER_AGENT")
        if ua:
            vote.add_metadata("ua", ua)

        if request.headers.get("x-requested-with") == "XMLHttpRequest":
            tmpl = "questions/includes/question_vote_thanks.html"
            form = _init_watch_form(request)
            html = render_to_string(
                tmpl,
                {
                    "question": question,
                    "user": request.user,
                    "watch_form": form,
                },
            )

            return HttpResponse(json.dumps({"html": html}))

    # We've already voted, so don't do anything.
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return HttpResponse(json.dumps({"ignored": True}))

    return HttpResponseRedirect(question.get_absolute_url())


@require_POST
@login_required
def answer_vote(request, question_id, answer_id):
    """Vote for Helpful/Not Helpful answers"""
    answer = get_object_or_404(
        Answer,
        pk=answer_id,
        question=question_id,
        is_spam=False,
        question__is_spam=False,
    )

    if not answer.question.editable:
        raise PermissionDenied

    if not answer.has_voted(request):
        if vote_is_ratelimited(request, "answer-vote"):
            msg = _("You've hit your voting limit for now. Please try again later.")
            if request.headers.get("x-requested-with") == "XMLHttpRequest":
                return HttpResponse(json.dumps({"message": msg, "ignored": True}))
            messages.add_message(request, messages.WARNING, msg)
            return HttpResponseRedirect(answer.get_absolute_url())

        vote = AnswerVote(answer=answer, creator=request.user)

        if "helpful" in request.POST:
            vote.helpful = True
            message = _("Glad to hear it!")
        else:
            message = _("Sorry to hear that.")

        vote.save()

        if "referrer" in request.GET:
            referrer = request.GET.get("referrer")
            vote.add_metadata("referrer", referrer)

            if referrer == "search" and "query" in request.GET:
                vote.add_metadata("query", request.GET.get("query"))

        ua = request.META.get("HTTP_USER_AGENT")
        if ua:
            vote.add_metadata("ua", ua)
    else:
        message = _("You already voted on this reply.")

    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return HttpResponse(json.dumps({"message": message}))

    return HttpResponseRedirect(answer.get_absolute_url())


@permission_required("questions.tag_question")
def add_tag(request, question_id):
    """Add a (case-insensitive) tag to question.

    If the question already has the tag, do nothing.

    """
    # If somebody hits Return in the address bar after provoking an error from
    # the add form, nicely send them back to the question:
    if request.method == "GET":
        return HttpResponseRedirect(reverse("questions.details", args=[question_id]))

    try:
        _, canonical_name = _add_tag(request, question_id)
    except SumoTag.DoesNotExist:
        template_data = _answers_data(request, question_id)
        template_data["tag_adding_error"] = UNAPPROVED_TAG
        template_data["tag_adding_value"] = request.POST.get("tag-name", "")
        return render(request, "questions/question_details.html", template_data)

    if canonical_name:  # success
        return HttpResponseRedirect(reverse("questions.details", args=[question_id]))

    # No tag provided
    template_data = _answers_data(request, question_id)
    template_data["tag_adding_error"] = NO_TAG
    return render(request, "questions/question_details.html", template_data)


@permission_required("questions.tag_question")
@require_POST
def add_tag_async(request, question_id):
    """Add a (case-insensitive) tag to question asyncronously. Return empty.

    If the question already has the tag, do nothing.
    """

    if request.content_type == "application/json":
        tag_ids = json.loads(request.body).get("tags", [])
        _, tags = _add_tag(request, question_id, tag_ids)
        if not tags:
            return JsonResponse({"error": "Some tags do not exist or are invalid"}, status=400)
        return JsonResponse({"message": "Tags updated successfully.", "data": {"tags": tags}})

    try:
        question, canonical_name = _add_tag(request, question_id)
    except SumoTag.DoesNotExist:
        return HttpResponse(
            json.dumps({"error": str(UNAPPROVED_TAG)}), content_type="application/json", status=400
        )

    if canonical_name:
        tag = SumoTag.objects.get(name=canonical_name)
        tag_url = urlparams(
            reverse("questions.list", args=[question.product_slug]), tagged=tag.slug
        )
        data = {"canonicalName": canonical_name, "tagUrl": tag_url}
        return HttpResponse(json.dumps(data), content_type="application/json")

    return HttpResponse(
        json.dumps({"error": str(NO_TAG)}), content_type="application/json", status=400
    )


@permission_required("questions.tag_question")
@require_POST
def remove_tag(request, question_id):
    """Remove a (case-insensitive) tag from question.

    Expects a POST with the tag name embedded in a field name, like
    remove-tag-tagNameHere. If question doesn't have that tag, do nothing.

    """
    prefix = "remove-tag-"
    names = [k for k in request.POST if k.startswith(prefix)]
    if names:
        name = names[0][len(prefix) :]
        question = get_object_or_404(Question, pk=question_id)
        question.tags.remove(name)

    return HttpResponseRedirect(reverse("questions.details", args=[question_id]))


@permission_required("questions.tag_question")
@require_POST
def remove_tag_async(request, question_id):
    """Remove a (case-insensitive) tag from question.

    If question doesn't have that tag, do nothing. Return value is JSON.

    """

    question = get_object_or_404(Question, pk=question_id)
    if request.content_type == "application/json":
        data = json.loads(request.body)
        tag_id = data.get("tagId")

        try:
            tag = SumoTag.objects.get(id=tag_id)
        except SumoTag.DoesNotExist:
            return JsonResponse({"error": "Tag does not exist."}, status=400)

        question.tags.remove(tag)
        return JsonResponse({"message": f"Tag '{tag.name}' removed successfully."})

    name = request.POST.get("name")
    if name:
        question.tags.remove(name)
        return HttpResponse("{}", content_type="application/json")
    return HttpResponseBadRequest(
        json.dumps({"error": str(NO_TAG)}), content_type="application/json"
    )


@permission_required("flagit.can_moderate")
@require_POST
def mark_spam(request):
    """Mark a question or an answer as spam"""
    if request.POST.get("question_id"):
        question_id = request.POST.get("question_id")
        obj = get_object_or_404(Question, pk=question_id)
    else:
        answer_id = request.POST.get("answer_id")
        obj = get_object_or_404(Answer, pk=answer_id)
        question_id = obj.question.id

    obj.mark_as_spam(request.user)

    return HttpResponseRedirect(reverse("questions.details", kwargs={"question_id": question_id}))


@permission_required("flagit.can_moderate")
@require_POST
def unmark_spam(request):
    """Unmark a question or an answer as spam"""
    if request.POST.get("question_id"):
        question_id = request.POST.get("question_id")
        obj = get_object_or_404(Question, pk=question_id)
    else:
        answer_id = request.POST.get("answer_id")
        obj = get_object_or_404(Answer, pk=answer_id)
        question_id = obj.question.id

    obj.is_spam = False
    obj.marked_as_spam = None
    obj.marked_as_spam_by = None
    obj.save()

    return HttpResponseRedirect(reverse("questions.details", kwargs={"question_id": question_id}))


@login_required
def delete_question(request, question_id):
    """Delete a question"""
    question = get_object_or_404(Question, pk=question_id)

    if not question.allows_delete(request.user):
        raise PermissionDenied

    if request.method == "GET":
        # Render the confirmation page
        return render(request, "questions/confirm_question_delete.html", {"question": question})

    # Capture the product slug to build the questions.list url below.
    product = question.product_slug

    # Handle confirm delete form POST
    log.warning("User {} is deleting question with id={}".format(request.user, question.id))
    question.delete()

    return HttpResponseRedirect(reverse("questions.list", args=[product]))


@login_required
def delete_answer(request, question_id, answer_id):
    """Delete an answer"""
    answer = get_object_or_404(Answer, pk=answer_id, question=question_id)

    if not answer.allows_delete(request.user):
        raise PermissionDenied

    if request.method == "GET":
        # Render the confirmation page
        return render(request, "questions/confirm_answer_delete.html", {"answer": answer})

    # Handle confirm delete form POST
    log.warning("User {} is deleting answer with id={}".format(request.user, answer.id))
    answer.delete()

    return HttpResponseRedirect(reverse("questions.details", args=[question_id]))


@require_POST
@login_required
def lock_question(request, question_id):
    """Lock or unlock a question"""
    question = get_object_or_404(Question, pk=question_id)

    if not question.allows_lock(request.user):
        raise PermissionDenied

    question.is_locked = not question.is_locked
    log.info(
        "User {} set is_locked={} on question with id={} ".format(
            request.user, question.is_locked, question.id
        )
    )
    question.save()

    return HttpResponseRedirect(question.get_absolute_url())


@require_POST
@login_required
def archive_question(request, question_id):
    """Archive or unarchive a question"""
    question = get_object_or_404(Question, pk=question_id)

    if not question.allows_archive(request.user):
        raise PermissionDenied

    question.is_archived = not question.is_archived
    log.info(
        "User {} set is_archived={} on question with id={} ".format(
            request.user, question.is_archived, question.id
        )
    )
    question.save()

    return HttpResponseRedirect(question.get_absolute_url())


@login_required
def edit_answer(request, question_id, answer_id):
    """Edit an answer."""
    answer = get_object_or_404(Answer, pk=answer_id, question=question_id)
    answer_preview = None

    if not answer.allows_edit(request.user):
        raise PermissionDenied

    if request.method == "GET":
        form = AnswerForm({"content": answer.content}, user=request.user)
        return render(request, "questions/edit_answer.html", {"form": form, "answer": answer})

    form = AnswerForm(request.POST, **{"user": request.user})

    if form.is_valid():
        answer.content = form.cleaned_data["content"]
        answer.updated_by = request.user
        if "preview" in request.POST:
            answer.updated = timezone.now()
            answer_preview = answer
        else:
            log.warning("User {} is editing answer with id={}".format(request.user, answer.id))

            if form.cleaned_data.get("is_spam"):
                _add_to_moderation_queue(request, answer)
            else:
                answer.save()

            return HttpResponseRedirect(answer.get_absolute_url())

    return render(
        request,
        "questions/edit_answer.html",
        {"form": form, "answer": answer, "answer_preview": answer_preview},
    )


@require_POST
@ratelimit("watch-question", "10/d")
def watch_question(request, question_id):
    """Start watching a question for replies or solution."""

    if request.limited:
        msg = _(
            "We were unable to register your request. You've exceeded the "
            "limit for the number of questions allowed to watch in a day. "
            "Please try again tomorrow."
        )
        if request.headers.get("x-requested-with") == "XMLHttpRequest":
            return HttpResponse(json.dumps({"message": msg, "ignored": True}))

        messages.add_message(request, messages.ERROR, msg)
        return HttpResponseRedirect(
            reverse("questions.details", kwargs={"question_id": question_id})
        )

    question = get_object_or_404(Question, pk=question_id, is_spam=False)

    form = WatchQuestionForm(request.user, request.POST)

    # Process the form
    msg = None
    if form.is_valid():
        user_or_email = (
            request.user if request.user.is_authenticated else form.cleaned_data["email"]
        )
        try:
            if form.cleaned_data["event_type"] == "reply":
                QuestionReplyEvent.notify(user_or_email, question)
            else:
                QuestionSolvedEvent.notify(user_or_email, question)
        except ActivationRequestFailed:
            msg = _("Could not send a message to that email address.")

    # Respond to ajax request
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        if form.is_valid():
            msg = msg or (
                _("You will be notified of updates by email.")
                if request.user.is_authenticated
                else _("You should receive an email shortly to confirm your subscription.")
            )
            return HttpResponse(json.dumps({"message": msg}))

        if request.POST.get("from_vote"):
            tmpl = "questions/includes/question_vote_thanks.html"
        else:
            tmpl = "questions/includes/email_subscribe.html"

        html = render_to_string(
            tmpl, context={"question": question, "watch_form": form}, request=request
        )
        return HttpResponse(json.dumps({"html": html}))

    if msg:
        messages.add_message(request, messages.ERROR, msg)

    return HttpResponseRedirect(question.get_absolute_url())


@require_POST
@login_required
def unwatch_question(request, question_id):
    """Stop watching a question."""
    question = get_object_or_404(Question, pk=question_id)
    QuestionReplyEvent.stop_notifying(request.user, question)
    QuestionSolvedEvent.stop_notifying(request.user, question)
    return HttpResponseRedirect(question.get_absolute_url())


@require_GET
def unsubscribe_watch(request, watch_id, secret):
    """Stop watching a question, for anonymous users."""
    watch = get_object_or_404(Watch, pk=watch_id)
    question = watch.content_object
    success = False
    if watch.secret == secret and isinstance(question, Question):
        user_or_email = watch.user or watch.email
        QuestionReplyEvent.stop_notifying(user_or_email, question)
        QuestionSolvedEvent.stop_notifying(user_or_email, question)
        success = True

    return render(
        request,
        "questions/unsubscribe_watch.html",
        {"question": question, "success": success},
    )


@require_GET
def activate_watch(request, watch_id, secret):
    """Activate watching a question."""
    watch = get_object_or_404(Watch, pk=watch_id)
    question = watch.content_object
    if watch.secret == secret and isinstance(question, Question):
        watch.activate().save()

    return render(
        request,
        "questions/activate_watch.html",
        {
            "question": question,
            "unsubscribe_url": reverse("questions.unsubscribe", args=[watch_id, secret]),
            "is_active": watch.is_active,
        },
    )


@login_required
@require_POST
def answer_preview_async(request):
    """Create an HTML fragment preview of the posted wiki syntax."""
    answer = Answer(creator=request.user, content=request.POST.get("content", ""))
    template = "questions/includes/answer_preview.html"

    question_id = request.POST.get("slug", "").split("/")[-1]
    question = None

    if question_id and question_id.isdigit():
        try:
            question = Question.objects.get(pk=question_id)
        except Question.DoesNotExist:
            pass

    return render(request, template, {"answer_preview": answer, "question": question})


def metrics(request, locale_code=None):
    """The Support Forum metrics dashboard."""
    template = "questions/metrics.html"

    product = request.GET.get("product")
    if product:
        product = get_object_or_404(Product, slug=product)

    data = {
        "current_locale": locale_code,
        "product": product,
        "products": Product.active.filter(visible=True),
    }

    return render(request, template, data)


def _answers_data(request, question_id, form=None, watch_form=None, answer_preview=None):
    """Return a map of the minimal info necessary to draw an answers page."""
    question = get_object_or_404(
        Question.objects.select_related(
            "creator",
            "updated_by",
            "last_answer",
            "last_answer__creator",
            "solution",
            "marked_as_spam_by",
            "taken_by",
            "product",
            "topic",
        ).prefetch_related("tags", "metadata_set"),
        pk=question_id,
    )
    answers_ = question.answers.all()

    if not request.user.has_perm("flagit.can_moderate"):
        answers_ = answers_.filter(is_spam=False)

    answers_ = paginate(request, answers_, per_page=config.ANSWERS_PER_PAGE)
    feed_urls = (
        (
            reverse("questions.answers.feed", kwargs={"question_id": question_id}),
            AnswersFeed().title(question),
        ),
    )

    frequencies = dict(FREQUENCY_CHOICES)

    is_watching_question = request.user.is_authenticated and (
        QuestionReplyEvent.is_notifying(request.user, question)
        or QuestionSolvedEvent.is_notifying(request.user, question)
    )

    # Sort the tags without modifying the query, so we ensure that
    # the prefetch cache is used.
    tags = sorted(question.tags.all(), key=lambda t: t.name)

    return {
        "question": question,
        "product": question.product,
        "topic": question.topic,
        "answers": answers_,
        "form": form or AnswerForm(),
        "answer_preview": answer_preview,
        "watch_form": watch_form or _init_watch_form(request, "reply"),
        "feeds": feed_urls,
        "crash_id_label": CRASH_ID_LABEL,
        "frequency_label": FREQUENCY_LABEL,
        "frequencies": frequencies,
        "started_label": STARTED_LABEL,
        "plugins_label": PLUGINS_LABEL,
        "is_watching_question": is_watching_question,
        "tags": tags,
        "tag_ids": {t.id for t in tags},
        "can_tag": request.user.has_perm("questions.tag_question"),
        "can_create_tags": request.user.has_perm("taggit.add_tag"),
    }


def _add_tag(
    request: HttpRequest, question_id: int, tag_ids: list[int] | None = None
) -> tuple[Question | None, list[str] | str | None]:
    """Add tags to a question by tag IDs or tag name.

    If tag_ids is provided, adds tags with those IDs to the question.
    Otherwise looks for tag name in request.POST['tag-name'].

    Returns a tuple of (question, tag_names) if successful.
    Returns (None, None) if no valid tags found or SumoTag.DoesNotExist raised.
    """

    question = get_object_or_404(Question, pk=question_id)
    if tag_ids:
        sumo_tags = SumoTag.objects.active().filter(id__in=tag_ids)
        if len(tag_ids) != len(sumo_tags):
            return None, None
        question.tags.add(*sumo_tags)
        return question, list(sumo_tags.values_list("name", flat=True))

    if tag_name := request.POST.get("tag-name", "").strip():
        # This raises SumoTag.DoesNotExist if the tag doesn't exist.
        canonical_name = add_existing_tag(tag_name, question.tags)

        return question, canonical_name

    return None, None


# Initialize a WatchQuestionForm
def _init_watch_form(request, event_type="solution"):
    initial = {"event_type": event_type}
    return WatchQuestionForm(request.user, initial=initial)


def _add_to_moderation_queue(request, instance):
    instance.is_spam = True
    instance.save()

    flag = FlaggedObject(
        content_type=ContentType.objects.get_for_model(instance),
        object_id=instance.id,
        reason="spam",
        notes="Automatically flagged at creation and marked as spam.",
        creator=request.user,
    )
    flag.save()

    messages.add_message(
        request,
        messages.WARNING,
        _("A moderator must manually approve your post before it will be visible."),
    )
