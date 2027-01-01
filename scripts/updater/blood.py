"""Verified, additive Blood release registry updates."""

from __future__ import annotations

import argparse
import base64
import difflib
import fcntl
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from scripts.blood_registry import (
    COMMIT_RE,
    SRI_RE,
    SUPPORTED_CACHE_SCHEMAS,
    SUPPORTED_GIT_DOMAIN,
    SUPPORTED_LOCK_SCHEMAS,
    SUPPORTED_TAG_DOMAIN,
    SUPPORTED_WORKSPACE_DOMAIN,
    SYSTEM_ASSETS,
    RegistryError,
    canonical_json,
    expected_asset_url,
    load_registry,
    strict_json_loads,
    validate_manifest,
    version_tuple as _version_tuple,
)
from scripts.updater.hash import hex_to_sri

API_RELEASES = "https://api.github.com/repos/anomalyco/blood/releases"
API_GIT = "https://api.github.com/repos/anomalyco/blood/git"
RELEASES = "https://github.com/anomalyco/blood/releases"
VERSION_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+", re.ASCII)
HEX_RE = re.compile(r"[0-9a-fA-F]{64}", re.ASCII)
NIX32_RE = re.compile(r"[0-9abcdfghijklmnpqrsvwxyz]{52}", re.ASCII)
CHECKSUM_RE = re.compile(
    r"([0-9a-fA-F]{64})[ \t]+[* ]?([A-Za-z0-9][A-Za-z0-9._+-]*)", re.ASCII
)
ASSET_HOSTS = {"github.com", "release-assets.githubusercontent.com"}
SOURCE_HOSTS = {"github.com", "codeload.github.com"}
API_HOSTS = {"api.github.com"}
REQUEST_TIMEOUT = 30
MAX_CHECKSUM_BYTES = 1_000_000
MAX_ARCHIVE_BYTES = 2 * 1024 * 1024 * 1024
MAX_SOURCE_ARCHIVE_BYTES = 256 * 1024 * 1024
MAX_PAGES = 100
MIN_LINUX_VERSION = (0, 0, 24)
SOURCE_FILES = (
    "compiler/ir/version.blood",
    "compiler/drive_core/workspace/lock.blood",
    "compiler/drive_core/workspace/pkg_mount.blood",
    "compiler/drive_core/workspace/ws_sibling.blood",
)


class UpdateError(Exception):
    """Raised when release metadata, verification, or atomic publication fails."""


@dataclass(frozen=True)
class AssetDigest:
    system: str
    asset: str
    sha256: str
    sri: str
    api_digest: str | None


@dataclass(frozen=True)
class Proposal:
    status: str
    old_version: str | None
    new_version: str
    release_url: str
    assets: tuple[AssetDigest, ...]
    source_rev: str
    source_hash: str
    manifest: dict[str, Any] | None


def version_tuple(version: str) -> tuple[int, int, int]:
    try:
        return _version_tuple(version)
    except RegistryError as error:
        raise UpdateError(str(error)) from error


def release_version(tag: str) -> str:
    if not isinstance(tag, str) or not tag.startswith("v"):
        raise UpdateError(f"invalid Blood release tag {tag!r}; expected vX.Y.Z")
    version = tag[1:]
    if VERSION_RE.fullmatch(version) is None or version_tuple(version) == ():
        raise UpdateError(f"invalid Blood release tag {tag!r}; expected vX.Y.Z")
    if ".".join(str(part) for part in version_tuple(version)) != version:
        raise UpdateError(f"invalid Blood release tag {tag!r}; leading zeros are forbidden")
    return version


def valid_sri(value: str) -> bool:
    if not isinstance(value, str) or SRI_RE.fullmatch(value) is None:
        return False
    try:
        return len(base64.b64decode(value.removeprefix("sha256-"), validate=True)) == 32
    except ValueError:
        return False


def _allowed_url(url: str, allowed_hosts: set[str]) -> bool:
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and parsed.hostname in allowed_hosts
        and port in (None, 443)
        and parsed.username is None
        and parsed.password is None
    )


