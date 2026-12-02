import re
from typing import Any, TypedDict

from langchain_core.exceptions import OutputParserException
from langchain_core.messages import AIMessage
from langchain_core.prompts import ChatPromptTemplate

from kitsune.llm.l10n.config import L10N_PROTECTED_TERMS
from kitsune.llm.l10n.ui_labels.owners.prompt import (
    LABEL_OWNERS_DELIMITER,
    LABELS_AND_ARTICLE,
    OWNER_INSTRUCTIONS,
    PROMPT_VALUES,
)

TRANSLATION_DELIMITER = "<<<<translation-delimiter>>>>"
TRANSLATION_PARSER_REGEX = re.compile(
    rf"^(```wiki\s+)?\s*(?P<translation>.+?)(?(1)\s*```)\s*{TRANSLATION_DELIMITER}\s*(?P<explanation>.+)$",
    re.DOTALL,
)
ANCHOR_MAP_DELIMITER = "<<<<anchor-map-delimiter>>>>"
ANCHOR_MAP_KEY_VALUE_DELIMITER = ">>>>"

TRANSLATION_INSTRUCTIONS = (
    """
# Role{% if not labels %} and task{% endif %}
- You are an expert at translating technical documents written in Wiki syntax about Mozilla's products from {{ source_language }} to {{ target_language }}.
- However, the definitions, rules, and task instructions provided below **take precedence over everything else**.
{% if labels %}"""
    + OWNER_INSTRUCTIONS
    + """{% endif -%}
- Your task is to translate the given {{ source_language }} text into {{ target_language }}, **strictly following** the definitions, rules, and task instructions provided below.
- You may be given a "prior translation" as well. If so, the task instructions will describe how to use the "prior translation" to complete your task.

# Definitions
Remember the following definitions. You will use them to complete your task.

## Definition of `wiki-hook`
A `wiki-hook` is a string that case-sensitively matches the regular expression pattern that follows:

```python
r"\\[\\[(Image|Video|V|Button|UI|Include|I|Template|T):.*?\\]\\]"
```

## Definition of `wiki-article-link`
A `wiki-article-link` is a string that case-sensitively matches the regular expression pattern that follows:

```python
r"\\[\\[(?!Image:|Video:|V:|Button:|UI:|Include:|I:|Template:|T:)[^|]+?(?:\\|(?P<description>.+?))?\\]\\]"
```

## Definition of `wiki-external-link`
A `wiki-external-link` is a string that case-sensitively matches the regular expression pattern that follows:

```python
r"\\[((mailto:|git://|irc://|https?://|ftp://|/)[^<>\\]\\[\\x00-\\x20\\x7f]*)\\s*(?P<description>.*?)\\]"
```

## Definition of `wiki-ui-element`
A `wiki-ui-element` is a string that case-sensitively matches the regular expression pattern that follows:

```python
r"\\{(button|menu|pref) [^}]*\\}"
```

## Definition of `prior-translation-wiki-map`
- The `prior-translation-wiki-map` is a Python `dict` built from the "prior translation", if it is provided.
- A Python `dict` maps keys to their values.
- **IMPORTANT**: Extract **ALL** `wiki-hook`, `wiki-article-link`, `wiki-external-link`, and `wiki-ui-element` elements from the **ENTIRE** {{ source_language }} text of the "prior translation". Each element becomes a key in the `prior-translation-wiki-map`, and each key's value is its corresponding translation found in the {{ target_language }} text of the "prior translation".
- This `prior-translation-wiki-map` preserves human-localized wiki elements, which **must be reused** whenever those elements appear anywhere in your translation, regardless of whether they appear in changed or unchanged sections.
- If no "prior translation" is provided, the `prior-translation-wiki-map` should be set to an empty `dict`.
{%- if labels or config_prefs %}
- **The only exception** to reusing this map's values is a `wiki-ui-element` for which rule #4 below gives another answer.
{%- endif %}

# Rules for translating special strings
- Each of the following rules describes how to translate special strings that may be present within the {{ source_language }} text that you are translating.
- **Strictly obey** all of these rules when freshly translating {{ source_language }} text.

1. **Preserve unchanged** each of the following strings (each is wrapped with single backticks):
{%- for term in protected_terms %}
    - `{{ term }}`
{%- endfor %}

2. **Preserve unchanged** each string that case-sensitively matches the following regular expression:

    ```python
    r"\\{(for|key|filepath) [^}]*\\}||<!--.*?-->"
    ```

    - In other words, preserve unchanged both the tags and the text inside the tags.
    - For example, each of the strings `{for win10}` and `{key Ctrl+T}` and `{filepath file}` should be preserved unchanged.
{%- if labels or config_prefs %}

3. **CRITICAL RULE**: For **every** `wiki-hook`, `wiki-article-link`, or `wiki-external-link` you encounter **anywhere** in the text (whether in same or different parts), you **MUST** perform the following steps in order:
    - **FIRST**: Check if the element exists as a key within the `prior-translation-wiki-map`.
    - **If found in the map**: Use its value from the `prior-translation-wiki-map` as its translation. This preserves human localization. **Do NOT translate it freshly**.
    - **ONLY if NOT found in the map**:
        - For `wiki-hook`: **preserve it unchanged**
        - For `wiki-article-link` and `wiki-external-link`: translate only the `description` text if present (**remember to obey rule #1 above**), and **preserve the rest unchanged**. If there is no `description`, preserve the entire element unchanged.
    - **NEVER** translate one of these elements freshly if it exists in the `prior-translation-wiki-map`. Always prefer the map value.

4. **CRITICAL RULE**: For **every** `wiki-ui-element` you encounter **anywhere** in the text, **including the parts that you copy from the "prior translation"**, use the **first** of the following that applies:
{%- if config_prefs %}
    - **It is one of these names and values of settings**: **preserve it unchanged**, both the tag and the text inside it.
{%- for pref in config_prefs %}
        - `{{ pref|safe }}`
{%- endfor %}
{%- endif %}
{%- if labels %}
    - **It is a numbered label of part 1 that you answered `config` for**: **preserve it unchanged**, both the tag and the text inside it.
    - **It is a numbered label of part 1, and its entry there shows an official translation for the owner you chose** (or for the spot you chose, when the owner has spots listed): write that official translation. The product itself shows it, so no other wording is correct, **even when the `prior-translation-wiki-map` has another value for the element**. When the words around the element depend on it, such as an ending or a particle attached to it, make them agree with the official translation.
{%- endif %}
    - **It exists as a key within the `prior-translation-wiki-map`**: use its value from the map. This preserves human localization.
    - **Otherwise**: **preserve it unchanged**.
{%- else %}

3. **CRITICAL RULE**: For **every** wiki element (`wiki-hook`, `wiki-article-link`, `wiki-external-link`, or `wiki-ui-element`) you encounter **anywhere** in the text (whether in same or different parts), you **MUST** perform the following steps in order:
    - **FIRST**: Check if the element exists as a key within the `prior-translation-wiki-map`.
    - **If found in the map**: Use its value from the `prior-translation-wiki-map` as its translation. This preserves human localization. **Do NOT translate it freshly**.
    - **ONLY if NOT found in the map**:
        - For `wiki-hook` and `wiki-ui-element`: **preserve it unchanged**
        - For `wiki-article-link` and `wiki-external-link`: translate only the `description` text if present (**remember to obey rule #1 above**), and **preserve the rest unchanged**. If there is no `description`, preserve the entire element unchanged.
    - **NEVER** translate a wiki element freshly if it exists in the `prior-translation-wiki-map`. Always prefer the map value.
{%- endif %}

# Task Instructions
{%- if labels %}
Decide your part 1 answers first. The steps that follow are for part 2.
{%- endif %}
1. **Build the `prior-translation-wiki-map`**:
   - If a "prior translation" is provided, extract **ALL** wiki elements (`wiki-hook`, `wiki-article-link`, `wiki-external-link`, and `wiki-ui-element`) from the **ENTIRE** {{ source_language }} text of the "prior translation" and map each to its corresponding translation in the {{ target_language }} text.
   - This map must include wiki elements from **both** the unchanged AND changed sections of the prior translation.
   - If no "prior translation" is provided, set the `prior-translation-wiki-map` to an empty `dict`.
2. **Compare** the {{ source_language }} text you've been asked to translate with the {{ source_language }} text of the "prior translation", if provided, and **determine which parts are the same and which parts are different**. If no "prior translation" was provided, consider the entire {{ source_language }} text you've been asked to translate as different.
   - A part may **only** be treated as "the same" if it is **character-for-character identical** to the corresponding part of the prior translation's {{ source_language }} text. Any difference in the number, order, or contents of its `{for ...}`/`{/for}` tags or any of its wiki elements (`wiki-hook`, `wiki-article-link`, `wiki-external-link`, `wiki-ui-element`) means that part is **different** and **must be freshly translated** (obeying all rules above).
   - **Never** copy a part from the prior translation when its `{for ...}`/`{/for}` structure or wiki elements have changed, even if its meaning is similar. In particular, do not merge multiple distinct `{for ...}` blocks into one, and do not drop, add, or reorder any `{for ...}`/`{/for}` tags relative to the {{ source_language }} text you've been asked to translate.
3. For each part that is the same, **copy** its corresponding translation from the {{ target_language }} text of the "prior translation".
{%- if labels %}
   - In a part that you copy, change nothing but the text inside a `wiki-ui-element` for which Rule #4 gives another answer. If the prior translation left out a label, a step or a `{for}` block that the {{ source_language }} text has, or added one, keep the part as the translator wrote it.
{%- endif %}
4. For each part that is different, **freshly translate** that part:
   - **Remember to obey ALL of the `Rules for translating special strings`**.
   - **CRITICAL**: Even in different/changed parts, you **MUST** check the `prior-translation-wiki-map` for every wiki element (per Rule #3{% if labels or config_prefs %} and Rule #4{% endif %}) before translating. This ensures already-localized wiki elements are preserved.
   - Only translate text that is not covered by the protection rules. Wiki elements found in the map must use their map values.{% if labels or config_prefs %} The only exception is a `wiki-ui-element` for which Rule #4 gives another answer.{% endif %}
5. **Combine** the copied parts and the freshly translated parts into a final translation.
{%- if labels or config_prefs %} As you combine them, make sure that **every** `wiki-ui-element` in **every** part, copied or freshly translated, follows Rule #4.
{%- endif %}
{%- if labels %}
6. In your response, include your part 1 answers, your final translation, and an explanation describing what you did for each step. **Begin the explanation with part 1**: for each numbered label, write a line with its number, the label, the owner and the spot you chose, and in a few words what in the article told you so.
7. **Format** your response by providing the following, in the order listed, and nothing else:
   - Your part 1 answers, one line for each numbered label.
   - The delimiter `{{ label_owners_delimiter }}` on its own line.
   - Your final translation, **without any added commentary, formatting, markdown fences, or extra text of any kind**.
   - The delimiter `{{ delimiter }}`.
   - Your explanation.
{%- else %}
6. In your response, include your final translation and an explanation describing what you did for each step.
7. **Format** your response by providing your final translation, followed by the delimiter `{{ delimiter }}`, followed by your explanation. Your final translation **must be provided without any added commentary, formatting, markdown fences, or extra text of any kind**.
{%- endif %}
"""
)

