# Historical compatibility evidence

## Policy and classification

Only stable `X.Y.Z` releases are imported. The committed registry contains 0.0.28, 0.0.29 and 0.0.30; each has source and Linux archive pins for `x86_64-linux` and `aarch64-linux`. The reference overlay's exclusion of Linux releases before 0.0.24 remains a hypothesis about upstream binary patching breaking standard-library verification. Those releases are not exposed by this repository, and the updater refuses explicit or backfill imports below 0.0.24. 0.0.25 through 0.0.27 are also not imported because no independent evidence was recorded for them here.

A version is a compiler-only release unless the manifest capability flags say `packageBuilder: true`. Builder compatibility requires the source archive's version, package.lock schema 1, cache-helper schema 3 and `blood.pkg.git.v3`, `blood.pkg.tag.v1`, `blood.pkg.ws-member.v2` receipt domains to match the parser/helper. Those checks are verified during source identity resolution and again by the Nix builder gates. Standalone compiler installation needs only the compiler archive and capability flags do not enable builder use.

## Commands and evidence on native x86_64-linux

Host: `x86_64-linux`, Nix 2.34.9, checkout base `e63a5b502e8e4bae18679b2987d409d894dbaf17`, discovery date 2027-01-01. Exact recorded commands:

```sh
python3 scripts/validate-blood-registry.py
nix build --no-link --print-out-paths .#blood_0_0_28 .#blood_0_0_29 .#blood_0_0_30
bash scripts/smoke-blood.sh <package-output> 0.0.28
bash scripts/smoke-blood.sh <package-output> 0.0.29
bash scripts/smoke-blood.sh <package-output> 0.0.30
nix build --no-link .#checks.x86_64-linux.build-blood-package .#checks.x86_64-linux.blood-lock-reader .#checks.x86_64-linux.blood-versioned-packages
```

Result: all commands exited 0. Each package's derivation install check ran `blood --version`, `blood-dev --version` and `blood guide language` with an isolated HOME/XDG environment. `scripts/smoke-blood.sh` ran outside the checkout under a fresh temporary HOME/XDG/cache and `BLOOD_OFFLINE=1`, created a project with `blood new`, ran `blood check`, `blood test`, `blood build`, executed the compiled program, ran `blood run`, checked that the executable interpreter is a Nix store path and its shared libraries resolve, verified an unavailable toolchain pin diagnostic, and rejected an invalid source file. All three versions printed `Blood <version> native smoke checks passed on x86_64` and built a program importing the standard library.

The builder check built applications and a library with default `pkgs.blood`, explicit latest `0.0.30`, explicit older `0.0.28` (`blood-builder-older-compiler` and `blood-builder-older-library`), workspace, native C and offline dependency fixtures. It asserted isolated dependency cache derivation paths for 0.0.28 and 0.0.30, rejected compiler-only capability, tampered source, stale commit, unsupported lock/cache/receipt protocols and missing cache receipts. Existing hash-mismatch failure checks remained active and passed.

## Platform matrix

| Release | x86_64-linux compiler | x86_64-linux builder | aarch64-linux compiler | aarch64-linux builder |
| --- | --- | --- | --- | --- |
| 0.0.28 | verified natively (build/install check/smoke) | verified natively (app/library + protocol fixtures) | CI required, not run on this host | CI required, not run on this host |
| 0.0.29 | verified natively (build/install check/smoke) | covered by source-format and x86 builder gates | CI required, not run on this host | CI required, not run on this host |
| 0.0.30 | verified natively (build/install check/smoke) | verified natively (default/explicit) | CI required, not run on this host | CI required, not run on this host |

The generated [capability catalog](capabilities.md) reflects the committed manifest flags, not a claim that aarch64 native jobs have passed. CI defines native `ubuntu-24.04-arm` jobs for oldest/newest compiler smoke tests and the builder check. Do not merge a candidate or treat blockquote aarch64 support as release evidence until both Linux native jobs pass. The implementation report records this runner gap explicitly.

## Known limits

Checksums and GitHub asset digests are consistency checks, not signatures. No signature/attestation authenticity is claimed and no cryptographic verification was weakened or bypassed. Reference source commit `db9e14a0024b021a91664f958c876aace0b6a795` had no detected license and no LICENSE file, so no reference code was copied.
