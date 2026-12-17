import base64
import hashlib
import json
import time
from datetime import UTC, date, datetime
from unittest.mock import patch
from uuid import uuid4

import jwt
import sentry_sdk
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.conf import settings
from django.test import override_settings
from sentry_sdk.integrations.django import DjangoIntegration
from sentry_sdk.transport import Transport

from kitsune.customercare.models import (
    CompanyIdentity,
)
from kitsune.customercare.provisioning import (
    UNSET,
    ContractEvent,
    InvalidToken,
    ProvisioningError,
    parse_payload,
    provision_contract,
    verify_token,
)
from kitsune.customercare.zendesk import ZendeskClient
from kitsune.groups.models import GroupProfile
from kitsune.groups.tests import EnterpriseCompanyFactory, GroupProfileFactory
from kitsune.products.models import SupportContract
from kitsune.products.tests import (
    ProductFactory,
    SupportContractFactory,
    SupportCoverageFactory,
)
from kitsune.settings import filter_exceptions
from kitsune.sumo.tests import TestCase


def keypair():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return key, public_pem.decode()


KEY, PUBLIC_KEY = keypair()
NEXT_KEY, NEXT_PUBLIC_KEY = keypair()
OTHER_KEY, _ = keypair()
ISSUER = "growtharc-workato-test"
AUDIENCE = "https://sumo.test/support/provision-contract"
BODY = b'{"contract": {}}'
REQUEST_ID = str(uuid4()).upper()
JWT_SETTINGS = {
    "WORKATO_JWT_ISSUER": ISSUER,
    "WORKATO_JWT_AUDIENCE": AUDIENCE,
    "WORKATO_JWT_PUBLIC_KEY": PUBLIC_KEY,
    "WORKATO_JWT_PUBLIC_KEY_NEXT": "",
    "WORKATO_JWT_MAX_AGE": 300,
}


ACCOUNT_ID = "001XX0000000001AAA"
REMOVE = object()


def event_payload(**changes):
    """A direct-support event; `contract__startDate=...` replaces a nested value, REMOVE drops it."""
    payload = {
        "supportProvidedBy": "Mozilla",
        "salesChannel": "Reseller",
        "endCustomer": {
            "salesforceAccountId": ACCOUNT_ID,
            "sumoCustomerId": None,
            "name": "Example Manufacturing GmbH",
        },
        "contract": {
            "contractNumber": "00001234",
            "ironcladContractId": "IC-2027-0042",
            "startDate": "2027-02-01",
            "endDate": "2028-01-31",
            "lastModifiedDate": "2027-01-15T10:00:00Z",
        },
    }
    for path, value in changes.items():
        *parents, leaf = path.split("__")
        target = payload
        for parent in parents:
            target = target[parent]
        if value is REMOVE:
            target.pop(leaf)
        else:
            target[leaf] = value
    return payload


def account(number):
    return f"001XX{number:013d}"


def make_token(body=BODY, *, key=KEY, algorithm="RS256", headers=None, **claims):
    """Sign a token for `body`; a claim passed as None is left out."""
    now = int(time.time())
    payload = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": now,
        "exp": now + 300,
        "jti": str(uuid4()),
        "body_sha256": hashlib.sha256(body).hexdigest(),
        **claims,
    }
    return jwt.encode(
        {name: value for name, value in payload.items() if value is not None},
        key,
        algorithm=algorithm,
        headers=headers,
    )


class CapturingTransport(Transport):
    def __init__(self):
        super().__init__()
        self.envelopes = []

    def capture_envelope(self, envelope):
        self.envelopes.append(envelope)


