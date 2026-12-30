import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date
from threading import Barrier, Event
from unittest.mock import patch

from django.contrib import admin
from django.core.exceptions import ValidationError
from django.db import connections, transaction
from django.db.models.deletion import ProtectedError
from django.test import Client, TransactionTestCase, override_settings
from django.urls import path

from kitsune.customercare.models import CompanyIdentity
from kitsune.customercare.tests import EnterpriseTicketFactory
from kitsune.customercare.zendesk import ZendeskClient
from kitsune.groups import membership
from kitsune.groups.models import GroupProfile
from kitsune.groups.tests import DepartmentFactory, EnterpriseCompanyFactory, GroupProfileFactory
from kitsune.products.admin import lock_contract_company
from kitsune.products.models import Product, SupportContract, SupportCoverage, ZendeskConfig
from kitsune.products.tests import ProductFactory, SupportCoverageFactory, ZendeskConfigFactory
from kitsune.sumo.tests import TestCase
from kitsune.sumo.urlresolvers import reverse
from kitsune.urls import urlpatterns as sumo_urlpatterns
from kitsune.users.tests import UserFactory, add_permission

urlpatterns = [path("admin/", admin.site.urls), *sumo_urlpatterns]
Status = SupportContract.Status


class ContractAdminFixtures:
    def setUp(self):
        super().setUp()
        self.actor = UserFactory(is_staff=True, is_superuser=True)
        self.company = EnterpriseCompanyFactory()
        self.product = ProductFactory()
        self.config = ZendeskConfigFactory()
        self.add_url = reverse("admin:products_supportcontract_add")

    def admin_client(self):
        client = Client()
        client.force_login(self.actor, backend="kitsune.users.auth.SumoOIDCAuthBackend")
        session = client.session
        session["oidc_id_token_expiration"] = time.time() + 3600
        session.save()
        return client

    def change_url(self, contract):
        return reverse("admin:products_supportcontract_change", args=[contract.pk])

    def delete_url(self, contract):
        return reverse("admin:products_supportcontract_delete", args=[contract.pk])

    def covered(self, starts_on="2026-01-01", ends_on="2026-03-31", **kwargs):
        kwargs.setdefault("contract__company", self.company)
        kwargs.setdefault("product", self.product)
        return SupportCoverageFactory(
            contract__starts_on=date.fromisoformat(starts_on),
            contract__ends_on=date.fromisoformat(ends_on),
            **kwargs,
        )

    def coverage_row(self, coverage=None, **changes):
        coverage = coverage or SupportCoverage(
            product=self.product,
            zendesk_config=self.config,
            zendesk_product_value="firefox-enterprise",
            includes_chat=True,
        )
        return {
            "id": coverage.pk or "",
            "contract": coverage.contract_id or "",
            "product": coverage.product_id,
            "zendesk_config": coverage.zendesk_config_id,
            "zendesk_product_value": coverage.zendesk_product_value,
            "includes_chat": "on" if coverage.includes_chat else "",
            **changes,
        }

    def contract_data(self, *, contract=None, coverages=None, **changes):
        contract = contract or SupportContract(
            company=self.company,
            name="Annual support",
            starts_on=date(2026, 1, 1),
            ends_on=date(2026, 3, 31),
        )
        if coverages is None:
            rows = contract.coverages.all() if contract.pk else [None]
            coverages = [self.coverage_row(coverage) for coverage in rows]
        data = {
            field: getattr(contract, field) for field in ("name", "status", "starts_on", "ends_on")
        }
        data.update(
            {
                "company": contract.company_id,
                "_save": "Save",
                "coverages-TOTAL_FORMS": str(len(coverages)),
                "coverages-INITIAL_FORMS": str(sum(bool(row["id"]) for row in coverages)),
                "coverages-MIN_NUM_FORMS": "1",
                "coverages-MAX_NUM_FORMS": "1000",
                **changes,
            }
        )
        for index, row in enumerate(coverages):
            data.update({f"coverages-{index}-{key}": value for key, value in row.items()})
        return data

    def assert_overlap_rejected(self, response, contract=None):
        self.assertContains(response, "already covers a selected product")
        if contract is not None:
            ends_on = contract.ends_on
            contract.refresh_from_db()
            self.assertEqual(contract.ends_on, ends_on)


