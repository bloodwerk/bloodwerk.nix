{ pkgs, system, ... }:

let
  supportedSystems = [
    "x86_64-linux"
    "aarch64-linux"
  ];
in
if !(builtins.elem system supportedSystems) then
  pkgs.runCommand "blood-git-dependency-lock-check" { meta.platforms = supportedSystems; } ''
    touch "$out"
  ''
else
  let
    reader = import ../lib/build-blood-package/lock.nix { lib = pkgs.lib; };
    deps = reader.read ../lib/build-blood-package/tests/git-dep/package.lock;
    dep = builtins.head deps;
  in
  assert builtins.length deps == 1;
  assert dep.url == "https://github.com/anomalyco/casket.git";
  assert dep.commit == "ab444a57ded3265a553c52e5222f91f27db15c7e";
  assert dep.rev == dep.commit;
  assert dep.path == "lib";
  assert dep.allow_ffi;
  pkgs.runCommand "blood-git-dependency-lock-check" { meta.platforms = supportedSystems; } ''
    touch "$out"
  ''
