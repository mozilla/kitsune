# llm — AI features

LLM-backed features: content moderation / categorization, spam detection, l10n / translation, and support flows. Subpackages: `categorization/`, `spam/`, `l10n/`, `support/`.

- **Model access goes through the factory `get_llm(...)` in `utils.py`** — don't instantiate provider clients directly. Model choice is config-driven (currently Vertex AI Gemini via LangChain).
- Prompts live in `prompt.py`; batch / async work in `tasks.py`.
- Keep provider specifics (project, model id, credentials) in settings / env — never hardcode them here.

## `l10n/ui_labels/` — official translations of UI labels

Finds the official translation of each `{menu}`, `{button}` and `{pref}` label in a KB article, from the products' own l10n repos, and writes it into machine translations when the waffle switch `official-ui-labels` is on.

- **Start with the package docstring** (`l10n/ui_labels/__init__.py`). It gives the big picture and defines the words the code uses: label, use, position, official label, owner, string, source, catalog, spot.
- **One LLM call does it all.** The call that translates an article first says whose screen each label is on, then writes the translation. Nothing about owners is saved. Each locale's call decides for itself.
- **Layout.** `strings/` reads the products' strings from GitHub and looks them up. `owners/` holds the list of owners and the first part of the translation prompt. `official.py` chooses a label's official label. `translation.py` builds what the prompt lists for each label, reads the owners from the reply, and finds the labels that the translation missed.
- **Prompts.** The owner question is in `owners/prompt.py`. `l10n/prompt.py` puts it between the role and the translation task when an article has labels, and holds the label rules of the translation itself. Without labels the prompt is the same as before, to the last space, and a test checks that.
- **The wording of the owner question was measured.** "Shows it on its screen", one entry per numbered label, a second copy of the article that carries the numbers, the rule that what an add-on adds is the add-on's screen, and an answer line that says where the label is before it names the owner all made the answers steadier or the reply safer. Try a change on real articles before keeping it. One run can't rank two wordings, because the same prompt varies from run to run: compare several runs on the articles whose owners are the least clear.
- **Strings are synced once a day** from GitHub. The `sync_ui_strings` task starts one `sync_ui_string_source` task per source. A source that borrows brand names from another one is read again the day after that one changes.
- **To add an owner**, add it to `owners/__init__.py`, its files to `strings/sources.py`, and its list of shipped locales to `strings/shipped_locales.py`.
- **Strings are saved and reused.** After changing a parser, what a catalog holds, or how `text.py` cleans up a text, raise `PARSER_VERSION` in `strings/sync.py`. Otherwise the old strings stay in use.
- **Machine translation** (`translation.py`, used by `l10n/translator.py`) shows the LLM what each owner translates a label to. After the reply it finds the labels whose official label the translation doesn't have, and records them in the explanation that is saved with the translation (its translation record, which staff can read in the admin). It never changes the translation's words: only the LLM writes official labels. A problem there goes to Sentry and never costs an article its translation. The one exception is a reply that leaves out the lines about the owners: it doesn't follow the format, so the task tries again.
- **Tests never call GitHub or an LLM.** Patch `strings.github` functions, and `get_llm` in `translator`, with stand-ins.