@override_settings(**JWT_SETTINGS)
class VerifyTokenTests(TestCase):
    def test_accepted_tokens(self):
        now = int(time.time())
        digest = hashlib.sha256(BODY).digest()
        for name, token, overrides in (
            ("current key", make_token(), {}),
            (
                "next key during rotation",
                make_token(key=NEXT_KEY),
                {"WORKATO_JWT_PUBLIC_KEY_NEXT": NEXT_PUBLIC_KEY},
            ),
            (
                "base64 body hash",
                make_token(body_sha256=base64.b64encode(digest).decode()),
                {},
            ),
            (
                "unpadded base64url body hash",
                make_token(body_sha256=base64.urlsafe_b64encode(digest).rstrip(b"=").decode()),
                {},
            ),
            ("iat inside the clock leeway", make_token(iat=now + 30, exp=now + 330), {}),
            (
                "Workato's documented token: kid, sub, nbf and env",
                make_token(
                    headers={"kid": "workato-dev-01", "typ": "JWT"},
                    sub="workato-customer-entitlements-request",
                    nbf=now,
                    env="dev",
                ),
                {},
            ),
        ):
            with self.subTest(name), override_settings(**overrides):
                claims = verify_token(f"Bearer {token}", BODY)
                self.assertEqual(claims["iss"], ISSUER)

    def test_rejected_tokens(self):
        now = int(time.time())
        token = f"Bearer {make_token()}"
        for name, reason, authorization, body, overrides in (
            ("no bearer scheme", "missing_token", token.replace("Bearer", "Basic"), BODY, {}),
            ("malformed token", "malformed", "Bearer not.a.token", BODY, {}),
            ("tampered body", "body_hash", token, BODY + b" ", {}),
            (
                "expired",
                "ExpiredSignatureError",
                f"Bearer {make_token(iat=now - 420, exp=now - 120)}",
                BODY,
                {},
            ),
            (
                "iat in the future",
                "ImmatureSignatureError",
                f"Bearer {make_token(iat=now + 120, exp=now + 300)}",
                BODY,
                {},
            ),
            (
                "nbf in the future",
                "ImmatureSignatureError",
                f"Bearer {make_token(nbf=now + 120)}",
                BODY,
                {},
            ),
            (
                "wrong audience",
                "InvalidAudienceError",
                f"Bearer {make_token(aud='https://other.test/')}",
                BODY,
                {},
            ),
            (
                "wrong issuer",
                "InvalidIssuerError",
                f"Bearer {make_token(iss='someone-else')}",
                BODY,
                {},
            ),
            ("wrong key", "signature", f"Bearer {make_token(key=OTHER_KEY)}", BODY, {}),
            ("next key unset", "signature", f"Bearer {make_token(key=NEXT_KEY)}", BODY, {}),
            (
                "HS256",
                "algorithm",
                f"Bearer {make_token(key='secret', algorithm='HS256')}",
                BODY,
                {},
            ),
            (
                "missing jti",
                "MissingRequiredClaimError",
                f"Bearer {make_token(jti=None)}",
                BODY,
                {},
            ),
            ("blank jti", "jti", f"Bearer {make_token(jti='')}", BODY, {}),
            (
                "missing body hash",
                "MissingRequiredClaimError",
                f"Bearer {make_token(body_sha256=None)}",
                BODY,
                {},
            ),
            (
                "garbage body hash",
                "body_hash",
                f"Bearer {make_token(body_sha256='not-a-digest')}",
                BODY,
                {},
            ),
            ("lifetime over 300 s", "lifetime", f"Bearer {make_token(exp=now + 301)}", BODY, {}),
            ("no issuer", "not_configured", token, BODY, {"WORKATO_JWT_ISSUER": ""}),
            ("no audience", "not_configured", token, BODY, {"WORKATO_JWT_AUDIENCE": ""}),
            ("no key", "not_configured", token, BODY, {"WORKATO_JWT_PUBLIC_KEY": ""}),
            ("key not a PEM", "signature", token, BODY, {"WORKATO_JWT_PUBLIC_KEY": "x"}),
        ):
            with self.subTest(name), override_settings(**overrides):
                with self.assertRaises(InvalidToken) as raised:
                    verify_token(authorization, body)
                self.assertEqual(raised.exception.reason, reason)

    def test_each_token_is_accepted_once(self):
        token = f"Bearer {make_token()}"
        with self.assertRaises(InvalidToken):
            verify_token(token, BODY + b" ")
        verify_token(token, BODY)
        with self.assertRaises(InvalidToken) as raised:
            verify_token(token, BODY)
        self.assertEqual(raised.exception.reason, "replayed")

    def test_lifetime_limit_follows_the_setting(self):
        now = int(time.time())
        token = make_token(exp=now + 200)
        with override_settings(WORKATO_JWT_MAX_AGE=100), self.assertRaises(InvalidToken):
            verify_token(f"Bearer {token}", BODY)


