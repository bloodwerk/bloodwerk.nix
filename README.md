# bloodwerk.nix

Nix packaging for [Blood](https://github.com/anomalyco/blood), the Blood programming language compiler, with pinned historical releases and an offline, compiler-aware package builder.

<!-- BEGIN GENERATED PACKAGE DOCS -->

### Utilities

<details>
<summary><strong>blood</strong> - Blood programming language compiler</summary>

- **Source**: binary
- **License**: MIT
- **Homepage**: https://blood-lang.org
- **Usage**: `nix run .#blood -- --help`
- **Nix**: [packages/blood/package.nix](packages/blood/package.nix)

</details>
<details>
<summary><strong>blood-0.0.28</strong> - Blood programming language compiler</summary>

- **Source**: binary
- **License**: MIT
- **Homepage**: https://blood-lang.org
- **Usage**: `nix run .#blood-0.0.28 -- --help`
- **Nix**: [packages/blood-0.0.28/package.nix](packages/blood-0.0.28/package.nix)

</details>
<details>
<summary><strong>blood-0.0.29</strong> - Blood programming language compiler</summary>

- **Source**: binary
- **License**: MIT
- **Homepage**: https://blood-lang.org
- **Usage**: `nix run .#blood-0.0.29 -- --help`
- **Nix**: [packages/blood-0.0.29/package.nix](packages/blood-0.0.29/package.nix)

</details>
<details>
<summary><strong>blood-0.0.30</strong> - Blood programming language compiler</summary>

- **Source**: binary
- **License**: MIT
- **Homepage**: https://blood-lang.org
- **Usage**: `nix run .#blood-0.0.30 -- --help`
- **Nix**: [packages/blood-0.0.30/package.nix](packages/blood-0.0.30/package.nix)

</details>
<details>
<summary><strong>blood-latest</strong> - Blood programming language compiler</summary>

- **Source**: binary
- **License**: MIT
- **Homepage**: https://blood-lang.org
- **Usage**: `nix run .#blood-latest -- --help`
- **Nix**: [packages/blood-latest/package.nix](packages/blood-latest/package.nix)

</details>
<details>
<summary><strong>blood_0_0_28</strong> - Blood programming language compiler</summary>

- **Source**: binary
- **License**: MIT
- **Homepage**: https://blood-lang.org
- **Usage**: `nix run .#blood_0_0_28 -- --help`
- **Nix**: [packages/blood/package.nix](packages/blood/package.nix)

</details>
<details>
<summary><strong>blood_0_0_29</strong> - Blood programming language compiler</summary>

- **Source**: binary
- **License**: MIT
- **Homepage**: https://blood-lang.org
- **Usage**: `nix run .#blood_0_0_29 -- --help`
- **Nix**: [packages/blood/package.nix](packages/blood/package.nix)

</details>
<details>
<summary><strong>blood_0_0_30</strong> - Blood programming language compiler</summary>

- **Source**: binary
- **License**: MIT
- **Homepage**: https://blood-lang.org
- **Usage**: `nix run .#blood_0_0_30 -- --help`
- **Nix**: [packages/blood/package.nix](packages/blood/package.nix)

</details>
<details>
<summary><strong>blood_latest</strong> - Blood programming language compiler</summary>

- **Source**: binary
- **License**: MIT
- **Homepage**: https://blood-lang.org
- **Usage**: `nix run .#blood_latest -- --help`
- **Nix**: [packages/blood/package.nix](packages/blood/package.nix)

</details>
<!-- END GENERATED PACKAGE DOCS -->

## Supported Blood releases

<!-- BEGIN GENERATED BLOOD CATALOG -->

| Version | x86_64-linux | aarch64-linux | Package builder |
| --- | --- | --- | --- |
| 0.0.28 | yes | yes | x86_64-linux, aarch64-linux |
| 0.0.29 | yes | yes | x86_64-linux, aarch64-linux |
| 0.0.30 | yes | yes | x86_64-linux, aarch64-linux |

Registry latest: `0.0.30`. Full pins and protocol details: [docs/capabilities.md](docs/capabilities.md).

<!-- END GENERATED BLOOD CATALOG -->

Only stable numeric releases with committed manifests in `packages/blood/versions/` are published. `blood` is the rolling default and `blood_latest`/`blood-latest` select the highest verified release supporting the requested host system. Fixed releases use `blood_0_0_30` (existing convention) and `blood-0.0.30`; the overlay exposes the same derivations as `bloodVersions."0.0.30"`. `blood_latest` is not a promise that a future release works on an untested system.

The registry currently contains 0.0.28, 0.0.29 and 0.0.30. Linux releases before 0.0.24 are intentionally excluded until independently verified: the reference overlay reports that patching those binaries breaks standard-library verification. 0.0.25 through 0.0.27 are also not imported. See [compatibility evidence](docs/compatibility.md) and [generated capabilities](docs/capabilities.md).

## Install

```sh
nix run github:bloodwerk/bloodwerk.nix#blood -- --version
nix run github:bloodwerk/bloodwerk.nix#blood_latest -- --version
nix run github:bloodwerk/bloodwerk.nix#blood_0_0_30 -- --version
nix run github:bloodwerk/bloodwerk.nix#blood-0.0.30 -- --version
nix profile install github:bloodwerk/bloodwerk.nix#blood_0_0_28
nix build github:bloodwerk/bloodwerk.nix#blood_0_0_30
```

A fixed release pins Blood's upstream source revision, unpacked source hash and per-platform archive pin. It does **not** pin nixpkgs or the full dependency closure across repository revisions. Commit your downstream `flake.lock` to pin the Bloodwerk flake, nixpkgs and all inputs. A moving branch such as `main` is not an immutable environment. Updating Bloodwerk does not update a locked downstream input.

Different compiler versions install the same executable names. Use separate profiles or development shells when more than one compiler must coexist. To roll back a profile use `nix profile rollback`; for a flake restore the previous `bloodwerk` and `nixpkgs` entries in `flake.lock` and rebuild.

## Use from a flake or NixOS

```nix
inputs.bloodwerk = {
  url = "github:bloodwerk/bloodwerk.nix";
  inputs.nixpkgs.follows = "nixpkgs";
};
```

Use a package directly with `bloodwerk.packages.${system}.blood_0_0_30`, or enable the overlay:

```nix
{
  nixpkgs.overlays = [ bloodwerk.overlays.default ];
  environment.systemPackages = [
    pkgs.blood
    pkgs.bloodVersions."0.0.28"
    pkgs.blood_0_0_30
  ];
}
```

The overlay uses the caller's `pkgs` and exports `blood`, `blood_latest`, `blood-latest`, underscore/dash fixed aliases, `bloodVersions."<version>"` and `buildBloodPackage`. Aliases for a version reference the same derivation. On systems with no compatible release, compiler aliases are omitted; `bloodVersions` is empty and `buildBloodPackage` still exists for explicit compiler selection.

Supported compiler systems are `x86_64-linux` and `aarch64-linux` for the imported releases. `aarch64-darwin` schema keys exist for future reviewed manifests, but no Darwin compiler or builder is advertised: [Apple Silicon assessment](docs/apple-silicon.md) records the required native verification. Intel macOS and Windows are not promised.

### NixOS-WSL

Install Blood through Nix as above. Keep active Blood projects in the Linux home directory (for example `~/src` on the WSL virtual disk), not under `/mnt/c`, to avoid cross-filesystem I/O cost. No upstream installer is needed.

## Blood projects

Create a project with the packaged compiler and pin its matching toolchain version in `package.blood`:

```sh
blood new hello
cd hello
```

Add `toolchain: "0.0.30"` inside the `Package { ... }` block, replacing the version with the one reported by `blood --version`. With a matching pin, `BLOOD_OFFLINE=1 blood check` uses the installed compiler. A pin for an unavailable compiler fails instead of silently downloading another toolchain.

The native smoke check runs `blood check`, `blood test`, `blood build`, `blood run`, minimal standard-library imports and an invalid-source check with an isolated HOME and working directory. Direct Blood CLI workflows still use Blood's package manager and its cache/network policy. The Nix builder below prepares pinned dependencies before invoking the compiler offline.

## Build Blood packages with Nix

`pkgs.buildBloodPackage` builds applications and source libraries with the selected compiler. The default remains `pkgs.blood`; `blood` and `compiler` select an explicit derivation. The selected compiler's pinned source, lock schema, cache schema and receipt domains flow through dependency preparation and the final build. An incompatible compiler, schema, receipt format or tampered cache fails at evaluation/build instead of falling back to latest.

```nix
{
  nixpkgs.overlays = [ bloodwerk.overlays.default ];
  environment.systemPackages = [
    (pkgs.buildBloodPackage {
      pname = "hello-blood";
      version = "0.1.0";
      src = ./.;
      entry = "app.main";
      compiler = pkgs.bloodVersions."0.0.30";
      meta.mainProgram = "hello-blood";
    })
  ];
}
```

Use `kind = "library";` for a source output under `share/blood/<pname>`. The builder reads `package.lock` from `src`; pass an evaluation-accessible `lockFile` when `src` is derivation-valued. Add dependencies with Blood's package manager, run `blood pkg lock`, and commit the result. The derivation never runs `blood pkg fetch` or enables network access. Nix fetches locked Git sources by immutable commit before the build; the compiler runs with `--offline`, isolated HOME/cache/database paths and the prepared local cache. Stale locks, wrong commits, tampered source trees, missing receipts, unsupported schemas and hash mismatches fail.

The current builder supports package-lock schema 1, cache-helper schema 3, applications, libraries, workspaces, locked official/Git dependencies and native C sources on Linux `x86_64`/`aarch64`. A compiler marked compiler-only has no builder capabilities and fails early with its version and host system; it remains installable standalone. Darwin and Windows builder support is not claimed.

## Developer templates

```sh
nix flake init -t github:bloodwerk/bloodwerk.nix#default
nix flake init -t github:bloodwerk/bloodwerk.nix#application
nix flake init -t github:bloodwerk/bloodwerk.nix#library
```

Templates pin `blood_0_0_30`, include a working source fixture and `.gitignore`/optional `.envrc`, and expose the real builder outputs. Initialize in a temporary directory, run `git init`, `nix develop`, `nix build` and `nix flake check`. The remote input resolves only after the template API is published; during development override it:

```sh
nix flake lock --override-input bloodwerk path:/path/to/bloodwerk.nix
nix build --override-input bloodwerk path:/path/to/bloodwerk.nix
```

No workspace template is shipped because workspace behavior has not been verified as a template contract.

## Release updates and verification

`packages/blood/versions/*.json` is the shared source of truth for both Nix and Python. Each committed manifest records schema version, stable version/tag/channel, immutable source commit and unpacked source hash, per-system archive URL/hash/capabilities, known incompatibilities, LLVM major and provenance. `packages/blood/versions.nix` loads and strictly validates every manifest offline; no evaluation-time network query or handwritten second version list exists. `scripts/validate-blood-registry.py` adds JSON-duplicate-key and schema checks.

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

`--check` reports new stable releases without writing. `--apply` imports the latest eligible release additively; an existing identical manifest is a no-op and a conflicting one fails. `--backfill` plans older missing stable releases and writes only with `--apply`; a backfill never lowers latest. `--verify-all` validates committed metadata offline and `--remote` rechecks remote assets/source; ordinary tests mock the network. `--list` prints the version/platform/capability catalog. The updater uses paginated releases, excludes drafts/prereleases, resolves annotated tags to immutable commits, checksum-checks `SHA256SUMS.txt` and GitHub digests, downloads archives to compute actual SHA-256, stages all files and commits atomically with rollback. New manifests start compiler-only, so `--enable-builder` is passed only after source compatibility and native builder validation; the scheduled workflow's required x86_64/aarch64 jobs gate promotion. Linux releases before 0.0.24 are refused unless a reviewed manifest is added manually with evidence.

Corrections and withdrawal are explicit reviewed changes. Never silently rewrite an existing manifest or delete history to roll back latest. See [release maintenance](docs/release-maintenance.md) for the correction/withdrawal policy, workflow security and reproduction steps.

GitHub asset digests and `SHA256SUMS.txt` are consistency checks, not proof of publisher identity or cryptographic authenticity. No upstream release signature attestation is claimed. Blood is pre-alpha; upstream warns crypto/TLS are unaudited and not for production.

## Repository maintenance

```sh
nix develop
nix fmt
python3 scripts/generate-package-docs.py
python3 scripts/generate-blood-catalog.py
nix flake show --all-systems
nix flake check --show-trace
python3 -m unittest discover -s tests -v
```

Further documentation: [generated capabilities](docs/capabilities.md), [compatibility evidence](docs/compatibility.md), [release maintenance](docs/release-maintenance.md), [Apple Silicon assessment](docs/apple-silicon.md), [optional binary cache assessment](docs/binary-cache.md), [discovery report](docs/discovery.md) and [implementation report](docs/implementation-report.md).
