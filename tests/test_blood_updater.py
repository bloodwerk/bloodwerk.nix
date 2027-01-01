"""Fixture-based tests for the Blood release updater."""

from __future__ import annotations

import base64
import base64
import hashlib
import io
import subprocess
import tarfile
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
    fetch_source_identity,
    nix_unpack_hash,
    package_source_metadata,
    prepare_update,
    release_version,
    run_update,
    run_registry_update,
    _baseline_package_text,
    _record_from_proposal,
    _render_release_nix,
    validate_changed_files,
    validate_compiler_source,
    version_tuple,
)
from scripts.updater.hash import hex_to_sri

SYSTEM_SUFFIXES = {
    "x86_64-linux": "linux-x86_64",
    "aarch64-linux": "linux-arm64",
}


def sri(digest: str) -> str:
    return "sha256-" + base64.b64encode(bytes.fromhex(digest)).decode("ascii")


OLD_SOURCE_REV = "5" * 40
OLD_SOURCE_HASH = sri("6" * 64)
NEW_SOURCE_REV = "7" * 40
NEW_SOURCE_HASH = sri("8" * 64)


def package_text(
    version: str,
    digests: dict[str, str],
    source_rev: str = OLD_SOURCE_REV,
    source_hash: str = OLD_SOURCE_HASH,
) -> str:
    return f'''{{
  lib,
  stdenvNoCC,
  fetchurl,
  autoPatchelfHook,
}}:
let
  version = "{version}";
  sourceRev = "{source_rev}";
  sourceHash = "{source_hash}";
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
  passthru = {{
    bloodPackageLockSchema = 1;
    bloodPackageCacheSchema = 3;
    bloodPackageGitReceiptDomain = "blood.pkg.git.v3";
    bloodPackageTagReceiptDomain = "blood.pkg.tag.v1";
    bloodPackageWorkspaceReceiptDomain = "blood.pkg.ws-member.v2";
  }};
}}
'''


