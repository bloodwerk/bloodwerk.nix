# Discovery report

Recorded before source changes on 2027-01-01, scratch checkout `e63a5b502e8e4bae18679b2987d409d894dbaf17` on `main`, x86_64-linux, Nix 2.34.9. Untracked input files were the implementation brief and its Zone.Identifier stream; they were preserved.

## Existing interface and baseline

The pre-existing tree already contains the versioned-package skeleton from task-0001: `packages/blood/versions.nix` validates handwritten Nix records, `versions/0.0.29.nix` and `0.0.30.nix` hold verified pins, `flake.nix` exports `blood`, `blood_latest`, `blood_0_0_29`, `blood_0_0_30`, and `packages/blood/update.py` appends immutable Nix records. The overlay exports those aliases and `buildBloodPackage`; it does not yet export `bloodVersions`. `mk-blood.nix` is the compiler factory. `lib/build-blood-package/default.nix` already accepts `blood`/`compiler`, validates lock schema 1 and cache schema 3/receipt domains, pins official sources per compiler, and runs offline. Checks cover lock parsing, applications, libraries, workspaces, native C, Git and official dependencies, tampered sources, stale commits and unsupported protocols on Linux x86_64/aarch64 runners.

Baseline commands on the native x86_64-linux host:

- `python3 -m unittest discover -s tests -q`: 35 tests passed.
- `nix flake show --all-systems --json`: exited 0.
- `nix flake check --no-build --all-systems`: all checks evaluated.
- `nix build --no-link .#checks.x86_64-linux.blood-versioned-packages`: exited 0.
- Full native package builds and aarch64 runs were not part of this baseline. Task-0001 is recorded `failed_validation`; its transcript contains no managed validation commands, so there is no recorded failure detail to reproduce. Fresh checks replace that evidence.

## Reference repository

Resolved `https://github.com/schwarz/blood-overlay` at `db9e14a0024b021a91664f958c876aace0b6a795`. GitHub reports no license (`None`) and the tree contains no LICENSE file. No code was copied; only documented public patterns were compared: per-release JSON, filename/version validation, caller package set, host-platform filtering and oldest/latest tests. The reference excludes Linux versions before 0.0.24 because patching the ELF binary makes the compiler reject its standard library. This remains a hypothesis for our verification, not a copied rule. Reference `lib/blood-bin.nix` advertises Linux 0.0.24+ and aarch64-darwin 0.0.19+, but that list is not independent evidence.

## Upstream releases and format

The official `anomalyco/blood` releases API on the discovery date exposed stable v0.0.30 down through v0.0.21 and Linux x86_64/arm64 assets, SHA256SUMS.txt, macOS arm64 assets and Windows assets. v0.0.28 resolves to commit `c3b7430d145ebedb7248e0b92a86780d14c8c211`; its GitHub digest and SHA256SUMS for Linux x86_64 are `6722f48ec0407017595c0539682077132385607710f1657e3766884a6483365b` and for arm64 `657610f36a2c0b04148a651f2f1308f58ef304e11f2991a4b7e0ad2207db1bce`. Its source declares package.lock schema 1 and the `blood.pkg.git.v3`, `blood.pkg.ws-member.v2` receipt domains; source hash is pinned by the existing frozen test compiler. v0.0.29 and v0.0.30 pins were retained from the existing tree. No upstream signature was independently verified; GitHub digests and SHA256SUMS are consistency checks, not proof of publisher identity.

## Migration risks and blockers

- Replace Nix manifests with strict JSON consumed by both Nix and Python, preserving exact pins and default 0.0.30.
- Keep the former underscore outputs alongside the brief's dash names and add overlay `bloodVersions`; aliases must share derivations.
- Native aarch64-linux and aarch64-darwin runners are unavailable on this host. Their tests must remain explicit runner jobs or blockers; evaluation is not native evidence.
- Verify candidates through isolated HOME, clean working directory, compiler version, stdlib import and real application/library builds before enabling builder capabilities.
- The updater will leave new builder capabilities disabled until native fixture validation is recorded, rather than inferring support from schema strings alone.
