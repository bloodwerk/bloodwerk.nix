#!/usr/bin/env python3
"""Generate capability catalog from committed Blood manifests."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.blood_registry import RegistryError, load_registry  # noqa: E402

BEGIN = "<!-- BEGIN GENERATED BLOOD CATALOG -->"
END = "<!-- END GENERATED BLOOD CATALOG -->"


def capability_summary(capabilities: dict[str, object]) -> str:
    if not capabilities.get("packageBuilder"):
        return "compiler only"
    offline = "offline builds" if capabilities.get("offlineBuilds") else "builder"
    return (
        f"{offline}; lock {capabilities.get('lockSchemas')}; "
        f"cache {capabilities.get('cacheSchemas')}"
    )


def render_full_catalog() -> str:
    registry = load_registry(ROOT / "packages/blood/versions")
    lines = [
        "# Generated Blood capability catalog",
        "",
        "Generated from `packages/blood/versions/*.json` by `scripts/generate-blood-catalog.py`. Do not edit by hand.",
        "",
        f"Registry latest: `{registry['latest']}`.",
        "",
        "## Compiler releases",
        "",
        "| Version | Channel | Source commit | x86_64-linux | aarch64-linux |",
        "| --- | --- | --- | --- | --- |",
    ]
    for version in registry["ordered"]:
        release = registry["releases"][version]
        cells = []
        for system in ("x86_64-linux", "aarch64-linux"):
            platform = release["platforms"].get(system)
            cells.append("unavailable" if platform is None else "available")
        lines.append(
            f"| {version} | {release['channel']} | `{release['source']['rev']}` | {cells[0]} | {cells[1]} |"
        )
    lines.extend(
        [
            "",
            "## Capability matrix",
            "",
            "| Version | System | Capability | Lock schemas | Cache schemas |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for version in registry["ordered"]:
        release = registry["releases"][version]
        for system, platform in sorted(release["platforms"].items()):
            capabilities = platform["capabilities"]
            lines.append(
                f"| {version} | {system} | {capability_summary(capabilities)} | "
                f"{capabilities.get('lockSchemas')} | {capabilities.get('cacheSchemas')} |"
            )
    lines.extend(["", "## Incompatibilities", ""])
    any_incompatibility = False
    for version in registry["ordered"]:
        release = registry["releases"][version]
        for item in release["incompatibilities"]:
            any_incompatibility = True
            lines.append(f"- {version} on {item['platform']}: {item['reason']}")
    if not any_incompatibility:
        lines.append("No per-release incompatibilities are recorded.")
    lines.extend(["", "## Pins and provenance", ""])
    for version in registry["ordered"]:
        release = registry["releases"][version]
        lines.append(f"### {version}")
        lines.append("")
        lines.append(f"- Source archive: `{release['source']['hash']}` at `{release['source']['rev']}`")
        lines.append(f"- Release metadata: {release['provenance']['releaseUrl']}")
        for system, platform in sorted(release["platforms"].items()):
            lines.append(f"- {system} archive: `{platform['hash']}` from {platform['url']}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_readme_table() -> str:
    registry = load_registry(ROOT / "packages/blood/versions")
    lines = [
        BEGIN,
        "",
        "| Version | x86_64-linux | aarch64-linux | Package builder |",
        "| --- | --- | --- | --- |",
    ]
    for version in registry["ordered"]:
        release = registry["releases"][version]
        available = []
        builders = []
        for system in ("x86_64-linux", "aarch64-linux"):
            platform = release["platforms"].get(system)
            available.append("yes" if platform else "no")
            if platform and platform["capabilities"].get("packageBuilder"):
                builders.append(system)
        builder_text = ", ".join(builders) if builders else "compiler only"
        lines.append(
            f"| {version} | {available[0]} | {available[1]} | {builder_text} |"
        )
    lines.extend(
        [
            "",
            f"Registry latest: `{registry['latest']}`. Full pins and protocol details: [docs/capabilities.md](docs/capabilities.md).",
            "",
            END,
        ]
    )
    return "\n".join(lines)


def update_marked_file(path: Path, content: str) -> bool:
    text = path.read_text(encoding="utf-8")
    start = text.find(BEGIN)
    end = text.find(END)
    if start == -1 or end == -1 or end < start:
        raise SystemExit(f"missing generated catalog markers in {path}")
    updated = text[:start] + content + text[end + len(END):]
    if updated == text:
        return False
    path.write_text(updated, encoding="utf-8")
    return True


def main() -> int:
    try:
        full = render_full_catalog()
        table = render_readme_table()
    except (OSError, RegistryError) as error:
        print(f"catalog generation failed: {error}", file=sys.stderr)
        return 1
    catalog_path = ROOT / "docs/capabilities.md"
    old = catalog_path.read_text(encoding="utf-8") if catalog_path.exists() else None
    if old != full:
        catalog_path.write_text(full, encoding="utf-8")
    changed = update_marked_file(ROOT / "README.md", table)
    print(
        f"{'Updated' if old != full or changed else 'No changes to'} "
        "docs/capabilities.md and README catalog"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