class SafeRedirectHandler(HTTPRedirectHandler):
    def __init__(self, allowed_hosts: set[str]) -> None:
        super().__init__()
        self.allowed_hosts = allowed_hosts

    def redirect_request(
        self,
        req: Any,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Any:
        if not _allowed_url(newurl, self.allowed_hosts):
            raise URLError("refusing redirect to an unexpected host")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch(
    url: str,
    *,
    api: bool,
    allowed_hosts: set[str] | None = None,
    hash_only: bool = False,
    max_bytes: int | None = None,
    timeout: int = REQUEST_TIMEOUT,
) -> bytes | str:
    allowed_hosts = (
        (API_HOSTS if api else ASSET_HOSTS) if allowed_hosts is None else allowed_hosts
    )
    if not _allowed_url(url, allowed_hosts):
        raise UpdateError(f"refusing unexpected {'API' if api else 'asset'} URL")
    headers = {"User-Agent": "bloodwerk-nix-updater"}
    if api:
        headers["Accept"] = "application/vnd.github+json"
        headers["X-GitHub-Api-Version"] = "2022-11-28"
        token = os.environ.get("GITHUB_TOKEN")
        if token:
            headers["Authorization"] = f"Bearer {token}"
    request = Request(url, headers=headers)
    opener = build_opener(SafeRedirectHandler(allowed_hosts))
    last_error = "request failed"
    for attempt in range(3):
        try:
            with opener.open(request, timeout=timeout) as response:
                final_url = response.geturl()
                if not _allowed_url(final_url, allowed_hosts):
                    raise UpdateError("refusing response from an unexpected host")
                digest = hashlib.sha256()
                chunks: list[bytes] = []
                total = 0
                while chunk := response.read(1024 * 1024):
                    total += len(chunk)
                    if max_bytes is not None and total > max_bytes:
                        raise UpdateError("download exceeded its size limit")
                    if total > MAX_ARCHIVE_BYTES:
                        raise UpdateError("download exceeded the 2 GiB archive limit")
                    digest.update(chunk)
                    if not hash_only:
                        chunks.append(chunk)
                if hash_only:
                    return digest.hexdigest()
                return b"".join(chunks)
        except HTTPError as error:
            if api and error.code in (403, 429):
                raise UpdateError(
                    "GitHub API rate limit or permission failure "
                    f"(HTTP {error.code}); set GITHUB_TOKEN for API access"
                ) from error
            if error.code == 429 or 500 <= error.code < 600:
                last_error = f"HTTP {error.code}"
            else:
                raise UpdateError(f"HTTP {error.code} while fetching release data") from error
        except (URLError, TimeoutError, OSError) as error:
            last_error = str(error)
        if attempt < 2:
            time.sleep(attempt + 1)
    raise UpdateError(f"request failed after 3 attempts: {last_error}")


def _fetch_json_value(url: str) -> Any:
    raw = _fetch(url, api=True, max_bytes=MAX_CHECKSUM_BYTES)
    if not isinstance(raw, bytes):
        raise UpdateError("internal error: API response was not bytes")
    try:
        return json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise UpdateError("GitHub API returned invalid JSON") from error


def fetch_json(url: str) -> dict[str, Any]:
    data = _fetch_json_value(url)
    if not isinstance(data, dict):
        raise UpdateError("GitHub API returned an unexpected response")
    return data


def fetch_release_page(page: int) -> list[dict[str, Any]]:
    url = f"{API_RELEASES}?per_page=100&page={page}"
    data = _fetch_json_value(url)
    if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
        raise UpdateError("GitHub API returned an unexpected release page")
    return data


def list_releases() -> list[dict[str, Any]]:
    """Walk paginated release metadata and return stable, well-tagged records."""
    releases: list[dict[str, Any]] = []
    seen: set[str] = set()
    for page in range(1, MAX_PAGES + 1):
        batch = fetch_release_page(page)
        for release in batch:
            tag = release.get("tag_name")
            if not isinstance(tag, str):
                raise UpdateError("release has no valid tag_name")
            version = release_version(tag)
            if version in seen:
                raise UpdateError(f"duplicate release returned by API: {tag}")
            seen.add(version)
            if release.get("draft") is not False or release.get("prerelease") is not False:
                if not isinstance(release.get("draft"), bool) or not isinstance(
                    release.get("prerelease"), bool
                ):
                    raise UpdateError(f"release {tag} has invalid draft or prerelease metadata")
                continue
            releases.append(release)
        if len(batch) < 100:
            return releases
    raise UpdateError(f"release API pagination exceeded {MAX_PAGES} pages")


def fetch_release(tag: str | None) -> dict[str, Any]:
    if tag is None:
        url = f"{API_RELEASES}/latest"
    else:
        release_version(tag)
        url = f"{API_RELEASES}/tags/{tag}"
    return fetch_json(url)


def _source_archive_files(archive: bytes) -> dict[str, str]:
    wanted = set(SOURCE_FILES)
    found: dict[str, str] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as source:
            total = 0
            for member in source.getmembers():
                if member.name.startswith("/") or ".." in member.name.split("/"):
                    raise UpdateError("Blood source archive contains an unsafe path")
                if not (member.isfile() or member.isdir()):
                    raise UpdateError("Blood source archive contains a non-regular entry")
                total += member.size
                if total > MAX_SOURCE_ARCHIVE_BYTES:
                    raise UpdateError("Blood source archive expands beyond its size limit")
                parts = member.name.split("/", 1)
                if len(parts) != 2 or parts[1] not in wanted or not member.isfile():
                    continue
                relative = parts[1]
                if relative in found:
                    raise UpdateError(f"Blood source archive has duplicate {relative}")
                if member.size > 1_000_000:
                    raise UpdateError(f"Blood source archive has invalid {relative}")
                stream = source.extractfile(member)
                if stream is None:
                    raise UpdateError(f"Blood source archive is missing {relative}")
                with stream:
                    raw = stream.read(member.size + 1)
                if len(raw) != member.size:
                    raise UpdateError(f"Blood source archive has truncated {relative}")
                found[relative] = raw.decode("utf-8")
    except (OSError, EOFError, tarfile.TarError, UnicodeDecodeError) as error:
        raise UpdateError(f"could not read Blood source archive: {error}") from error
    missing = wanted - found.keys()
    if missing:
        raise UpdateError(f"Blood source archive is missing {', '.join(sorted(missing))}")
    return found


def validate_compiler_source(archive: bytes, version: str) -> dict[str, Any]:
    """Validate release source and return the builder protocol it proves."""
    files = _source_archive_files(archive)
    version_source = files["compiler/ir/version.blood"]
    values: list[int] = []
    for component in ("MAJOR", "MINOR", "PATCH"):
        match = re.search(
            rf"(?m)^pub const BLOOD_VERSION_{component}: u16 = ([0-9]+)u16$",
            version_source,
        )
        if match is None:
            raise UpdateError(f"Blood source has no numeric BLOOD_VERSION_{component}")
        values.append(int(match.group(1)))
    source_version = ".".join(str(value) for value in values)
    if source_version != version:
        raise UpdateError(
            f"Blood release tag v{version} contains compiler source version {source_version}"
        )
    lock_source = files["compiler/drive_core/workspace/lock.blood"]
    schema = re.search(r"(?m)^const LOCK_SCHEMA_VERSION: u64 = ([0-9]+)$", lock_source)
    if schema is None or int(schema.group(1)) not in SUPPORTED_LOCK_SCHEMAS:
        actual = schema.group(1) if schema is not None else "missing"
        raise UpdateError(
            f"Blood package.lock schema {actual} is unsupported; expected schema 1"
        )
    locked_dep = re.search(r"(?ms)^pub struct LockedDep \{(.*?)^\}", lock_source)
    if locked_dep is None:
        raise UpdateError("Blood source has no LockedDep definition")
    required_fields = {
        "name", "url", "rev", "commit", "hash", "path",
        "deps", "caps", "allow_ffi", "allow_callbacks",
    }
    present_fields = set(re.findall(r"(?m)^\s+([a-z_]+):", locked_dep.group(1)))
    missing_fields = required_fields - present_fields
    if missing_fields:
        raise UpdateError(
            f"Blood LockedDep fields are incompatible: missing {', '.join(sorted(missing_fields))}"
        )
    mounts = files["compiler/drive_core/workspace/pkg_mount.blood"]
    git_receipt = re.search(r"(?ms)^fn pkg_git_receipt\([^\n]*\) \{(.*?)^\}", mounts)
    if git_receipt is None or any(
        marker not in git_receipt.group(1)
        for marker in (
            "d.url.clone()", "d.rev.clone()", "d.path.clone()", "d.hash.clone()",
            f'"{SUPPORTED_GIT_DOMAIN}"',
        )
    ):
        raise UpdateError("Blood Git package-cache receipt format is incompatible")
    tag_receipt = re.search(
        r"(?ms)^pub fn pkg_official_tag_receipt\([^\n]*\) .*?\{(.*?)^\}", mounts
    )
    if tag_receipt is None or any(
        marker not in tag_receipt.group(1)
        for marker in (
            "pkg_fetch_url(url)", "tag_ref.clone()", "commit.clone()",
            f'"{SUPPORTED_TAG_DOMAIN}"',
        )
    ):
        raise UpdateError("Blood package tag receipt format is incompatible")
    workspace_receipt = re.search(
        r"(?ms)^priv fn pkg_ws_member_receipt\([^\n]*\) .*?\{(.*?)^\}",
        files["compiler/drive_core/workspace/ws_sibling.blood"],
    )
    if workspace_receipt is None or any(
        marker not in workspace_receipt.group(1)
        for marker in (
            "pkg_fetch_url(url)", "commit.clone()", "dep_name.clone()",
            f'"{SUPPORTED_WORKSPACE_DOMAIN}"',
        )
    ):
        raise UpdateError("Blood workspace package-cache receipt format is incompatible")
    return {
        "packageBuilder": True,
        "offlineBuilds": True,
        "lockSchemas": list(SUPPORTED_LOCK_SCHEMAS),
        "cacheSchemas": list(SUPPORTED_CACHE_SCHEMAS),
        "gitReceiptDomain": SUPPORTED_GIT_DOMAIN,
        "tagReceiptDomain": SUPPORTED_TAG_DOMAIN,
        "workspaceReceiptDomain": SUPPORTED_WORKSPACE_DOMAIN,
    }


def nix_unpack_hash(archive: bytes) -> str:
    if shutil.which("nix-prefetch-url") is None or shutil.which("nix") is None:
        raise UpdateError("Nix is required to calculate the Blood source hash")
    with tempfile.TemporaryDirectory(prefix="blood-source-hash-") as temporary:
        path = Path(temporary) / "blood-source.tar.gz"
        path.write_bytes(archive)
        try:
            prefetched = subprocess.run(
                ["nix-prefetch-url", "--unpack", "--type", "sha256", path.as_uri()],
                check=False, capture_output=True, text=True, timeout=300,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise UpdateError(f"could not prefetch Blood source archive: {error}") from error
        if prefetched.returncode != 0:
            raise UpdateError(
                f"could not prefetch Blood source archive: {prefetched.stderr.strip()}"
            )
        nix32 = prefetched.stdout.strip().splitlines()[-1] if prefetched.stdout.strip() else ""
        if NIX32_RE.fullmatch(nix32) is None:
            raise UpdateError("nix-prefetch-url returned an invalid source hash")
        try:
            converted = subprocess.run(
                ["nix", "hash", "convert", "--hash-algo", "sha256", "--from", "nix32", "--to", "sri", nix32],
                check=False, capture_output=True, text=True, timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise UpdateError(f"could not convert Blood source hash: {error}") from error
        result = converted.stdout.strip()
        if converted.returncode != 0 or not valid_sri(result):
            raise UpdateError("nix hash convert returned an invalid source hash")
        return result


def resolve_tag_commit(tag: str) -> str:
    """Resolve a lightweight or annotated tag through the Git data API."""
    ref = fetch_json(f"{API_GIT}/ref/tags/{tag}")
    target = ref.get("object")
    if not isinstance(target, dict):
        raise UpdateError("GitHub tag reference has no object")
    for _ in range(5):
        if not isinstance(target, dict):
            raise UpdateError("GitHub annotated tag has no target object")
        sha = target.get("sha")
        kind = target.get("type")
        if not isinstance(sha, str):
            raise UpdateError("GitHub tag target has no commit identity")
        if COMMIT_RE.fullmatch(sha) is not None and kind == "commit":
            return sha
        if kind != "tag":
            raise UpdateError("GitHub tag does not resolve to a commit")
        annotated = fetch_json(f"{API_GIT}/tags/{sha}")
        target = annotated.get("object")
    raise UpdateError("GitHub annotated tag nesting is too deep")


def fetch_source_identity(tag: str) -> tuple[str, str]:
    source_rev = resolve_tag_commit(tag)
    archive_url = f"https://github.com/anomalyco/blood/archive/{source_rev}.tar.gz"
    archive = _fetch(
        archive_url, api=False, allowed_hosts=SOURCE_HOSTS,
        max_bytes=MAX_SOURCE_ARCHIVE_BYTES,
    )
    if not isinstance(archive, bytes):
        raise UpdateError("Blood source archive fetch did not return bytes")
    validate_compiler_source(archive, release_version(tag))
    return source_rev, nix_unpack_hash(archive)


def _api_digest(asset: dict[str, Any], name: str) -> str | None:
    value = asset.get("digest")
    if value is None:
        return None
    if not isinstance(value, str) or not value.startswith("sha256:"):
        raise UpdateError(f"malformed GitHub API digest for {name}")
    digest = value.removeprefix("sha256:")
    if HEX_RE.fullmatch(digest) is None:
        raise UpdateError(f"malformed GitHub API digest for {name}")
    return digest.lower()


def _release_assets(release: dict[str, Any], tag: str) -> dict[str, dict[str, Any]]:
    if release.get("draft") is not False or release.get("prerelease") is not False:
        raise UpdateError(f"release {tag} is a draft, prerelease, or has invalid metadata")
    if release.get("tag_name") != tag:
        raise UpdateError(
            f"GitHub returned a different tag than requested: {release.get('tag_name')!r}"
        )
    if release.get("html_url") != f"{RELEASES}/tag/{tag}":
        raise UpdateError("release URL does not match the fixed upstream repository")
    raw_assets = release.get("assets")
    if not isinstance(raw_assets, list):
        raise UpdateError(f"release {tag} has no valid assets list")
    version = release_version(tag)
    expected_names = [f"blood-{version}-{suffix}.tar.gz" for suffix in SYSTEM_ASSETS.values()]
    required_names = {"SHA256SUMS.txt", *expected_names}
    selected: dict[str, dict[str, Any]] = {}
    counts = dict.fromkeys(required_names, 0)
    for asset in raw_assets:
        if not isinstance(asset, dict) or not isinstance(asset.get("name"), str):
            raise UpdateError("release contains a malformed asset record")
        name = asset["name"]
        if name not in required_names:
            continue
        counts[name] += 1
        selected[name] = asset
    if counts["SHA256SUMS.txt"] != 1:
        raise UpdateError(
            f"expected exactly one release asset named SHA256SUMS.txt, found {counts['SHA256SUMS.txt']}"
        )
    for name in expected_names:
        if counts[name] > 1:
            raise UpdateError(f"expected at most one release asset named {name}, found {counts[name]}")
        if counts[name] == 1:
            asset = selected[name]
            if asset.get("browser_download_url") != f"{RELEASES}/download/{tag}/{name}":
                raise UpdateError(f"unexpected download URL for release asset {name}")
            _api_digest(asset, name)
    if not any(counts[name] == 1 for name in expected_names):
        raise UpdateError(f"release {tag} has no recognized Linux archive asset")
    return selected


def _parse_checksums(text: str) -> dict[str, str]:
    checksums: dict[str, str] = {}
    for line_number, line in enumerate(text.splitlines(), start=1):
        match = CHECKSUM_RE.fullmatch(line)
        if match is None:
            raise UpdateError(f"malformed SHA256SUMS.txt line {line_number}")
        digest, name = match.groups()
        if name in checksums:
            raise UpdateError(f"duplicate checksum entry for {name}")
        checksums[name] = digest.lower()
    if not checksums:
        raise UpdateError("SHA256SUMS.txt is empty")
    return checksums


def prepare_candidate(
    release: dict[str, Any],
    existing: dict[str, Any] | None,
    *,
    read_asset: Any,
    hash_asset: Any,
    source_identity: Any,
    enable_builder: bool = False,
) -> Proposal:
    """Verify one release against all available evidence and build its manifest."""
    tag = release.get("tag_name")
    if not isinstance(tag, str):
        raise UpdateError("release has no valid tag_name")
    version = release_version(tag)
    release_url = f"{RELEASES}/tag/{tag}"
    assets = _release_assets(release, tag)
    sums_asset = assets["SHA256SUMS.txt"]
    sums_url = str(sums_asset["browser_download_url"])
    sums_raw = read_asset(sums_url)
    if not isinstance(sums_raw, bytes):
        raise UpdateError("checksum asset fetch did not return bytes")
    sums_api_digest = _api_digest(sums_asset, "SHA256SUMS.txt")
    if sums_api_digest is not None and hashlib.sha256(sums_raw).hexdigest() != sums_api_digest:
        raise UpdateError("SHA256SUMS.txt does not match its GitHub API digest")
    try:
        checksums = _parse_checksums(sums_raw.decode("utf-8"))
    except UnicodeDecodeError as error:
        raise UpdateError("SHA256SUMS.txt is not UTF-8") from error

    digests: list[AssetDigest] = []
    platforms: dict[str, Any] = {}
    existing_platforms = existing.get("platforms", {}) if isinstance(existing, dict) else {}
    for system, suffix in SYSTEM_ASSETS.items():
        if system not in ("x86_64-linux", "aarch64-linux"):
            continue
        name = f"blood-{version}-{suffix}.tar.gz"
        if name not in assets:
            if system in existing_platforms:
                raise UpdateError(f"retained release {version} lost asset {name}")
            continue
        if name not in checksums:
            raise UpdateError(f"SHA256SUMS.txt has no entry for {name}")
        checksum = checksums[name]
        asset = assets[name]
        api_digest = _api_digest(asset, name)
        if api_digest is not None and checksum != api_digest:
            raise UpdateError(f"GitHub API digest disagrees with SHA256SUMS.txt for {name}")
        expected_sri = hex_to_sri(checksum)
        expected_platform = expected_asset_url(version, system)
        old_platform = existing_platforms.get(system)
        if existing is not None and old_platform is not None:
            if old_platform.get("url") != expected_platform or old_platform.get("hash") != expected_sri:
                raise UpdateError(
                    f"same-tag integrity anomaly for {name}: published asset differs from retained manifest"
                )
            if api_digest is None:
                actual = hash_asset(asset["browser_download_url"])
                if not isinstance(actual, str) or actual.lower() != checksum:
                    raise UpdateError(
                        f"same-tag integrity anomaly for {name}: downloaded archive digest changed"
                    )
        else:
            actual = hash_asset(asset["browser_download_url"])
            if not isinstance(actual, str) or HEX_RE.fullmatch(actual) is None:
                raise UpdateError(f"could not calculate raw archive SHA-256 for {name}")
            if actual.lower() != checksum:
                raise UpdateError(
                    f"downloaded archive SHA-256 disagrees with SHA256SUMS.txt for {name}"
                )
        platforms[system] = {
            "url": expected_platform,
            "hash": expected_sri,
        }
        digests.append(AssetDigest(system, name, checksum, expected_sri, api_digest))

    source_result = source_identity(tag)
    if (
        not isinstance(source_result, tuple)
        or len(source_result) != 2
        or not isinstance(source_result[0], str)
        or not isinstance(source_result[1], str)
        or COMMIT_RE.fullmatch(source_result[0]) is None
        or not valid_sri(source_result[1])
    ):
        raise UpdateError("Blood source identity fetch returned invalid metadata")
    source_rev, source_hash = source_result
    if existing is not None and (
        existing.get("source", {}).get("rev") != source_rev
        or existing.get("source", {}).get("hash") != source_hash
    ):
        raise UpdateError("same-tag integrity anomaly for Blood source identity")

    compatibility = {
        "packageBuilder": False,
        "offlineBuilds": False,
        "lockSchemas": [],
        "cacheSchemas": [],
        "gitReceiptDomain": "",
        "tagReceiptDomain": "",
        "workspaceReceiptDomain": "",
    }
    if enable_builder:
        # The source validator already passed during source_identity.
        compatibility = {
            "packageBuilder": True,
            "offlineBuilds": True,
            "lockSchemas": list(SUPPORTED_LOCK_SCHEMAS),
            "cacheSchemas": list(SUPPORTED_CACHE_SCHEMAS),
            "gitReceiptDomain": SUPPORTED_GIT_DOMAIN,
            "tagReceiptDomain": SUPPORTED_TAG_DOMAIN,
            "workspaceReceiptDomain": SUPPORTED_WORKSPACE_DOMAIN,
        }
    if existing is not None and not enable_builder:
        retained = next(
            (item.get("capabilities", {}) for item in existing_platforms.values()), compatibility
        )
        compatibility = {**compatibility, **retained}
    if existing is not None:
        for system in platforms:
            retained = existing_platforms.get(system)
            if retained is not None:
                platforms[system]["capabilities"] = retained.get("capabilities", compatibility)
        for system in platforms:
            platforms[system].setdefault("capabilities", compatibility)
    else:
        for system in platforms:
            platforms[system]["capabilities"] = compatibility

    manifest = {
        "schemaVersion": 1,
        "version": version,
        "tag": tag,
        "channel": "stable",
        "source": {"rev": source_rev, "hash": source_hash},
        "platforms": platforms,
        "incompatibilities": [],
        "llvmMajor": 21,
        "provenance": {
            "releaseUrl": release_url,
            "tag": tag,
            "checksumFile": "SHA256SUMS.txt",
            "sourceIdentity": "GitHub tag resolved to immutable commit; source archive version/schema checked; unpacked tree hashed with Nix",
        },
    }
    try:
        manifest = validate_manifest(manifest, f"{version}.json")
    except RegistryError as error:
        raise UpdateError(f"generated manifest is invalid: {error}") from error
    if existing is not None:
        same = all(
            existing.get(key) == manifest.get(key)
            for key in ("schemaVersion", "version", "tag", "channel", "source", "llvmMajor")
        ) and set(existing.get("platforms", {})) == set(manifest["platforms"]) and all(
            existing["platforms"][system].get("url") == manifest["platforms"][system]["url"]
            and existing["platforms"][system].get("hash") == manifest["platforms"][system]["hash"]
            for system in manifest["platforms"]
        )
        if not same:
            raise UpdateError(f"retained Blood release {version} has different pins; refusing to overwrite it")
        status = "no-update"
    else:
        status = "update-available"
    return Proposal(
        status, existing.get("version") if isinstance(existing, dict) else None,
        version, release_url, tuple(digests), source_rev, source_hash, manifest,
    )


def prepare_update(
    release: dict[str, Any],
    existing: dict[str, Any] | None = None,
    *,
    read_asset: Any,
    hash_asset: Any,
    source_identity: Any,
    enable_builder: bool = False,
) -> Proposal:
    """Compatibility alias for callers preparing a single candidate."""
    return prepare_candidate(
        release, existing, read_asset=read_asset, hash_asset=hash_asset,
        source_identity=source_identity, enable_builder=enable_builder,
    )


def _atomic_write(path: Path, text: str) -> None:
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as output:
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        temporary.chmod(mode)
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _registry_lock(versions_dir: Path):
    identity = hashlib.sha256(str(versions_dir.resolve()).encode("utf-8")).hexdigest()
    lock_path = Path(tempfile.gettempdir()) / f"bloodwerk-nix-{identity}.lock"
    lock = lock_path.open("a+")
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
    return lock


def _atomic_publish(changes: dict[Path, str], snapshots: dict[Path, bytes | None]) -> None:
    for path, expected in snapshots.items():
        current = path.read_bytes() if path.exists() else None
        if current != expected:
            raise UpdateError(f"{path} changed while the release update was being prepared")
    written: list[Path] = []
    try:
        for path, text in changes.items():
            _atomic_write(path, text)
            written.append(path)
    except BaseException:
        for path in reversed(written):
            previous = snapshots[path]
            if previous is None:
                path.unlink(missing_ok=True)
            else:
                _atomic_write(path, previous.decode("utf-8"))
        raise


def _diff_changes(changes: dict[Path, str], snapshots: dict[Path, bytes | None]) -> str:
    output: list[str] = []
    for path, updated in changes.items():
        previous = snapshots[path]
        before = previous.decode("utf-8").splitlines(keepends=True) if previous is not None else []
        after = updated.splitlines(keepends=True)
        output.extend(
            difflib.unified_diff(
                before, after,
                fromfile=str(path) if previous is not None else "/dev/null",
                tofile=str(path),
            )
        )
    return "".join(output)


def _proposal_report(
    proposal: Proposal, *, root: Path, changed_files: list[str], diff: str, status: str
) -> dict[str, Any]:
    return {
        "status": status,
        "old_version": proposal.old_version,
        "new_version": proposal.new_version,
        "latest_after": proposal.new_version,
        "source_rev": proposal.source_rev,
        "source_hash": proposal.source_hash,
        "release_url": proposal.release_url,
        "assets": [
            {
                "system": asset.system,
                "name": asset.asset,
                "sha256": asset.sha256,
                "sri": asset.sri,
                "api_digest": asset.api_digest,
            }
            for asset in proposal.assets
        ],
        "changed_files": changed_files,
        "diff": diff,
    }


def _validate_candidate(
    release: dict[str, Any],
    existing: dict[str, Any] | None,
    *,
    read_asset: Any,
    hash_asset: Any,
    source_identity: Any,
    enable_builder: bool,
) -> Proposal:
    try:
        return prepare_candidate(
            release, existing, read_asset=read_asset, hash_asset=hash_asset,
            source_identity=source_identity, enable_builder=enable_builder,
        )
    except RegistryError as error:
        raise UpdateError(str(error)) from error


def run_registry_update(
    mode: str,
    versions_dir: Path,
    tag: str | None,
    *,
    backfill: bool = False,
    enable_builder: bool = False,
    release_fetcher: Any = None,
    releases_lister: Any = None,
    read_asset: Any = None,
    hash_asset: Any = None,
    source_identity: Any = None,
) -> dict[str, Any]:
    """Discover, verify, and optionally atomically publish additive manifests."""
    if mode not in {"check", "dry-run", "apply"}:
        raise UpdateError(f"unsupported update mode: {mode}")
    versions_dir = versions_dir.resolve()
    root = Path(__file__).resolve().parents[2]
    if release_fetcher is None:
        release_fetcher = fetch_release
    if releases_lister is None:
        releases_lister = list_releases
    if read_asset is None:
        read_asset = lambda url: _fetch(url, api=False, max_bytes=MAX_CHECKSUM_BYTES)
    if hash_asset is None:
        hash_asset = lambda url: _fetch(url, api=False, hash_only=True)
    if source_identity is None:
        source_identity = fetch_source_identity
    lock = _registry_lock(versions_dir)
    try:
        try:
            registry = load_registry(versions_dir)
        except (OSError, RegistryError) as error:
            raise UpdateError(f"invalid Blood registry: {error}") from error
        existing_by_version: dict[str, dict[str, Any]] = registry["releases"]
        current_latest: str | None = registry["latest"]

        if mode == "check" and tag is None and not backfill:
            discovered = releases_lister()
            raw_tags = [item.get("tag_name") for item in discovered]
            if any(not isinstance(item, str) for item in raw_tags):
                raise UpdateError("discovered release has no valid tag_name")
            versions = sorted(
                (release_version(item) for item in raw_tags if isinstance(item, str)),
                key=version_tuple,
            )
            new_versions = [version for version in versions if version not in existing_by_version]
            return {
                "status": "check",
                "latest": current_latest,
                "retained": sorted(existing_by_version, key=version_tuple),
                "eligible": new_versions,
                "latest_upstream": versions[-1] if versions else None,
            }

        if tag is not None:
            selected_version = release_version(tag)
            if version_tuple(selected_version) < MIN_LINUX_VERSION:
                raise UpdateError(
                    f"refusing unverified Linux release {selected_version}: releases before 0.0.24 require reviewed native validation"
                )
            releases = [release_fetcher(tag)]
        elif backfill:
            discovered = releases_lister()
            by_version: dict[str, dict[str, Any]] = {}
            for item in discovered:
                item_tag = item.get("tag_name")
                if not isinstance(item_tag, str):
                    raise UpdateError("discovered release has no valid tag_name")
                version = release_version(item_tag)
                if version in by_version:
                    raise UpdateError(f"duplicate discovered release {item_tag}")
                by_version[version] = item
            missing = [
                version for version in sorted(by_version, key=version_tuple)
                if version not in existing_by_version
                and version_tuple(version) >= MIN_LINUX_VERSION
                and (current_latest is None or version_tuple(version) < version_tuple(current_latest))
            ]
            if not missing:
                return {"status": "no-update", "backfill_plan": [], "changed_files": [], "diff": ""}
            if mode == "check" or mode == "dry-run":
                return {
                    "status": "backfill-plan",
                    "latest": current_latest,
                    "backfill_plan": missing,
                    "changed_files": [],
                    "diff": "",
                }
            releases = [by_version[version] for version in missing]
        else:
            discovered = releases_lister()
            eligible: list[dict[str, Any]] = []
            for item in discovered:
                item_tag = item.get("tag_name")
                if not isinstance(item_tag, str):
                    raise UpdateError("discovered release has no valid tag_name")
                release_version(item_tag)
                eligible.append(item)
            if not eligible:
                return {"status": "no-update", "changed_files": [], "diff": ""}
            latest_release = max(
                (item for item in eligible if isinstance(item.get("tag_name"), str)),
                key=lambda item: version_tuple(release_version(str(item["tag_name"]))),
            )
            latest_version = release_version(str(latest_release["tag_name"]))
            if version_tuple(latest_version) < MIN_LINUX_VERSION:
                raise UpdateError(
                    f"refusing unverified Linux release {latest_version}: releases before 0.0.24 require reviewed native validation"
                )
            releases = [latest_release]

        proposals: list[Proposal] = []
        changes: dict[Path, str] = {}
        snapshots: dict[Path, bytes | None] = {}
        for release in releases:
            release_tag = release.get("tag_name")
            if not isinstance(release_tag, str):
                raise UpdateError("release has no valid tag_name")
            version = release_version(release_tag)
            existing = existing_by_version.get(version)
            if current_latest is not None and version_tuple(version) < version_tuple(current_latest) and existing is None and not backfill and tag is None:
                raise UpdateError(f"refusing to add {version} below latest without --backfill or --tag")
            proposal = _validate_candidate(
                release, existing,
                read_asset=read_asset, hash_asset=hash_asset,
                source_identity=source_identity, enable_builder=enable_builder,
            )
            proposals.append(proposal)
            if proposal.status == "update-available" and proposal.manifest is not None:
                path = versions_dir / f"{version}.json"
                if path.exists():
                    raise UpdateError(f"unregistered release file already exists: {path}")
                changes[path] = canonical_json(proposal.manifest)
                snapshots[path] = None
        diff = _diff_changes(changes, snapshots)
        changed_files = sorted(
            str(path.relative_to(root)) if path.is_relative_to(root) else str(path)
            for path in changes
        )
        updated_proposals = [item for item in proposals if item.status == "update-available"]
        if not changes:
            subject = proposals[-1]
            report = _proposal_report(subject, root=root, changed_files=[], diff="", status="no-update")
            if len(proposals) > 1:
                report["releases"] = [item.new_version for item in proposals]
            return report
        status = "updated" if mode == "apply" else "update-available"
        if mode == "apply":
            _atomic_publish(changes, snapshots)
        subject = updated_proposals[-1]
        report = _proposal_report(
            subject, root=root, changed_files=changed_files, diff=diff, status=status
        )
        if len(proposals) > 1:
            report["releases"] = [item.new_version for item in updated_proposals]
        return report
    finally:
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()


def verify_all_registry(
    versions_dir: Path,
    *,
    remote: bool = False,
    release_fetcher: Any = None,
    read_asset: Any = None,
    hash_asset: Any = None,
    source_identity: Any = None,
) -> dict[str, Any]:
    """Validate committed manifests offline, optionally rechecking remote bytes."""
    try:
        registry = load_registry(versions_dir)
    except (OSError, RegistryError) as error:
        raise UpdateError(f"invalid Blood registry: {error}") from error
    verified: list[str] = []
    if remote:
        if release_fetcher is None:
            release_fetcher = fetch_release
        if read_asset is None:
            read_asset = lambda url: _fetch(url, api=False, max_bytes=MAX_CHECKSUM_BYTES)
        if hash_asset is None:
            hash_asset = lambda url: _fetch(url, api=False, hash_only=True)
        if source_identity is None:
            source_identity = fetch_source_identity
        for version in registry["ordered"]:
            manifest = registry["releases"][version]
            tag = manifest["tag"]
            proposal = _validate_candidate(
                release_fetcher(tag), manifest,
                read_asset=read_asset, hash_asset=hash_asset,
                source_identity=source_identity, enable_builder=False,
            )
            if proposal.new_version != version:
                raise UpdateError(f"remote verification returned an unexpected version for {version}")
            verified.append(version)
    return {
        "status": "ok",
        "verified": verified if remote else registry["ordered"],
        "remote": remote,
        "latest": registry["latest"],
        "releases": len(registry["releases"]),
    }


def registry_catalog(versions_dir: Path) -> dict[str, Any]:
    try:
        registry = load_registry(versions_dir)
    except (OSError, RegistryError) as error:
        raise UpdateError(f"invalid Blood registry: {error}") from error
    catalog: dict[str, Any] = {"latest": registry["latest"], "releases": {}}
    for version in registry["ordered"]:
        manifest = registry["releases"][version]
        catalog["releases"][version] = {
            "tag": manifest["tag"],
            "channel": manifest["channel"],
            "sourceRev": manifest["source"]["rev"],
            "sourceHash": manifest["source"]["hash"],
            "llvmMajor": manifest["llvmMajor"],
            "platforms": {
                system: {
                    "url": platform["url"],
                    "hash": platform["hash"],
                    "capabilities": platform["capabilities"],
                }
                for system, platform in manifest["platforms"].items()
            },
            "incompatibilities": manifest["incompatibilities"],
        }
    return catalog


def main(argv: list[str] | None = None) -> int:
    root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description="Verify and append Blood release manifests.")
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--check", action="store_const", const="check", dest="mode")
    modes.add_argument("--dry-run", action="store_const", const="dry-run", dest="mode")
    modes.add_argument("--apply", action="store_const", const="apply", dest="mode")
    modes.add_argument("--verify-all", action="store_true")
    modes.add_argument("--list", action="store_true")
    parser.add_argument("--tag", help="select one exact upstream tag, such as v0.0.29")
    parser.add_argument("--backfill", action="store_true", help="plan historical releases; writes only with --apply")
    parser.add_argument("--remote", action="store_true", help="with --verify-all, recheck remote metadata and bytes")
    parser.add_argument("--enable-builder", action="store_true", help="advertise builder capabilities only after native validation")
    parser.add_argument("--keep-latest", action="store_true", help="deprecated: latest is always derived numerically")
    parser.add_argument("--verify-all-remote", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "--versions-dir", type=Path, default=root / "packages/blood/versions"
    )
    parser.add_argument("--registry-file", type=Path, default=None, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.registry_file is not None:
        parser.error("--registry-file is no longer used; manifests live in --versions-dir")
    try:
        if args.list:
            result = registry_catalog(args.versions_dir)
        elif args.verify_all:
            result = verify_all_registry(
                args.versions_dir, remote=args.remote or args.verify_all_remote
            )
        else:
            result = run_registry_update(
                str(args.mode),
                args.versions_dir,
                args.tag,
                backfill=args.backfill,
                enable_builder=args.enable_builder,
            )
    except (OSError, UpdateError) as error:
        print(json.dumps({"status": "error", "error": str(error)}, indent=2), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
