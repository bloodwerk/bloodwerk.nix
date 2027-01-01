let
  versionsDir = ./versions;
  knownSystems = [
    "x86_64-linux"
    "aarch64-linux"
    "aarch64-darwin"
  ];
  assetSuffix = {
    x86_64-linux = "linux-x86_64";
    aarch64-linux = "linux-arm64";
    aarch64-darwin = "macos-arm64";
  };
  validVersion =
    version: builtins.match "(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)" version != null;
  isSRI = value: builtins.isString value && builtins.match "sha256-[A-Za-z0-9+/]{43}=" value != null;
  isCommit = value: builtins.isString value && builtins.match "[0-9a-f]{40}" value != null;
  exactFields =
    label: required: value:
    if !(builtins.isAttrs value) then
      throw "${label} must be an attribute set"
    else if builtins.attrNames (builtins.removeAttrs value required) != [ ] then
      throw "${label} has unknown fields"
    else if !(builtins.all (name: value ? ${name}) required) then
      throw "${label} is missing required fields"
    else
      value;
  versionParts =
    version:
    map builtins.fromJSON (
      builtins.filter (item: builtins.isString item) (builtins.split "\\." version)
    );
  compareParts =
    left: right:
    if left == [ ] then
      0
    else if builtins.head left != builtins.head right then
      if builtins.head left < builtins.head right then -1 else 1
    else
      compareParts (builtins.tail left) (builtins.tail right);
  compareVersions = left: right: compareParts (versionParts left) (versionParts right);
  readCapabilities =
    label: value:
    let
      defaults = {
        packageBuilder = false;
        offlineBuilds = false;
        lockSchemas = [ ];
        cacheSchemas = [ ];
        gitReceiptDomain = "";
        tagReceiptDomain = "";
        workspaceReceiptDomain = "";
      };
      known = builtins.attrNames defaults;
      caps = defaults // (exactFields label known value);
      integers = list: builtins.isList list && builtins.all (item: builtins.isInt item && item > 0) list;
      unique =
        list:
        builtins.foldl' (
          seen: item: seen && builtins.length (builtins.filter (other: other == item) list) == 1
        ) true list;
      validDomains = {
        gitReceiptDomain = [
          ""
          "blood.pkg.git.v3"
        ];
        tagReceiptDomain = [
          ""
          "blood.pkg.tag.v1"
        ];
        workspaceReceiptDomain = [
          ""
          "blood.pkg.ws-member.v2"
        ];
      };
      requiredWhenBuilder = {
        lockSchemas = [ 1 ];
        cacheSchemas = [ 3 ];
        gitReceiptDomain = "blood.pkg.git.v3";
        tagReceiptDomain = "blood.pkg.tag.v1";
        workspaceReceiptDomain = "blood.pkg.ws-member.v2";
      };
    in
    if !(builtins.isBool caps.packageBuilder) || !(builtins.isBool caps.offlineBuilds) then
      throw "${label} boolean capability is invalid"
    else if !(integers caps.lockSchemas) || !(integers caps.cacheSchemas) then
      throw "${label} schema capability lists must contain positive integers"
    else if !(unique caps.lockSchemas) || !(unique caps.cacheSchemas) then
      throw "${label} schema capability lists contain duplicates"
    else if !(builtins.all (item: builtins.elem item [ 1 ]) caps.lockSchemas) then
      throw "${label} contains an unsupported package.lock schema"
    else if !(builtins.all (item: builtins.elem item [ 3 ]) caps.cacheSchemas) then
      throw "${label} contains an unsupported package-cache schema"
    else if
      !(builtins.all (name: builtins.elem caps.${name} validDomains.${name}) (
        builtins.attrNames validDomains
      ))
    then
      throw "${label} contains an unsupported receipt domain"
    else if caps.offlineBuilds && !caps.packageBuilder then
      throw "${label} offlineBuilds requires packageBuilder"
    else if
      caps.packageBuilder
      && !(builtins.all (name: caps.${name} == requiredWhenBuilder.${name}) (
        builtins.attrNames requiredWhenBuilder
      ))
    then
      throw "${label} packageBuilder requires the supported schema and receipt metadata"
    else
      caps;
  readPlatform =
    version: system: value:
    let
      label = "platforms.${system}";
      expectedUrl = "https://github.com/anomalyco/blood/releases/download/v${version}/blood-${version}-${assetSuffix.${system}}.tar.gz";
      platform = exactFields label [ "url" "hash" "capabilities" ] value;
    in
    if !(builtins.elem system knownSystems) then
      throw "${label} is not a recognized Nix system"
    else if platform.url != expectedUrl then
      throw "${label}.url is not the official release asset URL"
    else if !(isSRI platform.hash) then
      throw "${label}.hash is not an SRI SHA-256 hash"
    else
      platform
      // {
        capabilities = readCapabilities "${label}.capabilities" platform.capabilities;
      };
  readManifest =
    file:
    let
      path = versionsDir + "/${file}";
      data = builtins.fromJSON (builtins.readFile path);
      required = [
        "schemaVersion"
        "version"
        "tag"
        "channel"
        "source"
        "platforms"
        "incompatibilities"
        "llvmMajor"
        "provenance"
      ];
      manifest = exactFields "versions/${file}" required data;
      version = manifest.version;
      source = exactFields "versions/${file}.source" [ "rev" "hash" ] manifest.source;
      provenance = exactFields "versions/${file}.provenance" [
        "releaseUrl"
        "tag"
        "checksumFile"
        "sourceIdentity"
      ] manifest.provenance;
      platforms = manifest.platforms;
      incompatibilities = manifest.incompatibilities;
    in
    if manifest.schemaVersion != 1 then
      throw "Blood manifest ${file} has an unsupported schemaVersion"
    else if !(validVersion version) || file != "${version}.json" then
      throw "Blood manifest ${file} filename and stable version do not match"
    else if manifest.tag != "v${version}" || manifest.channel != "stable" then
      throw "Blood manifest ${file} tag or channel metadata is invalid"
    else if !(isCommit source.rev) || !(isSRI source.hash) then
      throw "Blood manifest ${file} source identity is invalid"
    else if !(builtins.isInt manifest.llvmMajor) || manifest.llvmMajor <= 0 then
      throw "Blood manifest ${file} llvmMajor must be a positive integer"
    else if !(builtins.isAttrs platforms) || platforms == { } then
      throw "Blood manifest ${file} needs at least one platform"
    else if
      provenance.releaseUrl != "https://github.com/anomalyco/blood/releases/tag/v${version}"
      || provenance.tag != "v${version}"
      || provenance.checksumFile != "SHA256SUMS.txt"
      || !(builtins.isString provenance.sourceIdentity)
      || provenance.sourceIdentity == ""
    then
      throw "Blood manifest ${file} provenance is invalid"
    else if
      !(builtins.isList incompatibilities)
      || !(builtins.all (
        item:
        let
          checked = exactFields "versions/${file}.incompatibilities" [ "platform" "reason" ] item;
        in
        builtins.elem checked.platform knownSystems
        && builtins.isString checked.reason
        && checked.reason != ""
      ) incompatibilities)
    then
      throw "Blood manifest ${file} incompatibilities are invalid"
    else
      manifest
      // {
        source = source;
        provenance = provenance;
        platforms = builtins.mapAttrs (readPlatform version) platforms;
      };
  entries = builtins.readDir versionsDir;
  unexpected = builtins.filter (
    name:
    name != "schema.json"
    && !(builtins.match "[0-9]+\\.[0-9]+\\.[0-9]+\\.json" name != null && entries.${name} == "regular")
  ) (builtins.attrNames entries);
  manifestFiles = builtins.filter (name: name != "schema.json") (builtins.attrNames entries);
  releasesList = map readManifest manifestFiles;
  orderedReleases = builtins.sort (
    left: right: compareVersions left.version right.version < 0
  ) releasesList;
  versions = map (release: release.version) orderedReleases;
  releases = builtins.listToAttrs (
    map (release: {
      name = release.version;
      value = release;
    }) orderedReleases
  );
  uniqueVersions =
    builtins.length versions == builtins.length (
      builtins.foldl' (
        seen: item: if builtins.elem item seen then seen else seen ++ [ item ]
      ) [ ] versions
    );
in
if unexpected != [ ] then
  throw "Blood registry contains unexpected files: ${builtins.concatStringsSep ", " unexpected}"
else if orderedReleases == [ ] then
  throw "Blood registry has no release manifests"
else if !uniqueVersions then
  throw "Blood registry contains duplicate versions"
else
  {
    latest = builtins.elemAt versions (builtins.length versions - 1);
    inherit
      versions
      releases
      orderedReleases
      ;
  }
