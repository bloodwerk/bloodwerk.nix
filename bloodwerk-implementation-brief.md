# bloodwerk.nix — implementation brief

**Audience:** autonomous coding agent with checkout access. **Date:** 2026-12-30. **Target:** https://github.com/bloodwerk/bloodwerk.nix. **Upstream:** https://github.com/anomalyco/blood.

## Mission

Evolve the existing flake into a reliable Blood distribution for NixOS, NixOS-WSL and Linux developers. Automatically propose new upstream releases, verify all supported architectures, and retain reproducible historical revisions. Do not rewrite the repository or fork the compiler. Deliver small reviewable commits and a working update pipeline, not merely a design.

## 1. Observed baseline

The GitHub main branch was inspected on the date above. Re-read the current checkout and AGENTS.md before changing anything.

- `flake.nix` uses numtide/blueprint, nix-systems/default, nixpkgs-unstable, treefmt-nix and flake-parts; preserve the existing public outputs and lockfile.
- `packages/blood/package.nix` packages upstream 0.0.28 binary archives for x86_64-linux and aarch64-linux using `fetchurl`, with an inline version and two SRI hashes. It extracts into `$out/libexec/blood`, manually autoPatchelf-patches blood and blood-dev, and symlinks both into `$out/bin`. It disables automatic ELF patching and stripping.
- `packages/blood/default.nix` calls the derivation. `overlays/default.nix` exposes `pkgs.blood`.
- `.github/workflows/ci.yml` runs flake checks and builds enumerated packages on ubuntu-latest; `.github/workflows/readme-check.yml` exists. No release updater workflow was present in the workflow directory.
- `scripts/updater/` already has Python helpers for HTTP, versions, hashes, Nix and platforms. `devshell.nix` includes nix-update, jq, curl and other maintenance tools. AGENTS.md prefers nix-update and custom updaters only when necessary.
- README has generated package documentation. pyproject.toml still names the project nixwerk-nix; AGENTS.md has inherited examples and references to absent paths. Audit these rather than blindly adding unrelated packages.
- Upstream latest release observed: v0.0.28, published 2026-12-30. Assets include Linux x86_64/arm64 tarballs, macOS arm64 tarball, experimental Windows zip, SHA256SUMS.txt, UPGRADE.md and API diff. GitHub API exposes SHA-256 asset digests. The release warns of pre-alpha incompatibility and unaudited crypto/TLS.

## 2. Scope and priorities

P0: reliable current package, automated version/hash updates, CI for both Linux systems, documentation and rollback. P1: consumer development shell and templates, NixOS integration examples, optional macOS arm64 after native validation. P2: reusable offline Blood package builder and optional binary cache. Do not make P1/P2 prerequisites for release automation. Compare https://github.com/grisetio/blood-nix before implementing overlapping helpers; reuse or contribute upstream where appropriate, respecting licenses. Keep bloodwerk-specific integration independent of that project's release cadence unless an explicit dependency decision is documented.

## 3. Package hardening (P0)

1. Establish baseline with `nix build .#blood`, `nix run .#blood -- --version`, `nix flake check` and a real generated hello project. Record exact commands and outputs. Verify archive layout, launcher behavior, resource lookup via symlinks, and whether blood-dev is a separate executable. Inspect ELF interpreter and dependencies with readelf/patchelf; add only proven runtime libraries. Preserve archive resources and selective patching unless tests justify a change. Never blindly patch every embedded executable or strip compiler resources.
2. Add install checks for the exact expected compiler version, both entry points where supported, and clean writable HOME/XDG directories. Verify upstream license and maintainers metadata; do not invent maintainer identities. Keep binaryNativeCode provenance. Fail clearly on unsupported systems; ensure Blueprint evaluation does not expose a broken package for unsupported platforms. Check `nix flake show` and per-system outputs.
3. Test compiler behavior outside the checkout: initialize a temporary project, check, test, build and run it using commands verified against the pinned CLI. Assert known output and successful exit. Test a deliberately invalid program returns failure. Verify the generated binary runs on NixOS without relying on nix-ld or FHS compatibility. Inspect generated binary interpreter and runtime dependencies. Add a minimal checked-in fixture if generated scaffolding is unstable.
4. Determine supported version pin and store/cache options from upstream help/docs. Ensure a project pin matching the packaged version does not silently download another compiler; document mismatch behavior and explicitly test offline mode. Do not write to `/nix/store` at runtime. Use temporary writable cache and HOME. Avoid network during derivation builds except fixed-output fetchers; distinguish compiler packaging from fetching Blood project dependencies and native FFI archives. Upstream 0.0.28 changes read-only-store behavior; read-only is not equivalent to offline.

