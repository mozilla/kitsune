from abc import ABC, abstractmethod

from elasticsearch.dsl import Q as DSLQ


class BaseToken(ABC):
    def __init__(self, tokens):
        self.tokens = tokens

    @abstractmethod
    def __repr__(self):
        """Create a string representation of this token suitable for debugging."""
        pass

    @abstractmethod
    def elastic_query(self, context):
        """Create an elastic query out of this token."""
        pass


class TermToken(BaseToken):
    def __init__(self, tokens):
        if isinstance(tokens, str):
            self.term = tokens
        else:
            self.term = tokens.term

    def __repr__(self):
        return rf"t{self.term!r}"

    @property
    def is_quoted(self) -> bool:
        """True when the term is a double-quoted phrase rather than a bare token."""
        return len(self.term) > 1 and self.term.startswith('"') and self.term.endswith('"')

    def elastic_query(self, context):
        params = {
            "query": self.term,
            "default_operator": context.get("default_operator", "AND"),
            "fields": context["fields"],
            "flags": "PHRASE",
        }
        if minimum_should_match := context.get("minimum_should_match"):
            params["minimum_should_match"] = minimum_should_match
        return DSLQ("simple_query_string", **params)


class AllQuestionsToken(BaseToken):
    """Matches everything, and makes the search advanced so that it covers all questions."""

    def __repr__(self):
        return "AllQuestionsToken()"

    def elastic_query(self, context):
        return DSLQ("match_all")


class RangeToken(BaseToken):
    def __repr__(self):
        return r"RangeToken(field={}, operator={}, value={})".format(
            repr(self.tokens.field), repr(self.tokens.operator), repr(self.tokens.value)
        )

    def elastic_query(self, context):
        field = self.tokens.field
        allowed = context["settings"].get("range_allowed", [])
        if field in allowed:
            return DSLQ("range", **{field: {self.tokens.operator: self.tokens.value}})
        else:
            return DSLQ("match_none")


class ExactToken(BaseToken):
    def __repr__(self):
        return r"ExactToken(field={}, value={})".format(
            repr(self.tokens.field), repr(self.tokens.value)
        )

    def elastic_query(self, context):
        field = self.tokens.field
        value = self.tokens.value
        values = None

        mappings = context["settings"].get("exact_mappings", [])
        if field in mappings:
            # map field
            mapping = mappings[field]
            field = mapping["field"]
            # map value
            if "dict" in mapping:
                value = mapping["dict"].get(value, value)

        return DSLQ("terms", **{field: values or [value]})
