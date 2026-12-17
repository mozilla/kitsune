"""Sync OS releases from endoflife.date (MIT, Copyright 2020 endoflife.date contributors)."""

import json
import re
from datetime import date
from typing import Any, NamedTuple

import requests
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from urllib3.exceptions import HTTPError

from kitsune.products.models import OSFamily, OSRelease


class CatalogProduct(NamedTuple):
    source: str
    # An OSFamily member; without Django stubs, mypy types TextChoices members as their tuples.
    family: Any
    name: str
    grouping: str = "release"
    show_codename: bool = False
    show_lts: bool = False
    aliases: str = ""


CATALOG = (
    CatalogProduct("windows", OSFamily.WINDOWS, "Windows", grouping="major"),
    CatalogProduct("macos", OSFamily.MACOS, "macOS", show_codename=True, aliases="OS X"),
    CatalogProduct("ubuntu", OSFamily.LINUX, "Ubuntu", show_lts=True),
    CatalogProduct("debian", OSFamily.LINUX, "Debian"),
    CatalogProduct("fedora", OSFamily.LINUX, "Fedora"),
    CatalogProduct("rhel", OSFamily.LINUX, "Red Hat Enterprise Linux", aliases="RHEL"),
    CatalogProduct("rocky-linux", OSFamily.LINUX, "Rocky Linux"),
    CatalogProduct("almalinux", OSFamily.LINUX, "AlmaLinux"),
    CatalogProduct("opensuse", OSFamily.LINUX, "openSUSE Leap", grouping="major"),
    CatalogProduct(
        "sles", OSFamily.LINUX, "SUSE Linux Enterprise", grouping="major", aliases="SLES SLED"
    ),
    CatalogProduct("linuxmint", OSFamily.LINUX, "Linux Mint", grouping="major", aliases="Mint"),
)
ROLLING_RELEASES = (("arch-linux", "Arch Linux"), ("opensuse-tumbleweed", "openSUSE Tumbleweed"))
MAX_BODY_BYTES = 1024 * 1024
# Each product's releases take display_order values from position * ORDER_STEP upward.
ORDER_STEP = 1000


class Command(BaseCommand):
    help = "Sync operating system releases from endoflife.date"

    def handle(self, *args, **options):
        failures = []
        for position, product in enumerate(CATALOG):
            try:
                rows = self._release_rows(product, position, self._fetch_releases(product.source))
            except (
                requests.RequestException,
                HTTPError,
                KeyError,
                ValueError,
                RecursionError,
            ) as exc:
                failures.append(f"{product.source}: {exc}")
                continue

            self._replace(product.source, rows)

        self._replace(
            "rolling",
            [
                OSRelease(
                    family=OSFamily.LINUX,
                    slug=slug,
                    source="rolling",
                    name=name,
                    keywords="rolling",
                    display_order=len(CATALOG) * ORDER_STEP + rank,
                    visible=True,
                )
                for rank, (slug, name) in enumerate(ROLLING_RELEASES)
            ],
        )
        OSRelease.objects.exclude(
            source__in=[product.source for product in CATALOG] + ["rolling"]
        ).update(visible=False)
        if failures:
            raise CommandError(f"Failed to sync OS releases: {'; '.join(failures)}")

    def _fetch_releases(self, source):
        with requests.get(
            f"https://endoflife.date/api/v1/products/{source}/", timeout=(5, 10), stream=True
        ) as response:
            if not 200 <= response.status_code < 300:
                raise ValueError(f"HTTP {response.status_code}")
            body = response.raw.read(MAX_BODY_BYTES + 1, decode_content=True)
            if len(body) > MAX_BODY_BYTES:
                raise ValueError("Response exceeds 1 MiB")
        payload = json.loads(body)
        if not isinstance(payload, dict) or not isinstance(payload.get("result"), dict):
            raise ValueError("Expected a result object")
        releases = payload["result"].get("releases")
        if not isinstance(releases, list) or not 1 <= len(releases) <= 200:
            raise ValueError("Expected 1–200 releases")
        for release in releases:
            if not isinstance(release, dict):
                raise ValueError("Expected a release object")
            name = release["name"]
            if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,39}", name):
                raise ValueError("Invalid release name")
            if not isinstance(release["isMaintained"], bool) or not isinstance(
                release["isLts"], bool
            ):
                raise ValueError("Expected boolean maintenance and LTS flags")
            release_date = release["releaseDate"]
            if not isinstance(release_date, str) or not re.fullmatch(
                r"[0-9]{4}-[0-9]{2}-[0-9]{2}", release_date
            ):
                raise ValueError("Invalid release date")
            date.fromisoformat(release_date)
            codename = release["codename"]
            if codename is not None and (not isinstance(codename, str) or len(codename) > 50):
                raise ValueError("Invalid release codename")
        return releases

    def _release_rows(self, product, position, releases):
        groups = {}
        for release in sorted(releases, key=lambda release: release["releaseDate"], reverse=True):
            key = release["name"]
            if product.grouping == "major":
                match = re.match(r"[a-z]*\d+", key)
                if not match:
                    raise ValueError(f"No major version in {key}")
                key = match.group()
            groups.setdefault(key, []).append(release)

        rows = []
        for rank, (key, group) in enumerate(groups.items()):
            prefix = re.fullmatch(r"([a-z]+)(\d+)", key)
            name = f"{prefix[1].upper()} {prefix[2]}" if prefix else f"{product.name} {key}"
            if product.show_codename and group[0]["codename"]:
                name += f" {group[0]['codename']}"
            if product.show_lts and any(release["isLts"] for release in group):
                name += " LTS"
            keywords = dict.fromkeys(
                release["codename"] for release in group if release["codename"]
            )
            if product.aliases:
                keywords[product.aliases] = None
            keywords = " ".join(keywords)
            if len(keywords) > 255:
                raise ValueError(f"Keywords exceed 255 characters for {key}")
            rows.append(
                OSRelease(
                    family=product.family,
                    slug=f"{product.source}-{key}",
                    source=product.source,
                    name=name,
                    keywords=keywords,
                    display_order=position * ORDER_STEP + rank,
                    visible=any(release["isMaintained"] for release in group),
                )
            )
        return rows

    def _replace(self, source, rows):
        """Save a source's rows and hide the ones it no longer lists."""
        with transaction.atomic():
            OSRelease.objects.bulk_create(
                rows,
                update_conflicts=True,
                unique_fields=["slug"],
                update_fields=["family", "source", "name", "keywords", "display_order", "visible"],
            )
            OSRelease.objects.filter(source=source).exclude(
                slug__in=[row.slug for row in rows]
            ).update(visible=False)
