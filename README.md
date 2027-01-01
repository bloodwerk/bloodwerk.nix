# bloodwerk.nix

Nix packaging for [Blood](https://github.com/anomalyco/blood), the Blood language compiler.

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

## Install

`blood` remains the rolling package and default output. `blood_latest` resolves to the currently selected latest release. Fixed aliases preserve the selected upstream release pins.

```sh
nix run github:bloodwerk/bloodwerk.nix#blood -- --version
nix run github:bloodwerk/bloodwerk.nix#blood_latest -- --version
nix run github:bloodwerk/bloodwerk.nix#blood_0_0_30 -- --version
nix profile install github:bloodwerk/bloodwerk.nix#blood_0_0_29
nix build github:bloodwerk/bloodwerk.nix#blood_0_0_30
```

The current registry contains fixed releases `0.0.29` and `0.0.30`. The `0.0.29` historical candidate passed source and archive verification and x86_64 Linux install and smoke checks. Its native aarch64 Linux check is still pending. Do not merge or publish this candidate until that native CI job passes.

All package aliases are exposed on `x86_64-linux` and `aarch64-linux`. A fixed alias pins Blood's upstream source and binary artifacts, not the complete Nix environment. Commit your downstream `flake.lock` to pin nixpkgs and the Bloodwerk flake revision. Different compiler versions install the same executable names, so use separate profiles or development shells when you need more than one version.
## Use from a flake or NixOS

Add the flake as an input:

```nix
inputs.bloodwerk = {
  url = "github:bloodwerk/bloodwerk.nix";
  inputs.nixpkgs.follows = "nixpkgs";
};
```

Use a package directly with `bloodwerk.packages.${system}.blood_0_0_30`, or enable the overlay in a NixOS configuration:

```nix
{
  nixpkgs.overlays = [ bloodwerk.overlays.default ];
  environment.systemPackages = [ pkgs.blood ];
}
```
The overlay exports `blood`, `blood_latest`, and each supported fixed `blood_<major>_<minor>_<patch>` alias. `pkgs.blood` remains the rolling default.

A downstream `flake.lock` pins the exact Bloodwerk revision. Updating this repository does not update a locked downstream input automatically. To roll back a Nix profile, run `nix profile rollback`. To restore a downstream flake, restore the previous `bloodwerk` entry in its `flake.lock` and rebuild.

### NixOS-WSL

Install Blood through Nix as above. Keep active Blood projects in the Linux home directory (for example `~/src` on the WSL virtual disk), not under `/mnt/c`, to avoid the cross-filesystem I/O cost. No Linux compatibility layer or upstream installer is needed.

## Blood projects

Create a project with the packaged compiler and pin its matching version in `package.blood`:

```sh
blood new hello
cd hello
```

Add `toolchain: "0.0.30"` inside the `Package { ... }` block, replacing the version with the one reported by `blood --version`. With a matching pin, `BLOOD_OFFLINE=1 blood check` uses the installed compiler. A pin for an unavailable compiler fails instead of silently downloading another toolchain.

The native smoke check exercises `blood check`, `blood test`, `blood build`, and `blood run`, including an invalid source file. Native builds use Nix-provided Clang and LLD. Direct Blood CLI workflows still use Blood's package manager and its own cache/network policy. The Nix package builder below instead prepares pinned dependencies before running the compiler offline.

## Build Blood packages with Nix

The overlay provides `pkgs.buildBloodPackage` for Blood applications and libraries. It runs checks and builds with `pkgs.blood` by default. Set `blood = pkgs.blood_0_0_30;` to select a fixed compiler; the builder uses that compiler and its matching package protocol metadata throughout.

```nix
{
  nixpkgs.overlays = [ bloodwerk.overlays.default ];
  environment.systemPackages = [
    (pkgs.buildBloodPackage {
      pname = "hello-blood";
      blood = pkgs.blood_0_0_30;
      version = "0.1.0";
      src = ./.;
      entry = "app.main";
      meta.mainProgram = "hello-blood";
    })
  ];
}
```

Use `kind = "library";` for a source library. By default, the builder reads `package.lock` from `src`; pass an evaluation-accessible `lockFile` when `src` is generated by a derivation. Add dependencies with Blood's package manager, run `blood pkg lock`, then commit the resulting lock. The derivation does not run `blood pkg fetch` or perform online resolution. Nix obtains locked Git sources by immutable commit before the build, then the compiler runs offline. The builder checks lock metadata and pinned tree integrity, and fails on stale locks or an unsupported cache format.

The builder currently supports Blood package-lock schema 1, applications, libraries, workspaces, locked official and Git dependencies, and Linux `x86_64` and `aarch64`. It also supports native code supplied by the package source. Darwin and Windows Nix builds are not supported or claimed. This builder does not replace Blood's package manager for direct CLI use outside Nix.

## Release updates and verification

The updater discovers stable Blood releases and verifies the exact source tag, supported release compatibility metadata, both Linux archives, GitHub asset digests, and `SHA256SUMS.txt`. It computes Nix-compatible source and archive hashes. A new release is stored in `packages/blood/versions/<version>.nix` and appended to `packages/blood/versions.nix`; existing records cannot be replaced with different pins. The latest pointer advances only for a newer stable release. Historical imports use `--keep-latest`. Writes are serialized and publish the version file and registry atomically. The custom updater is required because `nix-update` cannot safely manage the multi-architecture archive pins, source metadata, and append-only registry together.

From a checkout:

```sh
nix develop
python3 packages/blood/update.py --check
python3 packages/blood/update.py --dry-run
python3 packages/blood/update.py --apply
python3 packages/blood/update.py --apply --tag v0.0.29 --keep-latest
```

The scheduled workflow polls every six hours and serializes updater runs. Candidate changes are validated with native x86_64 and aarch64 Linux builds, package install checks, and integration tests before the workflow creates or updates the `automation/blood-update` pull request. Merge remains manual. Configure the repository secret `BLOODWERK_BOT_TOKEN` with a narrowly scoped fine-grained token that can write contents and pull requests if automatic PR publication is wanted. Without it, discovery and native validation still run and the workflow reports that no PR was created. Manual dispatch supports an exact release tag, `keep_latest`, and validation-only `dry_run` inputs. See [release maintenance](docs/release-maintenance.md) for workflow behavior and safety details.

GitHub's asset digests and the release checksum file are consistency checks, not proof of publisher identity. This repository does not claim that upstream release attestations or signatures were verified. Blood is pre-alpha; upstream warns that its crypto and TLS implementations are unaudited and should not be used in production.

## Repository maintenance

```sh
nix develop
nix fmt
nix flake check
python3 -m unittest discover -s tests -v
```
