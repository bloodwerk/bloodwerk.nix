# Blood development shell

This template pins Blood 0.0.30 from `bloodwerk.nix` and provides a shell with `blood` and Git.

```sh
nix flake init -t github:bloodwerk/bloodwerk.nix#default
git init
nix develop
blood --version
```

To update Blood, change the fixed `blood_<version>` attribute and refresh `flake.lock`:

```sh
nix flake update bloodwerk nixpkgs
```

During local Bloodwerk development, override the input:

```sh
nix develop --override-input bloodwerk path:/path/to/bloodwerk.nix
```
