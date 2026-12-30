{ pkgs, ... }:
pkgs.mkShellNoCC {
  packages = [
    pkgs.bash
    pkgs.coreutils
    pkgs.curl
    pkgs.gnugrep
    pkgs.gnused
    pkgs.jq
    pkgs.nix-prefetch-scripts
    pkgs.nix-update
    pkgs.mypy
    pkgs.python313
  ];

  shellHook = ''
    export PRJ_ROOT=$PWD
  '';
}
