{
  pkgs,
  release,
  callPackage ? pkgs.callPackage,
}:
let
  llvmPackages = pkgs.${"llvmPackages_${toString release.llvmMajor}"};
in
callPackage ./package.nix {
  inherit release llvmPackages;
}
