"""Offline tests for Blood registry validation and release updates."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import tempfile
import tarfile
import unittest
from http.client import HTTPMessage
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.error import HTTPError

from scripts.blood_registry import (
    RegistryError,
    canonical_json,
    host_versions,
    load_registry,
    strict_json_loads,
    validate_manifest,
    version_tuple,
)
from scripts.updater import blood as updater
from scripts.updater.blood import (
    UpdateError,
    _fetch,
    fetch_release_page,
    fetch_source_identity,
    list_releases,
    nix_unpack_hash,
    prepare_candidate,
    release_version,
    resolve_tag_commit,
    run_registry_update,
    verify_all_registry,
)
from scripts.updater.hash import hex_to_sri

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "packages/blood/schema.json"
SYSTEM_SUFFIXES = {"x86_64-linux": "linux-x86_64", "aarch64-linux": "linux-arm64"}
OLD_DIGESTS = {"x86_64-linux": "1" * 64, "aarch64-linux": "2" * 64}
NEW_DIGESTS = {"x86_64-linux": "3" * 64, "aarch64-linux": "4" * 64}
OLD_REV = "a" * 40
OLD_HASH = "sha256-" + base64.b64encode(b"\x05" * 32).decode()
NEW_REV = "b" * 40
NEW_HASH = "sha256-" + base64.b64encode(b"\x06" * 32).decode()


def sri(digest: str) -> str:
    return hex_to_sri(digest)


def capabilities(enabled: bool = True) -> dict[str, Any]:
    if not enabled:
        return {
            "packageBuilder": False,
            "offlineBuilds": False,
            "lockSchemas": [],
            "cacheSchemas": [],
            "gitReceiptDomain": "",
            "tagReceiptDomain": "",
            "workspaceReceiptDomain": "",
        }
    return {
        "packageBuilder": True,
        "offlineBuilds": True,
        "lockSchemas": [1],
        "cacheSchemas": [3],
        "gitReceiptDomain": "blood.pkg.git.v3",
        "tagReceiptDomain": "blood.pkg.tag.v1",
        "workspaceReceiptDomain": "blood.pkg.ws-member.v2",
    }


def manifest(
    version: str,
    digests: dict[str, str] | None = None,
    *,
    rev: str = OLD_REV,
    source_hash: str = OLD_HASH,
    builder: bool = True,
    platforms: tuple[str, ...] = ("x86_64-linux", "aarch64-linux"),
) -> dict[str, Any]:
    digests = digests or OLD_DIGESTS
    platforms_data: dict[str, Any] = {}
    for system in platforms:
        suffix = SYSTEM_SUFFIXES[system]
        platforms_data[system] = {
            "url": f"https://github.com/anomalyco/blood/releases/download/v{version}/blood-{version}-{suffix}.tar.gz",
            "hash": sri(digests[system]),
            "capabilities": capabilities(builder),
        }
    return {
        "schemaVersion": 1,
        "version": version,
        "tag": f"v{version}",
        "channel": "stable",
        "source": {"rev": rev, "hash": source_hash},
        "platforms": platforms_data,
        "incompatibilities": [],
        "llvmMajor": 21,
        "provenance": {
            "releaseUrl": f"https://github.com/anomalyco/blood/releases/tag/v{version}",
            "tag": f"v{version}",
            "checksumFile": "SHA256SUMS.txt",
            "sourceIdentity": "test fixture",
        },
    }


def write_registry(root: Path, manifests: list[dict[str, Any]]) -> Path:
    versions_dir = root / "versions"
    versions_dir.mkdir()
    (versions_dir / "schema.json").write_bytes(SCHEMA.read_bytes())
    for item in manifests:
        validated = validate_manifest(item, f"{item['version']}.json")
        (versions_dir / f"{item['version']}.json").write_text(
            canonical_json(validated), encoding="utf-8"
        )
    return versions_dir


def source_archive(
    version: str = "0.0.26",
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
    omit_asset: str | None = None,
    duplicate_asset: str | None = None,
    api_override: dict[str, str] | None = None,
    checksum_text: bytes | None = None,
) -> tuple[dict[str, Any], bytes, dict[str, str]]:
    tag = f"v{version}"
    present = [system for system in SYSTEM_SUFFIXES if system != omit_asset]
    checksums = checksum_text or "".join(
        f"{digests[system]}  blood-{version}-{suffix}.tar.gz\n"
        for system, suffix in SYSTEM_SUFFIXES.items()
        if system != omit_checksum and system != omit_asset
    ).encode("utf-8")
    sums_url = f"https://github.com/anomalyco/blood/releases/download/{tag}/SHA256SUMS.txt"
    assets: list[dict[str, Any]] = [
        {
            "name": "SHA256SUMS.txt",
            "browser_download_url": sums_url,
            "digest": f"sha256:{hashlib.sha256(checksums).hexdigest()}",
        }
    ]
    for system in present:
        suffix = SYSTEM_SUFFIXES[system]
        name = f"blood-{version}-{suffix}.tar.gz"
        url = f"https://github.com/anomalyco/blood/releases/download/{tag}/{name}"
        asset = {
            "name": name,
            "browser_download_url": url,
            "digest": f"sha256:{(api_override or {}).get(name, digests[system])}",
        }
        assets.append(asset)
        if name == duplicate_asset:
            assets.append(asset.copy())
    record: dict[str, Any] = {
        "tag_name": tag,
        "draft": draft,
        "prerelease": prerelease,
        "html_url": f"https://github.com/anomalyco/blood/releases/tag/{tag}",
        "assets": assets,
    }
    return record, checksums, {a["browser_download_url"]: digests[sys] for sys in present for a in assets if a["name"].endswith(f"{SYSTEM_SUFFIXES[sys]}.tar.gz")}


def fake_fetchers(checksums: bytes, digests: dict[str, str]):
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


class RegistryValidationTests(unittest.TestCase):
    def test_duplicate_json_key_is_rejected(self) -> None:
        with self.assertRaisesRegex(RegistryError, "duplicate JSON key"):
            strict_json_loads('{"version":"0.0.1","version":"0.0.2"}')

    def test_numeric_ordering(self) -> None:
        self.assertLess(version_tuple("0.0.25"), version_tuple("0.0.26"))
        self.assertLess(version_tuple("0.0.26"), version_tuple("0.1.0"))
        self.assertLess(version_tuple("0.9.99"), version_tuple("0.10.0"))
        ordered = sorted(["0.1.0", "0.0.26", "0.0.25"], key=version_tuple)
        self.assertEqual(ordered, ["0.0.25", "0.0.26", "0.1.0"])

    def test_valid_manifest_roundtrips(self) -> None:
        validated = validate_manifest(manifest("0.0.25"), "0.0.25.json")
        self.assertEqual(validated["version"], "0.0.25")

    def test_manifest_rejects_invalid_versions_filenames_and_paths(self) -> None:
        for version in ("0.00.1", "0.0.1-rc1", "0.0", "0.0.1.2", "0.0.1/evil", "../0.0.1"):
            item = manifest("0.0.25")
            item["version"] = version
            with self.subTest(version=version), self.assertRaises(RegistryError):
                validate_manifest(item)
        with self.assertRaisesRegex(RegistryError, "does not match version"):
            validate_manifest(manifest("0.0.25"), "0.0.26.json")

    def test_manifest_rejects_unknown_fields_and_bad_schema(self) -> None:
        item = manifest("0.0.25")
        item["unknown"] = True
        with self.assertRaisesRegex(RegistryError, "unknown fields"):
            validate_manifest(item)
        for schema in (2, True, "1"):
            item = manifest("0.0.25")
            item["schemaVersion"] = schema
            with self.assertRaises(RegistryError):
                validate_manifest(item)

    def test_manifest_rejects_bad_tags_source_and_hashes(self) -> None:
        cases: list[tuple[str, Any]] = [
            ("tag", "1.2.3"),
            ("channel", "beta"),
            ("llvmMajor", 0),
        ]
        for key, value in cases:
            item = manifest("0.0.25")
            item[key] = value
            with self.subTest(key=key), self.assertRaises(RegistryError):
                validate_manifest(item)
        item = manifest("0.0.25")
        item["source"]["rev"] = "abc"
        with self.assertRaises(RegistryError):
            validate_manifest(item)
        item = manifest("0.0.25")
        item["source"]["hash"] = "sha256-short"
        with self.assertRaises(RegistryError):
            validate_manifest(item)
        item = manifest("0.0.25")
        item["platforms"]["x86_64-linux"]["hash"] = "not-sri"
        with self.assertRaises(RegistryError):
            validate_manifest(item)

    def test_manifest_requires_official_asset_origin_and_known_system(self) -> None:
        item = manifest("0.0.25")
        item["platforms"]["x86_64-linux"]["url"] = "https://evil.example/blood.tar.gz"
        with self.assertRaisesRegex(RegistryError, "official release asset"):
            validate_manifest(item)
        item = manifest("0.0.25")
        item["platforms"]["x86_64-darwin"] = item["platforms"].pop("x86_64-linux")
        with self.assertRaisesRegex(RegistryError, "unknown or unsupported"):
            validate_manifest(item)
        item = manifest("0.0.25")
        item["platforms"] = {}
        with self.assertRaisesRegex(RegistryError, "non-empty"):
            validate_manifest(item)

    def test_capabilities_default_unsupported_and_reject_implications(self) -> None:
        item = manifest("0.0.25")
        item["platforms"]["x86_64-linux"]["capabilities"] = {}
        validated = validate_manifest(item)
        caps = validated["platforms"]["x86_64-linux"]["capabilities"]
        self.assertFalse(caps["packageBuilder"])
        self.assertFalse(caps["offlineBuilds"])
        self.assertEqual(caps["lockSchemas"], [])

        item = manifest("0.0.25")
        item["platforms"]["x86_64-linux"]["capabilities"] = {
            "packageBuilder": False,
            "offlineBuilds": True,
        }
        with self.assertRaisesRegex(RegistryError, "requires packageBuilder"):
            validate_manifest(item)

    def test_invalid_schema_identifiers_and_domains_are_rejected(self) -> None:
        for key, value in [
            ("lockSchemas", [2]),
            ("cacheSchemas", [99]),
            ("lockSchemas", [True]),
            ("gitReceiptDomain", "blood.pkg.git.v4"),
            ("tagReceiptDomain", "blood.pkg.tag.v2"),
            ("workspaceReceiptDomain", "blood.pkg.ws-member.v3"),
        ]:
            item = manifest("0.0.25")
            item["platforms"]["x86_64-linux"]["capabilities"][key] = value
            with self.subTest(key=key), self.assertRaises(RegistryError):
                validate_manifest(item)

    def test_manifest_directory_rejects_unexpected_files_and_empty_registry(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            versions = root / "versions"
            versions.mkdir()
            (versions / "schema.json").write_text("{}", encoding="utf-8")
            (versions / "README.md").write_text("not a manifest", encoding="utf-8")
            with self.assertRaisesRegex(RegistryError, "unexpected file"):
                load_registry(versions)
            (versions / "README.md").unlink()
            with self.assertRaisesRegex(RegistryError, "no releases"):
                load_registry(versions)

    def test_host_filtering_and_latest_per_platform(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            versions = write_registry(Path(directory), [manifest("0.0.25", platforms=("x86_64-linux",))])
            registry = load_registry(versions)
            self.assertEqual(host_versions(registry, "x86_64-linux"), ["0.0.25"])
            self.assertEqual(host_versions(registry, "aarch64-linux"), [])
            (versions / "0.0.26.json").write_text(
                canonical_json(manifest("0.0.26", NEW_DIGESTS, platforms=("aarch64-linux",), builder=False)),
                encoding="utf-8",
            )
            registry = load_registry(versions)
            self.assertEqual(host_versions(registry, "x86_64-linux"), ["0.0.25"])
            self.assertEqual(host_versions(registry, "aarch64-linux"), ["0.0.26"])
            self.assertEqual(registry["latest"], "0.0.26")

    def test_committed_registry_validates_offline(self) -> None:
        registry = load_registry(ROOT / "packages/blood/versions")
        self.assertEqual(registry["latest"], "0.0.30")
        self.assertEqual(registry["ordered"], ["0.0.28", "0.0.29", "0.0.30"])

    def test_canonical_serialization_is_deterministic(self) -> None:
        item = manifest("0.0.25")
        first = canonical_json(item)
        second = canonical_json(json.loads(first))
        self.assertEqual(first, second)
        self.assertEqual(first, first.strip() + "\n")


class SourceAndNetworkTests(unittest.TestCase):
    def test_source_archive_validates_compiler_and_cache_schemas(self) -> None:
        validated = updater.validate_compiler_source(source_archive(), "0.0.26")
        self.assertTrue(validated["packageBuilder"])
        with self.assertRaisesRegex(UpdateError, "source version"):
            updater.validate_compiler_source(source_archive("0.0.25"), "0.0.26")
        with self.assertRaisesRegex(UpdateError, "schema 2"):
            updater.validate_compiler_source(source_archive(lock_schema=2), "0.0.26")
        with self.assertRaisesRegex(UpdateError, "Git package-cache receipt"):
            updater.validate_compiler_source(source_archive(git_domain="blood.pkg.git.v4"), "0.0.26")
        with self.assertRaisesRegex(UpdateError, "package tag receipt"):
            updater.validate_compiler_source(source_archive(tag_domain="blood.pkg.tag.v2"), "0.0.26")
        with self.assertRaisesRegex(UpdateError, "workspace package-cache receipt"):
            updater.validate_compiler_source(source_archive(workspace_domain="blood.pkg.ws-member.v3"), "0.0.26")

    def test_source_archive_path_traversal_is_rejected(self) -> None:
        output = io.BytesIO()
        with tarfile.open(fileobj=output, mode="w:gz") as archive:
            member = tarfile.TarInfo("../evil")
            member.size = 1
            archive.addfile(member, io.BytesIO(b"x"))
        with self.assertRaisesRegex(UpdateError, "unsafe path"):
            updater.validate_compiler_source(output.getvalue(), "0.0.26")

    def test_source_identity_checks_archive_before_hashing(self) -> None:
        archive = source_archive()
        with (
            patch("scripts.updater.blood.resolve_tag_commit", return_value="a" * 40),
            patch("scripts.updater.blood._fetch", return_value=archive) as fetch,
            patch("scripts.updater.blood.nix_unpack_hash", return_value=NEW_HASH) as hash_source,
        ):
            self.assertEqual(fetch_source_identity("v0.0.26"), ("a" * 40, NEW_HASH))
        fetch.assert_called_once()
        hash_source.assert_called_once_with(archive)

    def test_source_identity_rejects_incompatible_archive_before_hashing(self) -> None:
        with (
            patch("scripts.updater.blood.resolve_tag_commit", return_value="a" * 40),
            patch("scripts.updater.blood._fetch", return_value=source_archive(lock_schema=2)),
            patch("scripts.updater.blood.nix_unpack_hash") as hash_source,
        ):
            with self.assertRaisesRegex(UpdateError, "schema 2"):
                fetch_source_identity("v0.0.26")
        hash_source.assert_not_called()

    def test_annotated_tag_resolves_through_tag_object(self) -> None:
        responses = [
            {"object": {"type": "tag", "sha": "1" * 40}},
            {"object": {"type": "commit", "sha": "2" * 40}},
        ]
        with patch("scripts.updater.blood.fetch_json", side_effect=responses) as fetch:
            self.assertEqual(resolve_tag_commit("v0.0.26"), "2" * 40)
        self.assertEqual(fetch.call_count, 2)

    def test_lightweight_tag_returns_commit(self) -> None:
        with patch(
            "scripts.updater.blood.fetch_json",
            return_value={"object": {"type": "commit", "sha": "3" * 40}},
        ):
            self.assertEqual(resolve_tag_commit("v0.0.26"), "3" * 40)

    def test_tag_to_non_commit_is_rejected(self) -> None:
        with patch(
            "scripts.updater.blood.fetch_json",
            return_value={"object": {"type": "blob", "sha": "3" * 40}},
        ):
            with self.assertRaisesRegex(UpdateError, "does not resolve to a commit"):
                resolve_tag_commit("v0.0.26")

    def test_nix_source_hash_uses_unpacked_sha256_and_converts_to_sri(self) -> None:
        completed = [
            __import__("subprocess").CompletedProcess([], 0, stdout="0" * 52 + "\n", stderr=""),
            __import__("subprocess").CompletedProcess([], 0, stdout=NEW_HASH + "\n", stderr=""),
        ]
        with (
            patch("scripts.updater.blood.shutil.which", return_value="/nix"),
            patch("scripts.updater.blood.subprocess.run", side_effect=completed) as run,
        ):
            self.assertEqual(nix_unpack_hash(b"archive bytes"), NEW_HASH)
        self.assertEqual(run.call_args_list[0].args[0][:3], ["nix-prefetch-url", "--unpack", "--type"])
        self.assertEqual(run.call_args_list[1].args[0][1:3], ["hash", "convert"])

    def test_strict_release_tags(self) -> None:
        self.assertEqual(release_version("v0.0.26"), "0.0.26")
        for invalid in ("0.0.26", "v0.0.26-rc1", "v0.0", "v1.2.3.4", "v01.2.3", "v1.2.3/evil"):
            with self.subTest(tag=invalid), self.assertRaises(UpdateError):
                release_version(invalid)

    def test_asset_fetch_rejects_unexpected_ports_and_credentials(self) -> None:
        for url in (
            "https://github.com:444/anomalyco/blood/releases/file.tar.gz",
            "https://user@github.com/anomalyco/blood/releases/file.tar.gz",
            "https://github.com:invalid/anomalyco/blood/releases/file.tar.gz",
        ):
            with self.subTest(url=url), self.assertRaises(UpdateError):
                _fetch(url, api=False)

    def test_network_failure_retries_and_reports(self) -> None:
        class FailingOpener:
            calls = 0

            def open(self, request: object, timeout: int) -> None:
                self.calls += 1
                raise TimeoutError("fixture timeout")

        opener = FailingOpener()
        with (
            patch("scripts.updater.blood.build_opener", return_value=opener),
            patch("scripts.updater.blood.time.sleep"),
        ):
            with self.assertRaisesRegex(UpdateError, "after 3 attempts"):
                _fetch("https://api.github.com/repos/anomalyco/blood/releases/latest", api=True)
        self.assertEqual(opener.calls, 3)

    def test_rate_limit_error_is_clear_and_hides_token(self) -> None:
        error = HTTPError(
            "https://api.github.com/repos/anomalyco/blood/releases/latest",
            403, "rate limited", HTTPMessage(), None,
        )

        class RateLimitOpener:
            def open(self, request: object, timeout: int) -> None:
                raise error

        with (
            patch("scripts.updater.blood.build_opener", return_value=RateLimitOpener()),
            patch.dict("os.environ", {"GITHUB_TOKEN": "secret-token"}),
        ):
            with self.assertRaisesRegex(UpdateError, "rate limit") as raised:
                updater.fetch_release(None)
        self.assertNotIn("secret-token", str(raised.exception))

    def test_pagination_stops_on_short_page_and_skips_drafts_prereleases(self) -> None:
        page1 = [
            {
                "tag_name": "v0.0.27",
                "draft": True,
                "prerelease": False,
            },
            {
                "tag_name": "v0.0.26",
                "draft": False,
                "prerelease": True,
            },
            {
                "tag_name": "v0.0.25",
                "draft": False,
                "prerelease": False,
            },
        ]
        with patch("scripts.updater.blood.fetch_release_page", return_value=page1) as fetch:
            releases = list_releases()
        fetch.assert_called_once_with(1)
        self.assertEqual([item["tag_name"] for item in releases], ["v0.0.25"])

    def test_malformed_tag_in_discovery_fails(self) -> None:
        with patch(
            "scripts.updater.blood.fetch_release_page",
            return_value=[{"tag_name": "v1.2", "draft": False, "prerelease": False}],
        ):
            with self.assertRaises(UpdateError):
                list_releases()

    def test_pagination_walks_multiple_pages(self) -> None:
        first = [
            {"tag_name": f"v0.1.{index}", "draft": False, "prerelease": False}
            for index in range(100)
        ]
        second = [{"tag_name": "v0.0.1", "draft": False, "prerelease": False}]
        with patch(
            "scripts.updater.blood.fetch_release_page",
            side_effect=[first, second],
        ) as fetch:
            releases = list_releases()
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(len(releases), 101)


class CandidateVerificationTests(unittest.TestCase):
    def prepare(self, version="0.0.26", digests=None, **release_kwargs):
        digests = digests or NEW_DIGESTS
        record, checksums, _ = release_record(version, digests, **release_kwargs)
        read_asset, hash_asset = fake_fetchers(checksums, digests)
        return prepare_candidate(
            record,
            None,
            read_asset=read_asset,
            hash_asset=hash_asset,
            source_identity=lambda _: (NEW_REV, NEW_HASH),
        )

    def test_candidate_defaults_builder_capabilities_off(self) -> None:
        proposal = self.prepare()
        assert proposal.manifest is not None
        for platform in proposal.manifest["platforms"].values():
            self.assertFalse(platform["capabilities"]["packageBuilder"])
            self.assertFalse(platform["capabilities"]["offlineBuilds"])

    def test_candidate_can_enable_builder_after_verified_source(self) -> None:
        digests = NEW_DIGESTS
        record, checksums, _ = release_record("0.0.26", digests)
        read_asset, hash_asset = fake_fetchers(checksums, digests)
        proposal = prepare_candidate(
            record,
            None,
            read_asset=read_asset,
            hash_asset=hash_asset,
            source_identity=lambda _: (NEW_REV, NEW_HASH),
            enable_builder=True,
        )
        assert proposal.manifest is not None
        self.assertTrue(
            proposal.manifest["platforms"]["x86_64-linux"]["capabilities"]["packageBuilder"]
        )

    def test_draft_and_prerelease_are_rejected(self) -> None:
        for draft, prerelease in ((True, False), (False, True)):
            with self.subTest(draft=draft, prerelease=prerelease), self.assertRaises(UpdateError):
                self.prepare(draft=draft, prerelease=prerelease)

    def test_missing_platform_asset_is_allowed_but_ambiguous_is_rejected(self) -> None:
        proposal = self.prepare(omit_asset="aarch64-linux")
        assert proposal.manifest is not None
        self.assertEqual(list(proposal.manifest["platforms"]), ["x86_64-linux"])
        with self.assertRaisesRegex(UpdateError, "at most one"):
            self.prepare(duplicate_asset="blood-0.0.26-linux-arm64.tar.gz")
        record, checksums, _ = release_record("0.0.26", NEW_DIGESTS)
        record["assets"] = [a for a in record["assets"] if a["name"] != "SHA256SUMS.txt"]
        read_asset, hash_asset = fake_fetchers(checksums, NEW_DIGESTS)
        with self.assertRaisesRegex(UpdateError, "exactly one"):
            prepare_candidate(
                record, None, read_asset=read_asset, hash_asset=hash_asset,
                source_identity=lambda _: (NEW_REV, NEW_HASH),
            )

    def test_malformed_asset_and_unexpected_url_are_rejected(self) -> None:
        record, checksums, _ = release_record("0.0.26", NEW_DIGESTS)
        record["assets"][1]["name"] = None
        read_asset, hash_asset = fake_fetchers(checksums, NEW_DIGESTS)
        with self.assertRaisesRegex(UpdateError, "malformed asset"):
            prepare_candidate(record, None, read_asset=read_asset, hash_asset=hash_asset, source_identity=lambda _: (NEW_REV, NEW_HASH))
        record, checksums, _ = release_record("0.0.26", NEW_DIGESTS)
        record["assets"][1]["browser_download_url"] = "https://evil.example/blood.tar.gz"
        read_asset, hash_asset = fake_fetchers(checksums, NEW_DIGESTS)
        with self.assertRaisesRegex(UpdateError, "unexpected download URL"):
            prepare_candidate(record, None, read_asset=read_asset, hash_asset=hash_asset, source_identity=lambda _: (NEW_REV, NEW_HASH))

    def test_checksum_errors_extras_and_digest_disagreement_are_rejected(self) -> None:
        record, checksums, _ = release_record("0.0.26", NEW_DIGESTS, checksum_text=b"not-a-checksum\n")
        with self.assertRaisesRegex(UpdateError, "malformed"):
            prepare_candidate(record, None, read_asset=lambda _: b"not-a-checksum\n", hash_asset=lambda _: "", source_identity=lambda _: (NEW_REV, NEW_HASH))
        with self.assertRaisesRegex(UpdateError, "has no entry"):
            self.prepare(omit_checksum="aarch64-linux")
        line = f"{NEW_DIGESTS['x86_64-linux']}  blood-0.0.26-linux-x86_64.tar.gz\n"
        sums = (line + line + f"{NEW_DIGESTS['aarch64-linux']}  blood-0.0.26-linux-arm64.tar.gz\n").encode()
        record, _, _ = release_record("0.0.26", NEW_DIGESTS, checksum_text=sums)
        with self.assertRaisesRegex(UpdateError, "duplicate checksum"):
            prepare_candidate(record, None, read_asset=lambda _: sums, hash_asset=lambda _: "", source_identity=lambda _: (NEW_REV, NEW_HASH))
        name = "blood-0.0.26-linux-arm64.tar.gz"
        record, checksums, _ = release_record("0.0.26", NEW_DIGESTS, api_override={name: "f" * 64})
        read_asset, hash_asset = fake_fetchers(checksums, NEW_DIGESTS)
        with self.assertRaisesRegex(UpdateError, "API digest disagrees"):
            prepare_candidate(record, None, read_asset=read_asset, hash_asset=hash_asset, source_identity=lambda _: (NEW_REV, NEW_HASH))
        record, checksums, _ = release_record("0.0.26", NEW_DIGESTS)
        record["assets"][0]["digest"] = "sha256:" + "f" * 64
        with self.assertRaisesRegex(UpdateError, "SHA256SUMS.txt does not match"):
            prepare_candidate(record, None, read_asset=lambda _: checksums, hash_asset=lambda _: "", source_identity=lambda _: (NEW_REV, NEW_HASH))

    def test_archive_hash_mismatch_is_rejected(self) -> None:
        record, checksums, _ = release_record("0.0.26", NEW_DIGESTS)
        read_asset, _ = fake_fetchers(checksums, NEW_DIGESTS)
        with self.assertRaisesRegex(UpdateError, "downloaded archive SHA-256"):
            prepare_candidate(record, None, read_asset=read_asset, hash_asset=lambda _: "f" * 64, source_identity=lambda _: (NEW_REV, NEW_HASH))

    def test_hex_to_sri_uses_raw_digest_bytes(self) -> None:
        digest = "00" * 32
        expected = "sha256-" + base64.b64encode(bytes.fromhex(digest)).decode("ascii")
        self.assertEqual(hex_to_sri(digest), expected)

    def test_existing_identical_release_is_noop_and_conflict_fails(self) -> None:
        record, checksums, _ = release_record("0.0.25", OLD_DIGESTS)
        read_asset, _ = fake_fetchers(checksums, OLD_DIGESTS)
        existing = manifest("0.0.25")
        proposal = prepare_candidate(
            record,
            existing,
            read_asset=read_asset,
            hash_asset=lambda _: self.fail("same release must not re-download with API digests"),
            source_identity=lambda _: (OLD_REV, OLD_HASH),
        )
        self.assertEqual(proposal.status, "no-update")
        with self.assertRaisesRegex(UpdateError, "same-tag integrity anomaly"):
            prepare_candidate(
                record, existing, read_asset=read_asset,
                hash_asset=lambda _: OLD_DIGESTS["x86_64-linux"],
                source_identity=lambda _: (NEW_REV, NEW_HASH),
            )
        changed = dict(OLD_DIGESTS)
        changed["x86_64-linux"] = "a" * 64
        record, checksums, _ = release_record("0.0.25", changed)
        read_asset, hash_asset = fake_fetchers(checksums, changed)
        with self.assertRaisesRegex(UpdateError, "same-tag integrity anomaly"):
            prepare_candidate(record, existing, read_asset=read_asset, hash_asset=hash_asset, source_identity=lambda _: (OLD_REV, OLD_HASH))


class RegistryUpdateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.versions = write_registry(self.root, [manifest("0.0.25")])

    def source_identity(self, tag: str) -> tuple[str, str]:
        if tag == "v0.0.25":
            return OLD_REV, OLD_HASH
        return NEW_REV, NEW_HASH

    def run_update(
        self,
        mode: str,
        tag: str | None = None,
        *,
        releases: list[dict[str, Any]] | None = None,
        digests: dict[str, str] | None = None,
        backfill: bool = False,
        enable_builder: bool = False,
        hash_override: Any = None,
    ) -> dict[str, Any]:
        digests = digests or NEW_DIGESTS
        records: dict[str, tuple[dict[str, Any], bytes]] = {}
        if releases is None:
            record, checksums, _ = release_record("0.0.26", digests)
            release_list = [record]
        else:
            release_list = releases
            for item in releases:
                tag_name = item["tag_name"]
                if isinstance(tag_name, str):
                    version = tag_name[1:]
                    _, checksums, _ = release_record(version, digests)
                    records[version] = (item, checksums)
        if tag is not None and not release_list:
            record, checksums, _ = release_record(tag[1:], digests)
            release_list = [record]
        if releases is None:
            records["0.0.26"] = (release_list[0], release_record("0.0.26", digests)[1])

        def lister() -> list[dict[str, Any]]:
            return release_list

        def fetcher(selected_tag: str) -> dict[str, Any]:
            return release_record(selected_tag[1:], digests)[0]

        def read_asset(url: str) -> bytes:
            for version, (_, checksums) in records.items():
                if f"/v{version}/" in url:
                    return checksums
            return release_record("0.0.26", digests)[1]

        read_asset_local, hash_asset_local = fake_fetchers(
            release_record("0.0.26", digests)[1], digests
        )
        if hash_override is not None:
            hash_asset_local = hash_override
        return run_registry_update(
            mode,
            self.versions,
            tag,
            backfill=backfill,
            enable_builder=enable_builder,
            release_fetcher=fetcher,
            releases_lister=lister,
            read_asset=read_asset,
            hash_asset=hash_asset_local,
            source_identity=self.source_identity,
        )

    def test_apply_adds_release_deterministically_and_preserves_old_file(self) -> None:
        before = (self.versions / "0.0.25.json").read_bytes()
        result = self.run_update("apply")
        self.assertEqual(result["status"], "updated")
        self.assertEqual(result["new_version"], "0.0.26")
        self.assertEqual((self.versions / "0.0.25.json").read_bytes(), before)
        added = (self.versions / "0.0.26.json").read_text(encoding="utf-8")
        registry = load_registry(self.versions)
        self.assertEqual(canonical_json(registry["releases"]["0.0.26"]), added)
        self.assertEqual(registry["latest"], "0.0.26")
        changed = result["changed_files"]
        self.assertEqual(len(changed), 1)
        self.assertTrue(changed[0].endswith("versions/0.0.26.json"))

    def test_second_identical_apply_is_noop(self) -> None:
        self.run_update("apply")
        result = self.run_update("apply")
        self.assertEqual(result["status"], "no-update")
        self.assertEqual(result["changed_files"], [])

    def test_dry_run_and_check_do_not_write(self) -> None:
        dry = self.run_update("dry-run")
        self.assertEqual(dry["status"], "update-available")
        self.assertFalse((self.versions / "0.0.26.json").exists())
        check = self.run_update("check")
        self.assertEqual(check["status"], "check")
        self.assertEqual(check["eligible"], ["0.0.26"])
        self.assertFalse((self.versions / "0.0.26.json").exists())

    def test_conflicting_retained_manifest_fails_without_writing(self) -> None:
        (self.versions / "0.0.26.json").write_text(
            canonical_json(manifest("0.0.26", OLD_DIGESTS, rev=NEW_REV, source_hash=NEW_HASH, builder=False)),
            encoding="utf-8",
        )
        before = (self.versions / "0.0.26.json").read_bytes()
        with self.assertRaisesRegex(UpdateError, "same-tag integrity anomaly"):
            self.run_update("apply")
        self.assertEqual((self.versions / "0.0.26.json").read_bytes(), before)
        self.assertFalse((self.versions / "0.0.27.json").exists())

    def test_failed_archive_verification_leaves_no_candidate(self) -> None:
        def fail_arm(url: str) -> str:
            if url.endswith("linux-arm64.tar.gz"):
                raise UpdateError("fixture archive failure")
            return NEW_DIGESTS["x86_64-linux"]

        with self.assertRaisesRegex(UpdateError, "fixture archive failure"):
            self.run_update("apply", hash_override=fail_arm)
        self.assertFalse((self.versions / "0.0.26.json").exists())

    def test_failed_atomic_write_rolls_back_all_files(self) -> None:
        (self.versions / "0.0.25.json").unlink()
        (self.versions / "0.0.28.json").write_text(
            canonical_json(manifest("0.0.28", NEW_DIGESTS, rev=NEW_REV, source_hash=NEW_HASH)),
            encoding="utf-8",
        )
        releases = []
        checksums: dict[str, bytes] = {}
        for version in ("0.0.24", "0.0.27"):
            record, sums, _ = release_record(version, NEW_DIGESTS)
            releases.append(record)
            checksums[version] = sums
        real_write = updater._atomic_write
        calls = 0

        def flaky(path: Path, text: str) -> None:
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("disk full")
            real_write(path, text)

        with patch("scripts.updater.blood._atomic_write", side_effect=flaky):
            with self.assertRaises(OSError):
                run_registry_update(
                    "apply", self.versions, None, backfill=True,
                    release_fetcher=lambda tag: release_record(tag[1:], NEW_DIGESTS)[0],
                    releases_lister=lambda: releases,
                    read_asset=lambda url: checksums[next(v for v in checksums if f"/v{v}/" in url)],
                    hash_asset=fake_fetchers(b"", NEW_DIGESTS)[1],
                    source_identity=lambda _: (NEW_REV, NEW_HASH),
                )
        self.assertFalse((self.versions / "0.0.24.json").exists())
        self.assertFalse((self.versions / "0.0.27.json").exists())

    def test_backfill_plan_is_read_only_and_apply_preserves_latest(self) -> None:
        self.versions.joinpath("0.0.25.json").unlink()
        (self.versions / "0.0.26.json").write_text(
            canonical_json(manifest("0.0.26", NEW_DIGESTS, rev=NEW_REV, source_hash=NEW_HASH)),
            encoding="utf-8",
        )
        releases = []
        records: dict[str, tuple[dict[str, Any], bytes]] = {}
        for version in ("0.0.24", "0.0.25", "0.0.26", "0.0.27"):
            record, sums, _ = release_record(version, NEW_DIGESTS)
            releases.append(record)
            records[version] = (record, sums)
        plan = self.run_update("check", releases=releases, backfill=True)
        self.assertEqual(plan["status"], "backfill-plan")
        self.assertEqual(plan["backfill_plan"], ["0.0.24", "0.0.25"])
        self.assertFalse((self.versions / "0.0.24.json").exists())
        applied = self.run_update("apply", releases=releases, backfill=True)
        self.assertEqual(applied["status"], "updated")
        self.assertEqual(applied["releases"], ["0.0.24", "0.0.25"])
        registry = load_registry(self.versions)
        self.assertEqual(registry["latest"], "0.0.26")
        self.assertEqual(registry["ordered"], ["0.0.24", "0.0.25", "0.0.26"])

    def test_latest_apply_imports_only_newest_missing_release(self) -> None:
        releases = []
        records: dict[str, tuple[dict[str, Any], bytes]] = {}
        for version in ("0.0.26", "0.0.27", "0.0.28"):
            record, sums, _ = release_record(version, NEW_DIGESTS)
            releases.append(record)
            records[version] = (record, sums)
        source_map = {f"v{version}": (NEW_REV, NEW_HASH) for version in records}
        source_map["v0.0.25"] = (OLD_REV, OLD_HASH)

        def read_asset(url: str) -> bytes:
            version = next(v for v in records if f"/v{v}/" in url)
            return records[version][1]

        result = run_registry_update(
            "apply", self.versions, None,
            releases_lister=lambda: releases,
            release_fetcher=lambda tag: records[tag[1:]][0],
            read_asset=read_asset,
            hash_asset=fake_fetchers(b"", NEW_DIGESTS)[1],
            source_identity=lambda tag: source_map[tag],
        )
        self.assertEqual(result["new_version"], "0.0.28")
        self.assertFalse((self.versions / "0.0.27.json").exists())
        self.assertEqual(load_registry(self.versions)["latest"], "0.0.28")

    def test_older_tag_can_be_imported_without_downgrade(self) -> None:
        record, checksums, _ = release_record("0.0.24", OLD_DIGESTS)
        result = self.run_update(
            "apply", "v0.0.24", releases=[record], digests=OLD_DIGESTS
        )
        self.assertEqual(result["status"], "updated")
        self.assertEqual(load_registry(self.versions)["latest"], "0.0.25")


    def test_pre_0_0_24_linux_release_is_refused(self) -> None:
        with self.assertRaisesRegex(UpdateError, "before 0.0.24"):
            self.run_update("apply", "v0.0.23", releases=[], digests=OLD_DIGESTS)

    def test_backfill_excludes_pre_0_0_24_releases(self) -> None:
        self.versions.joinpath("0.0.25.json").unlink()
        (self.versions / "0.0.26.json").write_text(
            canonical_json(manifest("0.0.26", NEW_DIGESTS, rev=NEW_REV, source_hash=NEW_HASH)),
            encoding="utf-8",
        )
        releases = [release_record(version, NEW_DIGESTS)[0] for version in ("0.0.23", "0.0.24")]
        plan = self.run_update("check", releases=releases, backfill=True)
        self.assertEqual(plan["backfill_plan"], ["0.0.24"])

    def test_verify_all_offline_and_remote(self) -> None:
        offline = verify_all_registry(self.versions)
        self.assertEqual(offline["status"], "ok")
        self.assertEqual(offline["verified"], ["0.0.25"])
        record, checksums, _ = release_record("0.0.25", OLD_DIGESTS)
        read_asset, _ = fake_fetchers(checksums, OLD_DIGESTS)
        remote = verify_all_registry(
            self.versions, remote=True,
            release_fetcher=lambda tag: record,
            read_asset=read_asset,
            hash_asset=lambda _: self.fail("API digest avoids re-download"),
            source_identity=lambda _: (OLD_REV, OLD_HASH),
        )
        self.assertEqual(remote["verified"], ["0.0.25"])


if __name__ == "__main__":
    unittest.main()
