# Blood library

This template pins Blood 0.0.30 and exposes a source library built with `buildBloodPackage` (`kind = "library"`).

```sh
nix flake init -t github:bloodwerk/bloodwerk.nix#library
git init
nix build
test -f result/share/blood/blood-example-library/lib.blood
nix flake check
```

`nix develop` provides the fixed compiler for tests and direct CLI use. The packaged library is a source output; consumers copy or link its `share/blood/<name>` directory into their projects.

To update the compiler, change `pkgs.bloodVersions."0.0.30"` and the `blood_0_0_30` shell attribute to a verified release and run `nix flake update bloodwerk nixpkgs`. Commit `flake.lock` for a reproducible environment; a fixed compiler is not a full closure pin.

During local Bloodwerk development:

```sh
nix build --override-input bloodwerk path:/path/to/bloodwerk.nix
```
