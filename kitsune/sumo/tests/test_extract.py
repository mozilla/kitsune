import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from babel.messages.extract import extract_from_file
from django.conf import settings
from django.test import SimpleTestCase
from django.utils import timezone

from kitsune.lib.babel import extract_jinja
from kitsune.sumo.management.commands.extract import Command


@contextmanager
def chdir(path):
    old_cwd = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(old_cwd)


class ExtractCommandTests(SimpleTestCase):
    """Test that the extract command works and applies the correct resource comment."""
    def test_question_product_version_labels_are_extractable(self):
        templates = (
            "kitsune/questions/jinja2/questions/question_details.html",
            "kitsune/sumo/jinja2/sumo/includes/question_entry.html",
        )
        for name in templates:
            with self.subTest(template=name):
                template = Path(settings.ROOT) / name
                messages = {message for _, message, _, _ in extract_from_file(extract_jinja, template)}
                self.assertIn("{product} {version}", messages)
                self.assertNotIn("Firefox {version}", messages)
                self.assertNotIn("Thunderbird {version}", messages)

    def test_extract_writes_template_files_without_author_placeholder(self):
        with TemporaryDirectory() as tempdir:
            root = Path(tempdir)
            (root / "babel.cfg").write_text("[python: **.py]\n")
            (root / "babeljs.cfg").write_text(
                "[extractors]\n"
                "jinja2_custom = kitsune.lib.babel:extract_jinja\n"
                "svelte_custom = kitsune.lib.babel:extract_svelte\n"
                "\n"
                "[svelte_custom: svelte/**/*.svelte]\n"
                "[jinja2_custom: kitsune/**/static/**/tpl/**.njk]\n"
            )

            (root / "strings.py").write_text('_lazy("Python string")\n')

            static_js_dir = root / "kitsune/sumo/static/sumo/js"
            static_js_dir.mkdir(parents=True)
            (static_js_dir / "strings.js").write_text('_lazy("JavaScript string");\n')

            tpl_dir = root / "kitsune/sumo/static/sumo/tpl"
            tpl_dir.mkdir(parents=True)
            (tpl_dir / "strings.njk").write_text('{{ gettext("Nunjucks string") }}\n')

            svelte_dir = root / "svelte/contribute"
            svelte_dir.mkdir(parents=True)
            (svelte_dir / "Strings.svelte").write_text('<h1>{gettext("Svelte string")}</h1>\n')

            (root / "locale/templates/LC_MESSAGES").mkdir(parents=True)

            with chdir(root):
                Command().handle()

            current_year = timezone.now().year
            for filename in ("django.pot", "djangojs.pot"):
                path = root / "locale/templates/LC_MESSAGES" / filename
                text = path.read_text()

                self.assertIn("# Translations template for kitsune.", text)
                self.assertIn(f"# Copyright (C) {current_year} Mozilla", text)
                self.assertIn("# This file is distributed under the license specified at", text)
                self.assertIn("https://github.com/mozilla-l10n/sumo-l10n.", text)
                self.assertNotIn("FIRST AUTHOR", text)

            django_pot = root / "locale/templates/LC_MESSAGES/django.pot"
            django_text = django_pot.read_text()
            djangojs_pot = root / "locale/templates/LC_MESSAGES/djangojs.pot"
            djangojs_text = djangojs_pot.read_text()
            self.assertIn('msgid "Python string"', django_text)
            self.assertIn('msgid "JavaScript string"', djangojs_text)
            self.assertIn('msgid "Nunjucks string"', djangojs_text)
            self.assertIn('msgid "Svelte string"', djangojs_text )