class ParsePayloadTests(TestCase):
    def test_valid_event(self):
        self.assertEqual(
            parse_payload(json.dumps(event_payload())),
            ContractEvent(
                salesforce_account_id=ACCOUNT_ID,
                sumo_customer_id=None,
                name="Example Manufacturing GmbH",
                contract_number="00001234",
                starts_on=date(2027, 2, 1),
                ends_on=date(2028, 1, 31),
                ironclad_contract_id="IC-2027-0042",
                modified_at=datetime(2027, 1, 15, 10, 0, tzinfo=UTC),
            ),
        )

    def test_ironclad_id_absent_null_or_set(self):
        for value, expected in ((REMOVE, UNSET), (None, None), ("IC-1", "IC-1")):
            with self.subTest(value=value):
                event = parse_payload(
                    json.dumps(event_payload(contract__ironcladContractId=value))
                )
                self.assertEqual(event.ironclad_contract_id, expected)

    def test_invalid_events(self):
        for code, payload in (
            ("support_provider_not_supported", event_payload(supportProvidedBy="Reseller")),
            ("support_provider_not_supported", event_payload(supportProvidedBy="mozilla")),
            ("support_provider_not_supported", event_payload(supportProvidedBy=REMOVE)),
            ("invalid_payload", []),
            ("invalid_payload", "text"),
            ("invalid_payload", event_payload(endCustomer=None)),
            ("invalid_payload", event_payload(contract=["00001234"])),
            ("invalid_payload", event_payload(endCustomer__salesforceAccountId=ACCOUNT_ID[:15])),
            ("invalid_payload", event_payload(endCustomer__salesforceAccountId=1234)),
            ("invalid_payload", event_payload(endCustomer__sumoCustomerId="SUMO-12345")),
            ("invalid_payload", event_payload(endCustomer__sumoCustomerId=12345)),
            ("invalid_payload", event_payload(endCustomer__name=["Example"])),
            ("invalid_payload", event_payload(contract__contractNumber="  ")),
            ("invalid_payload", event_payload(contract__contractNumber=1234)),
            ("invalid_payload", event_payload(contract__contractNumber="9" * 81)),
            ("invalid_payload", event_payload(contract__startDate="20270201")),
            ("invalid_payload", event_payload(contract__startDate="2027-02-30")),
            ("invalid_payload", event_payload(contract__startDate=float("nan"))),
            ("invalid_payload", event_payload(contract__endDate=REMOVE)),
            ("invalid_payload", event_payload(contract__startDate="2028-02-01")),
            ("invalid_payload", event_payload(contract__ironcladContractId=42)),
            ("invalid_payload", event_payload(contract__ironcladContractId="x" * 256)),
            ("invalid_payload", event_payload(endCustomer__name="Example\x00GmbH")),
            ("invalid_payload", event_payload(contract__contractNumber="0000\x001234")),
            ("invalid_payload", event_payload(contract__ironcladContractId="IC\x00")),
            ("invalid_payload", event_payload(endCustomer__name="Example \ud83d")),
            ("invalid_payload", event_payload(contract__lastModifiedDate=REMOVE)),
            ("invalid_payload", event_payload(contract__lastModifiedDate="2027-01-15T10:00:00")),
            ("invalid_payload", event_payload(contract__lastModifiedDate="yesterday")),
            ("invalid_payload", event_payload(contract__lastModifiedDate=1736935200)),
        ):
            with self.subTest(code=code, payload=payload):
                with self.assertRaises(ProvisioningError) as raised:
                    parse_payload(json.dumps(payload))
                self.assertEqual(raised.exception.code, code)


