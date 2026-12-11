"""
The first part of the translation prompt: the question about the owner of each label.

The LLM that translates an article answers it at the start of its reply, one line
for each label, before it writes the translation. `kitsune/llm/l10n/prompt.py` puts
this between the role and the translation task when an article has labels.
"""

import re

from kitsune.llm.l10n.ui_labels.owners import OWNERS, UNKNOWN_REASONS

# What ends the lines about the labels' owners in a reply. The translation follows.
LABEL_OWNERS_DELIMITER = "<<<<label-owners-delimiter>>>>"
# One line of a reply: a label's number and its owner, then the reason or the spot.
OWNER_LINE = re.compile(
    r"^\W*(?P<number>\d+)\W*>>>>[ \t]*`?(?P<owner>[\w-]+)`?(?:[ \t]*>>>>[ \t]*`?(?P<extra>[\w-]+))?",
    re.MULTILINE,
)

# What the prompt is given besides an article's own text.
PROMPT_VALUES = {
    "owners": "\n".join(f"- {owner.name}: {owner.description}" for owner in OWNERS.values()),
    "reasons": "\n".join(f"- {name}: {meaning}" for name, meaning in UNKNOWN_REASONS.items()),
    "label_owners_delimiter": LABEL_OWNERS_DELIMITER,
}

# "Shows it on its screen" is deliberate. With "user interface", "interface" or "belongs
# to" in its place, the LLM wavers on an add-on's menus inside Firefox or Thunderbird.
# So is the rule about add-ons. Without it, a translation now and then gives all of an
# add-on's labels to the app it runs in.
OWNER_INSTRUCTIONS = """
# Overview
You do two things in one response, in this order:
- **Part 1**: you name the owner of each numbered label in a support article: the app, website or operating system that shows it on its screen.
- **Part 2**: you translate the article from {{ source_language }} to {{ target_language }}, and use your part 1 answers for its labels.

# Part 1: the owner of each numbered label
The article is from support.mozilla.org (SUMO), and is written in wiki markup. These words \
have a set meaning here:
- **label**: the name of a menu, a button, or another thing on a screen, written inside \
{menu …}, {button …} or {pref …}, like {menu Settings} or {button OK}.
- **numbered label**: a label with a number in front, like ⟦3⟧{menu View}. Only these need \
an answer.
- **owner**: the app, website or operating system that shows a particular label on its screen.
- **official translation**: what an owner shows on its screen in {{ target_language }} for a \
label's text. In the list of labels, it comes after an arrow (→).
- **spot**: when an owner translates a label's text into {{ target_language }} in more than \
one way, each way is a spot: s1, s2, …. Before a spot's arrow are a few of the places in the \
owner's screens that have it: the file, the string's name, and the translators' note if \
there is one.

Under "Part 1" in the next message, you get the article's title, its products, the list of \
numbered labels with hints about each, and then the article with its numbers.

For each numbered label, decide its owner from where the article uses it. The same text can \
have a different owner in another part of the article. Owners you can choose:
{{ owners }}
- config: not a label, but the name or the value of a preference in about:config. Only a \
{pref} can be this.
- unknown: anything else. Give a reason.

When the owner is "unknown", also give one of these reasons:
{{ reasons }}

How to decide:
- Read the whole article. The clue is often a few steps above the label, like "Open Windows \
Settings". Markup like {for win} and {for mac} says which readers see a part.
- The article's products are only a hint. A Firefox article often has steps in Windows or \
macOS, and a Thunderbird article can have steps in Thunderbird for Android.
- A menu, window or panel that an add-on adds is the add-on's screen, not the screen of the \
app it runs in. That holds for a plain button in it too, like OK or Next. Unless the add-on \
is in the list of owners, the owner is "unknown" with the reason "app".
- "Owners with this text" names the owners that have a string with this text, or with the \
same text apart from capital letters and a last …, : or . mark. It's a hint, not a limit. An \
old article can use a text that no owner has any more.
- If the owner you choose has spots listed for the label, also say which spot has the place \
this label means, or "none" if none fits or you can't tell. If it has no spots listed, leave \
the spot empty.
- The official translations are for part 2. Don't let them change your answer here. Decide \
the owner from the article, and the spot from the places listed for it.
- Answer every numbered label, by its number.

Answer with one line for each numbered label, formatted as `number>>>>owner`. After the \
owner "unknown", add `>>>>` and the reason. After an owner that has spots listed for the \
label, add `>>>>` and the spot. Like this:
1>>>>firefox>>>>s2
2>>>>unknown>>>>os
3>>>>amo
4>>>>config

# Part 2: the translation
- The {{ source_language }} text to translate is the article of part 1, without the numbers. Each numbered label of part 1 is a `wiki-ui-element` in it, and they come in the same order. A `wiki-ui-element` that has no number in part 1 has no answer there.
"""

# Each numbered label has an entry of its own, even when the article uses it several
# times. The LLM then finds one entry for one number.
LABELS_AND_ARTICLE = """
# Part 1: the article and its numbered labels

Title: {{ title|safe }}
Products: {{ products|join(", ") or "none" }}

Labels:
{%- for label in labels %}

⟦{{ label.number }}⟧ {{ label.markup|safe }}
  owners with this text: {{ label.found_in|join(", ") or "none" }}
{%- for owner, official in label.official.items() %}
  if the owner is {{ owner }} → `{{ official|safe }}`
{%- endfor %}
{%- for owner, spots in label.spots.items() %}
  spots if the owner is {{ owner }}:
{%- for name, spot in spots.items() %}
    {{ name }}: {{ spot.places|safe }} → `{{ spot.official|safe }}`
{%- endfor %}
{%- endfor %}
{%- endfor %}

Article:

```wiki
{{ numbered_article|safe }}
```

# Part 2: what to translate
The prior translation comes next, and then the {{ source_language }} text to translate.
"""
