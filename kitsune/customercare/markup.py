from markdown_it import MarkdownIt
from markupsafe import escape

from kitsune.sumo.sanitize import RESTRICTED_HTML_ATTRIBUTES, RESTRICTED_HTML_TAGS, clean


def underscore_text(state, silent):
    """Keep runs of underscores as text, so identifiers like __init__ never turn bold."""
    if state.src[state.pos] != "_":
        return False
    end = state.pos
    while end < state.posMax and state.src[end] == "_":
        end += 1
    if not silent:
        state.pending += state.src[state.pos : end]
    state.pos = end
    return True


# CommonMark parses hostile input in linear time; html=False keeps raw HTML as text.
MARKDOWN = MarkdownIt("commonmark", {"html": False, "breaks": True}).disable(
    # Typed definitions, images, entities and backslashes stay as typed.
    ["reference", "image", "entity", "escape"]
)
MARKDOWN.inline.ruler.before("emphasis", "underscore_text", underscore_text)


def plain_html(text: str) -> str:
    """Escape text for HTML, keeping its line breaks."""
    return str(escape(text)).replace("\n", "<br>")


def render_description(text: str) -> str:
    """Render a support ticket description from Markdown to sanitized HTML."""
    if not text:
        return ""
    html = clean(
        MARKDOWN.render(text),
        tags=RESTRICTED_HTML_TAGS,
        attributes=RESTRICTED_HTML_ATTRIBUTES,
        strip=True,
    ).strip()
    if not clean(html).strip():
        # E.g. a lone "---": show it as typed, never as nothing.
        return plain_html(text)
    return html