@override_settings(ENTERPRISE_GROUP_SLUG="provisioning-root", READ_ONLY=False)
class ProvisionContractTests(TestCase):
    def setUp(self):
        super().setUp()
        self.root = GroupProfileFactory(
            slug=settings.ENTERPRISE_GROUP_SLUG, visibility=GroupProfile.Visibility.PRIVATE
        )

    def provision(self, payload=None):
        return str(provision_contract(parse_payload(json.dumps(payload or event_payload()))))

    def snapshot(self):
        return (
            list(GroupProfile.objects.values_list("pk", flat=True)),
            list(
                CompanyIdentity.objects.order_by("pk").values_list("pk", "salesforce_account_id")
            ),
            list(
                SupportContract.objects.order_by("pk").values_list(
                    "pk", "starts_on", "ends_on", "ironclad_contract_id", "salesforce_modified_at"
                )
            ),
        )

    def test_new_account_creates_company_link_and_contract_without_calling_zendesk(self):
        with patch.object(ZendeskClient, "__init__", side_effect=AssertionError):
            customer_id = self.provision()
        company = GroupProfile.objects.get(group__name="Example Manufacturing GmbH")
        self.assertEqual(company.get_parent(), self.root)
        organization = CompanyIdentity.objects.get(group_profile=company)
        self.assertIsNone(organization.zendesk_id)
        self.assertEqual(organization.salesforce_account_id, ACCOUNT_ID)
        self.assertEqual(customer_id, str(organization.external_id))
        contract = company.support_contracts.get()
        self.assertEqual(
            (
                contract.name,
                contract.status,
                contract.starts_on,
                contract.ends_on,
                contract.languages,
                contract.salesforce_contract_number,
                contract.ironclad_contract_id,
            ),
            (
                "00001234",
                SupportContract.Status.ACTIVE,
                date(2027, 2, 1),
                date(2028, 1, 31),
                [],
                "00001234",
                "IC-2027-0042",
            ),
        )
        self.assertFalse(contract.coverages.exists())
        self.assertEqual(contract.salesforce_modified_at, datetime(2027, 1, 15, 10, 0, tzinfo=UTC))

    def test_linked_account_updates_its_contracts(self):
        customer_id = self.provision()
        changed = event_payload(
            endCustomer__sumoCustomerId=customer_id,
            contract__endDate="2029-01-31",
            contract__ironcladContractId=REMOVE,
            contract__lastModifiedDate="2027-01-16T10:00:00Z",
        )
        self.assertEqual(self.provision(changed), customer_id)
        contract = SupportContract.objects.get()
        self.assertEqual(
            (contract.ends_on, contract.ironclad_contract_id), (date(2029, 1, 31), "IC-2027-0042")
        )
        self.provision(
            event_payload(
                contract__ironcladContractId=None,
                contract__lastModifiedDate="2027-01-17T10:00:00Z",
            )
        )
        contract.refresh_from_db()
        self.assertEqual(contract.ironclad_contract_id, "")
        self.provision(event_payload(contract__contractNumber="00009999"))
        self.assertEqual(contract.company.support_contracts.count(), 2)
        self.assertEqual(GroupProfile.objects.filter(depth=2).count(), 1)

    def test_only_newer_events_update_a_contract(self):
        customer_id = self.provision()
        SupportContract.objects.update(ends_on=date(2030, 1, 1))
        for stamp in ("2027-01-15T10:00:00Z", "2027-01-15T09:00:00Z"):
            with self.subTest(stamp=stamp):
                event = event_payload(
                    contract__endDate="2029-01-31", contract__lastModifiedDate=stamp
                )
                with self.assertLogs("k.customercare", level="INFO") as logs:
                    self.assertEqual(self.provision(event), customer_id)
                self.assertIn("skipped: contract 00001234", logs.output[0])
                self.assertEqual(SupportContract.objects.get().ends_on, date(2030, 1, 1))
        self.provision(
            event_payload(
                contract__endDate="2029-01-31", contract__lastModifiedDate="2027-01-15T11:00:00Z"
            )
        )
        self.assertEqual(SupportContract.objects.get().ends_on, date(2029, 1, 31))
        SupportContract.objects.update(salesforce_modified_at=None)
        self.provision(
            event_payload(
                contract__endDate="2029-06-30", contract__lastModifiedDate="2027-01-01T00:00:00Z"
            )
        )
        self.assertEqual(SupportContract.objects.get().ends_on, date(2029, 6, 30))

    def test_rejected_events_change_nothing(self):
        def provisioned(number, **changes):
            payload = event_payload(
                endCustomer__salesforceAccountId=account(number),
                endCustomer__name=f"Company {number}",
                contract__contractNumber=f"C-{number}",
                **changes,
            )
            self.provision(payload)
            return payload

        def overlapping_coverage():
            contract = SupportContract.objects.get(salesforce_contract_number="C-6")
            product = ProductFactory()
            SupportCoverageFactory(contract=contract, product=product)
            later = SupportContractFactory(
                company=contract.company,
                starts_on=date(2028, 6, 1),
                ends_on=date(2028, 12, 31),
            )
            SupportCoverageFactory(contract=later, product=product)

        def link_off_root(number):
            company = EnterpriseCompanyFactory(root=GroupProfileFactory())
            CompanyIdentity.objects.create(
                group_profile=company, salesforce_account_id=account(number)
            )

        for code, setup, payload in (
            (
                "customer_mismatch",
                lambda: provisioned(1),
                lambda: event_payload(
                    endCustomer__salesforceAccountId=account(1),
                    endCustomer__sumoCustomerId=str(uuid4()),
                    contract__contractNumber="C-1",
                ),
            ),
            (
                "unknown_customer",
                lambda: None,
                lambda: event_payload(
                    endCustomer__salesforceAccountId=account(2),
                    endCustomer__sumoCustomerId=str(uuid4()),
                ),
            ),
            (
                "company_conflict",
                lambda: EnterpriseCompanyFactory(group__name="Company 3"),
                lambda: event_payload(
                    endCustomer__salesforceAccountId=account(3), endCustomer__name="Company 3"
                ),
            ),
            (
                "company_conflict",
                lambda: link_off_root(4),
                lambda: event_payload(endCustomer__salesforceAccountId=account(4)),
            ),
            (
                "contract_conflict",
                lambda: SupportContractFactory(salesforce_contract_number="C-5"),
                lambda: event_payload(
                    endCustomer__salesforceAccountId=account(5),
                    endCustomer__name="Company 5",
                    contract__contractNumber="C-5",
                ),
            ),
            (
                "coverage_overlap",
                lambda: (provisioned(6), overlapping_coverage()),
                lambda: event_payload(
                    endCustomer__salesforceAccountId=account(6),
                    contract__contractNumber="C-6",
                    contract__endDate="2028-07-31",
                    contract__lastModifiedDate="2027-01-16T10:00:00Z",
                ),
            ),
            (
                "invalid_payload",
                lambda: None,
                lambda: event_payload(
                    endCustomer__salesforceAccountId=account(7), endCustomer__name=REMOVE
                ),
            ),
            (
                "invalid_payload",
                lambda: None,
                lambda: event_payload(
                    endCustomer__salesforceAccountId=account(8), endCustomer__name="!!!"
                ),
            ),
        ):
            with self.subTest(code=code, payload=payload()):
                setup()
                before = self.snapshot()
                with self.assertRaises(ProvisioningError) as raised:
                    self.provision(payload())
                self.assertEqual(raised.exception.code, code)
                self.assertEqual(self.snapshot(), before)


