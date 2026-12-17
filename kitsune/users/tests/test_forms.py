from zoneinfo import ZoneInfo

from django.forms import ValidationError

from kitsune.sumo.tests import TestCase
from kitsune.users.forms import ProfileForm, username_allowed
from kitsune.users.models import Profile
from kitsune.users.validators import UsernameValidator


class UsernameValidatorTestCase(TestCase):
    def test_valid_and_invalid_names(self):
        for name in ("a_valid_name", "valid123", "valid_name_123"):
            with self.subTest(name):
                UsernameValidator(name)
        for name in ("x/", "@x", "user-name", "/../../wp-login.php"):
            with self.subTest(name):
                self.assertRaises(ValidationError, UsernameValidator, name)


class Testusername_allowed(TestCase):
    def test_good_names(self):
        data = [
            ("ana", True),
            ("rlr", True),
            ("anal", False),
        ]

        for name, expected in data:
            self.assertEqual(username_allowed(name), expected)


class ProfileFormTimezoneTests(TestCase):
    def test_retired_timezone_is_not_offered(self):
        offered = {str(tz) for tz, _label in ProfileForm().fields["timezone"].choices}
        self.assertIn("Europe/Kyiv", offered)
        self.assertNotIn("Europe/Kiev", offered)

    def test_retired_timezone_shows_the_current_name(self):
        form = ProfileForm(instance=Profile(timezone="Europe/Kiev"))
        self.assertEqual(form.initial["timezone"], ZoneInfo("Europe/Kyiv"))

    def test_other_timezones_are_unchanged(self):
        form = ProfileForm(instance=Profile(timezone="Europe/Paris"))
        self.assertEqual(form.initial["timezone"], ZoneInfo("Europe/Paris"))
