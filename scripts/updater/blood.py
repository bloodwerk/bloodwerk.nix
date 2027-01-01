"""Secure release discovery and atomic hash updates for Blood."""

from __future__ import annotations

import fcntl
import argparse
import base64
import difflib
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

from .hash import hex_to_sri

API_RELEASES = "https://api.github.com/repos/anomalyco/blood/releases"
API_COMMITS = "https://api.github.com/repos/anomalyco/blood/commits"
RELEASES = "https://github.com/anomalyco/blood/releases"
VERSION_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+", re.ASCII)
HEX_RE = re.compile(r"[0-9a-fA-F]{64}", re.ASCII)
COMMIT_RE = re.compile(r"[0-9a-f]{40}", re.ASCII)
SRI_RE = re.compile(r"sha256-[A-Za-z0-9+/]{43}=", re.ASCII)
NIX32_RE = re.compile(r"[0-9abcdfghijklmnpqrsvwxyz]{52}", re.ASCII)
CHECKSUM_RE = re.compile(
    r"([0-9a-fA-F]{64})[ \t]+[* ]?([A-Za-z0-9][A-Za-z0-9._+-]*)", re.ASCII
)
REQUIRED_ASSETS = {
    "x86_64-linux": ("x86_64", "linux-x86_64"),
    "aarch64-linux": ("arm64", "linux-arm64"),
}
ASSET_HOSTS = {"github.com", "release-assets.githubusercontent.com"}
SOURCE_HOSTS = {"github.com", "codeload.github.com"}
API_HOSTS = {"api.github.com"}
REQUEST_TIMEOUT = 30
MAX_CHECKSUM_BYTES = 1_000_000
MAX_ARCHIVE_BYTES = 2 * 1024 * 1024 * 1024
MAX_SOURCE_ARCHIVE_BYTES = 256 * 1024 * 1024
PACKAGE_LOCK_SCHEMA = 1
PACKAGE_CACHE_SCHEMA = 3
PACKAGE_GIT_RECEIPT_DOMAIN = "blood.pkg.git.v3"
PACKAGE_TAG_RECEIPT_DOMAIN = "blood.pkg.tag.v1"
PACKAGE_WORKSPACE_RECEIPT_DOMAIN = "blood.pkg.ws-member.v2"
PACKAGE_LLVM_MAJOR = 21
SOURCE_FILES = (
    "compiler/ir/version.blood",
    "compiler/drive_core/workspace/lock.blood",
    "compiler/drive_core/workspace/pkg_mount.blood",
    "compiler/drive_core/workspace/ws_sibling.blood",
)


class UpdateError(Exception):
    """Raised when release metadata or archive verification fails."""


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
    old_version: str
    new_version: str
    release_url: str
    assets: tuple[AssetDigest, ...]
    source_rev: str
    source_hash: str
    updated_text: str


def version_tuple(version: str) -> tuple[int, int, int]:
    """Parse the strict three-part version used by Blood releases."""
    if VERSION_RE.fullmatch(version) is None:
        raise UpdateError(f"invalid Blood version: {version!r}")
    parts = version.split(".")
    return (int(parts[0]), int(parts[1]), int(parts[2]))


def release_version(tag: str) -> str:
    """Validate and remove the v prefix from an upstream tag."""
    if not tag.startswith("v") or VERSION_RE.fullmatch(tag[1:]) is None:
        raise UpdateError(f"invalid Blood release tag {tag!r}; expected vX.Y.Z")
    return tag[1:]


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
    """Reject non-HTTPS redirects and redirects outside the expected hosts."""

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
                raise UpdateError(
                    f"HTTP {error.code} while fetching release data"
                ) from error
        except (URLError, TimeoutError, OSError) as error:
            last_error = str(error)
        if attempt < 2:
            time.sleep(attempt + 1)
    raise UpdateError(f"request failed after 3 attempts: {last_error}")


def fetch_json(url: str) -> dict[str, Any]:
    """Fetch one GitHub release API record with bounded retries."""
    raw = _fetch(url, api=True, max_bytes=MAX_CHECKSUM_BYTES)
    if not isinstance(raw, bytes):
        raise UpdateError("internal error: API response was not bytes")
    try:
        data = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise UpdateError("GitHub API returned invalid JSON") from error
    if not isinstance(data, dict):
        raise UpdateError("GitHub API returned an unexpected response")
    return data


