let
  registry = {
    latest = "0.0.30";
    releases = {
      "0.0.29" = import ./versions/0.0.29.nix;
      "0.0.30" = import ./versions/0.0.30.nix;
    };
  };
  versions = builtins.attrNames registry.releases;
  validVersion = version: builtins.match "[0-9]+\\.[0-9]+\\.[0-9]+" version != null;
  recordMatches =
    version:
    let
      release = registry.releases.${version};
    in
    release.version == version
    && builtins.isString release.sourceRev
    && builtins.match "[0-9a-f]{40}" release.sourceRev != null
    && builtins.isString release.sourceHash
    && builtins.match "sha256-[A-Za-z0-9+/]{43}=" release.sourceHash != null
    && builtins.isAttrs release.sources
    && release.sources != { }
    && builtins.isInt release.llvmMajor;
  names = map (version: "blood_" + builtins.replaceStrings [ "." ] [ "_" ] version) versions;
  uniqueNames = builtins.foldl' (
    seen: name: seen && builtins.length (builtins.filter (candidate: candidate == name) names) == 1
  ) true names;
in
if !(builtins.hasAttr registry.latest registry.releases) then
  throw "Blood release registry latest ${registry.latest} is not retained"
else if !(builtins.all validVersion versions) then
  throw "Blood release registry keys must be stable three-component versions"
else if !(builtins.all recordMatches versions) then
  throw "Blood release registry key and immutable release metadata do not match"
else if !uniqueNames then
  throw "Blood release registry contains colliding package attribute names"
else
  registry
