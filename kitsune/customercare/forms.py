import re

from django import forms
from django.conf import settings
from django.core.validators import MaxLengthValidator
from django.utils.translation import gettext_lazy as _lazy
from django.utils.translation import pgettext

from kitsune.customercare.markup import render_description
from kitsune.customercare.models import accepted_context_for
from kitsune.customercare.utils import create_support_ticket
from kitsune.products.models import OSArchitecture, OSFamily, OSRelease, ZendeskTopicConfiguration

OS_CODES = {
    (OSFamily.WINDOWS, OSArchitecture.X64): "win64",
    (OSFamily.WINDOWS, OSArchitecture.ARM64): "win_arm64",
    (OSFamily.WINDOWS, OSArchitecture.X86): "win32",
    (OSFamily.MACOS, ""): "mac",
    (OSFamily.LINUX, OSArchitecture.X64): "linux64",
    (OSFamily.LINUX, OSArchitecture.ARM64): "linux_arm64",
    (OSFamily.ANDROID, ""): "android",
    (OSFamily.IOS, ""): "ios",
}
RELEASE_FAMILIES = (OSFamily.WINDOWS, OSFamily.MACOS, OSFamily.LINUX)

ARCHITECTURE_KEYWORDS = {
    OSArchitecture.X64: "64-bit x86_64 amd64",
    OSArchitecture.ARM64: "aarch64",
    OSArchitecture.X86: "32-bit i386 i686",
}


def release_architectures(release):
    """The architectures a release is also offered with, each as its own choice."""
    if release.family == OSFamily.WINDOWS:
        # 32-bit Windows ended with Windows 10.
        if release.slug == "windows-10":
            return (OSArchitecture.X64, OSArchitecture.ARM64, OSArchitecture.X86)
        return (OSArchitecture.X64, OSArchitecture.ARM64)
    if release.family == OSFamily.LINUX:
        return (OSArchitecture.X64, OSArchitecture.ARM64)
    return ()


UPDATE_CHANNEL_CHOICES = [
    ("", _lazy("Select update channel")),
    # L10n: "ESR" is short for Extended Support Release, a Firefox update channel.
    ("esr", _lazy("ESR")),
    ("rapid_release", _lazy("Rapid Release")),
    ("full_release", _lazy("Full Release")),
    ("beta", _lazy("Beta")),
    ("other", _lazy("Other")),
]

POLICY_DISTRIBUTION_CHOICES = [
    ("", _lazy("Select policy distribution method")),
    ("firefox_admin_console", _lazy("Firefox Enterprise Admin Console")),
    # L10n: Please don't translate "ADMX". It's a Windows file type.
    ("group_policy_admx", _lazy("Windows Group Policy (ADMX)")),
    # L10n: Please don't translate "Intune", "OMA-URI", or "ADMX". They're technical names.
    ("windows_mdm", _lazy("Windows MDM (Intune / OMA-URI / ADMX-backed)")),
    (
        "macos_config_profiles",
        # L10n: Please don't translate ".mobileconfig", ".plist", or "Jamf". The first two
        # are file types and Jamf is a product name.
        _lazy(
            "macOS Configuration Profiles (.mobileconfig / .plist, including MDM tools like Jamf)"
        ),
    ),
    # L10n: Please don't translate "policies.json". It's a file name.
    ("policies_json", _lazy("policies.json (manual deployment, all platforms)")),
    # L10n: Please don't translate "mozilla.cfg" or "autoconfig.js". They're file names.
    ("autoconfig", _lazy("Autoconfig (mozilla.cfg + autoconfig.js)")),
    ("not_sure", _lazy("Not sure / Need help selecting")),
]

URGENCY_CHOICES = [
    ("", _lazy("Select urgency")),
    (
        "critical",
        # L10n: Please don't translate "SEV1". It's a standard severity level name.
        _lazy("SEV1 (Critical) – Production outage or security incident"),
    ),
    (
        "high",
        # L10n: Please don't translate "SEV2". It's a standard severity level name.
        _lazy("SEV2 (High) – Major degradation; workaround available"),
    ),
    (
        "normal",
        # L10n: Please don't translate "SEV3". It's a standard severity level name.
        _lazy("SEV3 (Normal) – Minor issue; no urgent business impact"),
    ),
]

