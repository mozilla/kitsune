import json
import logging
from datetime import timedelta
from functools import wraps

import waffle
from django.conf import settings
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import pgettext
from django.views.decorators.cache import cache_page

from kitsune import search as constants
from kitsune.products.models import Product, ProductSupportConfig
from kitsune.retrieval.access import PRIMARY_DATABASE
from kitsune.retrieval.query import KB_SOURCE
from kitsune.search.base import SumoSearchPaginator
from kitsune.search.forms import SimpleSearchForm
from kitsune.search.hybrid import run_hybrid_search, sources_for_where
from kitsune.search.search import CompoundSearch, QuestionSearch, WikiSearch
from kitsune.search.utils import locale_or_default
from kitsune.sumo.api_utils import JSONRenderer
from kitsune.sumo.templatetags.jinja_helpers import Paginator as PaginatorRenderer
from kitsune.sumo.urlresolvers import reverse
from kitsune.sumo.utils import (
    build_paged_url,
    get_aaq_context,
    get_aaq_url,
    has_support_action,
    in_staff_group,
    mark_private,
    paginate,
)
from kitsune.users.utils import user_is_contributor
from kitsune.wiki.facets import documents_for
from kitsune.wiki.managers import effective_group_ids, has_private_kb_access
from kitsune.wiki.models import Audience

log = logging.getLogger("k.search")


def cache_control(resp, cache_period):
    """Inserts cache/expires headers"""
    resp["Cache-Control"] = "max-age=%s" % (cache_period * 60)
    resp["Expires"] = (timezone.now() + timedelta(minutes=cache_period)).strftime(
        "%A, %d %B %Y %H:%M:%S GMT"
    )
    return resp


@cache_page(60 * 60 * 168)  # 1 week.
def opensearch_plugin(request):
    """Render an OpenSearch Plugin."""
    host = "{}://{}".format("https" if request.is_secure() else "http", request.get_host())

    response = render(
        request,
        "search/plugin.html",
        {"host": host, "locale": request.LANGUAGE_CODE},
        content_type="application/opensearchdescription+xml",
    )
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


def _fallback_results(user, locale, product_slugs):
    """Return the top 20 articles by votes for the given product(s)."""
    products = []
    for slug in product_slugs:
        try:
            p = Product.active.get(slug=slug)
            products.append(p)
        except Product.DoesNotExist:
            pass

    docs, fallback = documents_for(user, locale, products=products)
    docs = docs + (fallback or [])

    return docs[:20]


def _get_product_title(product_title):
    product = Product.active.filter(slug__in=product_title).first()
    if product:
        product_titles = [pgettext("DB: products.Product.title", product.title)]
    else:
        product_titles = [_("All Products")]
    return product, product_titles