## 4. Automated release updates (P0)

### Contract

Use `GET https://api.github.com/repos/anomalyco/blood/releases/latest` for the default latest published non-prerelease candidate. Validate `draft == false`, `prerelease == false`, and strict `^v[0-9]+\.[0-9]+\.[0-9]+$`. Compare numeric version tuples, not strings. Never downgrade automatically. Optional explicit tag for manual testing via `/releases/tags/{tag}`; validate tag and require newer version for production writes. This tracks the latest eligible release, not every intermediate release if several appear between polls. If all intermediate versions are required, implement paginated release discovery and a separate history policy later.

First evaluate whether pinned nix-update can correctly update BOTH platform hashes from the GitHub release. Test a real upgrade from an earlier version in a disposable worktree and inspect all hashes. Do not accept an updater that only changes the host architecture. If unsuitable, implement `packages/blood/update.py` using existing `scripts/updater` helpers where their contracts fit. Preserve inline version/hash structure unless a documented reason warrants a generated sources JSON file. Do not maintain two competing sources of truth.

### Asset mapping

| Nix system | Required asset |
|---|---|
| x86_64-linux | blood-{version}-linux-x86_64.tar.gz |
| aarch64-linux | blood-{version}-linux-arm64.tar.gz |

Resolve exact names from release assets; require exactly one uploaded asset for each supported system. Require SHA256SUMS.txt, parse exact filename entries (reject duplicate/missing/malformed values), and compare with API digest when available. Require a 64-digit hexadecimal SHA-256. Fetch each asset and independently verify raw archive bytes against expected digest, preferably with `nix store prefetch-file --json URL` (not unpacked) and compare its SRI hash. Convert hex to SRI using `sha256-` + base64 of the 32 digest bytes, not base64 of the hex text. Example current x86 hash: `sha256-ZyL0jsBAcBdZXAU5aCB3EyOFYHcQ8WV+N2aISmSDNls=`. API/checksum agreement is integrity checking, not independent proof of publisher identity; verify upstream attestations if available, without claiming signatures exist.

### Updater interface and invariants

Proposed CLI: `python3 packages/blood/update.py --check`, `--dry-run`, `--apply`, optional `--tag vX.Y.Z`. Adapt to existing updater conventions. Check reports current/candidate and exits successfully for no update; dry-run shows exact proposed diff without writes; apply changes only intended version/hash fields after all assets validate. Emit structured JSON result (status, old/new versions, release URL, asset names/digests, changed files) for workflow consumption. Use bounded HTTP timeouts, retries for transient errors, GitHub token only for API requests when needed, and clear errors for rate limits. Do not log secrets. Reject unexpected URL hosts/asset paths; use fixed upstream repository and validate redirects to GitHub asset infrastructure. Never execute release text as shell code.

Use a temporary candidate file, validate expected replacement counts, and atomic rename only after all inputs pass. No partial updates. On same version, no writes or PR; if upstream same-tag asset digest changes, report integrity anomaly and require manual review, never silently re-pin. On missing assets, checksum mismatch, unsupported archive layout, API failure or invalid tag, fail closed. Keep flake.lock unchanged for compiler-only updates. No fake hashes in commits. Ensure second run is idempotent.

## 5. GitHub Actions architecture

Add `.github/workflows/update-blood.yml`. Proposed schedule `17 */6 * * *` (UTC, four polls/day), plus workflow_dispatch with optional tag and dry-run input. GitHub schedules are best effort and may be delayed or disabled after inactivity; document manual dispatch. Use a concurrency group `update-blood` with cancel-in-progress false. Run only on the canonical repository/default branch. No upstream webhook is required.

