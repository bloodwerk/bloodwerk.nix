{
  packages,
}:
final: prev:
let
  bloodPackages = packages.${prev.stdenv.hostPlatform.system};
  bloodAliases = builtins.listToAttrs (
    builtins.map
      (name: {
        inherit name;
        value = bloodPackages.${name};
      })
      (
        builtins.filter (
          name:
          name == "blood"
          || name == "blood_latest"
          || builtins.match "blood_[0-9]+_[0-9]+_[0-9]+" name != null
        ) (builtins.attrNames bloodPackages)
      )
  );
in
bloodAliases
// {
  buildBloodPackage = final.callPackage ../lib/build-blood-package { blood = final.blood; };
}
