{ pkgs, ... }:
let
  registry = import ./versions.nix;
in
import ./mk-blood.nix {
  inherit pkgs;
  release = registry.releases.${registry.latest};
}