def _source_archive_files(archive: bytes) -> dict[str, str]:
    wanted = set(SOURCE_FILES)
    found: dict[str, str] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as source:
            for member in source.getmembers():
                parts = member.name.split("/", 1)
                if len(parts) != 2 or parts[1] not in wanted:
                    continue
                relative = parts[1]
                if relative in found:
                    raise UpdateError(f"Blood source archive has duplicate {relative}")
                if not member.isfile() or member.size > 1_000_000:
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
        raise UpdateError(
            f"Blood source archive is missing {', '.join(sorted(missing))}"
        )
    return found


def validate_compiler_source(archive: bytes, version: str) -> None:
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
    if schema is None or int(schema.group(1)) != PACKAGE_LOCK_SCHEMA:
        actual = schema.group(1) if schema is not None else "missing"
        raise UpdateError(
            f"Blood package.lock schema {actual} is unsupported; expected schema {PACKAGE_LOCK_SCHEMA}"
        )
    locked_dep = re.search(r"(?ms)^pub struct LockedDep \{(.*?)^\}", lock_source)
    if locked_dep is None:
        raise UpdateError("Blood source has no LockedDep definition")
    required_fields = {
        "name",
        "url",
        "rev",
        "commit",
        "hash",
        "path",
        "deps",
        "caps",
        "allow_ffi",
        "allow_callbacks",
    }
    present_fields = set(re.findall(r"(?m)^\s+([a-z_]+):", locked_dep.group(1)))
    missing_fields = required_fields - present_fields
    if missing_fields:
        raise UpdateError(
            f"Blood LockedDep fields are incompatible: missing {', '.join(sorted(missing_fields))}"
        )

    git_receipt = re.search(
        r"(?ms)^fn pkg_git_receipt\([^\n]*\) \{(.*?)^\}",
        files["compiler/drive_core/workspace/pkg_mount.blood"],
    )
    if git_receipt is None or any(
        marker not in git_receipt.group(1)
        for marker in (
            "d.url.clone()",
            "d.rev.clone()",
            "d.path.clone()",
            "d.hash.clone()",
            f'"{PACKAGE_GIT_RECEIPT_DOMAIN}"',
        )
    ):
        raise UpdateError("Blood Git package-cache receipt format is incompatible")

    tag_receipt = re.search(
        r"(?ms)^pub fn pkg_official_tag_receipt\([^\n]*\) .*?\{(.*?)^\}",
        files["compiler/drive_core/workspace/pkg_mount.blood"],
    )
    if tag_receipt is None or any(
        marker not in tag_receipt.group(1)
        for marker in (
            "pkg_fetch_url(url)",
            "tag_ref.clone()",
            "commit.clone()",
            f'"{PACKAGE_TAG_RECEIPT_DOMAIN}"',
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
            "pkg_fetch_url(url)",
            "commit.clone()",
            "dep_name.clone()",
            f'"{PACKAGE_WORKSPACE_RECEIPT_DOMAIN}"',
        )
    ):
        raise UpdateError(
            "Blood workspace package-cache receipt format is incompatible"
        )