def _private_access_headers(view):
    """Keep the responses of viewers with private KB access out of caches and referrers."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        response = view(request, *args, **kwargs)
        if has_private_kb_access(request.user):
            mark_private(response)
        return response

    return wrapper


@_private_access_headers
def simple_search(request):
    is_json = request.GET.get("format") == "json"
    # Retrieval authorizes against the primary; cache the membership from there first.
    effective_group_ids(request.user, using=PRIMARY_DATABASE)
    search_form = SimpleSearchForm(request.GET, auto_id=False, user=request.user)

    if not search_form.is_valid():
        if not is_json:
            return render(
                request,
                "search/form.html",
                {
                    "search_form": search_form,
                    "suppress_analytics": has_private_kb_access(request.user),
                },
            )
        return HttpResponse(
            json.dumps({"error": _("Invalid search data.")}),
            content_type="application/json",
            status=400,
            headers={"X-Robots-Tag": "noindex"},
        )

    cleaned = search_form.cleaned_data
    knowledge_base = cleaned["kb"]

    # get language
    language = locale_or_default(cleaned["language"] or request.LANGUAGE_CODE)
    lang_name = settings.LANGUAGES_DICT.get(language.lower()) or ""

    # get product and product titles
    product, product_titles = _get_product_title(cleaned["product"])

    has_answers = cleaned["replies"] != "none"

    hybrid = None
    # The form still accepts the legacy discussion value, which retrieval does not index.
    use_hybrid = waffle.switch_is_active("retrieval-hybrid-search") and (
        knowledge_base is not None or cleaned["w"] != constants.WHERE_DISCUSSION
    )
    if use_hybrid:
        try:
            page_number = int(request.GET.get("page", 1))
        except ValueError:
            page_number = 1
        max_page = settings.RETRIEVAL_MAX_PAGE_OFFSET // settings.SEARCH_RESULTS_PER_PAGE + 1
        page_number = min(max(page_number, 1), max_page)
        hybrid = run_hybrid_search(
            request,
            query=cleaned["q"],
            locale=language,
            sources=(
                frozenset({KB_SOURCE}) if knowledge_base else sources_for_where(cleaned["w"])
            ),
            product_id=product.id if product else None,
            page=page_number,
            knowledge_base=knowledge_base,
            with_private_block=has_private_kb_access(request.user),
            has_answers=has_answers,
        )
        page = None
        results = list(hybrid.results)
        if page_number > 1 and not results:
            redirect_params = request.GET.copy()
            redirect_params["page"] = 1
            return HttpResponseRedirect(f"{request.path}?{redirect_params.urlencode()}")
        total = (hybrid.approximate_total if results else 0) + hybrid.private_block_count
    elif knowledge_base is not None:
        # The legacy index can't filter by KB, and a scoped search must never broaden.
        page = paginate(request, [], per_page=settings.SEARCH_RESULTS_PER_PAGE)
        total = 0
        results = []
    else:
        search = CompoundSearch()
        if cleaned["w"] & constants.WHERE_WIKI:
            search.add(WikiSearch(query=cleaned["q"], locale=language, product=product))
        if cleaned["w"] & constants.WHERE_SUPPORT:
            search.add(
                QuestionSearch(
                    query=cleaned["q"], locale=language, product=product, has_answers=has_answers
                )
            )

        page = paginate(
            request,
            search,
            per_page=settings.SEARCH_RESULTS_PER_PAGE,
            paginator_cls=SumoSearchPaginator,
        )
        total = search.total
        results = search.results

    hybrid_pagination = (
        {
            "number": hybrid.page,
            "has_next": hybrid.has_next and bool(results) and hybrid.page < max_page,
            "has_previous": hybrid.has_previous,
        }
        if hybrid
        else None
    )

    # generate fallback results if necessary, never broadening a KB-scoped search
    fallback_results = None
    if total == 0 and knowledge_base is None:
        fallback_results = _fallback_results(request.user, language, cleaned["product"])

    knowledge_bases = []
    if use_hybrid:
        knowledge_bases = list(Audience.objects.listed_for(request.user))
        if knowledge_base is not None and knowledge_base not in knowledge_bases:
            # Staff can open any listed KB, but list only their own beside the selected one.
            knowledge_bases = sorted(
                [*knowledge_bases, knowledge_base],
                key=lambda kb: (kb.is_public, kb.name.casefold()),
            )

    data = {
        "num_results": total,
        "results": results,
        "fallback_results": fallback_results,
        "product_titles": ", ".join(product_titles),
        "q": cleaned["q"],
        "w": cleaned["w"],
        "lang_name": lang_name,
        "products": Product.active.filter(visible=True),
        "total_is_approximate": hybrid is not None,
        "pagination": hybrid_pagination,
        "pagination_url": build_paged_url(request) if hybrid else None,
        "knowledge_bases": [
            {"slug": kb.slug, "name": kb.name, "is_private": not kb.is_public}
            for kb in knowledge_bases
        ],
        "kb": knowledge_base.slug if knowledge_base else None,
        "replies": cleaned["replies"] or None,
        "show_replies_filter": (
            knowledge_base is None
            and bool(cleaned["w"] & constants.WHERE_SUPPORT)
            and (
                request.user.is_superuser
                or user_is_contributor(request.user)
                or in_staff_group(request.user)
            )
        ),
        "private_block": hybrid.private_block if hybrid else (),
        "private_block_heading": hybrid.private_block_heading if hybrid else None,
    }

    if not is_json:
        data.update(
            {
                "product": product,
                "pages": page,
                "search_form": search_form,
                "suppress_analytics": has_private_kb_access(request.user),
            }
        )
        return render(request, "search/results.html", data)

    # create results dictionary for instant search
    data.update(
        {
            "total": total,
            "products": [
                {"slug": p.slug, "title": pgettext("DB: products.Product.title", p.title)}
                for p in data["products"]
            ],
            "pagination": hybrid_pagination if hybrid else _make_pagination(page),
        }
    )
    if product:
        data["product"] = product.slug
    if not results:
        data["message"] = constants.NO_MATCH

    # Compute the support AAQ URL for the "Still need help?" card.
    # Its presence/absence controls whether the card is shown.
    is_ticketed = False
    support_aaq_url = None
    if not settings.READ_ONLY:
        if product:
            aaq_context = get_aaq_context(request, product)
            if has_support_action(aaq_context):
                support_aaq_url = get_aaq_url(aaq_context)
                support_type = aaq_context["current_support_type"]
                is_ticketed = support_type == ProductSupportConfig.SUPPORT_TYPE_ZENDESK
        else:
            support_aaq_url = reverse("questions.aaq_step1")
    data["support_aaq_url"] = support_aaq_url
    data["is_ticketed"] = is_ticketed

    json_data = JSONRenderer().render(data)
    return HttpResponse(
        json_data, content_type="application/json", headers={"X-Robots-Tag": "noindex, nofollow"}
    )


def _make_pagination(page):
    jinja_paginator = PaginatorRenderer(page)
    return {
        "number": page.number,
        "num_pages": page.paginator.num_pages,
        "has_next": page.has_next(),
        "has_previous": page.has_previous(),
        "page_range": jinja_paginator.pager.page_range,
        "dotted_upper": jinja_paginator.pager.dotted_upper,
        "dotted_lower": jinja_paginator.pager.dotted_lower,
    }