OS_TAGS = {
    "win64": "seg-platform-win64",
    "win_arm64": "seg-platform-win-arm64",
    "win32": "seg-platform-win32",
    "mac": "seg-platform-mac",
    "linux64": "seg-platform-linux64",
    "linux_arm64": "seg-platform-linux-arm64",
    "android": "seg-platform-android",
    "ios": "seg-platform-ios",
}
# For a platform sent without an OS code: Windows or Linux of unknown architecture, or Other.
FAMILY_TAGS = {
    OSFamily.WINDOWS: "seg-platform-windows",
    OSFamily.LINUX: "seg-platform-linux",
    OSFamily.OTHER: "seg-platform-other",
}

UPDATE_CHANNEL_TAGS = {
    "esr": "seg-rel-esr",
    "rapid_release": "seg-rel-rapid-release",
    "full_release": "seg-rel-full-release",
    "beta": "seg-rel-beta",
    "other": "seg-rel-channel-other",
}

POLICY_DISTRIBUTION_TAGS = {
    "firefox_admin_console": "seg-firefox-admin-console",
    "group_policy_admx": "seg-policy-windows-gpo",
    "windows_mdm": "seg-policy-windows-mdm",
    "macos_config_profiles": "seg-policy-macos-config-profiles",
    "policies_json": "seg-policy-json",
    "autoconfig": "seg-policy-autoconfig",
    "not_sure": "seg-policy-dist-other",
}

URGENCY_TAGS = {
    "normal": "seg-sev3",
    "high": "seg-sev2",
    "critical": "seg-sev1",
}

# Zendesk silently truncates comment bodies past 64 kB.
MAX_DESCRIPTION_HTML_BYTES = 64_000
DESCRIPTION_TOO_LONG = _lazy("This description is too long to send. Please shorten it.")


class OSReleaseSelect(forms.Select):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.os_choices = {}

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        if choice := self.os_choices.get(value):
            release, architecture = choice
            option["attrs"]["data-family"] = release.family
            option["attrs"]["data-keywords"] = " ".join(
                filter(None, (release.keywords, ARCHITECTURE_KEYWORDS.get(architecture)))
            )
        return option


