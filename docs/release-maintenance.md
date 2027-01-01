# Blood release maintenance

## Registry model

`packages/blood/versions/*.json` is the sole source of truth for versions and asset pins. Both Nix (`packages/blood/versions.nix`) and Python (`scripts/blood_registry.py`) read those files; there is no handwritten parallel list or latest pointer. `packages/blood/schema.json` documents the strict schema and `scripts/validate-blood-registry.py` performs offline validation, including duplicate-key rejection, canonical version/filename/tag checks, official asset URL checks, SRI SHA-256 pins, known Nix systems, capability implication rules, actual schema identifiers and allowed receipt domains. Unexpected files in the manifest directory fail validation.

Each manifest records schema version 1, stable version/tag/channel, immutable source commit and unpacked source hash, per-platform official archive URL/hash and capability flags, known incompatibilities, LLVM major and provenance. Absence of a platform means unavailable; null URLs/fake hashes are not allowed. `latest` and host-specific `blood_latest`/defaults are derived numerically, never lexicographically. Platform selection uses the host system. Capability defaults are unsupported; `offlineBuilds` implies `packageBuilder`; builder capability requires the verified lock/cache schemas and receipt domains. Compiler-only releases remain installable while builder selection fails early with version, host and reason.

A fixed compiler pins Blood's source revision, unpacked source hash and archive pins, not the entire dependency closure across repository revisions. Consumers must commit their own `flake.lock`; moving branches are not immutable environments. `blood`, fixed underscore/dash aliases and overlay `bloodVersions."<version>"` reference identical derivations for a package set. The overlay uses the caller's nixpkgs.

## Prerelease, historical and correction policy

- Only stable numeric `major.minor.patch` versions with no leading zeros are accepted. Drafts and prereleases are excluded. Prerelease ordering would require an explicit reviewed policy before support.
- Linux releases before 0.0.24 are refused by the updater unless a reviewed manifest is added manually with native standard-library evidence. The reference overlay's patching/stdlib hypothesis is documented in [compatibility](compatibility.md), not treated as universal proof.
- Existing manifests are immutable pins. Identical imports are no-ops; conflicting content fails hard without rewriting. Do not silently substitute archive-byte hashes for unpacked source hashes or vice versa.
- To correct metadata, make a reviewed change with rationale and verification evidence, preserving provenance. Never rewrite pins to make a failing build pass.
- Withdrawing a release does not delete history silently. Record the incompatibility/reason, remove it from supported platform/capability selection only through an explicit reviewed change, document impact on fixed-version consumers and keep audit history. Rolling back `latest` by deleting a newer manifest is forbidden; pin the previous Bloodwerk revision instead.

## Updater operations

From a checkout:

```sh
nix develop
python3 -m unittest discover -s tests -v
python3 scripts/validate-blood-registry.py
python3 packages/blood/update.py --check
python3 packages/blood/update.py --dry-run
python3 packages/blood/update.py --apply
python3 packages/blood/update.py --apply --tag v0.0.29
python3 packages/blood/update.py --backfill
python3 packages/blood/update.py --apply --backfill
python3 packages/blood/update.py --verify-all
python3 packages/blood/update.py --verify-all --remote
python3 packages/blood/update.py --list
```

- `--check` paginates the official release API, skips drafts/prereleases, validates tags and reports new eligible versions without writes.
- `--apply` imports the newest eligible missing release; `--apply --tag TAG` imports one exact stable release. `--backfill` plans older missing releases and writes only with `--apply`, never lowering the derived latest. Backfill excludes pre-0.0.24 releases.
- `--dry-run`/`--check` with an explicit tag validates a candidate without writing. Network failures retry with bounded timeouts/backoff; rate limits report clearly without tokens.
- Verification resolves lightweight and annotated tags through the Git data API to an immutable commit, downloads the source archive, validates version/lock/receipt compatibility before hashing, computes the unpacked Nix source hash, downloads `SHA256SUMS.txt` and archives, cross-checks GitHub API digests and actual archive SHA-256. Missing mandatory checksum material, ambiguous assets, digest disagreement, malformed JSON or same-tag mutation fail closed. Missing optional platform assets yield absence rather than fabricated pins.
- Writes use a process lock, canonical deterministic JSON, pre-write snapshot checks, atomic temp-file replace and rollback of all files on failure. All candidates in a multi-release apply are validated before publishing. Tests mock upstream access and cover pagination, drafts, prereleases, annotated tags, malformed tags, missing/duplicate assets, checksum mismatch/absence, digest disagreement, network failure/retry, rate limiting, identical/conflicting manifests, deterministic serialization, failed atomic writes, backfill without downgrade and per-platform latest.
- New manifests default compiler-only. Pass `--enable-builder` only when source compatibility and native application/library/offline checks have passed. The scheduled workflow performs required native x86_64/aarch64 validation before creating a PR, and merge remains manual.
- `--verify-all` is offline schema/registry verification. `--remote` additionally rechecks committed pins against upstream. Updater tests do not require live network.

## Automated workflow and CI security

`.github/workflows/update-blood.yml` polls every six hours and supports manual dispatch with `tag`, `keep_latest` (deprecated compatibility flag; latest is derived) and `dry_run`. It runs tests, imports with `--apply --enable-builder`, checks the changed-file set is exactly the new JSON manifest, formats and uploads a patch artifact, then applies it on native `ubuntu-24.04` and `ubuntu-24.04-arm` runners. Those jobs validate the manifest pins/capabilities, run tests/formatting, builder/lock checks, `nix flake check` and oldest/latest smoke tests on the candidate. Discovery and validation receive no write token. Only the proposal job can receive `BLOODWERK_BOT_TOKEN`, a narrowly scoped fine-grained token with Contents and Pull requests write access. Without it the report says no PR was created. Never use `pull_request_target` or pass tokens to compilers/builds.

CI `.github/workflows/ci.yml` runs updater tests, offline registry validation, all-systems flake evaluation, flake checks, native x86_64/aarch64 builder checks and oldest/newest release smoke tests. `macos-14` native validation is absent because no Darwin compiler/builder support is advertised; see [Apple Silicon](apple-silicon.md). Required checks must fail on integrity errors; do not use `continue-on-error`.

## Reproducing verification and provenance

Record exact host, Nix version, commit, commands and results in [compatibility](compatibility.md). GitHub asset digests and `SHA256SUMS.txt` are consistency checks, not publisher signatures. Upstream release attestations are not verified and no such claim is made. `blood` package metadata declares the archive's MIT license; no unverified maintainer identity is invented.

## Recovery and rollback

A failed candidate stays unmerged. Fix packaging/upstream incompatibility in a normal reviewed change or close the candidate PR. If the bot branch was altered or main moved during validation the workflow refuses to overwrite it. Consumers roll back by restoring a previous Bloodwerk input revision in `flake.lock` or `nix profile rollback`. Reverting a repository commit is preferred over deleting manifests. Existing CI runner gaps and historical exclusions must remain documented rather than hidden.
