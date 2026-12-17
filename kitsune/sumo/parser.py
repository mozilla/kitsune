import re
from urllib.parse import parse_qs, urlparse

from django.conf import settings
from django.db.models import QuerySet
from django.template.loader import render_to_string
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy
from sentry_sdk import capture_exception
from wikimarkup.parser import ALLOWED_TAGS, Parser

from kitsune.gallery.models import Image
from kitsune.sumo import email_utils
from kitsune.sumo.sanitize import clean, linkify
from kitsune.sumo.urlresolvers import reverse

BASE_ALLOWED_ATTRIBUTES = {
    "a": ["href", "title", "class", "rel", "data-mozilla-ui-reset", "data-mozilla-ui-preferences"],
    "div": ["class", "style", "data-for", "title"],
    "li": ["class"],
    "span": ["class", "data-for"],
    "img": ["class", "src", "data-original-src", "alt", "title", "height", "width", "style"],
    "video": [
        "height",
        "width",
        "controls",
        "data-fallback",
        "poster",
        "data-width",
        "data-height",
    ],
    "source": ["src", "type"],
}

ALLOWED_ATTRIBUTES = {
    **BASE_ALLOWED_ATTRIBUTES,
    "div": BASE_ALLOWED_ATTRIBUTES["div"] + ["id", "data-target", "data-modal"],
    "h1": ["id"],
    "h2": ["id"],
    "h3": ["id"],
    "h4": ["id"],
    "h5": ["id"],
    "h6": ["id"],
}
# Classes the wiki hooks write into user content. KB articles skip this filter.
WIKI_HOOK_CLASSES = frozenset(
    [
        "align-center",
        "align-left",
        "align-none",
        "align-right",
        "btn",
        "btn-submit",
        "caption",
        "frameless",
        "img",
        "img-inner",
        "new",
        "wiki-image",
    ]
)
ALLOWED_STYLES = ["vertical-align"]
IMAGE_PARAMS = ["alt", "align", "caption", "valign", "frame", "page", "link", "width", "height"]
IMAGE_PARAM_VALUES = {
    "align": ("none", "left", "center", "right"),
    "valign": ("baseline", "sub", "super", "top", "text-top", "middle", "bottom", "text-bottom"),
}
VIDEO_PARAMS = ["height", "width", "modal", "title", "placeholder"]
YOUTUBE_PLACEHOLDER = "<p>YOUTUBE_EMBED_PLACEHOLDER_%s</p>"
YOUTUBE_DOMAINS = frozenset(
    ["youtu.be", "youtube.com", "www.youtube.com", "www.youtube-nocookie.com"]
)
UI_COMPONENT_PLACEHOLDER = "<p>UI_COMPONENT_EMBED_PLACEHOLDER_%s</p>"
ALLOWED_UI_COMPONENTS = frozenset(["device_migration_wizard", "details_start", "details_end"])


def wiki_to_html(
    wiki_markup,
    locale=settings.WIKI_DEFAULT_LANGUAGE,
    nofollow=True,
    tags=None,
    attributes=None,
    classes=None,
):
    """Wiki Markup -> HTML"""
    return WikiParser().parse(
        wiki_markup,
        show_toc=False,
        locale=locale,
        nofollow=nofollow,
        tags=tags,
        attributes=attributes,
        classes=classes,
    )


def get_object_fallback(cls, title, locale, default=None, **kwargs):
    """Return an instance of cls, a model or a queryset of one, matching
    title and locale, or fall back to the default locale.

    When falling back to the default locale, follow any wiki redirects
    internally.

    If the fallback fails, the return value is `default`.

    You may pass in additional kwargs which go straight to the query.

    """
    objects = cls if isinstance(cls, QuerySet) else cls.objects
    try:
        return objects.get(title=title, locale=locale, **kwargs)
    except OSError, objects.model.DoesNotExist:
        pass

    # Fallback
    try:
        default_lang_doc = objects.get(
            title=title, locale=settings.WIKI_DEFAULT_LANGUAGE, **kwargs
        )

        # Return the translation of this English item:
        if hasattr(default_lang_doc, "translated_to"):
            trans = default_lang_doc.translated_to(locale)
            if trans and trans.current_revision:
                return trans

        # Follow redirects internally in an attempt to find a
        # translation of the final redirect target in the requested
        # locale. This happens a lot when an English article is
        # renamed and a redirect is left in its wake: we wouldn't want
        # the non-English user to be linked to the English redirect,
        # which would happily redirect them to the English final
        # article.
        if hasattr(default_lang_doc, "redirect_document"):
            target = default_lang_doc.redirect_document()
            if target:
                trans = target.translated_to(locale)
                if trans and trans.current_revision:
                    return trans

        # Return the English item:
        return default_lang_doc
    # Okay, all else failed
    except OSError, objects.model.DoesNotExist:
        return default


