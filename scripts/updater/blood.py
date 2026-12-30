"""Secure release discovery and atomic hash updates for Blood."""

from __future__ import annotations

import argparse
import base64
import difflib
import hashlib
import json
import os
import re
import sys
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
RELEASES = "https://github.com/anomalyco/blood/releases"
VERSION_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+", re.ASCII)
HEX_RE = re.compile(r"[0-9a-fA-F]{64}", re.ASCII)
CHECKSUM_RE = re.compile(r"([0-9a-fA-F]{64})[ \t]+[* ]?([A-Za-z0-9][A-Za-z0-9._+-]*)", re.ASCII)
REQUIRED_ASSETS = {
    "x86_64-linux": ("x86_64", "linux-x86_64"),
    "aarch64-linux": ("arm64", "linux-arm64"),
}
ASSET_HOSTS = {"github.com", "release-assets.githubusercontent.com"}
API_HOSTS = {"api.github.com"}
REQUEST_TIMEOUT = 30
MAX_CHECKSUM_BYTES = 1_000_000
MAX_ARCHIVE_BYTES = 2 * 1024 * 1024 * 1024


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
    hash_only: bool = False,
    max_bytes: int | None = None,
    timeout: int = REQUEST_TIMEOUT,
) -> bytes | str:
    allowed_hosts = API_HOSTS if api else ASSET_HOSTS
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
        raise UpdateError(f"release {tag} is a prerelease or has invalid prerelease metadata")
    if release.get("tag_name") != tag:
        raise UpdateError(f"GitHub returned a different tag than requested: {release.get('tag_name')!r}")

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
            raise UpdateError(f"expected exactly one release asset named {name}, found {count}")

    for name, asset in selected.items():
        expected_url = f"https://github.com/anomalyco/blood/releases/download/{tag}/{name}"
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
            digest_bytes = base64.b64decode(hash_fields[0].removeprefix("sha256-"), validate=True)
        except ValueError as error:
            raise UpdateError(f"invalid SRI hash for {system}") from error
        if len(digest_bytes) != 32:
            raise UpdateError(f"invalid SRI hash for {system}")
        hashes[system] = hash_fields[0]
    return version, hashes


def rewrite_package(text: str, version: str, hashes: dict[str, str]) -> str:
    """Replace only the inline version and the two supported archive hashes."""
    version_tuple(version)
    if set(hashes) != set(REQUIRED_ASSETS):
        raise UpdateError("candidate does not contain exactly the supported system hashes")
    package_version_and_hashes(text)
    edits: list[tuple[int, int, str]] = []

    version_match = re.search(r'(?m)^  version = "([^"]+)";$', text)
    if version_match is None:
        raise UpdateError("missing inline version while preparing update")
    edits.append((version_match.start(1), version_match.end(1), version))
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
    return result


def prepare_update(
    package_text: str,
    release: dict[str, Any],
    *,
    read_asset: Any,
    hash_asset: Any,
) -> Proposal:
    """Validate release metadata and both raw archive hashes before proposing edits."""
    old_version, old_hashes = package_version_and_hashes(package_text)
    tag = release.get("tag_name")
    if not isinstance(tag, str):
        raise UpdateError("release has no valid tag_name")
    new_version = release_version(tag)
    current_order = version_tuple(old_version)
    candidate_order = version_tuple(new_version)
    release_url = f"{RELEASES}/tag/{tag}"

    assets = _release_assets(release, tag)
    if candidate_order < current_order:
        return Proposal("older-release", old_version, new_version, release_url, (), package_text)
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
            raise UpdateError(f"GitHub API digest disagrees with SHA256SUMS.txt for {name}")

        expected_sri = hex_to_sri(checksum)
        if candidate_order > current_order:
            actual_digest = hash_asset(str(asset["browser_download_url"]))
            if not isinstance(actual_digest, str) or HEX_RE.fullmatch(actual_digest) is None:
                raise UpdateError(f"could not calculate raw archive SHA-256 for {name}")
            if actual_digest.lower() != checksum:
                raise UpdateError(f"downloaded archive SHA-256 disagrees with SHA256SUMS.txt for {name}")
        elif expected_sri != old_hashes[system]:
            raise UpdateError(
                f"same-tag integrity anomaly for {name}: published digest differs from package.nix"
            )
        elif api_digest is None:
            actual_digest = hash_asset(str(asset["browser_download_url"]))
            if not isinstance(actual_digest, str) or actual_digest.lower() != checksum:
                raise UpdateError(f"same-tag integrity anomaly for {name}: archive digest changed")

        next_hashes[system] = expected_sri
        digests.append(AssetDigest(system, name, checksum, expected_sri, api_digest))

    updated_text = rewrite_package(package_text, new_version, next_hashes)
    status = "update-available" if candidate_order > current_order else "no-update"
    return Proposal(status, old_version, new_version, release_url, tuple(digests), updated_text)


def validate_changed_files(paths: list[str]) -> None:
    """Fail closed if an updater run would change anything outside package.nix."""
    if paths != ["packages/blood/package.nix"]:
        raise UpdateError(f"unexpected updater changed-file list: {paths!r}")


def _atomic_write(path: Path, text: str) -> None:
    mode = path.stat().st_mode & 0o777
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify and update Blood release pins.")
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--check", action="store_const", const="check", dest="mode")
    modes.add_argument("--dry-run", action="store_const", const="dry-run", dest="mode")
    modes.add_argument("--apply", action="store_const", const="apply", dest="mode")
    parser.add_argument("--tag", help="inspect one explicit upstream tag, such as v0.0.29")
    parser.add_argument(
        "--package-file",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "packages/blood/package.nix",
    )
    args = parser.parse_args(argv)
    try:
        result = run_update(args.mode, args.package_file, args.tag)
    except (OSError, UpdateError) as error:
        print(json.dumps({"status": "error", "error": str(error)}, indent=2), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
