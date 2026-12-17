# Official UI labels

A Knowledge Base article often names a menu, a button or another part of a user interface
(UI). That can be the interface of an app, a website or an operating system. The article
writes the name inside `{menu …}`, `{button …}` or `{pref …}`, as in `Click {menu Settings}`.

A translated article should say what its reader's screen says. If Firefox shows "Paramètres"
in French, the French article must say `{menu Paramètres}`, and not another fair translation
such as "Réglages".

This feature finds how each product itself translates those names, and makes machine
translations use them. It is part of the [AI localization system](l10n-system.md). Machine
translations use it only once the waffle switch `official-ui-labels` is created and turned
on. The daily sync works without the switch.

The code is in `kitsune/llm/l10n/ui_labels/`. Its package docstring defines the words used
below, and `kitsune/llm/CLAUDE.md` has notes for working in it.

## The words we use

A **label** is the text inside the markup, like "Settings". Its **official label** is how the
product shows it in one locale, like "Paramètres". The **owner** of a label is the app or
website whose screen shows it, such as Firefox, Thunderbird or addons.mozilla.org.

Products keep their text as **strings**, each with an ID and a translation per locale. A
**source** is a repository that holds strings, and a **catalog** is all of one owner's strings
in one locale.

A **spot** matters when a product uses the same English text in several places. Firefox has
"View" in its menu bar, on a button for crash reports and in the password manager. French
translates these as "Affichage", "Afficher" and "Voir". Each of those translations is a spot.
So "View" in Firefox has several spots in French, and someone has to read the article to tell
which one a label means.

## How it works

```
GitHub ──► daily sync ──► catalogs ──┐
                                     ├─► translation prompt ──► one reply ──► check
English revision ────────────────────┘
```

One LLM call does two things. It first says whose screen each label is on, and then it
translates the article with the official labels that follow from that. Nothing about owners
is saved, so each locale's translation decides for itself.

### The daily sync

Every day at 05:00 the task `sync_ui_strings` starts one task for each source. A source is
downloaded only when something about it changed, and its strings are saved as catalogs, for
English and for each locale the owner really ships. An English catalog also holds a lookup
from each text to the strings that have it, which is how a label finds its strings.

A source that fails keeps the strings from its last good sync. The error is saved on the
source, shown in the admin, and reported to Sentry.

### Part 1 of the prompt: whose screen is it on?

The text alone can't say who owns a label. "Settings" is in Firefox, in Thunderbird and in
Windows. So the first part of the prompt asks who owns each label. It comes right after the
LLM's role. With it goes a copy of the article that has a number in front of each label, and
a list of the labels. For each one the list names the owners that have its text, and the
official label that each owner leads to in the locale:

```
⟦5⟧ {button Done}
  owners with this text: firefox, mozilla-vpn
  if the owner is mozilla-vpn → `{button Terminer}`
  spots if the owner is firefox:
    s1: browser/browser/customizeMode.ftl:customize-mode-done.label → `{button Terminé}`
    s2: browser/browser/preferences/containers.ftl:containers-dialog.buttonlabelaccept → `{button Terminer}`
```

Spots are listed for every owner that translates the text in more than one way, whatever the
article's products are. An article about Relay can have a step in Firefox's own install
prompt. The LLM reads the whole article and answers with one line for each label, before
anything else. Each line first says where the label is, then the owner, so the LLM works out
the place before it names an owner:

```
5>>>>the Customize screen of Firefox, opened in the step above>>>>firefox>>>>s1
6>>>>the file picker of Windows, opened by the step>>>>unknown>>>>os
```

A label on another program's screen gets the owner "unknown", with a reason such as "os" or
"website". It gets no official label and stays as it is. That goes for an add-on too: a menu,
window or panel that an add-on adds is the add-on's screen, not the screen of the app it runs
in.

### Part 2 of the prompt: the translation

The second part is the translation prompt as it is without this feature, with one more rule:
a label gets the official label of the owner chosen for it in part 1. The article to translate
has no numbers in it. The LLM is also told to leave config text as it is, like a preference's
name inside `{pref …}`, and to keep a part that it copies from an earlier translation as the
translator wrote it, apart from the text inside its labels.

When an article has no labels, the prompt is exactly what it is without this feature.

