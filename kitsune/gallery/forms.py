from django import forms
from django.conf import settings
from django.utils.translation import gettext_lazy as _lazy

from kitsune.gallery.models import Image
from kitsune.lib.sumo_locales import LOCALES
from kitsune.upload.forms import LimitedImageField
from kitsune.wiki.models import Audience

PUBLIC_KNOWLEDGE_BASE = "public"

# Error messages
MSG_TITLE_REQUIRED = _lazy("Please provide a title.")
MSG_TITLE_SHORT = _lazy(
    "The title is too short (%(show_value)s characters). It must be at "
    "least %(limit_value)s characters."
)
MSG_TITLE_LONG = _lazy(
    "Please keep the length of your title to %(limit_value)s characters "
    "or less. It is currently %(show_value)s characters."
)
MSG_DESCRIPTION_REQUIRED = _lazy("Please provide a description.")
MSG_DESCRIPTION_LONG = _lazy(
    "Please keep the length of your description to %(limit_value)s "
    "characters or less. It is currently %(show_value)s characters."
)
MSG_IMAGE_REQUIRED = _lazy("You have not selected an image to upload.")
MSG_IMAGE_LONG = _lazy(
    "Please keep the length of your image filename to %(max)s "
    "characters or less. It is currently %(length)s characters."
)
MSG_TITLE_DRAFT = _lazy("Please select a different title.")

TITLE_HELP_TEXT = _lazy("Include this in wiki syntax with [[Image:title]]")
DESCRIPTION_HELP_TEXT = _lazy("Provide a brief description of this image.")
KNOWLEDGE_BASE_HELP_TEXT = _lazy(
    "A private image shows only in the articles of its knowledge base, to their readers. "
    "Choose before selecting the image: it can't be changed after the upload."
)


class MediaForm(forms.ModelForm):
    """Common abstractions for Image form."""

    locale = forms.ChoiceField(
        required=False,
        label=_lazy("Locale"),
        choices=[(k, LOCALES[k].native) for k in settings.SUMO_LANGUAGES],
        initial=settings.WIKI_DEFAULT_LANGUAGE,
    )
    title = forms.CharField(
        required=False,
        label=_lazy("Title"),
        help_text=TITLE_HELP_TEXT,
        min_length=5,
        max_length=255,
        error_messages={
            "required": MSG_TITLE_REQUIRED,
            "min_length": MSG_TITLE_SHORT,
            "max_length": MSG_TITLE_LONG,
        },
    )
    description = forms.CharField(
        required=False,
        label=_lazy("Description"),
        help_text=DESCRIPTION_HELP_TEXT,
        max_length=10000,
        widget=forms.Textarea(),
        error_messages={"required": MSG_DESCRIPTION_REQUIRED, "max_length": MSG_DESCRIPTION_LONG},
    )

    def __init__(self, *args, **kwargs):
        self.is_ajax = kwargs.pop("is_ajax", True)
        super().__init__(*args, **kwargs)
        if not self.is_ajax:
            self.fields["locale"].required = True
            self.fields["title"].required = True
            self.fields["description"].required = True

    def save(self, update_user=None, is_draft=True, **kwargs):
        return save_form(self, update_user, is_draft=is_draft, **kwargs)


class ImageForm(MediaForm):
    """Image form."""

    accept = ",".join(
        f".{extension}" for extension in sorted(LimitedImageField.ALLOWED_IMAGE_EXTENSIONS)
    )

    file = LimitedImageField(
        error_messages={"required": MSG_IMAGE_REQUIRED, "max_length": MSG_IMAGE_LONG},
        label=_lazy("Image"),
        help_text=_lazy("Accepted formats include .PNG, .JPG, .JPEG and .GIF."),
        max_length=settings.MAX_FILENAME_LENGTH,
        widget=forms.FileInput(attrs={"accept": accept}),
    )

    class Meta:
        model = Image
        fields = ("file", "locale", "title", "description")

    def validate_unique(self):
        super().validate_unique()

        if self.instance.audience_id is None or "locale" in self.errors or "title" in self.errors:
            return

        # Model validation skips the title constraint because "audience" isn't a form field.
        title_taken = (
            Image.objects.filter(
                locale=self.instance.locale,
                title=self.instance.title,
                audience=self.instance.audience_id,
            )
            .exclude(pk=self.instance.pk)
            .exists()
        )
        if title_taken:
            self.add_error(None, self.instance.unique_error_message(Image, ("locale", "title")))


class KnowledgeBaseForm(forms.Form):
    """Who can see an uploaded image; a draft's choice is shown locked."""

    knowledge_base = forms.ChoiceField(
        label=_lazy("Who can see this image"), help_text=KNOWLEDGE_BASE_HELP_TEXT
    )

    def __init__(self, *args, knowledge_bases, draft=None, viewed=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.knowledge_bases = {str(kb.pk): kb for kb in knowledge_bases}

        choices = [("", _lazy("Choose…")), (PUBLIC_KNOWLEDGE_BASE, _lazy("Everyone (public)"))]
        if self.knowledge_bases:
            group_label = _lazy("Readers of a private knowledge base")
            choices.append(
                (group_label, [(pk, kb.name) for pk, kb in self.knowledge_bases.items()])
            )

        field = self.fields["knowledge_base"]
        field.choices = choices
        # The menu goes back to the gallery being viewed once a draft is gone.
        default = str(viewed.pk) if viewed else ""
        field.widget.attrs["data-default"] = default
        if draft:
            field.disabled = True
            field.initial = str(draft.audience_id) if draft.is_private else PUBLIC_KNOWLEDGE_BASE
        else:
            field.initial = default

    def clean_knowledge_base(self):
        choice = self.cleaned_data["knowledge_base"]
        if choice == PUBLIC_KNOWLEDGE_BASE:
            return Audience.objects.default()

        return self.knowledge_bases[choice]


def save_form(form, update_user=None, is_draft=True, **kwargs):
    """Save a media form, add user to updated_by.

    Warning: this assumes you're calling it from a subclass of MediaForm.

    """
    obj = super(MediaForm, form).save(commit=False, **kwargs)
    if update_user:
        obj.updated_by = update_user
    obj.is_draft = is_draft
    obj.save()
    return obj
