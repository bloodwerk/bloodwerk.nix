# Implementation report

Task: implement all phases A-G of the Bloodwerk versioned-toolchain brief at checkout base `e63a5b502e8e4bae18679b2987d409d894dbaf17`. No push, merge, release publication, paid infrastructure or external cache trust change was performed.

## Commits

- `8ac6bef` blood: add pinned developer templates
- `bb5a78f` blood: implement verified JSON registry and updater
- `2440980` blood: gate builder capabilities and test older releases
- `fba67c8` ci: validate Blood manifests and native release boundaries
- Documentation/catalog commit: the commit containing this report and generated catalog (`git log -1 -- docs/implementation-report.md`)

## Imported releases and capability matrix

Three independently source/checksum-verified releases coexist in `packages/blood/versions/`: 0.0.28, 0.0.29 and 0.0.30. All have committed immutable source revisions/hashes and Linux x86_64/aarch64 archive pins with package builder/offline capabilities based on verified schema 1, cache schema 3 and receipt domains.

| Release | x86_64-linux native | aarch64-linux native | Builder/offline flags |
| --- | --- | --- | --- |
| 0.0.28 | build, derivation install check and clean-HOME smoke passed | required CI job, not run on this host | enabled for both manifest platforms |
| 0.0.29 | build, derivation install check and clean-HOME smoke passed | required CI job, not run on this host | enabled for both manifest platforms |
| 0.0.30 | build, derivation install check and clean-HOME smoke passed | required CI job, not run on this host | enabled for both manifest platforms |

Native aarch64-linux and Apple Silicon execution are **not claimed** from this x86_64-linux host. `.github/workflows/ci.yml` now requires native `ubuntu-24.04-arm` oldest/newest smoke and builder checks; the workflow has not been executed remotely as part of this local task. Do not merge before those native jobs pass. `aarch64-darwin` has no manifest/output; its compiler and builder support are blocked per [Apple Silicon](apple-silicon.md). Linux before 0.0.24 and unimported 0.0.25-0.0.27 are excluded; backfill refuses pre-0.0.24.

## Actual public API

- `packages.${system}`: `blood`, `blood_latest`, `blood-latest`, `blood_0_0_28`/`blood_0_0_29`/`blood_0_0_30`, matching `blood-0.0.28`/`blood-0.0.29`/`blood-0.0.30`, and `default` (same derivation as latest default). Only `x86_64-linux` and `aarch64-linux` expose compiler packages. Executables remain `blood` and `blood-dev` with `meta.mainProgram = "blood"`; `nix run` works through package metadata. Existing `apps`, `devShells`, `checks`, `lib` and overlay names are preserved.
- Overlay: same aliases, plus `bloodVersions."<version>"` and `buildBloodPackage`. It uses the caller's `pkgs`; aliases/overlay/flake derivations have asserted equal drvPaths for the same package set.
- `buildBloodPackage`: existing entry-point arguments plus `blood`/`compiler` selection. Default remains `pkgs.blood`. Selected compiler source/commit, lock/cache schemas, receipt domains and dependency cache derivation are propagated; compiler-only or mismatched compilers fail early with version/host/reason. No implicit fallback to latest.
- New flake outputs: `templates.default`, `templates.application`, `templates.library`.
- Registry/scripts: `scripts/blood_registry.py`, `scripts/validate-blood-registry.py`, `scripts/updater/blood.py`, `packages/blood/update.py` CLI with `--check`, `--apply`, `--tag`, `--backfill`, `--verify-all`, `--remote`, `--list`, `--dry-run`, `--enable-builder`.

## Changes and rationale