def nix_unpack_hash(archive: bytes) -> str:
    if shutil.which("nix-prefetch-url") is None or shutil.which("nix") is None:
        raise UpdateError("Nix is required to calculate the Blood source hash")
    with tempfile.TemporaryDirectory(prefix="blood-source-hash-") as temporary:
        path = Path(temporary) / "blood-source.tar.gz"
        path.write_bytes(archive)
        try:
            prefetched = subprocess.run(
                ["nix-prefetch-url", "--unpack", "--type", "sha256", path.as_uri()],
                check=False,
                capture_output=True,
                text=True,
                timeout=300,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise UpdateError(
                f"could not prefetch Blood source archive: {error}"
            ) from error
        if prefetched.returncode != 0:
            raise UpdateError(
                f"could not prefetch Blood source archive: {prefetched.stderr.strip()}"
            )
        nix32 = (
            prefetched.stdout.strip().splitlines()[-1]
            if prefetched.stdout.strip()
            else ""
        )
        if NIX32_RE.fullmatch(nix32) is None:
            raise UpdateError("nix-prefetch-url returned an invalid source hash")
        try:
            converted = subprocess.run(
                [
                    "nix",
                    "hash",
                    "convert",
                    "--hash-algo",
                    "sha256",
                    "--from",
                    "nix32",
                    "--to",
                    "sri",
                    nix32,
                ],
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise UpdateError(
                f"could not convert Blood source hash: {error}"
            ) from error
        result = converted.stdout.strip()
        if converted.returncode != 0 or not valid_sri(result):
            raise UpdateError("nix hash convert returned an invalid source hash")
        return result


def valid_sri(value: str) -> bool:
    if SRI_RE.fullmatch(value) is None:
        return False
    try:
        return len(base64.b64decode(value.removeprefix("sha256-"), validate=True)) == 32
    except ValueError:
        return False


def fetch_source_identity(tag: str) -> tuple[str, str]:
    commit_record = fetch_json(f"{API_COMMITS}/{tag}")
    source_rev = commit_record.get("sha")
    if not isinstance(source_rev, str) or COMMIT_RE.fullmatch(source_rev) is None:
        raise UpdateError("GitHub returned an invalid Blood source commit")
    archive_url = f"https://github.com/anomalyco/blood/archive/{source_rev}.tar.gz"
    archive = _fetch(
        archive_url,
        api=False,
        allowed_hosts=SOURCE_HOSTS,
        max_bytes=MAX_SOURCE_ARCHIVE_BYTES,
    )
    if not isinstance(archive, bytes):
        raise UpdateError("Blood source archive fetch did not return bytes")
    version = release_version(tag)
    validate_compiler_source(archive, version)
    return source_rev, nix_unpack_hash(archive)


def fetch_release(tag: str | None) -> dict[str, Any]:
    """Fetch the latest release or one explicitly requested strict tag."""
    if tag is None:
        url = f"{API_RELEASES}/latest"
    else:
        release_version(tag)
        url = f"{API_RELEASES}/tags/{tag}"
    return fetch_json(url)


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
    if release.get("draft") is not False:
        raise UpdateError(f"release {tag} is a draft or has invalid draft metadata")
    if release.get("prerelease") is not False:
        raise UpdateError(
            f"release {tag} is a prerelease or has invalid prerelease metadata"
        )
    if release.get("tag_name") != tag:
        raise UpdateError(
            f"GitHub returned a different tag than requested: {release.get('tag_name')!r}"
        )

    expected_release_url = f"{RELEASES}/tag/{tag}"
    if release.get("html_url") != expected_release_url:
        raise UpdateError("release URL does not match the fixed upstream repository")

    raw_assets = release.get("assets")
    if not isinstance(raw_assets, list):
        raise UpdateError(f"release {tag} has no valid assets list")
    required_names = {"SHA256SUMS.txt"}
    required_names.update(
        f"blood-{tag[1:]}-{asset_suffix}.tar.gz"
        for _, asset_suffix in REQUIRED_ASSETS.values()
    )
    selected: dict[str, dict[str, Any]] = {}
    counts = dict.fromkeys(required_names, 0)
    for asset in raw_assets:
        if not isinstance(asset, dict):
            raise UpdateError("release contains a malformed asset record")
        if not isinstance(asset.get("name"), str):
            raise UpdateError("release contains a malformed asset name")
        name = asset.get("name")
        if name not in required_names:
            continue
        counts[name] += 1
        selected[name] = asset
    for name, count in counts.items():
        if count != 1:
            raise UpdateError(
                f"expected exactly one release asset named {name}, found {count}"
            )

    for name, asset in selected.items():
        expected_url = (
            f"https://github.com/anomalyco/blood/releases/download/{tag}/{name}"
        )
        if asset.get("browser_download_url") != expected_url:
            raise UpdateError(f"unexpected download URL for release asset {name}")
        _api_digest(asset, name)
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


def package_version_and_hashes(text: str) -> tuple[str, dict[str, str]]:
    versions = list(re.finditer(r'(?m)^  version = "([^"]+)";$', text))
    if len(versions) != 1:
        raise UpdateError("expected exactly one inline Blood version in package.nix")
    version = versions[0].group(1)
    version_tuple(version)

    hashes: dict[str, str] = {}
    for system, (arch, _) in REQUIRED_ASSETS.items():
        blocks = list(
            re.finditer(
                rf"(?ms)^    {re.escape(system)} = \{{\n(.*?)^    \}};",
                text,
            )
        )
        if len(blocks) != 1:
            raise UpdateError(f"expected exactly one source block for {system}")
        body = blocks[0].group(1)
        arch_fields = re.findall(r'(?m)^      arch = "([^"]+)";$', body)
        hash_fields = re.findall(r'(?m)^      hash = "([^"]+)";$', body)
        if arch_fields != [arch] or len(hash_fields) != 1:
            raise UpdateError(f"unexpected source fields for {system}")
        if not hash_fields[0].startswith("sha256-"):
            raise UpdateError(f"invalid SRI hash for {system}")
        try:
            digest_bytes = base64.b64decode(
                hash_fields[0].removeprefix("sha256-"), validate=True
            )
        except ValueError as error:
            raise UpdateError(f"invalid SRI hash for {system}") from error
        if len(digest_bytes) != 32:
            raise UpdateError(f"invalid SRI hash for {system}")
        hashes[system] = hash_fields[0]
    return version, hashes


def package_source_metadata(text: str) -> tuple[str, str]:
    source_revs = re.findall(r'(?m)^  sourceRev = "([^"]+)";$', text)
    source_hashes = re.findall(r'(?m)^  sourceHash = "([^"]+)";$', text)
    if len(source_revs) != 1 or COMMIT_RE.fullmatch(source_revs[0]) is None:
        raise UpdateError(
            "expected exactly one valid inline Blood sourceRev in package.nix"
        )
    if len(source_hashes) != 1 or not valid_sri(source_hashes[0]):
        raise UpdateError(
            "expected exactly one valid inline Blood sourceHash in package.nix"
        )

    integer_fields = {
        "bloodPackageLockSchema": PACKAGE_LOCK_SCHEMA,
        "bloodPackageCacheSchema": PACKAGE_CACHE_SCHEMA,
    }
    for name, supported in integer_fields.items():
        fields = re.findall(rf"(?m)^    {name} = ([0-9]+);$", text)
        if len(fields) != 1 or int(fields[0]) != supported:
            actual = fields[0] if len(fields) == 1 else "missing or duplicate"
            raise UpdateError(f"package.nix declares unsupported {name} {actual}")

    string_fields = {
        "bloodPackageGitReceiptDomain": PACKAGE_GIT_RECEIPT_DOMAIN,
        "bloodPackageTagReceiptDomain": PACKAGE_TAG_RECEIPT_DOMAIN,
        "bloodPackageWorkspaceReceiptDomain": PACKAGE_WORKSPACE_RECEIPT_DOMAIN,
    }
    for name, expected_domain in string_fields.items():
        fields = re.findall(rf'(?m)^    {name} = "([^"]+)";$', text)
        if fields != [expected_domain]:
            raise UpdateError(f"package.nix declares unsupported {name}")
    return source_revs[0], source_hashes[0]


def rewrite_package(
    text: str,
    version: str,
    hashes: dict[str, str],
    source_rev: str,
    source_hash: str,
) -> str:
    """Replace the release version, source pin, and supported archive hashes."""
    version_tuple(version)
    if set(hashes) != set(REQUIRED_ASSETS):
        raise UpdateError(
            "candidate does not contain exactly the supported system hashes"
        )
    if COMMIT_RE.fullmatch(source_rev) is None or not valid_sri(source_hash):
        raise UpdateError("candidate contains invalid Blood source identity")
    package_version_and_hashes(text)
    package_source_metadata(text)
    edits: list[tuple[int, int, str]] = []

    inline_values = {
        "version": (r'(?m)^  version = "([^"]+)";$', version),
        "sourceRev": (r'(?m)^  sourceRev = "([^"]+)";$', source_rev),
        "sourceHash": (r'(?m)^  sourceHash = "([^"]+)";$', source_hash),
    }
    for name, (pattern, replacement) in inline_values.items():
        matches = list(re.finditer(pattern, text))
        if len(matches) != 1:
            raise UpdateError(
                f"missing or duplicate inline {name} while preparing update"
            )
        match = matches[0]
        edits.append((match.start(1), match.end(1), replacement))

    for system in REQUIRED_ASSETS:
        block_match = re.search(
            rf"(?ms)^    {re.escape(system)} = \{{\n(.*?)^    \}};",
            text,
        )
        if block_match is None:
            raise UpdateError(f"missing source block for {system}")
        hash_match = re.search(r'(?m)^      hash = "([^"]+)";$', block_match.group(1))
        if hash_match is None:
            raise UpdateError(f"missing source hash for {system}")
        start = block_match.start(1) + hash_match.start(1)
        end = block_match.start(1) + hash_match.end(1)
        edits.append((start, end, hashes[system]))

    result = text
    for start, end, replacement in sorted(edits, reverse=True):
        result = result[:start] + replacement + result[end:]
    package_version_and_hashes(result)
    package_source_metadata(result)
    return result


def prepare_update(
    package_text: str,
    release: dict[str, Any],
    *,
    read_asset: Any,
    hash_asset: Any,
    source_identity: Any = None,
) -> Proposal:
    """Validate release metadata, source compatibility, and both archive hashes."""
    old_version, old_hashes = package_version_and_hashes(package_text)
    current_source_rev, current_source_hash = package_source_metadata(package_text)
    tag = release.get("tag_name")
    if not isinstance(tag, str):
        raise UpdateError("release has no valid tag_name")
    new_version = release_version(tag)
    current_order = version_tuple(old_version)
    candidate_order = version_tuple(new_version)
    release_url = f"{RELEASES}/tag/{tag}"

    assets = _release_assets(release, tag)
    if candidate_order < current_order:
        return Proposal(
            "older-release",
            old_version,
            new_version,
            release_url,
            (),
            current_source_rev,
            current_source_hash,
            package_text,
        )
    sums_asset = assets["SHA256SUMS.txt"]
    sums_url = str(sums_asset["browser_download_url"])
    sums_raw = read_asset(sums_url)
    if not isinstance(sums_raw, bytes):
        raise UpdateError("checksum asset fetch did not return bytes")
    sums_api_digest = _api_digest(sums_asset, "SHA256SUMS.txt")
    sums_actual_digest = hashlib.sha256(sums_raw).hexdigest()
    if sums_api_digest is not None and sums_actual_digest != sums_api_digest:
        raise UpdateError("SHA256SUMS.txt does not match its GitHub API digest")
    try:
        sums_text = sums_raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise UpdateError("SHA256SUMS.txt is not UTF-8") from error
    checksums = _parse_checksums(sums_text)

    digests: list[AssetDigest] = []
    next_hashes: dict[str, str] = {}
    for system, (_, asset_suffix) in REQUIRED_ASSETS.items():
        name = f"blood-{new_version}-{asset_suffix}.tar.gz"
        if name not in checksums:
            raise UpdateError(f"SHA256SUMS.txt has no entry for {name}")
        checksum = checksums[name]
        asset = assets[name]
        api_digest = _api_digest(asset, name)
        if api_digest is not None and checksum != api_digest:
            raise UpdateError(
                f"GitHub API digest disagrees with SHA256SUMS.txt for {name}"
            )

        expected_sri = hex_to_sri(checksum)
        if candidate_order > current_order:
            actual_digest = hash_asset(str(asset["browser_download_url"]))
            if (
                not isinstance(actual_digest, str)
                or HEX_RE.fullmatch(actual_digest) is None
            ):
                raise UpdateError(f"could not calculate raw archive SHA-256 for {name}")
            if actual_digest.lower() != checksum:
                raise UpdateError(
                    f"downloaded archive SHA-256 disagrees with SHA256SUMS.txt for {name}"
                )
        elif expected_sri != old_hashes[system]:
            raise UpdateError(
                f"same-tag integrity anomaly for {name}: published digest differs from package.nix"
            )
        elif api_digest is None:
            actual_digest = hash_asset(str(asset["browser_download_url"]))
            if not isinstance(actual_digest, str) or actual_digest.lower() != checksum:
                raise UpdateError(
                    f"same-tag integrity anomaly for {name}: archive digest changed"
                )

        next_hashes[system] = expected_sri
        digests.append(AssetDigest(system, name, checksum, expected_sri, api_digest))

    if source_identity is None:
        source_identity = fetch_source_identity
    source_result = source_identity(tag)
    if (
        not isinstance(source_result, tuple)
        or len(source_result) != 2
        or not isinstance(source_result[0], str)
        or not isinstance(source_result[1], str)
    ):
        raise UpdateError("Blood source identity fetch returned invalid metadata")
    source_rev, source_hash = source_result
    if COMMIT_RE.fullmatch(source_rev) is None or not valid_sri(source_hash):
        raise UpdateError("Blood source identity fetch returned invalid metadata")
    if candidate_order == current_order and (
        source_rev != current_source_rev or source_hash != current_source_hash
    ):
        raise UpdateError("same-tag integrity anomaly for Blood source identity")

    updated_text = rewrite_package(
        package_text, new_version, next_hashes, source_rev, source_hash
    )
    status = "update-available" if candidate_order > current_order else "no-update"
    return Proposal(
        status,
        old_version,
        new_version,
        release_url,
        tuple(digests),
        source_rev,
        source_hash,
        updated_text,
    )


def validate_changed_files(paths: list[str]) -> None:
    """Fail closed if an updater run would change anything outside package.nix."""
    if paths != ["packages/blood/package.nix"]:
        raise UpdateError(f"unexpected updater changed-file list: {paths!r}")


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


def _manifest(proposal: Proposal, *, status: str, diff: str) -> dict[str, Any]:
    changed = bool(diff)
    return {
        "status": status,
        "old_version": proposal.old_version,
        "new_version": proposal.new_version,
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
        "changed_files": ["packages/blood/package.nix"] if changed else [],
        "diff": diff,
    }


def run_update(
    mode: str,
    package_file: Path,
    tag: str | None,
    *,
    release_fetcher: Any = None,
    read_asset: Any = None,
    hash_asset: Any = None,
    source_identity: Any = None,
) -> dict[str, Any]:
    if mode not in {"check", "dry-run", "apply"}:
        raise UpdateError(f"unsupported update mode: {mode}")
    if tag is not None:
        release_version(tag)
    if release_fetcher is None:
        release_fetcher = fetch_release
    if read_asset is None:
        read_asset = lambda url: _fetch(url, api=False, max_bytes=MAX_CHECKSUM_BYTES)
    if hash_asset is None:
        hash_asset = lambda url: _fetch(url, api=False, hash_only=True)

    original = package_file.read_text(encoding="utf-8")
    release = release_fetcher(tag)
    proposal = prepare_update(
        original,
        release,
        read_asset=read_asset,
        hash_asset=hash_asset,
        source_identity=source_identity,
    )
    if mode == "apply" and proposal.status == "older-release":
        raise UpdateError("refusing to write a downgrade")

    diff = "".join(
        difflib.unified_diff(
            original.splitlines(keepends=True),
            proposal.updated_text.splitlines(keepends=True),
            fromfile="packages/blood/package.nix",
            tofile="packages/blood/package.nix",
        )
    )
    if proposal.status == "older-release":
        return _manifest(proposal, status="older-release", diff="")
    if proposal.updated_text == original:
        return _manifest(proposal, status="no-update", diff="")

    validate_changed_files(["packages/blood/package.nix"])
    if mode == "apply":
        _atomic_write(package_file, proposal.updated_text)
        return _manifest(proposal, status="updated", diff=diff)
    return _manifest(proposal, status="update-available", diff=diff)


def _eval_nix_json(path: Path) -> dict[str, Any]:
    try:
        result = subprocess.run(
            ["nix", "eval", "--json", "--file", str(path.resolve())],
            check=False,
            capture_output=True,
            text=True,
            timeout=300,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise UpdateError(f"could not evaluate Nix release metadata: {error}") from error
    if result.returncode != 0:
        raise UpdateError(f"could not evaluate {path}: {result.stderr.strip()}")
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise UpdateError(f"Nix returned invalid JSON for {path}") from error
    if not isinstance(data, dict):
        raise UpdateError(f"Nix metadata in {path} is not an attribute set")
    return data


def _validate_registry(registry: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    latest = registry.get("latest")
    releases = registry.get("releases")
    if not isinstance(latest, str) or not isinstance(releases, dict):
        raise UpdateError("Blood release registry must contain latest and releases")
    if latest not in releases:
        raise UpdateError(f"Blood release registry latest {latest} is not retained")
    for version, release in releases.items():
        version_tuple(version)
        if not isinstance(release, dict) or release.get("version") != version:
            raise UpdateError(f"Blood release registry record does not match {version}")
    return latest, releases


def _baseline_package_text() -> str:
    zero_hash = hex_to_sri("00" * 32)
    return f'''{{
  stdenvNoCC,
}}
let
  version = "0.0.0";
  sourceRev = "0000000000000000000000000000000000000000";
  sourceHash = "{zero_hash}";
  sources = {{
    x86_64-linux = {{
      arch = "x86_64";
      hash = "{zero_hash}";
    }};
    aarch64-linux = {{
      arch = "arm64";
      hash = "{zero_hash}";
    }};
  }};
in
stdenvNoCC.mkDerivation {{
  pname = "blood";
  passthru = {{
    bloodPackageLockSchema = {PACKAGE_LOCK_SCHEMA};
    bloodPackageCacheSchema = {PACKAGE_CACHE_SCHEMA};
    bloodPackageGitReceiptDomain = "{PACKAGE_GIT_RECEIPT_DOMAIN}";
    bloodPackageTagReceiptDomain = "{PACKAGE_TAG_RECEIPT_DOMAIN}";
    bloodPackageWorkspaceReceiptDomain = "{PACKAGE_WORKSPACE_RECEIPT_DOMAIN}";
  }};
}}
'''


def _record_from_proposal(proposal: Proposal) -> dict[str, Any]:
    assets = {asset.system: asset for asset in proposal.assets}
    if set(assets) != set(REQUIRED_ASSETS):
        raise UpdateError("validated Blood release does not contain both supported archives")
    sources = {
        system: {"arch": arch, "hash": assets[system].sri}
        for system, (arch, _) in REQUIRED_ASSETS.items()
    }
    return {
        "version": proposal.new_version,
        "sourceRev": proposal.source_rev,
        "sourceHash": proposal.source_hash,
        "sources": sources,
        "llvmMajor": PACKAGE_LLVM_MAJOR,
        "bloodPackageLockSchema": PACKAGE_LOCK_SCHEMA,
        "bloodPackageCacheSchema": PACKAGE_CACHE_SCHEMA,
        "bloodPackageGitReceiptDomain": PACKAGE_GIT_RECEIPT_DOMAIN,
        "bloodPackageTagReceiptDomain": PACKAGE_TAG_RECEIPT_DOMAIN,
        "bloodPackageWorkspaceReceiptDomain": PACKAGE_WORKSPACE_RECEIPT_DOMAIN,
    }


def _render_release_nix(release: dict[str, Any]) -> str:
    lines = [
        "{",
        f'  version = "{release["version"]}";',
        f'  sourceRev = "{release["sourceRev"]}";',
        f'  sourceHash = "{release["sourceHash"]}";',
        "  sources = {",
    ]
    for system, (arch, _) in REQUIRED_ASSETS.items():
        source = release["sources"][system]
        lines.extend(
            [
                f"    {system} = {{",
                f'      arch = "{arch}";',
                f'      hash = "{source["hash"]}";',
                "    };",
            ]
        )
    lines.extend(
        [
            "  };",
            f'  llvmMajor = {release["llvmMajor"]};',
            f'  bloodPackageLockSchema = {release["bloodPackageLockSchema"]};',
            f'  bloodPackageCacheSchema = {release["bloodPackageCacheSchema"]};',
            f'  bloodPackageGitReceiptDomain = "{release["bloodPackageGitReceiptDomain"]}";',
            f'  bloodPackageTagReceiptDomain = "{release["bloodPackageTagReceiptDomain"]}";',
            f'  bloodPackageWorkspaceReceiptDomain = "{release["bloodPackageWorkspaceReceiptDomain"]}";',
            "}",
            "",
        ]
    )
    return "\n".join(lines)


def _update_registry_text(text: str, version: str, latest: str) -> str:
    version_tuple(version)
    version_tuple(latest)
    release_blocks = list(
        re.finditer(r"(?ms)(^    releases = \{\n)(.*?)(^    \};)", text)
    )
    if len(release_blocks) != 1:
        raise UpdateError("expected exactly one releases block in versions.nix")
    block = release_blocks[0]
    entry_pattern = re.compile(
        r'^      "([0-9]+\.[0-9]+\.[0-9]+)" = import \.\/versions\/([0-9]+\.[0-9]+\.[0-9]+)\.nix;$'
    )
    entries: dict[str, str] = {}
    for line in block.group(2).splitlines():
        if not line.strip():
            continue
        match = entry_pattern.fullmatch(line)
        if match is None or match.group(1) != match.group(2):
            raise UpdateError("versions.nix contains an unsupported release entry")
        key = match.group(1)
        if key in entries:
            raise UpdateError(f"versions.nix contains duplicate release {key}")
        entries[key] = line
    entries.setdefault(version, f'      "{version}" = import ./versions/{version}.nix;')
    body = "\n".join(entries[key] for key in sorted(entries, key=version_tuple))
    if body:
        body += "\n"
    updated = text[: block.start(2)] + body + text[block.end(2) :]
    latest_pattern = re.compile(r'(?m)^    latest = "[0-9]+\.[0-9]+\.[0-9]+";$')
    latest_matches = list(latest_pattern.finditer(updated))
    if len(latest_matches) != 1:
        raise UpdateError("expected exactly one latest pointer in versions.nix")
    latest_line = f'    latest = "{latest}";'
    match = latest_matches[0]
    return updated[: match.start()] + latest_line + updated[match.end() :]


def _registry_lock(path: Path):
    identity = hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()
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
                before,
                after,
                fromfile=str(path) if previous is not None else "/dev/null",
                tofile=str(path),
            )
        )
    return "".join(output)


def _run_registry_update(
    mode: str,
    registry_file: Path,
    versions_dir: Path,
    tag: str | None,
    keep_latest: bool,
    *,
    release_fetcher: Any,
    read_asset: Any,
    hash_asset: Any,
    source_identity: Any,
    registry_loader: Any,
    release_loader: Any,
) -> dict[str, Any]:
    registry_file = registry_file.resolve()
    versions_dir = versions_dir.resolve()
    original_registry = registry_file.read_bytes()
    try:
        registry_text = original_registry.decode("utf-8")
    except UnicodeDecodeError as error:
        raise UpdateError("versions.nix is not UTF-8") from error
    latest, releases = _validate_registry(registry_loader(registry_file))
    release = release_fetcher(tag)
    release_tag = release.get("tag_name")
    if not isinstance(release_tag, str):
        raise UpdateError("release has no valid tag_name")
    version = release_version(release_tag)
    version_file = versions_dir / f"{version}.nix"
    original_version_file = version_file.read_bytes() if version_file.exists() else None
    proposal = prepare_update(
        _baseline_package_text(),
        release,
        read_asset=read_asset,
        hash_asset=hash_asset,
        source_identity=source_identity,
    )
    candidate = _record_from_proposal(proposal)
    existing = releases.get(version)
    if existing is not None and existing != candidate:
        raise UpdateError(
            f"retained Blood release {version} has different pins; refusing to overwrite it"
        )
    if existing is None and original_version_file is not None:
        try:
            stored = release_loader(version_file)
        except UpdateError:
            raise
        if stored != candidate:
            raise UpdateError(
                f"unregistered release file {version_file} has different pins; refusing to overwrite it"
            )
    latest_after = latest
    if not keep_latest and version_tuple(version) > version_tuple(latest):
        latest_after = version
    updated_registry = _update_registry_text(registry_text, version, latest_after)
    changes: dict[Path, str] = {}
    snapshots: dict[Path, bytes | None] = {registry_file: original_registry}
    if existing is None and original_version_file is None:
        changes[version_file] = _render_release_nix(candidate)
        snapshots[version_file] = None
    if updated_registry != registry_text:
        changes[registry_file] = updated_registry
    diff = _diff_changes(changes, snapshots)
    status = "updated" if mode == "apply" and changes else "update-available" if changes else "no-update"
    if mode == "apply" and changes:
        _atomic_publish(changes, snapshots)
    relative_changes = []
    root = Path(__file__).resolve().parents[2]
    for path in changes:
        try:
            relative_changes.append(str(path.relative_to(root)))
        except ValueError:
            relative_changes.append(str(path))
    relative_changes.sort()
    return {
        "status": status,
        "old_version": latest,
        "new_version": version,
        "latest_after": latest_after,
        "keep_latest": keep_latest,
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
        "changed_files": relative_changes,
        "diff": diff,
    }


def run_registry_update(
    mode: str,
    registry_file: Path,
    versions_dir: Path,
    tag: str | None,
    *,
    keep_latest: bool = False,
    release_fetcher: Any = None,
    read_asset: Any = None,
    hash_asset: Any = None,
    source_identity: Any = None,
    registry_loader: Any = None,
    release_loader: Any = None,
) -> dict[str, Any]:
    if mode not in {"check", "dry-run", "apply"}:
        raise UpdateError(f"unsupported update mode: {mode}")
    if tag is not None:
        release_version(tag)
    if release_fetcher is None:
        release_fetcher = fetch_release
    if read_asset is None:
        read_asset = lambda url: _fetch(url, api=False, max_bytes=MAX_CHECKSUM_BYTES)
    if hash_asset is None:
        hash_asset = lambda url: _fetch(url, api=False, hash_only=True)
    if source_identity is None:
        source_identity = fetch_source_identity
    if registry_loader is None:
        registry_loader = _eval_nix_json
    if release_loader is None:
        release_loader = _eval_nix_json
    lock = _registry_lock(registry_file)
    try:
        return _run_registry_update(
            mode,
            registry_file,
            versions_dir,
            tag,
            keep_latest,
            release_fetcher=release_fetcher,
            read_asset=read_asset,
            hash_asset=hash_asset,
            source_identity=source_identity,
            registry_loader=registry_loader,
            release_loader=release_loader,
        )
    finally:
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify and append Blood release pins."
    )
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--check", action="store_const", const="check", dest="mode")
    modes.add_argument("--dry-run", action="store_const", const="dry-run", dest="mode")
    modes.add_argument("--apply", action="store_const", const="apply", dest="mode")
    parser.add_argument("--tag", help="select one exact upstream tag, such as v0.0.29")
    parser.add_argument(
        "--keep-latest",
        action="store_true",
        help="append the release without changing the registry latest pointer",
    )
    root = Path(__file__).resolve().parents[2]
    parser.add_argument(
        "--registry-file",
        type=Path,
        default=root / "packages/blood/versions.nix",
    )
    parser.add_argument(
        "--versions-dir",
        type=Path,
        default=root / "packages/blood/versions",
    )
    args = parser.parse_args(argv)
    try:
        result = run_registry_update(
            args.mode,
            args.registry_file,
            args.versions_dir,
            args.tag,
            keep_latest=args.keep_latest,
        )
    except (OSError, UpdateError) as error:
        print(
            json.dumps({"status": "error", "error": str(error)}, indent=2),
            file=sys.stderr,
        )
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