Pipeline:

1. **Discover and prepare** (read-only token): checkout default branch, install pinned Nix tooling, run updater, produce candidate patch and manifest. If unchanged, exit green without creating a branch. Validate changed-file allowlist, including generated docs only if necessary. Do not interpolate upstream strings into shell scripts; use validated environment variables.
2. **Validate** (read-only token, no write secrets): apply candidate patch on the exact base SHA, run updater tests, formatting, flake checks, and native build/smoke tests for x86_64-linux and aarch64-linux. Use a supported native ARM runner or trusted remote builder; verify availability before selecting runner label. Do not mark ARM as tested using evaluation alone. Keep candidate builds sandboxed and do not expose credentials to upstream binaries. Disable persisted checkout credentials where possible.
3. **Propose PR** (separate job, only after validation): checkout same trusted base, apply only validated patch, verify base has not changed or abort/retry. Do not execute candidate code in this privileged job. Use a dedicated GitHub App installation token scoped to this repo with contents/pull-requests write, or a narrowly scoped fine-grained PAT if App setup is unavailable. Use pinned action commit SHAs or gh CLI. Create/update a single bot-owned branch `automation/blood-update` and PR, avoiding duplicates and overwriting human edits. Use safe lease semantics for branch updates; do not force push main. PR title `blood: OLD -> NEW`; include upstream release link, hashes, architectures, checks and upgrade notes link. Do not copy untrusted release prose into executable contexts.
4. **PR CI**: run existing CI plus new smoke checks on the actual PR head. Important: PRs created using the default GITHUB_TOKEN generally do not trigger ordinary push/pull_request workflows. Prefer App token or PAT to ensure required CI runs; do not assume successful preflight substitutes for required PR checks. If no credential is configured, allow discovery/dry-run and document the setup blocker. Do not use pull_request_target to build untrusted PR code.
5. **Merge**: manual approval initially. Optional GitHub auto-merge only after owner enables it and branch protection requires both architecture checks and updater tests. Never bypass required checks. Failed candidates remain unmerged; publish a useful workflow summary and optionally a deduplicated tracking issue. Preserve last known good main.

Pin third-party Actions to reviewed full commit SHAs; use Dependabot for action updates. Set job timeouts, minimal permissions per job, and retain logs/manifests for debugging. Separate nixpkgs lock updates into another PR workflow (weekly is sufficient). No broad write token in jobs running upstream compiler binaries.

## 6. CI and test matrix

Extend existing CI rather than duplicate all checks. Stable required check names should include updater-tests, blood-linux-x86_64, blood-linux-aarch64 and flake-check. Native runners must actually execute the packaged compiler. Use `nix build .#blood --print-build-logs`, `nix flake check --show-trace`, and a smoke script invoked with the built binary path. Ensure tests fail on unexpected version, missing resources, invalid program accepted, or failed execution. Validate generated README using existing workflow. Ensure formatter output is clean (`nix fmt` followed by git diff check) using actual configured formatter; inspect missing inherited paths.

Updater tests should use local fixture JSON/checksum files and mock downloads; no live network needed for unit tests. Cover newer version, equal version, older version, numeric ordering 0.0.9 vs 0.0.10, draft/prerelease, malformed tag, absent/duplicate asset, checksum mismatch, missing checksum, digest conversion, API timeout/rate limit, same-tag mutation, both architecture hashes changed, dry-run no writes, partial failure no writes, idempotency, and unexpected diff rejection. Add one real integration run against upstream using a disposable previous-version worktree. Test PR creation/update/no-op in a controlled branch or test repo with owner authorization; do not create production PRs just to simulate failures.

## 7. Developer experience (P1)

Document these public commands and verify them from a clean checkout:

```sh
nix run github:bloodwerk/bloodwerk.nix#blood -- --version
nix profile install github:bloodwerk/bloodwerk.nix#blood
nix build github:bloodwerk/bloodwerk.nix#blood
```