def _get_wiki_link(title, locale):
    """Checks the page exists, and returns its URL or the URL to create it.

    Return value is a dict: {'found': boolean, 'url': string}.
    found is False if the document does not exist.

    """
    # Prevent circular import. sumo is conceptually a utils apps and
    # shouldn't have import-time (or really, any, but that's not going
    # to happen) dependencies on client apps.
    from kitsune.wiki.models import Document

    d = get_object_fallback(Document, locale=locale, title=title, is_template=False)
    if d:
        # If the article redirects use its destination article
        while d.redirect_document():
            d = d.redirect_document()

        # The locale in the link urls should always match the current
        # document's locale even if the document/slug being linked to
        # is in the default locale.
        url = reverse("wiki.document", locale=locale, args=[d.slug])
        return {"found": True, "url": url, "text": d.title}

    # To avoid circular imports, wiki.models imports wiki_to_html
    from kitsune.sumo.templatetags.jinja_helpers import urlparams

    return {
        "found": False,
        "text": title,
        "url": urlparams(reverse("wiki.new_document", locale=locale), title=title),
    }


def build_hook_params(string, locale, allowed_params=None, allowed_param_values=None):
    """Parses a string of the form 'some-title|opt1|opt2=arg2|opt3...'

    Builds a list of items and returns relevant parameters in a dict.

    """
    if allowed_param_values is None:
        allowed_param_values = {}
    if allowed_params is None:
        allowed_params = []
    if "|" not in string:  # No params? Simple and easy.
        string = string.strip()
        return (string, {"alt": string})

    items = [i.strip() for i in string.split("|")]
    title = items.pop(0)
    params = {}

    last_item = ""
    for item in items:  # this splits by = or assigns the dict key to True
        if "=" in item:
            param, value = item.split("=", 1)
            params[param] = value
        else:
            params[item] = True
            last_item = item

    if "caption" in allowed_params:
        params["caption"] = title
        # Allowed parameters are not caption. All else is.
        if last_item and last_item not in allowed_params:
            params["caption"] = items.pop()
            del params[last_item]
        elif last_item == "caption":
            params["caption"] = last_item

    # Validate params allowed
    for p in list(params.keys()):
        if p not in allowed_params:
            del params[p]

    # Validate params with limited # of values
    for p in allowed_param_values:
        if p in params and params[p] not in allowed_param_values[p]:
            del params[p]

    # Handle page as a special case
    if "page" in params and params["page"] is not True:
        link = _get_wiki_link(params["page"], locale)
        params["link"] = link["url"]
        params["found"] = link["found"]

    return (title, params)


# py-wikimarkup's own pattern lets the namespace in [[namespace:body]] run up to the first
# colon, so a colon in the link text of [[Title|text:text]] made "Title|text" the namespace and
# the link was left as plain text. A namespace never contains a "|".
INTERNAL_LINK_PATTERN = re.compile(r"\[\[(?:(:?[^:\]|]*?):\s*)?(.*?)\]\]")


