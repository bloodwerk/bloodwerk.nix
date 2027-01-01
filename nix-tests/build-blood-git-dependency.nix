{ pkgs }:

let
  gitApp = pkgs.buildBloodPackage {
    pname = "blood-builder-git-dependency";
    version = "0.1.0";
    src = ../lib/build-blood-package/tests/git-dep;
    lockFile = ../lib/build-blood-package/tests/git-dep/package.lock;
    compiler = import ../lib/blood-test-compiler.nix { inherit pkgs; };
  };
in
pkgs.runCommand "blood-build-git-dependency-check"
  {
    nativeBuildInputs = [ gitApp ];
    meta.platforms = [
      "x86_64-linux"
      "aarch64-linux"
    ];
  }
  ''
    grep -F '"root":"work"' <(blood-builder-git-dependency)
    touch "$out"
  ''
