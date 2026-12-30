#!/usr/bin/env python3
"""CLI entry point for the Blood release updater."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.updater.blood import main

if __name__ == "__main__":
    raise SystemExit(main())