class WikiParser(Parser):
    """Wrapper for wikimarkup which adds Kitsune-specific callbacks
    and setup.
    """

    image_template = "wikiparser/hook_image.html"

    def __init__(self, base_url=None):
        super().__init__(base_url)

        # Register default hooks
        self.registerInternalLinkHook(None, self._hook_internal_link)
        self.registerInternalLinkHook("Image", self._hook_image_tag)
        self.registerInternalLinkHook("Video", self._hook_video)
        self.registerInternalLinkHook("V", self._hook_video)
        self.registerInternalLinkHook("Button", self._hook_button)
        self.registerInternalLinkHook("UI", self._hook_ui_component)

        # Register the abbr and acronym tags
        self.registerTagHook("abbr", self._abbr_tag_hook)

        self.youtube_videos = set()
        self.ui_components = set()
        self.rendered_images = []

    def parse(
        self,
        text,
        show_toc=None,
        tags=None,
        attributes=None,
        styles=None,
        locale=settings.WIKI_DEFAULT_LANGUAGE,
        nofollow=False,
        youtube_embeds=True,
        ui_component_embeds=True,
        classes=None,
        **kwargs,
    ):
        """Given wiki markup, return HTML.

        Pass a locale to get all the hooks to look up Documents or
        Media (Image) for that locale. We key Documents by
        title and locale, so both are required to identify it for a
        e.g. link.

        Since py-wikimarkup's hooks don't offer custom paramters for
        callbacks, we're using self.locale to keep things simple.

        :arg text: the text to parse
        :arg show_toc: should we show a table of contents?
        :arg tags: the allowed html tags
        :arg attributes: the allowed html attributes
        :arg styles: the allowed css styles
        :arg locale: the locale to use
        :arg nofollow: should links have nofollow set?
        :arg youtube_embeds: should we replace the youtube placeholders
            with the iframes? This is kind of a hack so that subclasses
            can skip embedding here and do it on their own at the end
            of parsing.
        :arg ui_component_embeds: should we replace the UI component
            placeholders with their HTML? This exists so that subclasses
            can skip embedding here and do it on their own at the end
            of parsing.
        :arg classes: the allowed class names, or None to allow any
        """
        self.locale = locale
        self.classes = classes

        @email_utils.safe_translation
        def _parse(locale):
            try:
                return super(WikiParser, self).parse(
                    text,
                    show_toc=show_toc,
                    tags=tags or ALLOWED_TAGS,
                    attributes=attributes or ALLOWED_ATTRIBUTES,
                    styles=styles or ALLOWED_STYLES,
                    nofollow=nofollow,
                    strip_comments=True,
                    **kwargs,
                )
            except TypeError as e:
                if settings.DEBUG:
                    raise e
                capture_exception(e)
                return "&#xFFFD; There was an error parsing this content. &#xFFFD;"

        html = _parse(locale)

        if youtube_embeds:
            html = self.add_youtube_embeds(html)

        if ui_component_embeds:
            html = self.add_ui_component_embeds(html)

        return html

    def bleach(self, text, nofollow, attributes, styles, strip_comments):
        """Override wikimarkup.parser.Parser's bleach method to use justhtml instead."""
        text = linkify(text, nofollow=nofollow)
        return clean(
            text,
            tags=self.tags,
            attributes=attributes,
            css_properties=styles,
            strip=False,
            classes=self.classes,
        )

    def _abbr_tag_hook(self, parser, body, attributes):
        """<abbr[ title="FullText"]>An Abbreviation</abbr>"""
        if not body:
            return ""
        if "title" in attributes:
            text = [f"<abbr title='{attributes['title']}'>"]
        else:
            text = ["<abbr>"]
        text.append(body.strip())
        text.append("</abbr>")
        return "".join(text)

    def add_youtube_embeds(self, html):
        """Insert youtube embeds.

        We need to play this placeholder replacement game because we don't
        allow iframes in the rendered content.
        """
        for video_id in self.youtube_videos:
            html = html.replace(YOUTUBE_PLACEHOLDER % video_id, generate_youtube_embed(video_id))
        return html

    def add_ui_component_embeds(self, html):
        """Insert UI component embeds.

        We need to play this placeholder replacement game because the UI
        component may use disallowed HTML elements, attributes, and styles.
        """

        for name in self.ui_components:
            html = html.replace(UI_COMPONENT_PLACEHOLDER % name, generate_ui_component_embed(name))

        return html

    def replaceInternalLinks(self, text):
        """Same as py-wikimarkup's, but split with INTERNAL_LINK_PATTERN."""
        # [[x]] -> (None, 'x'), [[type:x]] -> ('type', 'x'), [[:type:x]] -> (':type', 'x')
        bits = INTERNAL_LINK_PATTERN.split(text)
        output = []
        for index, bit in enumerate(bits):
            if index % 3 == 0:
                output.append(bit)
            elif index % 3 == 1:
                space, name = bit, bits[index + 1]
                if space in self.internalLinkHooks:
                    output.append(self.internalLinkHooks[space](self, space, name))
                elif space and space.startswith(":") and ":" in self.internalLinkHooks:
                    output.append(self.internalLinkHooks[":"](self, space, name))
                elif "*" in self.internalLinkHooks:
                    output.append(self.internalLinkHooks["*"](self, space, name))
                elif space:
                    output.append(f"[[{space}:{name}]]")
                else:
                    output.append(f"[[{name}]]")
        return "".join(output)

    def _hook_internal_link(self, parser, space, name):
        """Parses text and returns internal link."""
        text = False
        title = name

        # Split on pipe -- [[href|name]]
        if "|" in name:
            title, text = title.split("|", 1)
            title = re.sub(r"\s+", " ", title).strip()

        hash = ""
        if "#" in title:
            title, hash = title.split("#", 1)

        # Sections use _, page names use +
        if hash != "":
            hash = "#" + hash.replace(" ", "_")

        # Links to this page can just contain href="#hash"
        if title == "" and hash != "":
            if not text:
                text = hash.replace("_", " ")
            return '<a href="{}">{}</a>'.format(hash, text)

        link = _get_wiki_link(title, self.locale)
        extra_a_attr = ""
        if not link["found"]:
            extra_a_attr += ' class="new" title="{tooltip}"'.format(
                tooltip=_("Page does not exist.")
            )
        if not text:
            text = link["text"]
        return '<a href="{url}{hash}"{extra}>{text}</a>'.format(
            url=link["url"], hash=hash, extra=extra_a_attr, text=text
        )

    def find_image(self, title):
        """The image [[Image:title]] embeds, from the default knowledge base, or None."""
        return get_object_fallback(Image.objects.in_default_kb(), title, self.locale)

    def _hook_image_tag(self, parser, space, name):
        """Adds syntax for inserting images."""
        title, params = build_hook_params(name, self.locale, IMAGE_PARAMS, IMAGE_PARAM_VALUES)

        image = self.find_image(title)
        if image is None:
            return _lazy('The image "%s" does not exist.') % title

        if image not in self.rendered_images:
            self.rendered_images.append(image)

        return render_to_string(
            self.image_template,
            {
                "image": image,
                "params": params,
            },
        )

    # The [[Video:]] / [[V:]] hooks only support YouTube embeds; uploaded
    # gallery videos are no longer supported.
    def _hook_video(self, parser, space, title):
        """Handles [[Video:youtube-url]] with locale from parser."""
        title, _params = build_hook_params(title, self.locale, VIDEO_PARAMS)

        if video_id := _get_youtube_id(title):
            self.youtube_videos.add(video_id)
            return YOUTUBE_PLACEHOLDER % video_id

        return _lazy('The video "%s" does not exist.') % title

    def _hook_button(self, parser, space, btn_type):
        btn_type, params = build_hook_params(
            btn_type, self.locale, allowed_params=["pane", "text"]
        )

        if btn_type == "refresh":
            template = "wikiparser/hook_refresh_button.html"
        elif btn_type == "preferences":
            template = "wikiparser/hook_preferences_button.html"
        else:
            return _lazy('Button of type "%s" does not exist.') % btn_type

        return render_to_string(template, {"params": params})

    def _hook_ui_component(self, parser, space, name):
        if name not in ALLOWED_UI_COMPONENTS:
            return _lazy('The UI component "%s" does not exist.') % name

        self.ui_components.add(name)
        return UI_COMPONENT_PLACEHOLDER % name


