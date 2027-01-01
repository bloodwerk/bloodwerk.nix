"""Strict offline loader and validator for Blood release manifests."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
VERSION_RE = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", re.ASCII)
COMMIT_RE = re.compile(r"[0-9a-f]{40}", re.ASCII)
SRI_RE = re.compile(r"sha256-[A-Za-z0-9+/]{43}=", re.ASCII)
SYSTEM_ASSETS = {
    "x86_64-linux": "linux-x86_64",
    "aarch64-linux": "linux-arm64",
    "aarch64-darwin": "macos-arm64",
}
SUPPORTED_LOCK_SCHEMAS = [1]
SUPPORTED_CACHE_SCHEMAS = [3]
SUPPORTED_GIT_DOMAIN = "blood.pkg.git.v3"
SUPPORTED_TAG_DOMAIN = "blood.pkg.tag.v1"
SUPPORTED_WORKSPACE_DOMAIN = "blood.pkg.ws-member.v2"
TOP_FIELDS = {
    "schemaVersion",
    "version",
    "tag",
    "channel",
    "source",
    "platforms",
    "llvmMajor",
    "incompatibilities",
    "provenance",
}
CAPABILITY_FIELDS = {
    "packageBuilder",
    "offlineBuilds",
    "lockSchemas",
    "cacheSchemas",
    "gitReceiptDomain",
    "tagReceiptDomain",
    "workspaceReceiptDomain",
}
PLATFORM_FIELDS = {"url", "hash", "capabilities"}
SOURCE_FIELDS = {"rev", "hash"}
PROVENANCE_FIELDS = {"releaseUrl", "tag", "checksumFile", "sourceIdentity"}


class RegistryError(ValueError):
    """Raised when a manifest or registry violates the offline schema."""


def version_tuple(version: str) -> tuple[int, int, int]:
    if not isinstance(version, str) or VERSION_RE.fullmatch(version) is None:
        raise RegistryError(f"invalid stable numeric version: {version!r}")
    return tuple(int(part) for part in version.split("."))  # type: ignore[return-value]


def _object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise RegistryError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def strict_json_loads(text: str) -> Any:
    try:
        return json.loads(text, object_pairs_hook=_object_pairs)
    except json.JSONDecodeError as error:
        raise RegistryError(f"malformed JSON: {error}") from error


def canonical_json(data: Any) -> str:
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _expect_object(value: Any, label: str, required: set[str], allowed: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise RegistryError(f"{label} must be an object")
    unknown = set(value) - allowed
    if unknown:
        raise RegistryError(f"{label} has unknown fields: {', '.join(sorted(unknown))}")
    missing = required - set(value)
    if missing:
        raise RegistryError(f"{label} is missing fields: {', '.join(sorted(missing))}")
    return value


def expected_asset_url(version: str, system: str) -> str:
    return (
        "https://github.com/anomalyco/blood/releases/download/"
        f"v{version}/blood-{version}-{SYSTEM_ASSETS[system]}.tar.gz"
    )


def _validate_capabilities(value: Any, label: str) -> dict[str, Any]:
    caps = _expect_object(value, label, set(), CAPABILITY_FIELDS)
    result: dict[str, Any] = {
        "packageBuilder": False,
        "offlineBuilds": False,
        "lockSchemas": [],
        "cacheSchemas": [],
        "gitReceiptDomain": "",
        "tagReceiptDomain": "",
        "workspaceReceiptDomain": "",
    }
    result.update(caps)
    for name in ("packageBuilder", "offlineBuilds"):
        if not isinstance(result[name], bool):
            raise RegistryError(f"{label}.{name} must be a boolean")
    for name in ("lockSchemas", "cacheSchemas"):
        schemas = result[name]
        if not isinstance(schemas, list) or any(
            not isinstance(item, int) or isinstance(item, bool) or item <= 0
            for item in schemas
        ):
            raise RegistryError(f"{label}.{name} must be a list of positive integers")
        if len(set(schemas)) != len(schemas):
            raise RegistryError(f"{label}.{name} contains duplicates")
    if result["lockSchemas"] and any(
        item not in SUPPORTED_LOCK_SCHEMAS for item in result["lockSchemas"]
    ):
        raise RegistryError(f"{label}.lockSchemas contains an unsupported schema")
    if result["cacheSchemas"] and any(
        item not in SUPPORTED_CACHE_SCHEMAS for item in result["cacheSchemas"]
    ):
        raise RegistryError(f"{label}.cacheSchemas contains an unsupported schema")
    for name in ("gitReceiptDomain", "tagReceiptDomain", "workspaceReceiptDomain"):
        if not isinstance(result[name], str):
            raise RegistryError(f"{label}.{name} must be a string")
    if result["gitReceiptDomain"] not in ("", SUPPORTED_GIT_DOMAIN):
        raise RegistryError(f"{label}.gitReceiptDomain is not a supported receipt domain")
    if result["tagReceiptDomain"] not in ("", SUPPORTED_TAG_DOMAIN):
        raise RegistryError(f"{label}.tagReceiptDomain is not a supported receipt domain")
    if result["workspaceReceiptDomain"] not in ("", SUPPORTED_WORKSPACE_DOMAIN):
        raise RegistryError(f"{label}.workspaceReceiptDomain is not a supported receipt domain")
    if result["offlineBuilds"] and not result["packageBuilder"]:
        raise RegistryError(f"{label}.offlineBuilds requires packageBuilder")
    if result["packageBuilder"]:
        expected = {
            "lockSchemas": SUPPORTED_LOCK_SCHEMAS,
            "cacheSchemas": SUPPORTED_CACHE_SCHEMAS,
            "gitReceiptDomain": SUPPORTED_GIT_DOMAIN,
            "tagReceiptDomain": SUPPORTED_TAG_DOMAIN,
            "workspaceReceiptDomain": SUPPORTED_WORKSPACE_DOMAIN,
        }
        for name, required in expected.items():
            if result[name] != required:
                raise RegistryError(
                    f"{label}.{name} must be {required!r} when packageBuilder is enabled"
                )
    return result


def validate_manifest(data: Any, filename: str | None = None) -> dict[str, Any]:
    manifest = _expect_object(data, "manifest", TOP_FIELDS, TOP_FIELDS)
    schema = manifest["schemaVersion"]
    if not isinstance(schema, int) or isinstance(schema, bool) or schema != SCHEMA_VERSION:
        raise RegistryError(f"unsupported schemaVersion: {schema!r}")
    version = manifest["version"]
    version_tuple(version)
    if filename is not None and filename != f"{version}.json":
        raise RegistryError(f"filename {filename!r} does not match version {version}")
    if manifest["tag"] != f"v{version}":
        raise RegistryError("tag must be v followed by version")
    if manifest["channel"] != "stable":
        raise RegistryError("channel must be stable")
    source = _expect_object(manifest["source"], "source", SOURCE_FIELDS, SOURCE_FIELDS)
    if not isinstance(source["rev"], str) or COMMIT_RE.fullmatch(source["rev"]) is None:
        raise RegistryError("source.rev must be a full lower-case 40-character commit")
    if not isinstance(source["hash"], str) or SRI_RE.fullmatch(source["hash"]) is None:
        raise RegistryError("source.hash must be an SRI SHA-256 hash")
    llvm = manifest["llvmMajor"]
    if not isinstance(llvm, int) or isinstance(llvm, bool) or llvm <= 0:
        raise RegistryError("llvmMajor must be a positive integer")

    platforms = manifest["platforms"]
    if not isinstance(platforms, dict) or not platforms:
        raise RegistryError("platforms must be a non-empty object")
    normalized_platforms: dict[str, Any] = {}
    for system, raw_platform in platforms.items():
        if system not in SYSTEM_ASSETS:
            raise RegistryError(f"unknown or unsupported Nix system: {system}")
        platform = _expect_object(raw_platform, f"platforms.{system}", PLATFORM_FIELDS, PLATFORM_FIELDS)
        if platform["url"] != expected_asset_url(version, system):
            raise RegistryError(f"platforms.{system}.url is not the official release asset URL")
        if not isinstance(platform["hash"], str) or SRI_RE.fullmatch(platform["hash"]) is None:
            raise RegistryError(f"platforms.{system}.hash must be an SRI SHA-256 archive hash")
        normalized_platforms[system] = {
            "url": platform["url"],
            "hash": platform["hash"],
            "capabilities": _validate_capabilities(
                platform["capabilities"], f"platforms.{system}.capabilities"
            ),
        }

    incompatibilities = manifest["incompatibilities"]
    if not isinstance(incompatibilities, list):
        raise RegistryError("incompatibilities must be a list")
    normalized_incompatibilities: list[dict[str, str]] = []
    for index, entry in enumerate(incompatibilities):
        item = _expect_object(
            entry, f"incompatibilities[{index}]", {"platform", "reason"}, {"platform", "reason"}
        )
        if item["platform"] not in SYSTEM_ASSETS:
            raise RegistryError(f"incompatibilities[{index}].platform is not a known system")
        if not isinstance(item["reason"], str) or not item["reason"]:
            raise RegistryError(f"incompatibilities[{index}].reason must be a non-empty string")
        normalized_incompatibilities.append({"platform": item["platform"], "reason": item["reason"]})

    provenance = _expect_object(manifest["provenance"], "provenance", PROVENANCE_FIELDS, PROVENANCE_FIELDS)
    if provenance["releaseUrl"] != f"https://github.com/anomalyco/blood/releases/tag/v{version}":
        raise RegistryError("provenance.releaseUrl must match the official release tag")
    if provenance["tag"] != f"v{version}":
        raise RegistryError("provenance.tag must match the release tag")
    if provenance["checksumFile"] != "SHA256SUMS.txt":
        raise RegistryError("provenance.checksumFile must be SHA256SUMS.txt")
    if not isinstance(provenance["sourceIdentity"], str) or not provenance["sourceIdentity"]:
        raise RegistryError("provenance.sourceIdentity must be a non-empty string")

    normalized = dict(manifest)
    normalized["source"] = {"rev": source["rev"], "hash": source["hash"]}
    normalized["platforms"] = normalized_platforms
    normalized["incompatibilities"] = normalized_incompatibilities
    return normalized


def load_registry(versions_dir: Path) -> dict[str, Any]:
    if not versions_dir.is_dir():
        raise RegistryError(f"manifest directory does not exist: {versions_dir}")
    files: list[str] = []
    for entry in sorted(versions_dir.iterdir(), key=lambda path: path.name):
        if entry.name == "schema.json":
            if not entry.is_file():
                raise RegistryError("schema.json must be a regular file")
            continue
        if not entry.is_file() or not entry.name.endswith(".json"):
            raise RegistryError(f"unexpected file in manifest directory: {entry.name}")
        files.append(entry.name)
    if not files:
        raise RegistryError("manifest directory has no releases")
    releases: dict[str, dict[str, Any]] = {}
    for filename in files:
        raw = strict_json_loads(Path(versions_dir, filename).read_text(encoding="utf-8"))
        manifest = validate_manifest(raw, filename)
        version = manifest["version"]
        if version in releases:
            raise RegistryError(f"duplicate release version: {version}")
        releases[version] = manifest
    ordered = sorted(releases, key=version_tuple)
    return {"releases": releases, "ordered": ordered, "latest": ordered[-1]}


def host_versions(registry: dict[str, Any], system: str) -> list[str]:
    return [version for version in registry["ordered"] if system in registry["releases"][version]["platforms"]]