@override_settings(
    ENTERPRISE_GROUP_SLUG="contract-admin-root", ROOT_URLCONF=__name__, READ_ONLY=False
)
class SupportContractAdminTests(ContractAdminFixtures, TestCase):
    def setUp(self):
        super().setUp()
        self.client = self.admin_client()

    def test_create_bundle_with_independent_zendesk_configs(self):
        other_product, other_config = ProductFactory(), ZendeskConfigFactory()
        rows = [
            self.coverage_row(),
            self.coverage_row(
                product=other_product.pk,
                zendesk_config=other_config.pk,
                zendesk_product_value="vpn_relay_bundle",
                includes_chat="",
            ),
        ]
        with patch.object(ZendeskClient, "__init__", side_effect=AssertionError):
            response = self.client.post(self.add_url, self.contract_data(coverages=rows))
        self.assertEqual(response.status_code, 302)
        self.assertIsNone(CompanyIdentity.objects.get(group_profile=self.company).zendesk_id)
        contract = self.company.support_contracts.get()
        self.assertCountEqual(
            contract.coverages.values_list(
                "product_id", "zendesk_config_id", "zendesk_product_value", "includes_chat"
            ),
            [
                (self.product.pk, self.config.pk, "firefox-enterprise", True),
                (other_product.pk, other_config.pk, "vpn_relay_bundle", False),
            ],
        )

    def test_edit_contract_and_coverage_without_moving_company_or_product(self):
        coverage = self.covered()
        contract = coverage.contract
        data = self.contract_data(
            contract=contract,
            company=EnterpriseCompanyFactory().pk,
            name="Renewed agreement",
            languages=["el", "de"],
        )
        data["coverages-0-zendesk_product_value"] = "firefox"
        response = self.client.post(
            self.change_url(contract), {**data, "coverages-0-product": ProductFactory().pk}
        )
        self.assertContains(response, "The product of a saved coverage cannot be changed.")
        self.assertEqual(self.client.post(self.change_url(contract), data).status_code, 302)
        contract.refresh_from_db()
        coverage.refresh_from_db()
        self.assertEqual(contract.company, self.company)
        self.assertEqual(contract.name, "Renewed agreement")
        self.assertEqual(contract.languages, ["de", "el"])
        self.assertEqual(coverage.product, self.product)
        self.assertEqual(coverage.zendesk_product_value, "firefox")

    def test_invalid_period_and_non_company_choices_are_field_errors(self):
        unrelated = GroupProfileFactory()
        for field, changes in (
            ("ends_on", {"starts_on": "2026-04-01", "ends_on": "2026-03-31"}),
            ("company", {"company": "not-a-company"}),
            ("company", {"company": "9" * 100}),
            ("company", {"company": self.company.get_root().pk}),
            ("company", {"company": DepartmentFactory(company=self.company).pk}),
            ("company", {"company": unrelated.pk}),
            ("company", {"company": EnterpriseCompanyFactory(root=unrelated).pk}),
            ("languages", {"languages": ["en-US"]}),
            ("languages", {"languages": ["xx"]}),
        ):
            with self.subTest(changes=changes):
                response = self.client.post(self.add_url, self.contract_data(**changes))
                self.assertEqual(response.status_code, 200)
                self.assertIn(field, response.context["adminform"].form.errors)
                self.assertFalse(SupportContract.objects.exists())

    def test_missing_enterprise_root_is_a_form_error(self):
        with override_settings(ENTERPRISE_GROUP_SLUG="missing-contract-root"):
            self.assertEqual(self.client.get(self.add_url).status_code, 200)
            response = self.client.post(self.add_url, self.contract_data())
        self.assertEqual(response.status_code, 200)
        self.assertIn("company", response.context["adminform"].form.errors)
        self.assertFalse(SupportContract.objects.exists())

    def test_empty_and_duplicate_coverages_are_rejected(self):
        duplicate = self.coverage_row(zendesk_config=ZendeskConfigFactory().pk)
        for rows in ([], [self.coverage_row(), duplicate]):
            with self.subTest(rows=rows):
                response = self.client.post(self.add_url, self.contract_data(coverages=rows))
                errors = response.context["inline_admin_formsets"][0].formset.non_form_errors()
                self.assertContains(response, errors[0])
                self.assertFalse(SupportContract.objects.exists())
                self.assertFalse(SupportCoverage.objects.exists())

    def test_active_and_suspended_contracts_block_inclusive_overlap(self):
        for existing, new in (
            (Status.ACTIVE, Status.SUSPENDED),
            (Status.SUSPENDED, Status.ACTIVE),
        ):
            company = EnterpriseCompanyFactory()
            self.covered(contract__company=company, contract__status=existing)
            for start, end in (
                ("2025-12-01", "2026-01-01"),
                ("2026-03-31", "2026-04-30"),
                ("2026-02-01", "2026-02-28"),
                ("2025-12-01", "2026-04-30"),
            ):
                with self.subTest(existing=existing, new=new, start=start, end=end):
                    data = self.contract_data(
                        company=company.pk, status=new, starts_on=start, ends_on=end
                    )
                    response = self.client.post(self.add_url, data)
                    self.assert_overlap_rejected(response)
                    self.assertEqual(company.support_contracts.count(), 1)

    def test_cancelled_adjacent_and_unrelated_coverage_do_not_block(self):
        for existing, changes in (
            ({"contract__status": Status.CANCELLED}, {"status": Status.ACTIVE}),
            ({"contract__status": Status.ACTIVE}, {"status": Status.CANCELLED}),
            ({"contract__status": Status.CANCELLED}, {"status": Status.SUSPENDED}),
            ({}, {"starts_on": "2026-04-01", "ends_on": "2026-04-01"}),
            ({"contract__company": EnterpriseCompanyFactory()}, {}),
            ({"product": ProductFactory()}, {}),
        ):
            with self.subTest(existing=existing, changes=changes):
                company = EnterpriseCompanyFactory()
                self.covered(**{"contract__company": company, **existing})
                response = self.client.post(
                    self.add_url, self.contract_data(company=company.pk, **changes)
                )
                self.assertEqual(response.status_code, 302)
                self.assertTrue(company.support_contracts.filter(name="Annual support").exists())

    def test_editing_dates_cannot_extend_coverage_into_overlap(self):
        contract = self.covered().contract
        self.covered("2026-04-01", "2026-06-30")
        submitted = SupportCoverageFactory(contract=contract)
        contract_editor = UserFactory(is_staff=True)
        add_permission(contract_editor, SupportContract, "change_supportcontract")
        for actor, coverages in (
            (self.actor, None),
            (contract_editor, None),
            (self.actor, [self.coverage_row(submitted)]),
        ):
            with self.subTest(superuser=actor.is_superuser, omitted=bool(coverages)):
                self.actor = actor
                response = self.admin_client().post(
                    self.change_url(contract),
                    self.contract_data(
                        contract=contract, coverages=coverages, ends_on="2026-04-01"
                    ),
                )
                self.assert_overlap_rejected(response, contract)
                self.assertEqual(contract.coverages.count(), 2)

    def test_add_only_staff_can_create_contract_with_coverage(self):
        self.actor = UserFactory(is_staff=True)
        for model, permission in (
            (SupportContract, "add_supportcontract"),
            (Product, "view_product"),
            (ZendeskConfig, "view_zendeskconfig"),
        ):
            add_permission(self.actor, model, permission)
        client = self.admin_client()
        self.assertContains(client.get(self.add_url), 'name="coverages-0-product"')
        self.assertEqual(client.post(self.add_url, self.contract_data()).status_code, 302)
        self.assertEqual(
            self.company.support_contracts.get().coverages.get().product, self.product
        )

    def test_reactivating_cancelled_contract_rechecks_existing_coverages(self):
        self.covered()
        contract = self.covered(contract__status=Status.CANCELLED).contract
        response = self.client.post(
            self.change_url(contract), self.contract_data(contract=contract, status=Status.ACTIVE)
        )
        self.assert_overlap_rejected(response, contract)
        self.assertEqual(contract.status, Status.CANCELLED)

    def test_contracts_without_a_salesforce_number_store_null(self):
        for company in (self.company, EnterpriseCompanyFactory()):
            data = self.contract_data(
                company=company.pk, salesforce_contract_number="", ironclad_contract_id=""
            )
            self.assertEqual(self.client.post(self.add_url, data).status_code, 302)
        self.assertEqual(
            list(SupportContract.objects.values_list("salesforce_contract_number", flat=True)),
            [None, None],
        )

    def test_contract_edits_never_delete_coverages(self):
        coverage = self.covered(contract__status=Status.CANCELLED)
        data = self.contract_data(contract=coverage.contract)
        data["coverages-0-DELETE"] = "on"
        response = self.client.post(self.change_url(coverage.contract), data)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.company.support_contracts.filter(coverages=coverage).exists())

    def test_only_cancelled_contracts_can_be_deleted(self):
        for status, deletable in (
            (Status.ACTIVE, False),
            (Status.SUSPENDED, False),
            (Status.CANCELLED, True),
        ):
            for bulk in (False, True):
                with self.subTest(status=status, bulk=bulk):
                    contract = self.covered(contract__status=status).contract
                    if bulk:
                        url = reverse("admin:products_supportcontract_changelist")
                        data = {"action": "delete_selected", "_selected_action": [contract.pk]}
                    else:
                        url = self.delete_url(contract)
                        data = {}
                    response = self.client.post(url, {**data, "post": "yes"})
                    self.assertEqual(response.status_code, 302 if deletable else 403)
                    self.assertEqual(
                        SupportContract.objects.filter(pk=contract.pk).exists(), not deletable
                    )

    def test_cancelled_contract_with_tickets_cannot_be_deleted(self):
        coverage = self.covered(contract__status=Status.CANCELLED)
        EnterpriseTicketFactory(coverage=coverage)
        response = self.client.post(self.delete_url(coverage.contract), {"post": "yes"})
        self.assertEqual(len(response.context["protected"]), 1)
        self.assertTrue(self.company.support_contracts.filter(coverages=coverage).exists())

    def test_company_deletion_preserves_contract_history(self):
        coverage = self.covered(contract__status=Status.CANCELLED)
        for record in (self.company, self.company.group, self.company.get_root()):
            with self.subTest(record=repr(record)):
                with self.assertRaises(ProtectedError), transaction.atomic():
                    record.delete()
                self.assertTrue(self.company.support_contracts.filter(coverages=coverage).exists())


