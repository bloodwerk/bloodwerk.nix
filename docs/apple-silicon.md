# Apple Silicon assessment

## Status: blocked, unadvertised

No `aarch64-darwin` release manifest exists and no Darwin package output is exported. `aarch64-darwin` is recognized in the manifest schema so future reviewed data does not require a schema rename, but `packages/blood/package.nix` retains Linux-only `autoPatchelfHook`, Linux wrappers and ELF assumptions. A Darwin manifest must not be merged until the compiler derivation and both capability stages are independently verified on native Apple Silicon. Intel macOS remains out of scope (`x86_64-darwin` is rejected by validation).

## Findings

- The official GitHub release API advertises `blood-*-macos-arm64.tar.gz` assets for recent releases, including 0.0.28 (`sha256-` pin recorded in the failed reference overlay check, not promoted here). Upstream availability is not evidence of Nix functionality.
- The reference overlay resolves at `db9e14a0024b021a91664f958c876aace0b6a795`, has no detected license or LICENSE file, and advertises historical macOS assets in its README. That claim was treated as a hypothesis and no reference code was copied.
- Linux `autoPatchelfHook`, ELF interpreter checks and patching are not applicable to Mach-O. A future Darwin path needs conditional native build inputs, Mach-O inspection (`file`, `otool`/install-name checks), executable permissions, runtime/stdlib lookup, native toolchain requirements and code-signing analysis. Only justified install-name or signing changes are allowed; disabling platform security is not acceptable.
- No native Apple Silicon host or `macos-14` CI result was available during this implementation. Downloading a macOS archive on Linux cannot substitute for native execution, Mach-O validation or builder tests.
- Both compiler and builder support are blocked separately. The current builder assumes Linux Nix builds, POSIX package execution and ELF linkage through its compiler; no Darwin application/library or offline dependency evidence exists.

## Required follow-up before enabling

1. On native `aarch64-darwin`, inspect archive layout and Mach-O dependencies, implement reviewed conditional platform handling in `package.nix`, and add an explicit reviewed Darwin manifest with verified source/asset pins.
2. Run `blood --version`, `blood guide language` and a clean-HOME, unrelated-working-directory program that imports and executes the standard library.
3. Run application, library, native code, Git dependency and workspace fixtures with isolated HOME/cache and no network in the final build. Classify compiler-only or builder-compatible only from recorded native evidence.
4. Add a native macOS CI job and document signing/toolchain requirements. Ensure Linux aliases and derivation paths remain unchanged when Darwin manifests are added.

Until all steps pass, `--list`/the generated catalog must show no Darwin platform and Darwin consumers get no compiler output rather than an unverified binary.
