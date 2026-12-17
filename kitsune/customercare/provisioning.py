"""Salesforce contract provisioning: Workato posts a Salesforce entitlement event, signed with
a JWT, and SUMO creates or finds the company and its contract."""

import base64
import binascii
import hashlib
import hmac
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime

import jwt
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError

from kitsune.customercare.models import (
    SALESFORCE_ID_PATTERN,
    CompanyIdentity,
)
from kitsune.groups.membership import lock_enterprise_hierarchy
from kitsune.groups.onboarding import (
    add_enterprise_company,
    clean_company_name,
    get_enterprise_root,
)
from kitsune.products.models import SupportContract, SupportCoverage

log = logging.getLogger("k.customercare")

CLOCK_LEEWAY = 60
REQUIRED_CLAIMS = ("iss", "aud", "iat", "exp", "jti", "body_sha256")
# Marks an `ironcladContractId` the payload left out, which keeps the stored value.
UNSET = object()


class InvalidToken(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class ProvisioningError(Exception):
    """A request SUMO refuses with 400; Workato records `code` and `message` and alerts."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ContractEvent:
    salesforce_account_id: str
    sumo_customer_id: uuid.UUID | None
    name: str | None
    contract_number: str
    starts_on: date
    ends_on: date
    ironclad_contract_id: str | object | None
    modified_at: datetime


def _digest_bytes(value) -> bytes:
    """Decode a SHA-256 digest written as hex or as (URL-safe, unpadded) base64."""
    if not isinstance(value, str):
        return b""
    if len(value) == 64:
        try:
            return bytes.fromhex(value)
        except ValueError:
            return b""
    value = value.replace("-", "+").replace("_", "/")
    try:
        return base64.b64decode(value + "=" * (-len(value) % 4), validate=True)
    except binascii.Error:
        return b""


def verify_token(authorization: str, body: bytes) -> dict:
    """Return the claims of a valid Workato token for `body`, recording its `jti` so the
    token is accepted once. Raise InvalidToken otherwise."""
    keys = [
        key
        for key in (settings.WORKATO_JWT_PUBLIC_KEY, settings.WORKATO_JWT_PUBLIC_KEY_NEXT)
        if key
    ]
    if not (keys and settings.WORKATO_JWT_ISSUER and settings.WORKATO_JWT_AUDIENCE):
        raise InvalidToken("not_configured")

    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise InvalidToken("missing_token")
    try:
        algorithm = jwt.get_unverified_header(token).get("alg")
    except jwt.PyJWTError:
        raise InvalidToken("malformed") from None
    if algorithm != "RS256":
        raise InvalidToken("algorithm")

    claims = None
    for key in keys:
        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=settings.WORKATO_JWT_AUDIENCE,
                issuer=settings.WORKATO_JWT_ISSUER,
                leeway=CLOCK_LEEWAY,
                options={"require": list(REQUIRED_CLAIMS)},
            )
            break
        except jwt.InvalidSignatureError:
            continue
        except jwt.InvalidKeyError:
            log.warning("A configured Salesforce provisioning public key can't be parsed.")
            continue
        except jwt.PyJWTError as error:
            raise InvalidToken(type(error).__name__) from None
    if claims is None:
        raise InvalidToken("signature")

    if int(claims["exp"]) - int(claims["iat"]) > settings.WORKATO_JWT_MAX_AGE:
        raise InvalidToken("lifetime")
    jti = claims["jti"]
    if not isinstance(jti, str) or not jti or len(jti) > 255:
        raise InvalidToken("jti")
    if not hmac.compare_digest(
        _digest_bytes(claims["body_sha256"]), hashlib.sha256(body).digest()
    ):
        raise InvalidToken("body_hash")

    # After the body check, so a token copied with another body can't use up the real jti.
    key = f"customercare:provisioning-jti:{hashlib.sha256(jti.encode()).hexdigest()}"
    if not cache.add(key, True, max(int(claims["exp"]) + CLOCK_LEEWAY - int(time.time()), 1)):
        raise InvalidToken("replayed")
    return claims


def parse_request_id(value: str) -> str:
    """Return the X-Correlation-ID unchanged, so the response echoes it as sent."""
    if not re.fullmatch(r"[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}", value):
        raise ProvisioningError("invalid_payload", "X-Correlation-ID must be a UUID.")
    return value


def parse_payload(body: bytes | str) -> ContractEvent:
    """Decode the JSON body and validate the fields provisioning uses; everything else in the
    payload is ignored."""

    def invalid(message):
        return ProvisioningError("invalid_payload", message)

    try:
        data = json.loads(body)
    except ValueError, RecursionError:
        raise invalid("The body is not valid JSON.") from None
    if not isinstance(data, dict):
        raise invalid("The body must be a JSON object.")
    if data.get("supportProvidedBy") != "Mozilla":
        raise ProvisioningError(
            "support_provider_not_supported", 'Only supportProvidedBy "Mozilla" is processed.'
        )
    customer, contract = data.get("endCustomer"), data.get("contract")
    if not isinstance(customer, dict) or not isinstance(contract, dict):
        raise invalid("endCustomer and contract must be objects.")

    account_id = customer.get("salesforceAccountId")
    if not isinstance(account_id, str) or not re.fullmatch(SALESFORCE_ID_PATTERN, account_id):
        raise invalid("endCustomer.salesforceAccountId must be an 18-character Salesforce ID.")
    customer_id = customer.get("sumoCustomerId")
    if customer_id is not None:
        try:
            customer_id = uuid.UUID(customer_id)
        except TypeError, ValueError, AttributeError:
            raise invalid("endCustomer.sumoCustomerId must be null or a UUID.") from None
    name = customer.get("name")
    if name is not None and not isinstance(name, str):
        raise invalid("endCustomer.name must be a string.")

    number = contract.get("contractNumber")
    max_length = SupportContract._meta.get_field("salesforce_contract_number").max_length
    if not isinstance(number, str) or not number.strip() or len(number.strip()) > max_length:
        raise invalid(f"contract.contractNumber must be 1 to {max_length} characters.")
    dates = []
    for field in ("startDate", "endDate"):
        value = contract.get(field)
        try:
            if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                raise ValueError
            dates.append(date.fromisoformat(value))
        except ValueError:
            raise invalid(f"contract.{field} must be a YYYY-MM-DD date.") from None
    if dates[0] > dates[1]:
        raise invalid("contract.startDate must be on or before contract.endDate.")
    ironclad_id = contract.get("ironcladContractId", UNSET)
    if ironclad_id is not UNSET and ironclad_id is not None:
        max_length = SupportContract._meta.get_field("ironclad_contract_id").max_length
        if not isinstance(ironclad_id, str) or len(ironclad_id) > max_length:
            raise invalid(
                f"contract.ironcladContractId must be null or up to {max_length} characters."
            )
    modified = contract.get("lastModifiedDate")
    try:
        if not isinstance(modified, str):
            raise ValueError
        modified_at = datetime.fromisoformat(modified)
        if modified_at.tzinfo is None:
            raise ValueError
    except ValueError:
        raise invalid(
            "contract.lastModifiedDate must be an ISO 8601 timestamp with a timezone."
        ) from None
    # PostgreSQL rejects NUL and lone surrogates in text: a 500 that Workato would retry.
    if any(
        re.search(r"[\x00\ud800-\udfff]", value)
        for value in (name, number, ironclad_id)
        if isinstance(value, str)
    ):
        raise invalid("Text fields must not contain NUL characters or lone surrogates.")

    return ContractEvent(
        salesforce_account_id=account_id,
        sumo_customer_id=customer_id,
        name=(name or "").strip() or None,
        contract_number=number.strip(),
        starts_on=dates[0],
        ends_on=dates[1],
        ironclad_contract_id=ironclad_id,
        modified_at=modified_at,
    )


def _validation_codes(error: ValidationError) -> set[str]:
    if hasattr(error, "error_dict"):
        return {item.code for items in error.error_dict.values() for item in items}
    return {item.code for item in error.error_list}


def provision_contract(event: ContractEvent, request_id: str | None = None) -> uuid.UUID:
    """Create or find the company and its contract in one transaction under the exclusive
    hierarchy lock, and return the company's SUMO customer ID. An event no newer than the last
    one applied to its contract changes nothing."""
    with lock_enterprise_hierarchy(exclusive=True):
        return _provision(event, request_id)


def _provision(event: ContractEvent, request_id: str | None) -> uuid.UUID:
    root = get_enterprise_root(for_update=True)
    identity = (
        CompanyIdentity.objects.select_related("group_profile")
        .filter(salesforce_account_id=event.salesforce_account_id)
        .first()
    )
    if identity is not None:
        company = identity.group_profile
        if company.depth != 2 or not company.path.startswith(root.path):
            raise ProvisioningError(
                "company_conflict",
                "The company linked to this Salesforce account is no longer an enterprise company.",
            )
        if event.sumo_customer_id and event.sumo_customer_id != identity.external_id:
            raise ProvisioningError(
                "customer_mismatch",
                "sumoCustomerId doesn't match the company linked to this Salesforce account.",
            )
    elif event.sumo_customer_id:
        raise ProvisioningError(
            "unknown_customer",
            "No company is linked to this Salesforce account. Ask the support team to link it.",
        )
    else:
        try:
            name, slug = clean_company_name(event.name or "")
        except ValidationError:
            raise ProvisioningError(
                "invalid_payload",
                "endCustomer.name must give a company name and slug within the allowed length.",
            ) from None
        try:
            company = add_enterprise_company(root, name, slug)
        except ValidationError as error:
            if "company_conflict" not in _validation_codes(error):
                raise
            raise ProvisioningError(
                "company_conflict",
                "A company with this name or slug already exists. Ask the support team to link "
                "it to this Salesforce account.",
            ) from None
        identity = CompanyIdentity.objects.create(
            group_profile=company, salesforce_account_id=event.salesforce_account_id
        )

    contract = (
        SupportContract.objects.select_for_update()
        .filter(salesforce_contract_number=event.contract_number)
        .first()
    )
    if contract is None:
        SupportContract.objects.create(
            company=company,
            name=event.contract_number,
            status=SupportContract.Status.ACTIVE,
            starts_on=event.starts_on,
            ends_on=event.ends_on,
            languages=[],
            salesforce_contract_number=event.contract_number,
            ironclad_contract_id=event.ironclad_contract_id
            if isinstance(event.ironclad_contract_id, str)
            else "",
            salesforce_modified_at=event.modified_at,
        )
        return identity.external_id

    if contract.company_id != company.pk:
        raise ProvisioningError(
            "contract_conflict", "This contract number belongs to another company."
        )
    # Equal too: re-applying a resent event would undo a staff edit made since.
    if contract.salesforce_modified_at and event.modified_at <= contract.salesforce_modified_at:
        log.info(
            "Salesforce provisioning request %s skipped: contract %s modified %s, last applied %s.",
            request_id,
            contract.salesforce_contract_number,
            event.modified_at.isoformat(),
            contract.salesforce_modified_at.isoformat(),
        )
        return identity.external_id
    dates_changed = (contract.starts_on, contract.ends_on) != (event.starts_on, event.ends_on)
    contract.starts_on, contract.ends_on = event.starts_on, event.ends_on
    contract.salesforce_modified_at = event.modified_at
    if event.ironclad_contract_id is not UNSET:
        contract.ironclad_contract_id = event.ironclad_contract_id or ""
    if (
        dates_changed
        and SupportCoverage.objects.overlapping(
            contract, set(contract.coverages.values_list("product_id", flat=True))
        ).exists()
    ):
        raise ProvisioningError(
            "coverage_overlap",
            "Another active or suspended contract of this company covers one of this "
            "contract's products during the new period.",
        )
    contract.save()
    return identity.external_id