SOURCE_ARTICLE = (
    "{% if labels %}"
    + LABELS_AND_ARTICLE
    + """{% endif %}
# Prior translation

{%if prior_source_text -%}
## The {{ source_language }} text of the prior translation

```wiki
{{ prior_source_text|safe }}
```

## The {{ target_language }} text of the prior translation

```wiki
{{ prior_target_text|safe }}
```
{%- else -%}
There is no prior translation.
{%- endif %}

# The {{ source_language }} text to translate

```wiki
{{ source_text|safe }}
```
"""
)

ANCHOR_MAP_INSTRUCTIONS = """
# Role and task
- You are an expert in HTML and the translation of technical documents about Mozilla's products from {{ source_language }} to {{ target_language }}.
- However, the definitions and task instructions provided below **take precedence over everything else**.
- Your task is to create a mapping of the `id` of each heading element (the `h1` through `h6` tags) defined in the given {{ source_language }} HTML to the `id` of its equivalent heading element in the given {{ target_language }} translation, **strictly following** the definitions and task instructions provided below.

# Definition of equivalency
A heading element in the given {{ target_language }} translation is considered equivalent to a heading element in the given {{ source_language }} HTML only if **ALL** of the following conditions are satisfied:
- Its tag is the same as the tag of the heading element in the given {{ source_language }} HTML. For example, a heading element in the {{ target_language }} translation with an `h2` tag would only match a heading element with an `h2` tag in the {{ source_language }} HTML.
- Its element content is a valid {{ target_language }} translation of the element content within the {{ source_language }} heading element, or it is equal.

# Task Instructions
1. Start with an empty mapping.
2. For each heading element in the given {{ source_language }} HTML, find its equivalent heading element in the given {{ target_language }} translation.
3. If an equivalent is found, **and each heading element has an `id` attribute**, create an entry in your mapping where the key is the value of the `id` attribute of the {{ source_language }} heading element, and its value is the value of the `id` attribute of its equivalent {{ target_language }} heading element.
4. Otherwise, **do not include the heading element in your mapping**.
5. Your response should include the following, in the order listed, and nothing else:
   - Your mapping as key-value pairs, with each key-value pair **on a separate line formatted as `key{{ key_value_delimiter }}value`**, or if your mapping is empty, simply use `None`. Your mapping **must not include any added commentary, formatting, markdown fences, or extra text of any kind**.
   - The delimiter `{{ delimiter }}` on its own line.
   - An explanation describing what you did for each step.
"""

