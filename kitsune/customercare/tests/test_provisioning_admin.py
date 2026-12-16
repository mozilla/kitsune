import time
from unittest.mock import patch

from django.contrib import admin
from django.test import Client, override_settings
from django.urls import path

from kitsune.customercare.admin import CompanyIdentityAdmin
from kitsune.customercare.models import CompanyIdentity
from kitsune.groups.tests import DepartmentFactory, EnterpriseCompanyFactory
from kitsune.sumo.tests import TestCase
from kitsune.sumo.urlresolvers import reverse
from kitsune.urls import urlpatterns as sumo_urlpatterns
from kitsune.users.tests import UserFactory

urlpatterns = [path("admin/", admin.site.urls), *sumo_urlpatterns]
ACCOUNT_ID = "001XX0000000001AAA"


@override_settings(
    ENTERPRISE_GROUP_SLUG="salesforce-admin-root", ROOT_URLCONF=__name__, READ_ONLY=False
)
class CompanyIdentityAdminTests(TestCase):
    def setUp(self):
        super().setUp()
        self.company = EnterpriseCompanyFactory()
        self.client = Client()
        self.client.force_login(
            UserFactory(is_staff=True, is_superuser=True),
            backend="kitsune.users.auth.SumoOIDCAuthBackend",
        )
        session = self.client.session
        session["oidc_id_token_expiration"] = time.time() + 3600
        session.save()
        self.add_url = reverse("admin:customercare_companyidentity_add")

    def test_linking_a_company_without_an_identity_creates_it(self):
        data = {"group_profile": self.company.pk, "salesforce_account_id": ACCOUNT_ID}
        self.assertEqual(self.client.post(self.add_url, data).status_code, 302)
        self.assertEqual(
            CompanyIdentity.objects.get(group_profile=self.company).salesforce_account_id,
            ACCOUNT_ID,
        )

    def test_staff_change_the_account_id_but_never_delete_an_identity(self):
        identity = CompanyIdentity.objects.create(group_profile=self.company, zendesk_id="123")
        url = reverse("admin:customercare_companyidentity_change", args=[identity.pk])
        for value, stored in ((ACCOUNT_ID, ACCOUNT_ID), ("", None)):
            with self.subTest(value=value):
                response = self.client.post(url, {"salesforce_account_id": value})
                self.assertEqual(response.status_code, 302)
                identity.refresh_from_db()
                self.assertEqual(
                    (identity.salesforce_account_id, identity.zendesk_id), (stored, "123")
                )
        delete_url = reverse("admin:customercare_companyidentity_delete", args=[identity.pk])
        self.assertEqual(self.client.post(delete_url, {"post": "yes"}).status_code, 403)
        self.assertTrue(CompanyIdentity.objects.filter(pk=identity.pk).exists())
        company_url = reverse("admin:groups_groupprofile_delete", args=[self.company.pk])
        self.assertEqual(self.client.post(company_url, {"post": "yes"}).status_code, 302)
        self.assertFalse(CompanyIdentity.objects.filter(pk=identity.pk).exists())

    def test_saving_the_account_id_keeps_a_zendesk_id_synced_meanwhile(self):
        identity = CompanyIdentity.objects.create(group_profile=self.company)
        url = reverse("admin:customercare_companyidentity_change", args=[identity.pk])
        load = CompanyIdentityAdmin.get_object

        def load_then_sync(admin_self, request, object_id, from_field=None):
            loaded = load(admin_self, request, object_id, from_field)
            CompanyIdentity.objects.filter(pk=identity.pk).update(zendesk_id="999")
            return loaded

        with patch.object(CompanyIdentityAdmin, "get_object", load_then_sync):
            response = self.client.post(url, {"salesforce_account_id": ACCOUNT_ID})
        self.assertEqual(response.status_code, 302)
        identity.refresh_from_db()
        self.assertEqual(
            (identity.salesforce_account_id, identity.zendesk_id), (ACCOUNT_ID, "999")
        )

    def test_invalid_links_are_refused(self):
        CompanyIdentity.objects.create(
            group_profile=EnterpriseCompanyFactory(), salesforce_account_id="001XX0000000009AAA"
        )
        has_identity = EnterpriseCompanyFactory()
        CompanyIdentity.objects.create(group_profile=has_identity)
        for field, changes in (
            ("salesforce_account_id", {"salesforce_account_id": ACCOUNT_ID[:15]}),
            ("salesforce_account_id", {"salesforce_account_id": "001XX-000000001AAA"}),
            ("salesforce_account_id", {"salesforce_account_id": "001XX0000000009AAA"}),
            ("group_profile", {"group_profile": has_identity.pk}),
            ("group_profile", {"group_profile": DepartmentFactory(company=self.company).pk}),
            ("group_profile", {"group_profile": self.company.get_root().pk}),
        ):
            with self.subTest(changes=changes):
                data = {"group_profile": self.company.pk, "salesforce_account_id": ACCOUNT_ID}
                response = self.client.post(self.add_url, {**data, **changes})
                self.assertEqual(response.status_code, 200)
                self.assertIn(field, response.context["adminform"].form.errors)
        self.assertEqual(CompanyIdentity.objects.count(), 2)
