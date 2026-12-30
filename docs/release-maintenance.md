# Blood release maintenance

## Automated updates

`.github/workflows/update-blood.yml` polls the latest published release every six hours and also supports manual dispatch on `main`. Dispatch may name an exact `vX.Y.Z` tag and may run as a validation-only dry run. The updater does not walk intermediate releases if several are published between polls.

Discovery checks upstream metadata, source compatibility and hashes without write credentials. Candidate validation runs updater tests, formatting, explicit lock-reader and package-builder fixtures on native `ubuntu-24.04` and `ubuntu-24.04-arm` runners, plus the pinned Git-dependency fixture on x86_64. It also runs flake checks and native Blood smoke checks. The compiler build jobs receive no write token. Only after both native jobs pass does the proposal job receive the PR token.

To allow PR creation, add the repository secret `BLOODWERK_BOT_TOKEN` using a fine-grained PAT scoped only to this repository with **Contents: Read and write** and **Pull requests: Read and write**. A GitHub App installation token can be used instead if the workflow is changed to mint it at job start. Do not pass this token to discovery, package builds, the Blood compiler, or the validation matrix. PRs made with this credential trigger the ordinary `pull_request` CI workflow.

If the secret is not configured, scheduled detection and candidate validation still run. The proposal job records that it did not create a PR. This is an intentional setup blocker, not evidence that PR publication has been tested. Do not substitute `pull_request_target` or expose write credentials to a build job.

The bot uses one branch, `automation/blood-update`, and updates one open PR. It refuses to overwrite a branch that has no matching open bot PR, includes unexpected files, or contains non-bot commits. A compare-and-swap `--force-with-lease` protects an update to an existing bot branch. If `main` moves during candidate validation, the workflow stops and a later scheduled or manual run must prepare a new candidate.

## Review and merge

The PR body includes the upstream release link, both archive names and SHA-256 digests, and the upgrade-notes link. Review the upstream compatibility notes and native CI results. Merge manually only after the required checks pass. No workflow enables auto-merge or changes branch protection.

Recommended required checks for `main` are:

- `updater-tests`
- `flake-check`
- `blood-linux-x86_64`
- `blood-linux-aarch64`
- `blood-git-dependency`

The repository owner must configure branch protection. The workflow cannot make checks required by itself. GitHub scheduled workflows are best effort and can be delayed; use workflow dispatch if a release needs an immediate check.

## Package metadata

The published archive includes its MIT license, and `packages/blood/package.nix` declares `lib.licenses.mit`. No Nixpkgs maintainer identity was verified from the repository or upstream release metadata, so the derivation does not invent one. Add a verified maintainer before publishing package ownership or contact information.

## Compiler source and package-cache compatibility

The installed compiler remains the Linux binary release. `packages/blood/package.nix` also pins the matching source tag by `sourceRev` and `sourceHash`; the reusable builder uses that source to prepare dependency caches. The updater verifies that the source tree reports the release version, supports Blood package-lock schema 1, and still uses the Git, tag, and workspace receipt formats implemented by the cache helper. It computes the source hash over the unpacked source tree with Nix and changes the version, source pin, and both binary hashes in one atomic package edit.

The builder separately declares package-lock schema 1, Bloodwerk cache-helper schema 3, and the `blood.pkg.git.v3`, `blood.pkg.tag.v1`, and `blood.pkg.ws-member.v2` receipt domains. These are compatibility gates, not claims that the upstream lock schema and the helper schema are the same version. A compiler package with missing or different compatibility metadata fails evaluation. If upstream changes lock fields, receipt contents, or cache semantics, update the parser/helper and its fixtures first, then deliberately update these gates. Do not bump a schema constant to bypass a failed compatibility check.

The builder prepares official and immutable Git dependencies before invoking Blood. Git source acquisition is pinned by the lock commit and may happen while Nix evaluates the package. Compiler commands inside the derivation use `--offline`, isolated HOME/cache/database paths, and the prepared local package cache. Do not add a package-manager fetch step to the derivation.

## Manual operation and recovery

Pinned `nix-update` 1.15.1 was tested in a disposable 0.0.27 to 0.0.28 upgrade with `--system x86_64-linux`. It updated the x86_64 hash and left the aarch64 hash unchanged. The custom updater remains necessary because it verifies both architecture assets, resolves and validates the matching compiler source, and changes all release pins in one atomic operation.

From a clean checkout, use the repository dev shell:

```sh
nix develop
python3 -m unittest discover -s tests -v
python3 packages/blood/update.py --check
python3 packages/blood/update.py --dry-run
```

Use `--apply` only when preparing a reviewed source change. `--apply --tag vX.Y.Z` is intended for manual testing or maintenance; it rejects a downgrade. The updater validates release metadata, both raw archive hashes, the source commit, the compiler's package-lock and receipt compatibility, and the unpacked source hash before atomically replacing `packages/blood/package.nix`. It never updates `flake.lock` and does not change anything on a no-op.

A failure caused by a missing or duplicate asset, malformed checksum, digest disagreement, same-tag mutation, unexpected URL, incompatible source tree, unsupported lock/cache schema, or API error is fail-closed. Do not copy a guessed hash into the package. Inspect the upstream release and rerun after resolving the cause. The GitHub API digest and `SHA256SUMS.txt` provide cross-checks, not an independent publisher signature; no attestation verification is claimed.

If a candidate PR fails CI, leave it unmerged. Fix the packaging or upstream incompatibility in a normal reviewed change, or close the candidate PR. If a bot branch was edited by a human, the workflow refuses to replace it; review and close/reset that PR or remove the stale branch before retrying. The current `main` remains the last validated release.

Consumers pin this flake through their own `flake.lock`. To roll back, restore a known-good Bloodwerk revision in that lockfile and rebuild, or use `nix profile rollback` for a profile installation. Updating this repository does not update downstream locked inputs.
