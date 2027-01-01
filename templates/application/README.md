# Blood application

This template pins Blood 0.0.30 and builds the application with `buildBloodPackage`.

```sh
nix flake init -t github:bloodwerk/bloodwerk.nix#application
git init
nix build
./result/bin/hello-blood
nix run
nix flake check
```

`nix develop` provides the same fixed compiler for direct CLI use. Blood's direct CLI keeps its own package manager and cache policy; the Nix package build prepares locked dependencies offline.

Update the compiler by changing `pkgs.bloodVersions."0.0.30"` and the fixed `blood_0_0_30` shell package to a verified release, then run `nix flake update bloodwerk nixpkgs`. A fixed compiler does not pin the full dependency closure across repository revisions; commit `flake.lock` to pin Nixpkgs and Bloodwerk.

During local Bloodwerk development:

```sh
nix build --override-input bloodwerk path:/path/to/bloodwerk.nix
```
