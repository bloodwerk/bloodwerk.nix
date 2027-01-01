#!/usr/bin/env python3
"""Validate the committed Blood manifest directory without network access."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.blood_registry import RegistryError, load_registry  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--versions-dir",
        type=Path,
        default=ROOT / "packages/blood/versions",
    )
    args = parser.parse_args()
    try:
        registry = load_registry(args.versions_dir)
    except (OSError, RegistryError) as error:
        print(f"Blood registry error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(registry, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