class ZendeskForm(forms.Form):
    """Form for submitting a ticket to Zendesk."""

    required_css_class = "required"

    email = forms.EmailField(
        label=_lazy("Contact e-mail"), required=True, widget=forms.HiddenInput
    )
    category = forms.ChoiceField(
        label=_lazy("What do you need help with?"), required=True, choices=[]
    )
    urgency = forms.ChoiceField(
        label=_lazy("What is the impact to your org?"),
        choices=URGENCY_CHOICES,
        required=False,
    )
    os_family = forms.ChoiceField(
        label=_lazy("Operating system"),
        choices=OSFamily.choices,
        widget=forms.RadioSelect,
        required=False,
    )
    os_release = forms.ChoiceField(
        label=_lazy("Version"),
        # L10n: Help for the searchable list of operating system versions on the support form.
        help_text=_lazy("Select from the list, or type a version that isn't listed."),
        widget=OSReleaseSelect,
        required=False,
    )
    os_other = forms.CharField(
        label=_lazy("Operating system name and version"), max_length=100, required=False
    )
    update_channel = forms.ChoiceField(
        label=_lazy("What update channel are you using?"),
        choices=UPDATE_CHANNEL_CHOICES,
        required=False,
    )
    policy_distribution = forms.ChoiceField(
        # L10n: These are Firefox enterprise policies: settings that IT admins apply to
        # every copy of Firefox in their company.
        label=_lazy("How are you distributing policies?"),
        choices=POLICY_DISTRIBUTION_CHOICES,
        required=False,
    )
    subject = forms.CharField(label=_lazy("Subject"), max_length=255)
    description = forms.CharField(
        label=_lazy("Tell us more"),
        widget=forms.Textarea(),
        # Rejects long input unrendered; not max_length, whose maxlength makes browsers clip pastes.
        validators=[MaxLengthValidator(MAX_DESCRIPTION_HTML_BYTES, message=DESCRIPTION_TOO_LONG)],
        # L10n: Keep the three backticks (```) as they are: typing them marks code.
        help_text=_lazy(
            "You can format text with Markdown. To share an error message or code, "
            "put it between two lines of three backticks (```)."
        ),
    )
    country = forms.CharField(widget=forms.HiddenInput, required=False, max_length=255)

    def __init__(self, *args, product, zendesk_config, coverage=None, user=None, **kwargs):
        super().__init__(*args, **kwargs)

        self.product = product
        self.zendesk_config = zendesk_config
        self.coverage = coverage
        self.user = user

        is_loginless = product.slug in settings.LOGIN_EXCEPTIONS and (
            not user or not user.is_authenticated
        )

        if is_loginless:
            self.fields["email"].widget = forms.EmailInput()
        else:
            self.fields["email"].initial = user.email
            self.fields["email"].disabled = True

        topic_configs = list(
            ZendeskTopicConfiguration.objects.filter(zendesk_config=zendesk_config)
            .select_related("zendesk_topic")
            .order_by("display_order")
        )
        self.topics = {config.zendesk_topic.slug: config.zendesk_topic for config in topic_configs}
        self.fields["category"].choices = [
            ("", _lazy("Select a reason for contacting")),
            *[
                (
                    config.zendesk_topic.slug,
                    pgettext(
                        "DB: products.ZendeskTopic.form_title", config.zendesk_topic.form_title
                    ),
                )
                for config in topic_configs
                if config.loginless_only == is_loginless
            ],
        ]

        if coverage:
            self.fields["os_family"].choices = [
                choice
                for choice in self.fields["os_family"].choices
                if choice[0] not in (OSFamily.ANDROID, OSFamily.IOS)
            ]

        # Each value is a release slug, or "slug:architecture" for a release with its architecture.
        self.os_choices = {}
        if zendesk_config.enable_os_field:
            grouped_choices = {}
            for release in OSRelease.objects.visible():
                rows = grouped_choices.setdefault(release.family, [])
                self.os_choices[release.slug] = (release, "")
                rows.append((release.slug, release.name))
                for architecture in release_architectures(release):
                    value = f"{release.slug}:{architecture}"
                    self.os_choices[value] = (release, architecture)
                    rows.append((value, f"{release.name} {architecture.label}"))
            self.fields["os_release"].widget.os_choices = self.os_choices
            self.fields["os_release"].choices = [
                ("", _lazy("Not sure")),
                *[
                    (label, grouped_choices[family])
                    for family, label in OSFamily.choices
                    if family in grouped_choices
                ],
                # L10n: The operating system version isn't in the list.
                ("other", _lazy("Not listed")),
            ]

        for name, enabled in (
            ("os_family", zendesk_config.enable_os_field),
            ("os_release", zendesk_config.enable_os_field),
            ("os_other", zendesk_config.enable_os_field),
            ("update_channel", zendesk_config.enable_deployment_fields),
            ("policy_distribution", zendesk_config.enable_deployment_fields),
            ("urgency", zendesk_config.enable_urgency_field),
        ):
            field = self.fields[name]
            field.disabled = not enabled
            if not enabled:
                field.widget = forms.HiddenInput()
            field.required = enabled and not name.startswith("os_")

        self.label_suffix = ""

    def clean_email(self):
        email = self.cleaned_data.get("email")
        if not email:
            return email

        if (
            ("@" in email and re.search(r"\.[a-zA-Z]{2,}\d+", email.split("@", 1)[1]))
            or email.count("@") != 1
            or " " in email
        ):
            raise forms.ValidationError(_lazy("Please enter a valid email address."))

        return email

    def clean_description(self):
        description = self.cleaned_data["description"]
        if len(render_description(description).encode("utf-8")) > MAX_DESCRIPTION_HTML_BYTES:
            raise forms.ValidationError(DESCRIPTION_TOO_LONG)
        return description

    def clean(self):
        cleaned_data = super().clean()
        family = cleaned_data.get("os_family") or ""
        other = cleaned_data.get("os_other") or ""
        release, architecture = self.os_choices.get(cleaned_data.get("os_release"), (None, ""))
        if release and family and family != release.family:
            self.add_error(
                "os_release", _lazy("Choose a version of the selected operating system.")
            )
            return cleaned_data

        if release:
            details = {
                "family": release.family,
                "release": release.slug,
                "release_label": release.name,
                "architecture": architecture,
            }
        # Typed text: "Use …" with JavaScript, the always-shown name field without it.
        elif other and family in RELEASE_FAMILIES:
            details = {"family": family, "release": "other", "other": other}
        elif other and family in ("", OSFamily.OTHER):
            details = {"family": OSFamily.OTHER, "other": other}
        else:
            details = {"family": family}
        cleaned_data["os_details"] = {name: value for name, value in details.items() if value}
        cleaned_data["os"] = OS_CODES.get((details["family"], details.get("architecture", "")), "")
        return cleaned_data

    def send(self, user):
        """Create a SupportTicket record and trigger async classification."""
        zendesk_topic = self.topics.get(self.cleaned_data.get("category"))
        zendesk_tags = []

        if zendesk_topic:
            for tag_value in zendesk_topic.tags_dict.values():
                if tag_value:
                    if isinstance(tag_value, list):
                        zendesk_tags.extend(tag_value)
                    else:
                        zendesk_tags.append(tag_value)

        for field, tags in (
            ("os", OS_TAGS),
            ("update_channel", UPDATE_CHANNEL_TAGS),
            ("policy_distribution", POLICY_DISTRIBUTION_TAGS),
            ("urgency", URGENCY_TAGS),
        ):
            if tag := tags.get(self.cleaned_data.get(field)):
                zendesk_tags.append(tag)
        if not self.cleaned_data.get("os") and (
            tag := FAMILY_TAGS.get(self.cleaned_data.get("os_details", {}).get("family"))
        ):
            zendesk_tags.append(tag)

        if settings.STAGE:
            zendesk_tags.append("stage")

        accepted_context = accepted_context_for(
            self.product, self.zendesk_config, self.coverage, topics=self.topics.values()
        )
        accepted_context["selected_topic_id"] = zendesk_topic.topic_id if zendesk_topic else None
        return create_support_ticket(
            user if (user and user.is_authenticated) else None,
            self.product,
            subject=self.cleaned_data["subject"],
            description=self.cleaned_data["description"],
            category=self.cleaned_data.get("category", ""),
            email=self.cleaned_data["email"],
            os=self.cleaned_data.get("os", ""),
            os_details=self.cleaned_data.get("os_details", {}),
            country=self.cleaned_data.get("country", ""),
            update_channel=self.cleaned_data.get("update_channel", ""),
            policy_distribution=self.cleaned_data.get("policy_distribution", ""),
            urgency=self.cleaned_data.get("urgency", ""),
            zendesk_tags=zendesk_tags,
            coverage=self.coverage,
            accepted_context=accepted_context,
        )


class SupportTicketReplyForm(forms.Form):
    """Form for a ticket owner to author a reply that will be posted to Zendesk."""

    body = forms.CharField(
        label=_lazy("Reply"),
        widget=forms.Textarea,
        max_length=65_535,
        error_messages={
            "required": _lazy("Please enter a reply."),
            "max_length": _lazy("Replies are limited to %(limit_value)d characters."),
        },
    )

    def __init__(self, *args, placeholder=None, **kwargs):
        super().__init__(*args, **kwargs)
        if placeholder:
            self.fields["body"].widget.attrs["placeholder"] = placeholder
