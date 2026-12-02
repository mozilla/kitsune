from django.test import SimpleTestCase

from kitsune.customercare.markup import render_description


class RenderDescriptionTests(SimpleTestCase):
    def test_renders_markdown_safely(self):
        cases = [
            (
                "```\nif a < b:\n    raise X\n```",
                ["<pre><code>", "if a &lt; b:\n    raise X"],
                [],
            ),
            ("one\ntwo", ["one<br>"], []),
            ("<script>alert(1)</script>", ["&lt;script&gt;"], ["<script>"]),
            ("[x](javascript:alert(1))", ["[x](javascript:alert(1))"], ["<a"]),
            (
                "![error](https://example.com/error.png)",
                ["https://example.com/error.png"],
                ["<img"],
            ),
            ("Log:\n[12:00:01]: Failed", ["[12:00:01]: Failed"], []),
            ("Tom &amp; Jerry", ["Tom &amp;amp; Jerry"], []),
            ('File "/usr/lib/pkg/__init__.py"', ["__init__"], ["<strong>"]),
            ("my_function_name and _x_", ["my_function_name and _x_"], ["<em>"]),
            (r"\\fileserver\share", [r"\\fileserver\share"], []),
            ("**bold** and `code`", ["<strong>bold</strong>", "<code>code</code>"], []),
        ]
        for text, contains, excludes in cases:
            with self.subTest(text=text):
                html = render_description(text)
                for fragment in contains:
                    self.assertIn(fragment, html)
                for fragment in excludes:
                    self.assertNotIn(fragment, html)

        self.assertEqual(render_description(""), "")