@override_settings(**JWT_SETTINGS, ENTERPRISE_GROUP_SLUG="provisioning-root", READ_ONLY=False)
class ProvisioningViewTests(TestCase):
    url = "/support/provision-contract"

    def setUp(self):
        super().setUp()
        GroupProfileFactory(
            slug=settings.ENTERPRISE_GROUP_SLUG, visibility=GroupProfile.Visibility.PRIVATE
        )
        self.body = json.dumps(event_payload()).encode()

    def post(
        self,
        body=None,
        token=None,
        request_id=REQUEST_ID,
        content_type="application/json",
        **headers,
    ):
        body = self.body if body is None else body
        if token is not False:
            headers["HTTP_AUTHORIZATION"] = f"Bearer {token or make_token(body)}"
        if request_id is not None:
            headers["HTTP_X_CORRELATION_ID"] = request_id
        return self.client.post(self.url, body, content_type=content_type, **headers)

    def test_provisions_and_answers_with_the_customer_id(self):
        response = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "requestId": REQUEST_ID,
                "sumoCustomerId": str(CompanyIdentity.objects.get().external_id),
                "status": "SUCCESS",
            },
        )

    def test_refusals(self):
        for name, status, error, changes, overrides in (
            ("token for another body", 401, None, {"token": make_token(b"{}")}, {}),
            ("not JSON content", 415, None, {"content_type": "text/plain"}, {}),
            (
                "body over the cap",
                413,
                None,
                {},
                {"WORKATO_PROVISIONING_MAX_BODY_BYTES": 10},
            ),
            ("body over Django's cap", 413, None, {}, {"DATA_UPLOAD_MAX_MEMORY_SIZE": 10}),
            ("Content-Length not a number", 400, None, {"CONTENT_LENGTH": "many"}, {}),
            ("no X-Correlation-ID", 400, "invalid_payload", {"request_id": None}, {}),
            ("malformed JSON", 400, "invalid_payload", {"body": b'{"contract":'}, {}),
            (
                "deeply nested JSON",
                400,
                "invalid_payload",
                {"body": b"[" * 100_000 + b"]" * 100_000},
                {},
            ),
        ):
            with self.subTest(name), override_settings(**overrides):
                response = self.post(**changes)
                self.assertEqual(response.status_code, status)
                if error:
                    body = response.json()
                    self.assertEqual((body["status"], body["errorCode"]), ("FAILED", error))
                    self.assertIn(body["requestId"], (REQUEST_ID, None))
                elif status == 401:
                    self.assertEqual(response.content, b"")
        self.assertFalse(SupportContract.objects.exists())

    def test_rejected_token_is_logged_by_reason_never_by_token(self):
        token = make_token(b"{}")
        with self.assertLogs("k.customercare", level="WARNING") as logs:
            self.post(token=token)
        self.assertIn("body_hash", "\n".join(logs.output))
        self.assertNotIn(token, "\n".join(logs.output))

    def test_sentry_events_from_this_endpoint_carry_no_payload_or_token(self):
        transport = CapturingTransport()
        client = sentry_sdk.Client(
            dsn="https://key@sentry.invalid/1",
            transport=transport,
            default_integrations=False,
            integrations=[DjangoIntegration()],
            before_send=filter_exceptions,
        )
        self.addCleanup(client.close)
        contact = "contact-marker@example.com"
        body = json.dumps(event_payload(supportContact={"email": contact})).encode()
        token = make_token(body)
        with (
            sentry_sdk.isolation_scope() as scope,
            patch("kitsune.customercare.views.provision_contract", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            scope.set_client(client)
            self.post(body, token)
        events = [event for e in transport.envelopes if (event := e.get_event()) is not None]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["exception"]["values"][-1]["type"], "RuntimeError")
        wire = b"".join(envelope.serialize() for envelope in transport.envelopes)
        self.assertNotIn(contact.encode(), wire)
        self.assertNotIn(token.encode(), wire)

    def test_sentry_filter_strips_only_this_endpoint(self):
        site = "https://support.mozilla.org"
        for name, request, transaction, kept in (
            ("URL from the WSGI layer", {"url": site + self.url}, None, False),
            ("route from the Django layer", {}, self.url, False),
            ("another endpoint", {"url": f"{site}/en-US/questions/new"}, "/questions/new", True),
        ):
            with self.subTest(name):
                event = filter_exceptions(
                    {
                        "transaction": transaction,
                        "request": {**request, "data": self.body.decode()},
                        **{
                            container: {
                                "values": [{"stacktrace": {"frames": [{"vars": {"body": "x"}}]}}]
                            }
                            for container in ("exception", "threads")
                        },
                    },
                    {},
                )
                self.assertEqual("data" in event["request"], kept)
                for container in ("exception", "threads"):
                    frame = event[container]["values"][0]["stacktrace"]["frames"][0]
                    self.assertEqual("vars" in frame, kept)

    def test_a_refused_request_uses_up_its_token(self):
        body = json.dumps(event_payload(endCustomer__sumoCustomerId=str(uuid4()))).encode()
        token = make_token(body)
        first = self.post(body, token)
        self.assertEqual(first.json()["errorCode"], "unknown_customer")
        self.assertEqual(self.post(body, token).status_code, 401)