def generate_youtube_embed(video_id):
    """Takes a youtube video id and returns the embed markup."""
    return render_to_string("wikiparser/hook_youtube_embed.html", {"video_id": video_id})


def generate_ui_component_embed(name):
    """Takes a UI component name and returns the embed markup."""
    match name:
        case "details_start":
            return '<section class="mzp-c-details">'
        case "details_end":
            return "</section>"

    return render_to_string(f"wikiparser/hook_{name}.html", {"settings": settings})


def _get_youtube_id(url):
    """Extract the video id from a youtube URL.

    Returns None if the URL isn't a recognized youtube video URL, handling the
    various youtube URL formats:
      - youtu.be/<id>
      - youtube.com/watch?v=<id>
      - youtube.com/{embed,shorts,live,v}/<id> (also youtube-nocookie.com)
    """
    parsed_url = urlparse(url)

    if parsed_url.netloc not in YOUTUBE_DOMAINS:
        return None

    if parsed_url.netloc == "youtu.be":
        # The video id is the path minus the leading /.
        return parsed_url.path.lstrip("/").split("/")[0] or None

    # Standard watch URLs carry the id in the v= query param.
    video_id = parse_qs(parsed_url.query).get("v", [None])[0]
    if video_id:
        return video_id

    # The embed/shorts/live URLs carry the id in the path (/embed/<id>, etc.).
    path_parts = [part for part in parsed_url.path.split("/") if part]
    if len(path_parts) == 2 and path_parts[0] in ("embed", "shorts", "live", "v"):
        return path_parts[1]

    return None