Keep `nix develop` useful for repository maintenance; add a separate named consumer shell (e.g. `devShells.<system>.blood`) with Blood and only required build tools. Document a downstream flake input and `packages.${system}.blood` consumption, and the existing overlay (`nixpkgs.overlays = [ inputs.bloodwerk.overlays.default ]; environment.systemPackages = [ pkgs.blood ];`). Test examples before publishing. Provide NixOS-WSL guidance without requiring nix-ld, global library path hacks, or running the upstream installer. Explain WSL filesystem performance and use a Linux home checkout. Consider default package/app aliases only if they do not conflict with Blueprint conventions.

Add app/library templates based on actual pinned `blood new` output, with compiler version pin, flake.lock, optional direnv and concise AGENTS.md. Reference upstream Blood skill from its verified location and document how to obtain it at the matching release; do not guess a skill path or silently download agent instructions at shell startup. A future bloodcurve repo should be able to consume the flake without copying package logic.

## 8. Releases, compatibility and rollback

Main represents latest validated release. Keep Git history and publish optional Bloodwerk tags after merge, e.g. `blood-v0.0.28` (document that packaging revisions may need suffixes). Never retag existing releases. Record upstream version, asset hashes, supported systems and packaging revision. Users can pin a known-good flake revision or tag in their own lockfile; show rollback using prior lockfile revision and `nix profile rollback` where applicable. Do not imply updating Bloodwerk automatically changes downstream locked flakes. Optional Cachix cache later: use dedicated signing credentials only in trusted post-merge jobs, document public key and opt-in trust, and never cache unreviewed PR artifacts under a trusted signing key.

## 9. Proposed changes and delivery sequence

- Commit 1: baseline fixes, package metadata and install/smoke checks.
- Commit 2: release updater and fixture-based tests; reuse scripts/updater as appropriate.
- Commit 3: native architecture CI and scheduled update workflow with safe PR authentication.
- Commit 4: README, maintenance runbook (`docs/release-maintenance.md`), cleanup of stale inherited instructions and pyproject name if safe.
- Follow-up commits: consumer shell/templates, optional macOS arm64 packaging with native testing, offline package builder comparison with blood-nix.

Do not change upstream compiler code, add unrelated packages, enable auto-merge, configure secrets, or alter branch protection without owner approval. Keep existing overlay API and MIT packaging license.

## 10. Definition of done

- [ ] Existing public package and overlay work on both supported Linux systems.
- [ ] Actual compiler version, generated program build/run/test and failure behavior verified.
- [ ] Both archive hashes independently validated and updated atomically.
- [ ] Scheduled and manual update workflows exist; no-op does not create PR.
- [ ] New release creates one reviewable PR; repeated runs do not duplicate it.
- [ ] Required CI runs on bot PR head and blocks merge on failure.
- [ ] Unit tests exercise malformed and failed update cases; dry-run demonstrated.
- [ ] No build-time network outside fixed-output fetching for tested package/fixtures.
- [ ] README explains installation, WSL, pinning, upgrade and rollback; maintenance docs explain token setup and recovery.
- [ ] Final agent report lists files changed, commands/results per architecture, actual workflow run links if available, outstanding blockers, and any unverified claims. Do not report unexecuted tests as passing.

## 11. References and verification limits

- Repository: https://github.com/bloodwerk/bloodwerk.nix
- Package: https://github.com/bloodwerk/bloodwerk.nix/blob/main/packages/blood/package.nix
- Existing CI: https://github.com/bloodwerk/bloodwerk.nix/blob/main/.github/workflows/ci.yml
- Repository rules: https://github.com/bloodwerk/bloodwerk.nix/blob/main/AGENTS.md
- Upstream release: https://github.com/anomalyco/blood/releases/tag/v0.0.28
- Release API: https://api.github.com/repos/anomalyco/blood/releases/latest
- Existing community packaging: https://github.com/grisetio/blood-nix
- GitHub workflow triggering: https://docs.github.com/en/actions/how-tos/writing-workflows/choosing-when-your-workflow-runs/triggering-a-workflow

This brief is based on inspected repository files and upstream release metadata, not executed Nix builds. Runner availability, repository settings, upstream attestation availability, exact CLI flags and updater helper contracts must be verified by the implementing agent. The six-hour polling interval, manual merge default and proposed interfaces are design decisions, not existing configuration.
