# Blood release maintenance

## Release model

`packages/blood/versions.nix` is the authoritative registry. Each release has an immutable record under `packages/blood/versions/`. The record pins the upstream source revision and hash, the Linux archive hashes, the LLVM major version, and the Blood package protocol metadata.

`blood` remains the rolling package. `blood_latest` resolves to the same derivation as the registry's `latest` fixed alias. Fixed aliases use the form `blood_<major>_<minor>_<patch>`. Existing release records must not be overwritten with different pins. Updating nixpkgs can change derivations, so consumers should commit their own `flake.lock`.

The current feature branch imports `0.0.29` without changing `latest = 0.0.30`. The updater verified its source and both archive hashes, and the x86_64 Linux package install and smoke checks passed. Native aarch64 validation has not yet run in this working tree. Do not merge or publish this candidate until the native ARM CI job passes. Remove or correct a retained release only after explicit review and documentation.

## Automated updates

`.github/workflows/update-blood.yml` polls the latest published release every six hours and supports manual dispatch on `main`. Dispatch accepts an exact `vX.Y.Z` tag, `keep_latest`, and `dry_run`. The updater does not walk intermediate releases if several appear between polls.

The updater verifies stable release metadata, the exact source tag and commit, compatibility metadata, both expected Linux assets, `SHA256SUMS.txt`, GitHub API digests, and independently computed archive hashes. It computes the Nix source hash over the unpacked source tree. It does not claim that publisher signatures or attestations were verified.

A successful append writes a new version record and updates the registry only when needed. A historical import uses `--keep-latest`. Identical records are no-ops. Conflicting records fail instead of overwriting an existing version. Writes use a process lock and atomic publication with rollback on write failure. The workflow also serializes update runs with GitHub Actions concurrency.

For example, from a checkout:

```sh
nix develop
python3 -m unittest discover -s tests -v
python3 packages/blood/update.py --check
python3 packages/blood/update.py --dry-run --tag v0.0.29 --keep-latest
python3 packages/blood/update.py --apply --tag v0.0.29 --keep-latest
```

`--apply` changes the registry and release file in the working tree. Review both changes, format them, then run native package validation before proposing or merging them. No updater mode changes `flake.lock` or writes directly to `main`.

## Native validation and pull requests

Candidate discovery verifies the update and prepares a patch containing only `packages/blood/versions.nix` and the new version file. The patch is applied to the same base commit on native `ubuntu-24.04` and `ubuntu-24.04-arm` runners. Both jobs run updater tests, formatting checks, lock-reader and package-builder fixtures, `nix flake check`, the candidate fixed package and latest package install checks, and compiler smoke checks. The x86_64 job also runs the pinned Git-dependency integration fixture. A proposal job waits for both native jobs before creating or updating a pull request.

Validation jobs receive no write token. To allow PR creation, add `BLOODWERK_BOT_TOKEN` as a fine-grained token scoped to this repository with **Contents: Read and write** and **Pull requests: Read and write**. A GitHub App installation token can be used instead if the workflow is changed to mint it at job start. Do not pass this token to discovery, package builds, the Blood compiler, or the validation matrix. PRs made with this credential trigger the ordinary `pull_request` CI workflow.

Without the secret, scheduled detection and candidate validation still run. The proposal job reports that it did not create a PR. This is a setup limitation, not evidence that PR publication was tested. Do not substitute `pull_request_target` or expose write credentials to a build job.

The bot uses one branch, `automation/blood-update`, and updates one open PR. It refuses to overwrite a branch without a matching open bot PR, a branch containing unexpected file paths, or a branch containing non-bot commits. Existing branches are updated with `--force-with-lease`. If `main` moves during validation, publication stops and a later scheduled or manual run must prepare a new candidate. Merge remains manual. Configure branch protection separately because the workflow cannot make checks required.

Recommended required checks for `main` are `updater-tests`, `flake-check`, `blood-linux-x86_64`, `blood-linux-aarch64`, and `blood-git-dependency`.

## Compiler source and package-cache compatibility

The installed compiler is the upstream Linux binary release. Each release record also pins the matching source tag used by the reusable builder. The updater verifies the source version, package-lock schema, and package-cache receipt formats, then calculates the unpacked source hash with Nix. It fails closed if required metadata cannot be established.

The builder separately declares package-lock schema 1, Bloodwerk cache-helper schema 3, and the `blood.pkg.git.v3`, `blood.pkg.tag.v1`, and `blood.pkg.ws-member.v2` receipt domains. These are compatibility gates, not claims that the upstream lock schema and helper schema are the same version. A compiler package with missing or different compatibility metadata fails evaluation. If upstream changes lock fields, receipt contents, or cache semantics, update the parser, helper, and fixtures before changing these gates. Do not bump a schema constant to bypass a failed compatibility check.

The builder prepares official and immutable Git dependencies before invoking Blood. Git source acquisition is pinned by the lock commit and may happen while Nix evaluates the package. Compiler commands inside the derivation use `--offline`, isolated HOME, cache, and database paths, and the prepared local package cache. Do not add a package-manager fetch step to the derivation.

## Package metadata

The published archive includes its MIT license, and `packages/blood/package.nix` declares `lib.licenses.mit`. No Nixpkgs maintainer identity was verified from the repository or upstream release metadata, so the derivation does not invent one. Add a verified maintainer before publishing package ownership or contact information.

## Failure handling and rollback

A failure caused by a missing or duplicate asset, malformed checksum, digest disagreement, same-tag mutation, unexpected URL, incompatible source tree, unsupported lock or cache schema, or API error is fail-closed. Do not copy a guessed hash into a release record. Inspect the upstream release and rerun after resolving the cause. GitHub API digests and `SHA256SUMS.txt` provide cross-checks, not an independent publisher signature.

If a candidate PR fails CI, leave it unmerged. Fix the packaging or upstream incompatibility in a normal reviewed change, or close the candidate PR. If a bot branch was edited by a human, the workflow refuses to replace it. Review and close that PR or remove the stale branch before retrying. The current `main` remains the last published release.

Consumers pin this flake through their own `flake.lock`. To roll back, restore a known-good Bloodwerk revision in that lockfile and rebuild, or use `nix profile rollback` for a profile installation. Updating this repository does not update downstream locked inputs.