@override_settings(
    ENTERPRISE_GROUP_SLUG="contract-concurrency-root",
    ROOT_URLCONF=__name__,
    READ_ONLY=False,
    ES_LIVE_INDEXING=False,
)
class SupportContractConcurrencyTests(ContractAdminFixtures, TransactionTestCase):
    def race(self, *submissions):
        clients = [self.admin_client() for _ in submissions]
        barrier = Barrier(len(submissions), timeout=10)

        def synchronize_company(company_id):
            barrier.wait()
            lock_contract_company(company_id)

        def post(item):
            client, (url, data) = item
            try:
                response = client.post(url, data)
                return response.status_code, response.content
            finally:
                connections.close_all()

        connections.close_all()
        with (
            patch("kitsune.products.admin.lock_contract_company", synchronize_company),
            ThreadPoolExecutor(max_workers=len(submissions)) as pool,
        ):
            results = list(pool.map(post, zip(clients, submissions, strict=True)))
        self.assertCountEqual([status for status, content in results], [200, 302])
        rejected = next(body for status, body in results if status == 200)
        self.assertIn(b"already covers a selected product", rejected)

    def test_simultaneous_overlapping_admin_posts_have_one_winner(self):
        submission = (self.add_url, self.contract_data())
        self.race(submission, submission)
        self.assertEqual(self.company.support_contracts.count(), 1)

    def test_overlapping_edit_and_add_have_one_winner_without_posted_edit_company(self):
        contract = self.covered().contract
        data = self.contract_data(contract=contract, ends_on="2026-04-30")
        del data["company"]
        self.race(
            (self.change_url(contract), data),
            (self.add_url, self.contract_data(starts_on="2026-04-01", ends_on="2026-04-30")),
        )
        blocking = self.company.support_contracts.filter(
            status__in=(Status.ACTIVE, Status.SUSPENDED),
            coverages__product=self.product,
            starts_on__lte=date(2026, 4, 15),
            ends_on__gte=date(2026, 4, 15),
        )
        self.assertEqual(blocking.count(), 1)

    def test_save_as_new_locks_the_posted_company(self):
        contract = self.covered().contract
        company = EnterpriseCompanyFactory()
        self.race(
            (
                self.change_url(contract),
                self.contract_data(contract=contract, company=company.pk, _saveasnew="Save"),
            ),
            (self.add_url, self.contract_data(company=company.pk)),
        )
        self.assertEqual(company.support_contracts.count(), 1)

    def test_contract_add_and_company_move_serialize_in_either_order(self):
        client = self.admin_client()
        root = self.company.get_root()
        hierarchy_gate = membership.lock_enterprise_hierarchy
        for first, expected in (
            ("contract", {"contract": 302, "move": "contracted_company"}),
            ("move", {"contract": 200, "move": "moved"}),
        ):
            with self.subTest(first=first):
                company, target = EnterpriseCompanyFactory(), EnterpriseCompanyFactory()
                first_holds_gate, second_requested_gate = Event(), Event()

                @contextmanager
                def gate(operation, **kwargs):
                    if operation != first:
                        second_requested_gate.set()
                    with hierarchy_gate(**kwargs):
                        if operation == first:
                            first_holds_gate.set()
                            if not second_requested_gate.wait(timeout=10):
                                raise AssertionError("The concurrent operation did not start")
                        yield

                def run(operation):
                    try:
                        if operation != first and not first_holds_gate.wait(timeout=10):
                            raise AssertionError("The first operation did not take the gate")
                        if operation == "contract":
                            data = self.contract_data(company=company.pk)
                            return operation, client.post(self.add_url, data).status_code
                        GroupProfile.objects.move(company, target, "last-child")
                        return operation, "moved"
                    except ValidationError as error:
                        return operation, error.code
                    finally:
                        connections.close_all()

                connections.close_all()
                with (
                    patch(
                        "kitsune.products.admin.lock_enterprise_hierarchy",
                        lambda **kwargs: gate("contract", **kwargs),
                    ),
                    patch(
                        "kitsune.groups.membership.lock_enterprise_hierarchy",
                        lambda **kwargs: gate("move", **kwargs),
                    ),
                    ThreadPoolExecutor(max_workers=2) as pool,
                ):
                    results = dict(pool.map(run, ("contract", "move")))
                self.assertEqual(results, expected)
                contracted = first == "contract"
                self.assertEqual(company.support_contracts.exists(), contracted)
                self.assertEqual(
                    GroupProfile.objects.get_parent(GroupProfile.objects.get(pk=company.pk)),
                    root if contracted else target,
                )