- Replaced handwritten per-release Nix records with strict JSON manifests and `schema.json`; one shared data source is validated offline by both Nix and Python. Validation rejects duplicate JSON keys, malformed/leading-zero versions, filename mismatch, non-official URLs, bad hashes, unknown fields/systems/platforms, fake capability combinations and unsupported schema/domains.
- Added host-filtered numerical latest resolution and aliases without evaluation-time network access. Forced registry validation reads every manifest; `blood-registry-tests` runs the offline Python suite during `nix flake check`.
- Rebuilt updater around additive JSON manifests: paginated discovery, draft/prerelease exclusion, annotated tag resolution, source archive validation before hashing, archive/checksum cross-checks, deterministic canonical JSON, multi-file atomic rollback, conflict failure, backfill planning/application without downgrading latest and old-Linux refusal. New manifests stay compiler-only unless `--enable-builder` is explicitly passed after validation.
- Strengthened builder gates with explicit capability/compiler/host diagnostics while preserving explicit compiler metadata and offline dependency preparation. Added older 0.0.28 application/library fixtures, compiler-only rejection and isolated dependency cache drvPath assertions.
- Updated CI/readme workflows for JSON validation, generated docs and native oldest/newest boundaries and least-privilege existing credential separation.
- Added three tested pinned templates and generated capability catalog from manifests; documented usage, migration, maintenance, correction/withdrawal, Apple Silicon blockers and optional signed cache feasibility without enabling one.

## Verification provenance

Host `x86_64-linux`, Nix 2.34.9, checkout base above. Commands run locally:

- `python3 -m unittest discover -s tests -q` -> 49 tests OK (also inside `nix flake check` check `blood-registry-tests`).
- `python3 scripts/validate-blood-registry.py` -> exit 0.
- `python3 packages/blood/update.py --verify-all` and `--list` -> exit 0.
- `nix flake show --all-systems --json` -> exit 0; asserted `aarch64-darwin` absent from packages.
- `nix flake check --no-build --all-systems` -> all checks evaluated; `nix flake check --show-trace --print-build-logs` on x86_64-linux -> all checks passed.
- `nix build --no-link .#checks.x86_64-linux.build-blood-package .#checks.x86_64-linux.blood-lock-reader .#checks.x86_64-linux.blood-versioned-packages` -> exit 0.
- Built `.#blood_0_0_28`, `.#blood_0_0_29`, `.#blood_0_0_30`; ran `scripts/smoke-blood.sh` for each with clean HOME/XDG/cache outside checkout and `BLOOD_OFFLINE=1` -> all passed native x86_64 standard-library check/test/build/run, Nix linkage, unavailable-toolchain and invalid-source checks.
- Initialized all three templates in temporary Git repositories with `nix flake init -t path:<repo>#<template>`, resolved inputs with `--override-input bloodwerk path:<repo>`, ran dev-shell `blood --version` (0.0.30), `nix flake check`, application `nix run`/output and library file check -> all passed.
- `nix fmt` -> 0 files changed on final run; generators `scripts/generate-package-docs.py` and `scripts/generate-blood-catalog.py` are idempotent; `git diff --check` -> exit 0.

Skipped or not executed: native aarch64-linux commands (runner unavailable locally; configured in CI), native macOS commands, GitHub Actions remote execution and remote template URL resolution against a published revision (templates tested with local input override), live remote `--verify-all --remote` (unit tests mock network and run offline; no need to re-download), upstream signatures/attestations (not verified upstream).

## Deviations and compatibility notes

- The old `packages/blood/versions/*.nix` files were replaced by JSON; `versions.nix` remains the Nix loader but returns a normalized registry shape. Internal old fields such as `sourceRev`/`sources` moved under `source`/`platforms`.
- Existing package names are preserved and brief dash aliases were added. Derivation paths are deterministic for a given package set but byte-identical closures with the pre-migration tree are not claimed; default build behavior and outputs were exercised.
- Updater `--keep-latest` is retained as a deprecated no-op because latest is derived numerically; `--registry-file` was removed in favor of `--versions-dir`.
- The brief's illustrative 0.0.28 manifest was not assumed; actual pins and provenance were verified from official metadata/source and retained pins. No reference code was copied (reference had no detected license).

## Remaining blockers and recommended follow-up PRs

1. Run GitHub Actions on a branch to obtain native `aarch64-linux` compiler/builder evidence and publish/merge only after required checks pass.
2. Native Apple Silicon compiler work, then separate builder work, following [apple-silicon.md](apple-silicon.md); no Darwin support is advertised yet.
3. Optional P2 signed binary cache remains proposed only; see [binary-cache.md](binary-cache.md).
4. Optional reviewed backfill of 0.0.25-0.0.27 or evidence for pre-0.0.24 after native standard-library tests; optional workspace template after verified workspace contract.
5. If independent authenticity is required, add upstream signature attestation verification rather than treating checksums as signatures.
