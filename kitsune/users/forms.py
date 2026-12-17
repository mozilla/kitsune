import re
from datetime import datetime
from zoneinfo import ZoneInfo

from django import forms
from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy

from kitsune.users.models import ContributionAreas, Profile
from kitsune.users.theme import (
    DEFAULT_THEME_PREFERENCE,
    THEME_PREFERENCE_SETTING,
    THEME_PREFERENCES,
    set_theme_preference,
)
from kitsune.users.utils import add_to_contributors
from kitsune.users.widgets import MonthYearWidget

USERNAME_INVALID = _lazy(
    "Username may contain only English letters, " "numbers and ./-/_ characters."
)
USERNAME_REQUIRED = _lazy("Username is required.")
USERNAME_SHORT = _lazy(
    "Username is too short (%(show_value)s characters). "
    "It must be at least %(limit_value)s characters."
)
USERNAME_LONG = _lazy(
    "Username is too long (%(show_value)s characters). "
    "It must be %(limit_value)s characters or less."
)
EMAIL_REQUIRED = _lazy("Email address is required.")
EMAIL_SHORT = _lazy(
    "Email address is too short (%(show_value)s characters). "
    "It must be at least %(limit_value)s characters."
)
EMAIL_LONG = _lazy(
    "Email address is too long (%(show_value)s characters). "
    "It must be %(limit_value)s characters or less."
)
PASSWD_REQUIRED = _lazy("Password is required.")
PASSWD2_REQUIRED = _lazy("Please enter your password twice.")
PASSWD_MIN_LENGTH = 8
PASSWD_MIN_LENGTH_MSG = _lazy("Password must be 8 or more characters.")

USERNAME_CACHE_KEY = "username-blacklist"

THEME_PREFERENCE_LABELS = {
    "system": _lazy("System"),
    "light": _lazy("Light"),
    "dark": _lazy("Dark"),
}


class SettingsForm(forms.Form):
    forums_watch_new_thread = forms.BooleanField(
        required=False, label=_lazy("Watch forum threads I start")
    )
    forums_watch_after_reply = forms.BooleanField(
        required=False, label=_lazy("Watch forum threads I comment in")
    )
    kbforums_watch_new_thread = forms.BooleanField(
        required=False, label=_lazy("Watch KB discussion threads I start")
    )
    kbforums_watch_after_reply = forms.BooleanField(
        required=False, label=_lazy("Watch KB discussion threads I comment in")
    )
    questions_watch_after_reply = forms.BooleanField(
        required=False, label=_lazy("Watch Question threads I comment in")
    )
    email_private_messages = forms.BooleanField(
        required=False, label=_lazy("Send emails for private messages")
    )

    def __init__(self, *args, theme_enabled=False, **kwargs):
        super().__init__(*args, **kwargs)
        if theme_enabled:
            self.fields[THEME_PREFERENCE_SETTING] = forms.ChoiceField(
                label=_lazy("Appearance"),
                choices=[(value, THEME_PREFERENCE_LABELS[value]) for value in THEME_PREFERENCES],
                initial=DEFAULT_THEME_PREFERENCE,
            )

    def save_for_user(self, user):
        for field in list(self.fields.keys()):
            if field == THEME_PREFERENCE_SETTING:
                set_theme_preference(user, self.cleaned_data[field])
                continue
            value = str(self.cleaned_data[field])
            setting = user.settings.filter(name=field)
            update_count = setting.update(value=value)
            if update_count == 0:
                # This user didn't have this setting so create it.
                user.settings.create(name=field, value=value)


class ContributionAreaForm(forms.Form):
    area = forms.MultipleChoiceField(
        label="",
        required=False,
        choices=ContributionAreas.choices,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "field"}),
    )

    def __init__(self, *args, **kwargs):
        self.request = kwargs.pop("request", None)
        super().__init__(*args, **kwargs)
        if self.request and self.request.user.is_authenticated:
            groups_qs = self.request.user.groups.filter(
                name__in=ContributionAreas.get_values()
            ).values_list("name", flat=True)
            self.fields["area"].initial = list(groups_qs)

    def save(self):
        user = self.request.user
        if not user.is_authenticated:
            return
        cdata = self.cleaned_data.get("area")
        all_data = ContributionAreas.get_values()
        groups_to_remove = list(set(all_data) - set(cdata))
        groups_to_add = list(set(all_data).intersection(set(cdata)))
        for group_name in groups_to_add:
            add_to_contributors(
                user, user.profile.locale, ContributionAreas._value2member_map_[group_name].name
            )

        groups = []
        groups_to_remove += settings.LEGACY_CONTRIBUTOR_GROUPS
        for group_name in groups_to_remove:
            try:
                groups.append(Group.objects.get(name=group_name))
            except Group.DoesNotExist:
                continue
        user.groups.remove(*groups)


class UserForm(forms.ModelForm):
    """Form for editing the username of Django's user model."""

    class Meta:
        model = User
        fields = ["username"]
        help_texts = {
            "username": _lazy(
                """
                Keep in mind your username is visible to the public.
                This is a required field that must be unique, 150 characters or fewer.
                This value may contain only letters, numbers, and @/./+/-/_ characters.
                """
            )
        }


# tzdata keeps retired timezone names as aliases, so the timezone dropdown would list
# both. Offer only the current name, and show it for profiles that saved the old one.
RETIRED_TIMEZONES = {"Europe/Kiev": "Europe/Kyiv"}


class ProfileForm(forms.ModelForm):
    """The form for editing the user's profile."""

    involved_from = forms.DateField(
        required=False,
        label=_lazy("Involved with Mozilla from"),
        widget=MonthYearWidget(years=list(range(1998, datetime.today().year + 1)), required=False),
    )

    class Meta:
        model = Profile
        fields = (
            "name",
            "bio",
            "public_email",
            "website",
            "twitter",
            "people_mozilla_org",
            "community_mozilla_org",
            "matrix_handle",
            "country",
            "city",
            "timezone",
            "locale",
            "involved_from",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        for field in list(self.fields.values()):
            if isinstance(field, forms.CharField):
                field.empty_value = ""

        timezone_field = self.fields["timezone"]
        timezone_field.choices = [
            (tz, label) for tz, label in timezone_field.choices if str(tz) not in RETIRED_TIMEZONES
        ]
        current_timezone = RETIRED_TIMEZONES.get(str(self.initial.get("timezone")))
        if current_timezone:
            self.initial["timezone"] = ZoneInfo(current_timezone)


def username_allowed(username):
    """Returns True if the given username is not a blatent bad word."""

    if not username:
        return False
    blacklist = cache.get(USERNAME_CACHE_KEY)
    if blacklist is None:
        f = open(settings.USERNAME_BLACKLIST)
        blacklist = [w.strip() for w in f.readlines()]
        cache.set(USERNAME_CACHE_KEY, blacklist, settings.CACHE_SHORT_TIMEOUT)  # 1 hour
    # Lowercase
    username = username.lower()
    # Add lowercased and non alphanumerics to start.
    usernames = {username, re.sub(r"\W", "", username)}
    # Add words split on non alphanumerics.
    for name in re.findall(r"\w+", username):
        usernames.add(name)
    # Do any match the bad words?
    return not usernames.intersection(blacklist)


def _check_username(username):
    if username and not username_allowed(username):
        msg = _(
            "The user name you entered is inappropriate. Please pick "
            "another and consider that our helpers are other Firefox "
            "users just like you."
        )
        raise forms.ValidationError(msg)
