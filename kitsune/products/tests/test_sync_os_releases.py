import json
from io import BytesIO
from unittest import mock

import requests
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from urllib3.response import HTTPResponse

from kitsune.products.models import OSRelease


class SyncOSReleasesTests(TestCase):
    def setUp(self):
        self.payloads = {}
        self.failures = {}
        patcher = mock.patch(
            "kitsune.products.management.commands.sync_os_releases.requests.get",
            side_effect=self.get_response,
        )
        self.get = patcher.start()
        self.addCleanup(patcher.stop)

    def release(self, name="9", date="2026-01-01", maintained=True, lts=False, codename=None):
        return {
            "name": name,
            "releaseDate": date,
            "isMaintained": maintained,
            "isLts": lts,
            "codename": codename,
        }

    def get_response(self, url, *, timeout, stream):
        source = url.removeprefix("https://endoflife.date/api/v1/products/").removesuffix("/")
        if failure := self.failures.get(source):
            if isinstance(failure, requests.RequestException):
                raise failure
            status, body = failure
        else:
            status = 200
            body = json.dumps(
                self.payloads.get(source, {"result": {"releases": [self.release()]}})
            ).encode()
        response = requests.Response()
        response.status_code = status
        response.raw = HTTPResponse(body=BytesIO(body), preload_content=False)
        return response

    def catalog_payloads(self):
        releases = {
            "windows": [
                self.release("10-22h2-e", "2022-10-18"),
                self.release("11-26h2-e", "2026-10-01", maintained=False),
                self.release("11-26h2-w", "2026-09-01"),
                self.release("8.1", "2013-10-17", maintained=False),
            ],
            "macos": [
                self.release("14", "2023-09-26", maintained=False, codename="Sonoma"),
                self.release("26", "2025-09-15", codename="Tahoe"),
            ],
            "ubuntu": [
                self.release("26.04", "2026-04-23", lts=True, codename="Resolute Raccoon"),
                self.release("26.10", "2026-10-15"),
            ],
            "linuxmint": [
                self.release("22.2", "2025-09-04", codename="Zara"),
                self.release("22.3", "2026-01-01", codename="Zena"),
                self.release("22.3-e", "2026-01-02", codename="Zena"),
                self.release("lmde7", "2025-10-01", codename="Gigi"),
            ],
        }
        self.payloads = {
            source: {"result": {"releases": rows}} for source, rows in releases.items()
        }

    def test_groups_releases_into_labelled_choices(self):
        self.catalog_payloads()
        call_command("sync_os_releases")

        rows = {r.slug: (r.name, r.visible) for r in OSRelease.objects.all()}
        expected = {
            "windows-11": ("Windows 11", True),
            "windows-10": ("Windows 10", True),
            "windows-8": ("Windows 8", False),
            "macos-26": ("macOS 26 Tahoe", True),
            "macos-14": ("macOS 14 Sonoma", False),
            "ubuntu-26.04": ("Ubuntu 26.04 LTS", True),
            "ubuntu-26.10": ("Ubuntu 26.10", True),
            "linuxmint-22": ("Linux Mint 22", True),
            "linuxmint-lmde7": ("LMDE 7", True),
        }
        for slug, values in expected.items():
            with self.subTest(slug=slug):
                self.assertEqual(rows[slug], values)
        self.assertIn("RHEL", OSRelease.objects.get(slug="rhel-9").keywords)
        self.assertEqual(OSRelease.objects.get(slug="macos-26").keywords, "Tahoe OS X")
        self.assertCountEqual(
            OSRelease.objects.get(slug="linuxmint-22").keywords.split(), ["Zena", "Zara", "Mint"]
        )

    def test_a_failed_product_keeps_its_previous_rows(self):
        missing_maintained = self.release()
        del missing_maintained["isMaintained"]
        invalid_payloads = {
            "missing releases": {"result": {}},
            "missing result": {},
            "non-object payload": [],
            "empty releases": {"result": {"releases": []}},
            "too many releases": {"result": {"releases": [self.release()] * 201}},
            "non-object release": {"result": {"releases": [None]}},
            "missing maintained": {"result": {"releases": [missing_maintained]}},
        }
        invalid_fields = (
            ("name", "../x"),
            ("name", 12),
            ("name", "9" * 41),
            ("isMaintained", "true"),
            ("isLts", 1),
            ("releaseDate", "2026-02-30"),
            ("releaseDate", "20260101"),
            ("releaseDate", None),
            ("codename", 12),
            ("codename", "x" * 51),
        )
        for field, value in invalid_fields:
            invalid_payloads[f"{field}={value!r}"] = {
                "result": {"releases": [dict(self.release(), **{field: value})]}
            }
        oversized_body = json.dumps({"result": {"releases": [self.release()]}}).encode()
        failures = {
            "timeout": requests.Timeout(),
            "HTTP 500": (500, b""),
            "HTML": (200, b"<html>"),
            "deeply nested JSON": (200, b"[" * 100000),
            "oversized body": (200, oversized_body.ljust(1024 * 1024 + 1, b" ")),
            **{
                name: (200, json.dumps(payload).encode())
                for name, payload in invalid_payloads.items()
            },
        }
        for name, failure in failures.items():
            with self.subTest(name=name):
                OSRelease.objects.all().delete()
                previous = OSRelease.objects.create(
                    family="linux",
                    slug="debian-12",
                    source="debian",
                    name="Debian 12",
                    keywords="Bookworm",
                    visible=True,
                    display_order=3000,
                )
                before = OSRelease.objects.filter(pk=previous.pk).values().get()
                self.failures = {"debian": failure}

                with self.assertRaisesMessage(CommandError, "debian"):
                    call_command("sync_os_releases")

                self.assertEqual(OSRelease.objects.filter(pk=previous.pk).values().get(), before)
                self.assertTrue(OSRelease.objects.filter(source="ubuntu", visible=True).exists())
                self.assertTrue(
                    OSRelease.objects.filter(source="linuxmint", visible=True).exists()
                )

    def test_rows_leaving_the_catalog_are_hidden_not_deleted(self):
        for source, slug in (
            ("pop-os", "pop-os-24.04"),
            ("ubuntu", "ubuntu-18.04"),
            ("rolling", "antergos"),
        ):
            OSRelease.objects.create(
                family="linux", source=source, slug=slug, name=slug, visible=True, display_order=0
            )

        call_command("sync_os_releases")

        for slug in ("pop-os-24.04", "ubuntu-18.04", "antergos"):
            with self.subTest(slug=slug):
                self.assertFalse(OSRelease.objects.get(slug=slug).visible)

    def test_rolling_entries_survive_a_full_outage(self):
        self.get.side_effect = requests.ConnectionError()

        with self.assertRaises(CommandError):
            call_command("sync_os_releases")

        self.assertEqual(
            set(OSRelease.objects.visible().values_list("slug", flat=True)),
            {"arch-linux", "opensuse-tumbleweed"},
        )

    def test_order_follows_the_catalog_then_newest_release(self):
        self.catalog_payloads()
        call_command("sync_os_releases")

        slugs = list(OSRelease.objects.visible().values_list("slug", flat=True))
        self.assertLess(slugs.index("windows-11"), slugs.index("windows-10"))
        self.assertLess(slugs.index("windows-10"), slugs.index("macos-26"))
        self.assertLess(slugs.index("ubuntu-26.10"), slugs.index("ubuntu-26.04"))
        self.assertEqual(slugs[-2:], ["arch-linux", "opensuse-tumbleweed"])

    def test_rerun_with_the_same_data_changes_nothing(self):
        self.catalog_payloads()
        call_command("sync_os_releases")
        before = list(OSRelease.objects.values_list())

        call_command("sync_os_releases")

        self.assertEqual(list(OSRelease.objects.values_list()), before)
