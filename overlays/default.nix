final: prev:
let
  registry = import ../packages/blood/versions.nix;
  system = prev.stdenv.hostPlatform.system;
  mkBlood = import ../packages/blood/mk-blood.nix;
  callPackage = prev.lib.callPackageWith prev;
  supported = builtins.filter (
    version: registry.releases.${version}.platforms ? ${system}
  ) registry.versions;
  versionName = version: "blood_" + builtins.replaceStrings [ "." ] [ "_" ] version;
  dashName = version: "blood-" + version;
  versioned = builtins.listToAttrs (
    map (version: {
      name = version;
      value = mkBlood {
        pkgs = prev;
        inherit callPackage;
        release = registry.releases.${version};
      };
    }) supported
  );
  latest =
    if supported == [ ] then
      null
    else
      versioned.${builtins.elemAt supported (builtins.length supported - 1)};
  fixed = builtins.listToAttrs (
    builtins.concatMap (
      version:
      let
        package = versioned.${version};
      in
      [
        {
          name = versionName version;
          value = package;
        }
        {
          name = dashName version;
          value = package;
        }
      ]
    ) supported
  );
in
{
  bloodVersions = versioned;
  buildBloodPackage = callPackage ../lib/build-blood-package {
    blood = if latest == null then null else latest;
  };
}
// fixed
// (
  if latest == null then
    { }
  else
    {
      blood = latest;
      blood_latest = latest;
      blood-latest = latest;
    }
)
