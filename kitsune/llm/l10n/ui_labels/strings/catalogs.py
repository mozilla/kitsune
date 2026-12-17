"""Look up the owners' strings: which have a label's text, and what they say in a locale."""

from collections import defaultdict
from collections.abc import Iterable
from typing import Literal

from django.conf import settings
from django.db import connection
from django.db.models import F, Func, JSONField, TextField, Value
from django.db.models.functions import Cast

from kitsune.llm.l10n.ui_labels.text import loosen, normalize
from kitsune.llm.models import UIStringCatalog

# Unpacks each catalog once, however many strings we ask for. Looking them up one
# by one would unpack it once per string.
BY_STRING_ID = """
    SELECT string.key, string.value
    FROM llm_uistringcatalog AS catalog, jsonb_each_text(catalog.{field}) AS string
    WHERE catalog.owner = %s AND catalog.locale = %s AND string.key = ANY(%s)
"""


def get_strings_with_text(texts: Iterable[str]) -> dict[str, dict[str, list[dict]]]:
    """
    Find the strings that have a label's text, for each owner that has any.

    The answer is {owner: {text: strings}}, each string with its ID and its text.
    A string matches when its text is the label's, letter for letter. Only when an
    owner has none like that do its strings that differ in case, in "&" for "and", or
    in their last punctuation mark match.
    """
    texts = sorted(set(texts))
    # One lookup by key for each text. Naming the key as text keeps Postgres from
    # reading a label like "2" as a position in a list.
    lookups = {
        f"text{number}": Func(
            F("strings_by_text"),
            Cast(Value(loosen(text)), TextField()),
            template="(%(expressions)s)",
            arg_joiner=" -> ",
            output_field=JSONField(),
        )
        for number, text in enumerate(texts)
    }
    # An owner's strings can come from several sources, each with its own English catalog.
    loose: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    catalogs = UIStringCatalog.objects.filter(locale=settings.WIKI_DEFAULT_LANGUAGE)
    for owner, *values in (
        catalogs.annotate(**lookups).order_by("source__name").values_list("owner", *lookups)
    ):
        for text, strings in zip(texts, values, strict=True):
            if strings:
                loose[owner][text] += strings
    return {
        owner: {
            text: [s for s in strings if normalize(s["text"]) == normalize(text)] or strings
            for text, strings in by_text.items()
        }
        for owner, by_text in loose.items()
    }


def get_translations(
    owner: str,
    locale: str,
    string_ids: Iterable[str],
    field: Literal["strings", "comments"] = "strings",
) -> dict[str, str]:
    """
    Return what each of the owner's strings says in a locale, for those it has there.

    With the field "comments" and English, that is each string's note for translators.
    """
    with connection.cursor() as cursor:
        cursor.execute(BY_STRING_ID.format(field=field), [owner, locale, sorted(set(string_ids))])
        return dict(cursor.fetchall())


def get_owners_shipping(locale: str) -> set[str]:
    """Return the owners that ship a locale. Those are the ones with a catalog in it."""
    return set(UIStringCatalog.objects.filter(locale=locale).values_list("owner", flat=True))
