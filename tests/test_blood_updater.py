"""Fixture-based tests for the Blood release updater."""

from __future__ import annotations

import base64
import hashlib
import tempfile
import unittest
from collections.abc import Callable
from http.client import HTTPMessage
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.error import HTTPError

from scripts.updater.blood import (
    RELEASES,
    UpdateError,
    _fetch,
    fetch_release,
    prepare_update,
    release_version,
    run_update,
    validate_changed_files,
    version_tuple,
)
from scripts.updater.hash import hex_to_sri

SYSTEM_SUFFIXES = {
    "x86_64-linux": "linux-x86_64",
    "aarch64-linux": "linux-arm64",
}


def sri(digest: str) -> str:
    return "sha256-" + base64.b64encode(bytes.fromhex(digest)).decode("ascii")


def package_text(version: str, digests: dict[str, str]) -> str:
    return f'''{{
  lib,
  stdenvNoCC,
  fetchurl,
  autoPatchelfHook,
}}:
let
  version = "{version}";
  sources = {{
    x86_64-linux = {{
      arch = "x86_64";
      hash = "{sri(digests["x86_64-linux"])}";
    }};
    aarch64-linux = {{
      arch = "arm64";
      hash = "{sri(digests["aarch64-linux"])}";
    }};
  }};
  source = sources.x86_64-linux;
in
stdenvNoCC.mkDerivation {{
  pname = "blood";
}}
'''



def release_record(
    version: str,
    digests: dict[str, str],
    *,
    draft: bool = False,
    prerelease: bool = False,
    omit_checksum: str | None = None,
    duplicate_asset: str | None = None,
    api_override: dict[str, str] | None = None,
    checksum_text: bytes | None = None,
) -> tuple[dict[str, Any], bytes, dict[str, str]]:
    tag = f"v{version}"
    checksums = checksum_text or "".join(
        f"{digests[system]}  blood-{version}-{suffix}.tar.gz\n"
        for system, suffix in SYSTEM_SUFFIXES.items()
        if system != omit_checksum
    ).encode("utf-8")
    assets: list[dict[str, Any]] = []
    sums_url = f"https://github.com/anomalyco/blood/releases/download/{tag}/SHA256SUMS.txt"
    assets.append(
        {
            "name": "SHA256SUMS.txt",
            "browser_download_url": sums_url,
            "digest": f"sha256:{hashlib.sha256(checksums).hexdigest()}",
        }
    )
    urls: dict[str, str] = {}
    for system, suffix in SYSTEM_SUFFIXES.items():
        name = f"blood-{version}-{suffix}.tar.gz"
        url = f"https://github.com/anomalyco/blood/releases/download/{tag}/{name}"
        urls[url] = digests[system]
        assets.append(
            {
                "name": name,
                "browser_download_url": url,
                "digest": f"sha256:{(api_override or {}).get(name, digests[system])}",
            }
        )
        if name == duplicate_asset:
            assets.append(assets[-1].copy())
    record: dict[str, Any] = {
        "tag_name": tag,
        "draft": draft,
        "prerelease": prerelease,
        "html_url": f"{RELEASES}/tag/{tag}",
        "assets": assets,
    }
    return record, checksums, urls


def fake_fetchers(
    checksums: bytes, digests: dict[str, str]
) -> tuple[Callable[[str], bytes], Callable[[str], str]]:
    def read_asset(url: str) -> bytes:
        if url.endswith("/SHA256SUMS.txt"):
            return checksums
        raise AssertionError(f"unexpected checksum fetch: {url}")

    def hash_asset(url: str) -> str:
        for system, suffix in SYSTEM_SUFFIXES.items():
            if url.endswith(f"-{suffix}.tar.gz"):
                return digests[system]
        raise AssertionError(f"unexpected archive fetch: {url}")

    return read_asset, hash_asset


class BloodUpdaterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.old = {
            "x86_64-linux": "1" * 64,
            "aarch64-linux": "2" * 64,
        }
        self.new = {
            "x86_64-linux": "3" * 64,
            "aarch64-linux": "4" * 64,
        }
        self.current_text = package_text("0.0.9", self.old)

    def test_numeric_version_ordering(self) -> None:
        self.assertLess(version_tuple("0.0.9"), version_tuple("0.0.10"))
        self.assertGreater(version_tuple("0.10.0"), version_tuple("0.9.99"))

    def test_strict_release_tags(self) -> None:
        self.assertEqual(release_version("v0.0.10"), "0.0.10")
        for invalid in ("0.0.10", "v0.0.10-rc1", "v0.0", "v1.2.3.4", "v1.2.3/evil"):
            with self.subTest(tag=invalid), self.assertRaises(UpdateError):
                release_version(invalid)

    def test_draft_and_prerelease_are_rejected(self) -> None:
        for draft, prerelease in ((True, False), (False, True)):
            record, checksums, _ = release_record(
                "0.0.10", self.new, draft=draft, prerelease=prerelease
            )
            with self.subTest(draft=draft, prerelease=prerelease), self.assertRaises(UpdateError):
                prepare_update(
                    self.current_text,
                    record,
                    read_asset=lambda _: checksums,
                    hash_asset=lambda _: "",
                )
    def test_missing_and_duplicate_assets_are_rejected(self) -> None:
        record, checksums, _ = release_record("0.0.10", self.new)
        record["assets"] = [asset for asset in record["assets"] if asset["name"] != "SHA256SUMS.txt"]
        with self.assertRaisesRegex(UpdateError, "exactly one"):
            prepare_update(self.current_text, record, read_asset=lambda _: checksums, hash_asset=lambda _: "")

        record, checksums, _ = release_record(
            "0.0.10", self.new, duplicate_asset="blood-0.0.10-linux-arm64.tar.gz"
        )
        with self.assertRaisesRegex(UpdateError, "exactly one"):
            prepare_update(self.current_text, record, read_asset=lambda _: checksums, hash_asset=lambda _: "")

    def test_malformed_asset_name_is_rejected(self) -> None:
        record, checksums, _ = release_record("0.0.10", self.new)
        record["assets"][1]["name"] = None
        with self.assertRaisesRegex(UpdateError, "malformed asset name"):
            prepare_update(
                self.current_text,
                record,
                read_asset=lambda _: checksums,
                hash_asset=lambda _: "",
            )

    def test_asset_fetch_rejects_unexpected_ports_and_credentials(self) -> None:
        for url in (
            "https://github.com:444/anomalyco/blood/releases/file.tar.gz",
            "https://user@github.com/anomalyco/blood/releases/file.tar.gz",
            "https://github.com:invalid/anomalyco/blood/releases/file.tar.gz",
        ):
            with self.subTest(url=url), self.assertRaises(UpdateError):
                _fetch(url, api=False)

    def test_unexpected_asset_url_is_rejected(self) -> None:
        record, checksums, _ = release_record("0.0.10", self.new)
        assets = record["assets"]
        assets[1]["browser_download_url"] = "https://evil.example/blood.tar.gz"
        with self.assertRaisesRegex(UpdateError, "unexpected download URL"):
            prepare_update(self.current_text, record, read_asset=lambda _: checksums, hash_asset=lambda _: "")

    def test_checksum_file_malformed_or_missing_entry_is_rejected(self) -> None:
        malformed = b"not-a-checksum\n"
        record, _, _ = release_record("0.0.10", self.new, checksum_text=malformed)
        with self.assertRaisesRegex(UpdateError, "malformed"):
            prepare_update(self.current_text, record, read_asset=lambda _: malformed, hash_asset=lambda _: "")

        record, checksums, _ = release_record("0.0.10", self.new, omit_checksum="aarch64-linux")
        read_asset, hash_asset = fake_fetchers(checksums, self.new)
        with self.assertRaisesRegex(UpdateError, "has no entry"):
            prepare_update(self.current_text, record, read_asset=read_asset, hash_asset=hash_asset)
    def test_duplicate_checksum_entries_are_rejected(self) -> None:
        line = f'{self.new["x86_64-linux"]}  blood-0.0.10-linux-x86_64.tar.gz\n'
        sums = (line + line + f'{self.new["aarch64-linux"]}  blood-0.0.10-linux-arm64.tar.gz\n').encode()
        record, _, _ = release_record("0.0.10", self.new, checksum_text=sums)
        with self.assertRaisesRegex(UpdateError, "duplicate checksum"):
            prepare_update(self.current_text, record, read_asset=lambda _: sums, hash_asset=lambda _: "")

    def test_api_digest_must_match_checksum_file(self) -> None:
        changed = "f" * 64
        name = "blood-0.0.10-linux-arm64.tar.gz"
        record, checksums, _ = release_record("0.0.10", self.new, api_override={name: changed})
        read_asset, hash_asset = fake_fetchers(checksums, self.new)
        with self.assertRaisesRegex(UpdateError, "API digest disagrees"):
            prepare_update(self.current_text, record, read_asset=read_asset, hash_asset=hash_asset)
    def test_checksum_file_must_match_its_api_digest(self) -> None:
        record, checksums, _ = release_record("0.0.10", self.new)
        record["assets"][0]["digest"] = "sha256:" + "f" * 64
        with self.assertRaisesRegex(UpdateError, "SHA256SUMS.txt does not match"):
            prepare_update(self.current_text, record, read_asset=lambda _: checksums, hash_asset=lambda _: "")

    def test_archive_hashes_are_independently_verified(self) -> None:
        record, checksums, _ = release_record("0.0.10", self.new)
        read_asset, _ = fake_fetchers(checksums, self.new)
        with self.assertRaisesRegex(UpdateError, "downloaded archive SHA-256"):
            prepare_update(self.current_text, record, read_asset=read_asset, hash_asset=lambda _: "f" * 64)

    def test_hex_to_sri_uses_raw_digest_bytes(self) -> None:
        digest = "00" * 32
        expected = "sha256-" + base64.b64encode(bytes.fromhex(digest)).decode("ascii")
        self.assertEqual(hex_to_sri(digest), expected)

    def test_same_tag_asset_mutation_fails_closed(self) -> None:
        changed = {"x86_64-linux": "a" * 64, "aarch64-linux": self.old["aarch64-linux"]}
        record, checksums, _ = release_record("0.0.9", changed)
        with self.assertRaisesRegex(UpdateError, "same-tag integrity anomaly"):
            prepare_update(package_text("0.0.9", self.old), record, read_asset=lambda _: checksums, hash_asset=lambda _: "")

    def test_same_tag_unchanged_is_a_noop(self) -> None:
        record, checksums, _ = release_record("0.0.9", self.old)
        read_asset, _ = fake_fetchers(checksums, self.old)
        proposal = prepare_update(
            package_text("0.0.9", self.old), record, read_asset=read_asset,
            hash_asset=lambda _: self.fail("API digests make another archive download unnecessary"),
        )
        self.assertEqual(proposal.status, "no-update")
        self.assertEqual(proposal.updated_text, package_text("0.0.9", self.old))

    def test_dry_run_shows_both_hash_changes_without_writing(self) -> None:
        record, checksums, _ = release_record("0.0.10", self.new)
        read_asset, hash_asset = fake_fetchers(checksums, self.new)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "package.nix"
            path.write_text(self.current_text, encoding="utf-8")
            result = run_update(
                "dry-run", path, None, release_fetcher=lambda _: record,
                read_asset=read_asset, hash_asset=hash_asset,
            )
            self.assertEqual(path.read_text(encoding="utf-8"), self.current_text)
        self.assertEqual(result["status"], "update-available")
        self.assertEqual(result["changed_files"], ["packages/blood/package.nix"])
        self.assertEqual(len(result["assets"]), 2)
        self.assertIn(sri(self.new["x86_64-linux"]), result["diff"])
        self.assertIn(sri(self.new["aarch64-linux"]), result["diff"])

    def test_apply_is_atomic_and_second_run_is_idempotent(self) -> None:
        record, checksums, _ = release_record("0.0.10", self.new)
        read_asset, hash_asset = fake_fetchers(checksums, self.new)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "package.nix"
            path.write_text(self.current_text, encoding="utf-8")
            result = run_update(
                "apply", path, None, release_fetcher=lambda _: record,
                read_asset=read_asset, hash_asset=hash_asset,
            )
            updated = path.read_text(encoding="utf-8")
            self.assertEqual(result["status"], "updated")
            self.assertEqual(updated, package_text("0.0.10", self.new))
            second = run_update(
                "apply", path, None, release_fetcher=lambda _: record,
                read_asset=read_asset, hash_asset=lambda _: self.fail("same release must not re-download"),
            )
            self.assertEqual(second["status"], "no-update")
            self.assertEqual(path.read_text(encoding="utf-8"), updated)

    def test_failed_second_architecture_does_not_partially_write(self) -> None:
        record, checksums, _ = release_record("0.0.10", self.new)
        read_asset, hash_asset = fake_fetchers(checksums, self.new)

        def fail_arm(url: str) -> str:
            if url.endswith("linux-arm64.tar.gz"):
                raise UpdateError("fixture failure")
            return hash_asset(url)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "package.nix"
            path.write_text(self.current_text, encoding="utf-8")
            with self.assertRaisesRegex(UpdateError, "fixture failure"):
                run_update(
                    "apply", path, None, release_fetcher=lambda _: record,
                    read_asset=read_asset, hash_asset=fail_arm,
                )
            self.assertEqual(path.read_text(encoding="utf-8"), self.current_text)

    def test_older_release_never_downgrades(self) -> None:
        record, _, _ = release_record("0.0.8", self.old)
        result = prepare_update(self.current_text, record, read_asset=lambda _: b"", hash_asset=lambda _: "")
        self.assertEqual(result.status, "older-release")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "package.nix"
            path.write_text(self.current_text, encoding="utf-8")
            with self.assertRaisesRegex(UpdateError, "downgrade"):
                run_update("apply", path, None, release_fetcher=lambda _: record)
            self.assertEqual(path.read_text(encoding="utf-8"), self.current_text)

    def test_unexpected_changed_file_list_is_rejected(self) -> None:
        with self.assertRaisesRegex(UpdateError, "unexpected updater changed-file list"):
            validate_changed_files(["packages/blood/package.nix", "flake.lock"])

    def test_api_timeout_retries_three_times(self) -> None:
        class TimeoutOpener:
            calls = 0

            def open(self, request: object, timeout: int) -> None:
                self.calls += 1
                raise TimeoutError("fixture timeout")

        opener = TimeoutOpener()
        with patch("scripts.updater.blood.build_opener", return_value=opener), patch(
            "scripts.updater.blood.time.sleep"
        ):
            with self.assertRaisesRegex(UpdateError, "after 3 attempts"):
                _fetch("https://api.github.com/repos/anomalyco/blood/releases/latest", api=True)
        self.assertEqual(opener.calls, 3)

    def test_api_rate_limit_error_is_clear_and_does_not_include_token(self) -> None:
        error = HTTPError(
            "https://api.github.com/repos/anomalyco/blood/releases/latest",
            403,
            "rate limited",
            HTTPMessage(),
            None,
        )

        class RateLimitOpener:
            def open(self, request: object, timeout: int) -> None:
                raise error

        with patch("scripts.updater.blood.build_opener", return_value=RateLimitOpener()), patch.dict(
            "os.environ", {"GITHUB_TOKEN": "secret-token"}
        ):
            with self.assertRaisesRegex(UpdateError, "rate limit") as raised:
                fetch_release(None)
        self.assertNotIn("secret-token", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