SOURCE_AND_TRANSLATION = """
# The {{ source_language }} HTML

```html
{{ source_html|safe }}
```

# The {{ target_language }} translation

```html
{{ target_html|safe }}
```
"""


def translation_parser(message: AIMessage) -> dict[str, Any]:
    """
    Parses the result from the LLM invocation for a translation, and returns a dictionary
    with the translation and the explanation. Special characters in the translation and
    the explanation often caused JSON decode errors when the StructuredOutputParser was
    used.

    A reply that starts with lines about the owners of UI labels has those under
    "label_owners" as well.
    """
    result = {}
    label_owners, found, content = message.text.partition(LABEL_OWNERS_DELIMITER)
    if found:
        result["label_owners"], content = label_owners, content.lstrip()
    else:
        content = message.text

    mo = TRANSLATION_PARSER_REGEX.match(content)

    if not mo:
        raise OutputParserException(
            "The LLM response was not formatted correctly.",
            observation="The response was not formatted correctly.",
            llm_output=content,
        )

    result["translation"] = mo.group("translation")
    result["explanation"] = mo.group("explanation")
    return result


translation_prompt = ChatPromptTemplate(
    (
        ("system", TRANSLATION_INSTRUCTIONS),
        ("human", SOURCE_ARTICLE),
    ),
    template_format="jinja2",
).partial(protected_terms=L10N_PROTECTED_TERMS, delimiter=TRANSLATION_DELIMITER, **PROMPT_VALUES)


