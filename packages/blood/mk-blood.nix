{ pkgs, release }:
let
  llvmPackages = pkgs.${"llvmPackages_${toString release.llvmMajor}"};
in
pkgs.callPackage ./package.nix {
  inherit release llvmPackages;
}
