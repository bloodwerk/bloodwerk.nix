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
<!-- END GENERATED PACKAGE DOCS -->

## Install

```sh
nix run github:bloodwerk/bloodwerk.nix#blood -- --version
nix profile install github:bloodwerk/bloodwerk.nix#blood
nix build github:bloodwerk/bloodwerk.nix#blood
```

The supported systems are `x86_64-linux` and `aarch64-linux`. The package patches the upstream compiler executables for NixOS and adds Clang and LLD to their runtime `PATH`, which Blood needs to build and run native programs. It does not require `nix-ld`, FHS compatibility or a global library-path setting.

## Use from a flake or NixOS

Add the flake as an input:

```nix
inputs.bloodwerk = {
  url = "github:bloodwerk/bloodwerk.nix";
  inputs.nixpkgs.follows = "nixpkgs";
};
```

Use the package directly with `bloodwerk.packages.${system}.blood`, or enable the existing overlay in a NixOS configuration:

```nix
{
  nixpkgs.overlays = [ bloodwerk.overlays.default ];
  environment.systemPackages = [ pkgs.blood ];
}
```

A downstream `flake.lock` pins the exact Bloodwerk revision. Updating this repository does not update a locked downstream input automatically. To roll back a Nix profile, run `nix profile rollback`. To restore a downstream flake, restore the previous `bloodwerk` entry in its `flake.lock` and rebuild.

### NixOS-WSL

Install Blood through Nix as above. Keep active Blood projects in the Linux home directory (for example `~/src` on the WSL virtual disk), not under `/mnt/c`, to avoid the cross-filesystem I/O cost. No Linux compatibility layer or upstream installer is needed.

## Blood projects

Create a project with the packaged compiler and pin its matching version in `package.blood`:

```sh
blood new hello
cd hello
```

Add `toolchain: "0.0.28"` inside the `Package { ... }` block, replacing the version with the one reported by `blood --version`. With a matching pin, `BLOOD_OFFLINE=1 blood check` uses the installed compiler. A pin for an unavailable compiler fails instead of silently downloading another toolchain.

The native smoke check exercises `blood check`, `blood test`, `blood build`, and `blood run`, including an invalid source file. Native builds use Nix-provided Clang and LLD. Blood project dependencies and native FFI archives are separate from the compiler package and can have their own network or cache requirements.

## Release updates and verification

The updater checks GitHub's latest published Blood release, rejects drafts and prereleases, validates the exact Linux assets and `SHA256SUMS.txt`, compares GitHub API digests, then independently hashes each archive before proposing a newer version. It edits only the inline version and the two platform hashes in `packages/blood/package.nix`.

From a checkout:

```sh
nix develop
python3 packages/blood/update.py --check
python3 packages/blood/update.py --dry-run
python3 packages/blood/update.py --apply
python3 packages/blood/update.py --apply --tag v0.0.29
```

The scheduled workflow polls every six hours and validates candidates on native x86_64 and ARM64 Linux runners. It opens or updates one `automation/blood-update` pull request after validation. Merge remains manual. Configure the repository secret `BLOODWERK_BOT_TOKEN` with a narrowly scoped fine-grained token that can write contents and pull requests if automatic PR publication is wanted. Without it, discovery and native validation still run and the workflow reports that no PR was created. A manual workflow dispatch supports an explicit tag and a validation-only dry run.

GitHub's asset digests and the release checksum file are consistency checks, not proof of publisher identity. This repository does not claim that upstream release attestations or signatures were verified. Blood is pre-alpha; upstream warns that its crypto and TLS implementations are unaudited and should not be used in production.

## Repository maintenance

```sh
nix develop
nix fmt
nix flake check
python3 -m unittest discover -s tests -v
```