def source_archive(
    version: str = "0.0.10",
    lock_schema: int = 1,
    git_domain: str = "blood.pkg.git.v3",
    tag_domain: str = "blood.pkg.tag.v1",
    workspace_domain: str = "blood.pkg.ws-member.v2",
) -> bytes:
    major, minor, patch_version = (int(part) for part in version.split("."))
    files = {
        "compiler/ir/version.blood": (
            f"pub const BLOOD_VERSION_MAJOR: u16 = {major}u16\n"
            f"pub const BLOOD_VERSION_MINOR: u16 = {minor}u16\n"
            f"pub const BLOOD_VERSION_PATCH: u16 = {patch_version}u16\n"
        ),
        "compiler/drive_core/workspace/lock.blood": (
            f"const LOCK_SCHEMA_VERSION: u64 = {lock_schema}\n"
            "pub struct LockedDep {\n"
            "    name: str\n    url: str\n    rev: str\n    commit: str\n"
            "    hash: str\n    path: str\n    deps: Vec<str>\n    caps: Vec<str>\n"
            "    allow_ffi: bool\n    allow_callbacks: bool\n}\n"
        ),
        "compiler/drive_core/workspace/pkg_mount.blood": (
            "fn pkg_git_receipt(cache: str, d: LockedDep) {\n"
            "    let parts = [d.url.clone(), d.rev.clone(), d.path.clone(), d.hash.clone()]\n"
            f'    let id = blood.digest("{git_domain}", raw.view_of()).hex()\n'
            "}\n"
            "pub fn pkg_official_tag_receipt(cache: str, url: str, tag_ref: str, commit: str) {\n"
            "    let parts = [pkg_fetch_url(url), tag_ref.clone(), commit.clone()]\n"
            f'    let id = blood.digest("{tag_domain}", raw.view_of()).hex()\n'
            "}\n"
        ),
        "compiler/drive_core/workspace/ws_sibling.blood": (
            "priv fn pkg_ws_member_receipt(cache: str, url: str, commit: str, dep_name: str) {\n"
            "    let parts = [pkg_fetch_url(url), commit.clone(), dep_name.clone()]\n"
            f'    let id = blood.digest("{workspace_domain}", raw.view_of()).hex()\n'
            "}\n"
        ),
    }
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as archive:
        for relative, content in files.items():
            raw = content.encode("utf-8")
            member = tarfile.TarInfo(f"blood-{version}/{relative}")
            member.size = len(raw)
            archive.addfile(member, io.BytesIO(raw))
    return output.getvalue()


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
    sums_url = (
        f"https://github.com/anomalyco/blood/releases/download/{tag}/SHA256SUMS.txt"
    )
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
        self.source_identity_patch = patch(
            "scripts.updater.blood.fetch_source_identity",
            side_effect=self.source_identity_for_test,
        )
        self.source_identity_patch.start()
        self.addCleanup(self.source_identity_patch.stop)

    def source_identity_for_test(self, tag: str) -> tuple[str, str]:
        if tag == "v0.0.9":
            return OLD_SOURCE_REV, OLD_SOURCE_HASH
        return NEW_SOURCE_REV, NEW_SOURCE_HASH

    def test_numeric_version_ordering(self) -> None:
        self.assertLess(version_tuple("0.0.9"), version_tuple("0.0.10"))
        self.assertGreater(version_tuple("0.10.0"), version_tuple("0.9.99"))

    def test_source_archive_validates_compiler_and_cache_schemas(self) -> None:
        validate_compiler_source(source_archive(), "0.0.10")
        with self.assertRaisesRegex(UpdateError, "source version"):
            validate_compiler_source(source_archive("0.0.9"), "0.0.10")
        with self.assertRaisesRegex(UpdateError, "package.lock schema 2"):
            validate_compiler_source(source_archive(lock_schema=2), "0.0.10")
        with self.assertRaisesRegex(UpdateError, "Git package-cache receipt"):
            validate_compiler_source(
                source_archive(git_domain="blood.pkg.git.v4"), "0.0.10"
            )
        with self.assertRaisesRegex(UpdateError, "package tag receipt"):
            validate_compiler_source(
                source_archive(tag_domain="blood.pkg.tag.v2"), "0.0.10"
            )
        with self.assertRaisesRegex(UpdateError, "workspace package-cache receipt"):
            validate_compiler_source(
                source_archive(workspace_domain="blood.pkg.ws-member.v3"), "0.0.10"
            )

    def test_source_identity_fetch_checks_archive_before_hashing(self) -> None:
        archive = source_archive()
        with (
            patch("scripts.updater.blood.fetch_json", return_value={"sha": "a" * 40}),
            patch("scripts.updater.blood._fetch", return_value=archive) as fetch,
            patch(
                "scripts.updater.blood.nix_unpack_hash", return_value=NEW_SOURCE_HASH
            ) as hash_source,
        ):
            self.assertEqual(
                fetch_source_identity("v0.0.10"), ("a" * 40, NEW_SOURCE_HASH)
            )
        fetch.assert_called_once()
        hash_source.assert_called_once_with(archive)

    def test_source_identity_requires_upstream_commit_sha(self) -> None:
        with (
            patch("scripts.updater.blood.fetch_json", return_value={}),
            patch("scripts.updater.blood._fetch") as fetch,
        ):
            with self.assertRaisesRegex(UpdateError, "invalid Blood source commit"):
                fetch_source_identity("v0.0.10")
        fetch.assert_not_called()

    def test_source_identity_rejects_incompatible_archive_before_hashing(self) -> None:
        with (
            patch("scripts.updater.blood.fetch_json", return_value={"sha": "a" * 40}),
            patch(
                "scripts.updater.blood._fetch",
                return_value=source_archive(lock_schema=2),
            ),
            patch("scripts.updater.blood.nix_unpack_hash") as hash_source,
        ):
            with self.assertRaisesRegex(UpdateError, "package.lock schema 2"):
                fetch_source_identity("v0.0.10")
        hash_source.assert_not_called()

    def test_nix_source_hash_uses_unpacked_sha256_and_converts_to_sri(self) -> None:
        completed = [
            subprocess.CompletedProcess([], 0, stdout="0" * 52 + "\n", stderr=""),
            subprocess.CompletedProcess(
                [], 0, stdout=NEW_SOURCE_HASH + "\n", stderr=""
            ),
        ]
        with (
            patch("scripts.updater.blood.shutil.which", return_value="/nix"),
            patch("scripts.updater.blood.subprocess.run", side_effect=completed) as run,
        ):
            self.assertEqual(nix_unpack_hash(b"archive bytes"), NEW_SOURCE_HASH)
        self.assertEqual(
            run.call_args_list[0].args[0][:3],
            ["nix-prefetch-url", "--unpack", "--type"],
        )
        self.assertEqual(run.call_args_list[1].args[0][1:3], ["hash", "convert"])

    def test_package_source_metadata_rejects_unsupported_cache_schema(self) -> None:
        changed = self.current_text.replace(
            "bloodPackageCacheSchema = 3;", "bloodPackageCacheSchema = 4;"
        )
        with self.assertRaisesRegex(UpdateError, "bloodPackageCacheSchema 4"):
            package_source_metadata(changed)
        with self.assertRaisesRegex(UpdateError, "sourceRev"):
            package_source_metadata(
                self.current_text.replace("sourceRev =", "sourceRevision =")
            )

    def test_same_tag_source_identity_mutation_fails_closed(self) -> None:
        record, checksums, _ = release_record("0.0.9", self.old)
        with self.assertRaisesRegex(
            UpdateError, "same-tag integrity anomaly for Blood source"
        ):
            prepare_update(
                self.current_text,
                record,
                read_asset=lambda _: checksums,
                hash_asset=lambda _: "",
                source_identity=lambda _: (NEW_SOURCE_REV, NEW_SOURCE_HASH),
            )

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
            with (
                self.subTest(draft=draft, prerelease=prerelease),
                self.assertRaises(UpdateError),
            ):
                prepare_update(
                    self.current_text,
                    record,
                    read_asset=lambda _: checksums,
                    hash_asset=lambda _: "",
                )

    def test_missing_and_duplicate_assets_are_rejected(self) -> None:
        record, checksums, _ = release_record("0.0.10", self.new)
        record["assets"] = [
            asset for asset in record["assets"] if asset["name"] != "SHA256SUMS.txt"
        ]
        with self.assertRaisesRegex(UpdateError, "exactly one"):
            prepare_update(
                self.current_text,
                record,
                read_asset=lambda _: checksums,
                hash_asset=lambda _: "",
            )

        record, checksums, _ = release_record(
            "0.0.10", self.new, duplicate_asset="blood-0.0.10-linux-arm64.tar.gz"
        )
        with self.assertRaisesRegex(UpdateError, "exactly one"):
            prepare_update(
                self.current_text,
                record,
                read_asset=lambda _: checksums,
                hash_asset=lambda _: "",
            )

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
            prepare_update(
                self.current_text,
                record,
                read_asset=lambda _: checksums,
                hash_asset=lambda _: "",
            )

    def test_checksum_file_malformed_or_missing_entry_is_rejected(self) -> None:
        malformed = b"not-a-checksum\n"
        record, _, _ = release_record("0.0.10", self.new, checksum_text=malformed)
        with self.assertRaisesRegex(UpdateError, "malformed"):
            prepare_update(
                self.current_text,
                record,
                read_asset=lambda _: malformed,
                hash_asset=lambda _: "",
            )

        record, checksums, _ = release_record(
            "0.0.10", self.new, omit_checksum="aarch64-linux"
        )
        read_asset, hash_asset = fake_fetchers(checksums, self.new)
        with self.assertRaisesRegex(UpdateError, "has no entry"):
            prepare_update(
                self.current_text, record, read_asset=read_asset, hash_asset=hash_asset
            )

    def test_duplicate_checksum_entries_are_rejected(self) -> None:
        line = f"{self.new['x86_64-linux']}  blood-0.0.10-linux-x86_64.tar.gz\n"
        sums = (
            line
            + line
            + f"{self.new['aarch64-linux']}  blood-0.0.10-linux-arm64.tar.gz\n"
        ).encode()
        record, _, _ = release_record("0.0.10", self.new, checksum_text=sums)
        with self.assertRaisesRegex(UpdateError, "duplicate checksum"):
            prepare_update(
                self.current_text,
                record,
                read_asset=lambda _: sums,
                hash_asset=lambda _: "",
            )

    def test_api_digest_must_match_checksum_file(self) -> None:
        changed = "f" * 64
        name = "blood-0.0.10-linux-arm64.tar.gz"
        record, checksums, _ = release_record(
            "0.0.10", self.new, api_override={name: changed}
        )
        read_asset, hash_asset = fake_fetchers(checksums, self.new)
        with self.assertRaisesRegex(UpdateError, "API digest disagrees"):
            prepare_update(
                self.current_text, record, read_asset=read_asset, hash_asset=hash_asset
            )

    def test_checksum_file_must_match_its_api_digest(self) -> None:
        record, checksums, _ = release_record("0.0.10", self.new)
        record["assets"][0]["digest"] = "sha256:" + "f" * 64
        with self.assertRaisesRegex(UpdateError, "SHA256SUMS.txt does not match"):
            prepare_update(
                self.current_text,
                record,
                read_asset=lambda _: checksums,
                hash_asset=lambda _: "",
            )

    def test_archive_hashes_are_independently_verified(self) -> None:
        record, checksums, _ = release_record("0.0.10", self.new)
        read_asset, _ = fake_fetchers(checksums, self.new)
        with self.assertRaisesRegex(UpdateError, "downloaded archive SHA-256"):
            prepare_update(
                self.current_text,
                record,
                read_asset=read_asset,
                hash_asset=lambda _: "f" * 64,
            )

    def test_hex_to_sri_uses_raw_digest_bytes(self) -> None:
        digest = "00" * 32
        expected = "sha256-" + base64.b64encode(bytes.fromhex(digest)).decode("ascii")
        self.assertEqual(hex_to_sri(digest), expected)

    def test_same_tag_asset_mutation_fails_closed(self) -> None:
        changed = {"x86_64-linux": "a" * 64, "aarch64-linux": self.old["aarch64-linux"]}
        record, checksums, _ = release_record("0.0.9", changed)
        with self.assertRaisesRegex(UpdateError, "same-tag integrity anomaly"):
            prepare_update(
                package_text("0.0.9", self.old),
                record,
                read_asset=lambda _: checksums,
                hash_asset=lambda _: "",
            )

    def test_same_tag_unchanged_is_a_noop(self) -> None:
        record, checksums, _ = release_record("0.0.9", self.old)
        read_asset, _ = fake_fetchers(checksums, self.old)
        proposal = prepare_update(
            package_text("0.0.9", self.old),
            record,
            read_asset=read_asset,
            hash_asset=lambda _: self.fail(
                "API digests make another archive download unnecessary"
            ),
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
                "dry-run",
                path,
                None,
                release_fetcher=lambda _: record,
                read_asset=read_asset,
                hash_asset=hash_asset,
            )
            self.assertEqual(path.read_text(encoding="utf-8"), self.current_text)
        self.assertEqual(result["status"], "update-available")
        self.assertEqual(result["source_rev"], NEW_SOURCE_REV)
        self.assertEqual(result["source_hash"], NEW_SOURCE_HASH)
        self.assertEqual(result["changed_files"], ["packages/blood/package.nix"])
        self.assertEqual(len(result["assets"]), 2)
        self.assertIn(sri(self.new["x86_64-linux"]), result["diff"])
        self.assertIn(sri(self.new["aarch64-linux"]), result["diff"])
        self.assertIn(NEW_SOURCE_REV, result["diff"])
        self.assertIn(NEW_SOURCE_HASH, result["diff"])

    def test_apply_is_atomic_and_second_run_is_idempotent(self) -> None:
        record, checksums, _ = release_record("0.0.10", self.new)
        read_asset, hash_asset = fake_fetchers(checksums, self.new)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "package.nix"
            path.write_text(self.current_text, encoding="utf-8")
            result = run_update(
                "apply",
                path,
                None,
                release_fetcher=lambda _: record,
                read_asset=read_asset,
                hash_asset=hash_asset,
            )
            updated = path.read_text(encoding="utf-8")
            self.assertEqual(result["status"], "updated")
            self.assertEqual(
                updated,
                package_text("0.0.10", self.new, NEW_SOURCE_REV, NEW_SOURCE_HASH),
            )
            second = run_update(
                "apply",
                path,
                None,
                release_fetcher=lambda _: record,
                read_asset=read_asset,
                hash_asset=lambda _: self.fail("same release must not re-download"),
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
                    "apply",
                    path,
                    None,
                    release_fetcher=lambda _: record,
                    read_asset=read_asset,
                    hash_asset=fail_arm,
                )
            self.assertEqual(path.read_text(encoding="utf-8"), self.current_text)

    def test_older_release_never_downgrades(self) -> None:
        record, _, _ = release_record("0.0.8", self.old)
        result = prepare_update(
            self.current_text, record, read_asset=lambda _: b"", hash_asset=lambda _: ""
        )
        self.assertEqual(result.status, "older-release")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "package.nix"
            path.write_text(self.current_text, encoding="utf-8")
            with self.assertRaisesRegex(UpdateError, "downgrade"):
                run_update("apply", path, None, release_fetcher=lambda _: record)
            self.assertEqual(path.read_text(encoding="utf-8"), self.current_text)

    def test_unexpected_changed_file_list_is_rejected(self) -> None:
        with self.assertRaisesRegex(
            UpdateError, "unexpected updater changed-file list"
        ):
            validate_changed_files(["packages/blood/package.nix", "flake.lock"])

    def test_api_timeout_retries_three_times(self) -> None:
        class TimeoutOpener:
            calls = 0

            def open(self, request: object, timeout: int) -> None:
                self.calls += 1
                raise TimeoutError("fixture timeout")

        opener = TimeoutOpener()
        with (
            patch("scripts.updater.blood.build_opener", return_value=opener),
            patch("scripts.updater.blood.time.sleep"),
        ):
            with self.assertRaisesRegex(UpdateError, "after 3 attempts"):
                _fetch(
                    "https://api.github.com/repos/anomalyco/blood/releases/latest",
                    api=True,
                )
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

        with (
            patch("scripts.updater.blood.build_opener", return_value=RateLimitOpener()),
            patch.dict("os.environ", {"GITHUB_TOKEN": "secret-token"}),
        ):
            with self.assertRaisesRegex(UpdateError, "rate limit") as raised:
                fetch_release(None)
        self.assertNotIn("secret-token", str(raised.exception))


class VersionRegistryUpdaterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.old = {"x86_64-linux": "1" * 64, "aarch64-linux": "2" * 64}
        self.new = {"x86_64-linux": "3" * 64, "aarch64-linux": "4" * 64}

    def release_pins(
        self, version: str, digests: dict[str, str], source_rev: str, source_hash: str
    ) -> dict[str, Any]:
        arches = {"x86_64-linux": "x86_64", "aarch64-linux": "arm64"}
        return {
            "version": version,
            "sourceRev": source_rev,
            "sourceHash": source_hash,
            "sources": {
                system: {"arch": arches[system], "hash": sri(digest)}
                for system, digest in digests.items()
            },
            "llvmMajor": 21,
            "bloodPackageLockSchema": 1,
            "bloodPackageCacheSchema": 3,
            "bloodPackageGitReceiptDomain": "blood.pkg.git.v3",
            "bloodPackageTagReceiptDomain": "blood.pkg.tag.v1",
            "bloodPackageWorkspaceReceiptDomain": "blood.pkg.ws-member.v2",
        }

    def make_fixture(
        self,
        root: Path,
        *,
        latest: str = "0.0.9",
        existing: dict[str, dict[str, Any]] | None = None,
    ) -> tuple[Path, Path, dict[str, Any]]:
        versions_dir = root / "versions"
        versions_dir.mkdir()
        registry_file = root / "versions.nix"
        entries = existing or {
            "0.0.9": self.release_pins(
                "0.0.9", self.old, OLD_SOURCE_REV, OLD_SOURCE_HASH
            )
        }
        registry_file.write_text(
            "let\n  registry = {\n"
            f'    latest = "{latest}";\n'
            "    releases = {\n"
            + "".join(
                f'      "{version}" = import ./versions/{version}.nix;\n'
                for version in sorted(entries, key=version_tuple)
            )
            + "    };\n  };\nin registry\n",
            encoding="utf-8",
        )
        return registry_file, versions_dir, {"latest": latest, "releases": entries}

    def run_candidate(
        self,
        mode: str,
        registry_file: Path,
        versions_dir: Path,
        registry: dict[str, Any],
        version: str,
        digests: dict[str, str],
        *,
        keep_latest: bool = False,
        hash_asset: Callable[[str], str] | None = None,
    ) -> dict[str, Any]:
        release, checksums, _ = release_record(version, digests)
        read_asset, default_hash_asset = fake_fetchers(checksums, digests)

        def source_identity(tag: str) -> tuple[str, str]:
            if tag in {"v0.0.8", "v0.0.9"}:
                return OLD_SOURCE_REV, OLD_SOURCE_HASH
            return NEW_SOURCE_REV, NEW_SOURCE_HASH

        return run_registry_update(
            mode,
            registry_file,
            versions_dir,
            f"v{version}",
            keep_latest=keep_latest,
            release_fetcher=lambda _: release,
            read_asset=read_asset,
            hash_asset=hash_asset or default_hash_asset,
            source_identity=source_identity,
            registry_loader=lambda _: registry,
            release_loader=lambda _: {},
        )

    def test_apply_appends_and_advances_latest_without_changing_old_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            registry_file, versions_dir, registry = self.make_fixture(Path(directory))
            old_file = versions_dir / "0.0.9.nix"
            old_file.write_text("immutable old release\n", encoding="utf-8")
            old_bytes = old_file.read_bytes()
            result = self.run_candidate(
                "apply", registry_file, versions_dir, registry, "0.0.10", self.new
            )
            self.assertEqual(result["status"], "updated")
            self.assertEqual(result["latest_after"], "0.0.10")
            self.assertEqual(old_file.read_bytes(), old_bytes)
            self.assertTrue((versions_dir / "0.0.10.nix").exists())
            text = registry_file.read_text(encoding="utf-8")
            self.assertLess(
                text.index('"0.0.9" = import'), text.index('"0.0.10" = import')
            )
            self.assertIn('latest = "0.0.10";', text)

    def test_keep_latest_appends_release_without_advancing_pointer(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            registry_file, versions_dir, registry = self.make_fixture(Path(directory))
            result = self.run_candidate(
                "apply",
                registry_file,
                versions_dir,
                registry,
                "0.0.10",
                self.new,
                keep_latest=True,
            )
            self.assertEqual(result["latest_after"], "0.0.9")
            self.assertIn('"0.0.10" = import ./versions/0.0.10.nix;', registry_file.read_text())

    def test_historical_import_does_not_move_latest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            registry_file, versions_dir, registry = self.make_fixture(Path(directory))
            result = self.run_candidate(
                "apply", registry_file, versions_dir, registry, "0.0.8", self.old
            )
            self.assertEqual(result["latest_after"], "0.0.9")
            self.assertIn('"0.0.8" = import ./versions/0.0.8.nix;', registry_file.read_text())

    def test_conflicting_retained_release_fails_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            conflict = self.release_pins(
                "0.0.10", self.old, NEW_SOURCE_REV, NEW_SOURCE_HASH
            )
            registry_file, versions_dir, registry = self.make_fixture(
                root,
                existing={
                    "0.0.9": self.release_pins(
                        "0.0.9", self.old, OLD_SOURCE_REV, OLD_SOURCE_HASH
                    ),
                    "0.0.10": conflict,
                },
            )
            before = registry_file.read_bytes()
            with self.assertRaisesRegex(UpdateError, "different pins"):
                self.run_candidate(
                    "apply", registry_file, versions_dir, registry, "0.0.10", self.new
                )
            self.assertEqual(registry_file.read_bytes(), before)
            self.assertFalse((versions_dir / "0.0.10.nix").exists())

    def test_failed_archive_verification_leaves_no_candidate_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            registry_file, versions_dir, registry = self.make_fixture(Path(directory))
            before = registry_file.read_bytes()

            def fail_arm(url: str) -> str:
                if url.endswith("linux-arm64.tar.gz"):
                    raise UpdateError("fixture archive failure")
                return self.new["x86_64-linux"]

            with self.assertRaisesRegex(UpdateError, "fixture archive failure"):
                self.run_candidate(
                    "apply",
                    registry_file,
                    versions_dir,
                    registry,
                    "0.0.10",
                    self.new,
                    hash_asset=fail_arm,
                )
            self.assertEqual(registry_file.read_bytes(), before)
            self.assertFalse((versions_dir / "0.0.10.nix").exists())

    def test_identical_retained_release_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            expected = self.release_pins(
                "0.0.10", self.new, NEW_SOURCE_REV, NEW_SOURCE_HASH
            )
            registry_file, versions_dir, registry = self.make_fixture(
                Path(directory),
                latest="0.0.10",
                existing={
                    "0.0.9": self.release_pins(
                        "0.0.9", self.old, OLD_SOURCE_REV, OLD_SOURCE_HASH
                    ),
                    "0.0.10": expected,
                },
            )
            version_file = versions_dir / "0.0.10.nix"
            version_file.write_text(_render_release_nix(expected), encoding="utf-8")
            before = registry_file.read_bytes()
            result = self.run_candidate(
                "apply", registry_file, versions_dir, registry, "0.0.10", self.new
            )
            self.assertEqual(result["status"], "no-update")
            self.assertEqual(result["changed_files"], [])
            self.assertEqual(registry_file.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