### Choosing the official label

After the reply, the code works out each label's official label itself, from the owner and
spot the LLM named. These rules settle it, in this order:

1. The owner has only one translation of the text. That one is it.
2. The LLM chose a spot. The spot's translation is it.
3. Otherwise it is unclear, and the label has no official label. For such a label the prompt
   tells the LLM to keep what an earlier translation has, or to leave the label as it is.

A label has no official label when its owner is unknown, when the owner has no string with
that text, when the owner doesn't ship the locale or shows English in it, or when the owner's
strings are not synced yet.

### The check

The code then reads the translation, and finds the labels whose official label it doesn't
have: one left in English, one with the official label of another spot, or one written in
other words. It changes nothing in the translation. It records what it found in the
translation's explanation.

That explanation is saved in the database with each machine translation, in its translation
record, and staff can read it in the admin. After the LLM's own part, the code adds a line
for each label: its official label and why, and where the LLM said the label is. Then comes
what the check found:

```
UI labels: 2 of 3 have an official label.
{button Done} → Terminé (firefox, one of 2 official labels, chosen by spot browser/browser/customizeMode.ftl:customize-mode-done.label) — the Customize screen of Firefox, opened in the step above
{button Open} has no official label (unknown: os) — the file picker of Windows, opened by the step
{menu Settings} → Paramètres (firefox, the only translation) — the Settings page of Firefox, opened by the step
Have an official label that the translation doesn't use: {menu Settings}.
```

Because the explanations are in the database, a query for the words "that the translation
doesn't use" shows how often labels are missed, per locale and over time.

A problem in this feature never costs an article its translation. The error goes to Sentry,
and the article is translated as it would be with the switch off. A reply that leaves out the
lines about the owners doesn't follow the format. Like any such reply it isn't used, and the
task tries again.

## In the admin

The page **UI string sources**, in the `llm` section of the Django admin, shows each source's
last sync and its error, if it had one. What was decided for a translation's labels is in the
explanation of its translation record, in the `wiki` section.

## Turning it on

Create the waffle switch `official-ui-labels` and turn it on. One setting is optional:
`UI_LABELS_GITHUB_TIMEOUT` sets how long a download may take to connect and to answer.

After the first deploy, run the `sync_ui_strings` task a second time once the first run has
finished. Thunderbird and Firefox Enterprise use strings from Firefox's repositories with
their own brand names, and the second run fills in any that the first one read before those
names were saved.

## When you change something

Strings are saved and reused. After changing how strings are read, what a catalog holds, or
how `text.py` cleans up a text, raise `PARSER_VERSION` in `strings/sync.py`, so that every
source is read again.

To add an owner, add it to `owners/__init__.py`, its files to `strings/sources.py`, and its
list of shipped locales to `strings/shipped_locales.py`.

The wording of the owner question in `owners/prompt.py` was tested on real articles. Small
changes to it changed how steady the answers are, so try a change on real articles before
keeping it. The same prompt gives slightly different owners from one run to the next, so one
run can't rank two wordings. Compare several runs, on the articles whose owners are the least
clear.

## Limits to know about

- Each locale's translation decides the owners for itself. For a label that is truly unclear,
  such as an OK button in a dialog that the article doesn't name, one locale can now and then
  answer differently from the others. In our tests that happened for about 3 labels in 100.
- The check never changes a translation. A label that the LLM left in English or translated
  in its own words stays that way. It is recorded in the translation's explanation, as an
  official label that the translation doesn't use.
- A label that a translator left out of the markup in an earlier translation, for example by
  writing it as plain text, stays as the translator wrote it. It is recorded in the
  explanation too.
- SUMO has one Spanish locale, and it gets the labels of Spain's Spanish. A label that a
  translator took from another country's version of a product is replaced by Spain's.
- The check looks at the texts of a translation's labels, not at where they are. A label
  counts as having its official label when one of the translation's labels has that text,
  wherever it is. That includes a label that a translator hid in an HTML comment, and each
  part of a label that holds a path, like `{menu Aide > Paramètres}`. Each label of the
  translation, or each part of a path, counts for one English label. An English path or
  hidden label is never checked itself, so its translation can stand in for a label that
  was missed somewhere else.