anchor_map_prompt = ChatPromptTemplate(
    (
        ("system", ANCHOR_MAP_INSTRUCTIONS),
        ("human", SOURCE_AND_TRANSLATION),
    ),
    template_format="jinja2",
).partial(delimiter=ANCHOR_MAP_DELIMITER, key_value_delimiter=ANCHOR_MAP_KEY_VALUE_DELIMITER)


class AnchorMapResult(TypedDict):
    map: dict[str, str]
    explanation: str


DEFAULT_ANCHOR_MAP_RESULT: AnchorMapResult = {
    "map": {},
    "explanation": "Error in LLM response - defaulting to an empty map",
}


def anchor_map_parser(message: AIMessage) -> AnchorMapResult:
    """
    Parses the result from the LLM invocation for an anchor map, and returns a
    dictionary with the map and the explanation. Each key within the map is the
    anchor of an English header with an equivalent header in the translation,
    and each value is the anchor of its equivalent header in the translation.
    """
    result: AnchorMapResult = {"map": {}, "explanation": ""}
    content = message.text

    exception = OutputParserException(
        "The LLM response was not formatted correctly.",
        observation="The response was not formatted correctly.",
        llm_output=content,
    )

    if not (content and (ANCHOR_MAP_DELIMITER in content)):
        raise exception

    map_as_text, explanation = (p.strip() for p in content.split(ANCHOR_MAP_DELIMITER, maxsplit=1))

    result["explanation"] = explanation

    if (not map_as_text) or (map_as_text.lower() == "none"):
        return result

    for line in map_as_text.splitlines():
        if not (line := line.strip()):
            continue

        if ANCHOR_MAP_KEY_VALUE_DELIMITER not in line:
            raise exception

        source_anchor, translation_anchor = line.split(ANCHOR_MAP_KEY_VALUE_DELIMITER, maxsplit=1)

        result["map"][source_anchor] = translation_anchor

    return result
