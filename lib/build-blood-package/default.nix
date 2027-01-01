{
  lib,
  stdenv,
  runCommand,
  blood,
}:

let
  defaultBlood = blood;
  lockReader = import ./lock.nix { inherit lib; };
  officialUrl = "https://github.com/anomalyco/blood.git";
  cacheSchema = 3;
  lockSchema = 1;
  gitReceiptDomain = "blood.pkg.git.v3";
  tagReceiptDomain = "blood.pkg.tag.v1";
  workspaceReceiptDomain = "blood.pkg.ws-member.v2";

  builtBy =
    value:
    lib.any (context: context ? outputs || context.allOutputs or false) (
      lib.attrValues (builtins.getContext (toString value))
    );

  sourceFor =
    compiler: entry:
    if entry.url == officialUrl then
      let
        sourceRev = compiler.sourceRev or null;
        source = compiler.source or null;
      in
      if sourceRev == null || source == null then
        throw "buildBloodPackage: compiler does not expose its pinned Blood source and sourceRev"
      else if entry.commit != sourceRev then
        throw "package.lock: ${entry.name} is locked to Blood ${entry.commit}, but compiler ${compiler.version or "unknown"} uses source ${sourceRev}; regenerate the lock with this compiler"
      else
        source
    else
      builtins.fetchGit (
        {
          inherit (entry) url;
          rev = entry.commit;
        }
        // (if entry.ref != "" then { ref = entry.ref; } else { allRefs = true; })
      );

  pkgCacheFor =
    compiler: pname: entries:
    let
      ordered = lib.sort (a: b: a.name < b.name) entries;
      manifest = builtins.toJSON (
        map (entry: {
          inherit (entry)
            name
            url
            ref
            rev
            commit
            path
            hash
            deps
            ;
          tree = sourceFor compiler entry;
        }) ordered
      );
      pkgcacheTool =
        runCommand "blood-pkgcache-tool-${compiler.version or "unknown"}"
          {
            nativeBuildInputs = [ compiler ];
          }
          ''
            export HOME="$TMPDIR/home"
            export XDG_CACHE_HOME="$TMPDIR/cache"
            export XDG_CONFIG_HOME="$TMPDIR/config"
            export XDG_DATA_HOME="$TMPDIR/data"
            export BLOOD_DB="$TMPDIR/blood-db"
            export BLOOD_OFFLINE=1
            mkdir -p "$HOME" "$XDG_CACHE_HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$BLOOD_DB" "$out/bin" "$TMPDIR/pkgcache"
            cp -R ${./pkgcache}/. "$TMPDIR/pkgcache/"
            cd "$TMPDIR/pkgcache"
            blood build --offline -o "$out/bin/pkgcache"
          '';
    in
    runCommand "${pname}-blood-pkgs"
      {
        entries = manifest;
        passAsFile = [ "entries" ];
      }
      ''
        ${pkgcacheTool}/bin/pkgcache "$entriesPath" "$out"
      '';
in
args@{
  pname,
  version,
  src,
  lockFile ? null,
  entry ? null,
  kind ? "application",
  blood ? defaultBlood,
  compiler ? blood,
  doCheck ? true,
  meta ? { },
  passthru ? { },
  nativeBuildInputs ? [ ],
  buildInputs ? [ ],
  ...
}:
let
  explicitLock = lockFile != null;
  defaultLockPath = if builtBy src then null else "${src}/package.lock";
  lockPath =
    if explicitLock then
      if builtBy lockFile then
        throw "buildBloodPackage: lockFile ${toString lockFile} is built by a derivation; pass an evaluation-accessible package.lock"
      else if !builtins.pathExists lockFile then
        throw "buildBloodPackage: lockFile ${toString lockFile} does not exist: ${toString lockFile}"
      else
        builtins.toFile "blood-package.lock" (builtins.readFile lockFile)
    else if defaultLockPath != null && builtins.pathExists defaultLockPath then
      builtins.toFile "blood-package.lock" (builtins.readFile defaultLockPath)
    else
      null;
  entries = if lockPath == null then [ ] else lockReader.read lockPath;
  compilerVersion = compiler.version or "unknown";
  compilerSystem = stdenv.hostPlatform.system;
  compilerCapabilities = compiler.capabilities or { };
  compilerBuilderCapability = compilerCapabilities.packageBuilder or false;
  compilerSchema = compiler.bloodPackageCacheSchema or null;
  compilerLockSchema = compiler.bloodPackageLockSchema or null;
  compilerGitReceiptDomain = compiler.bloodPackageGitReceiptDomain or null;
  compilerTagReceiptDomain = compiler.bloodPackageTagReceiptDomain or null;
  compilerWorkspaceReceiptDomain = compiler.bloodPackageWorkspaceReceiptDomain or null;
  pkgCache = if entries == [ ] then null else pkgCacheFor compiler pname entries;
  mainProgram = meta.mainProgram or pname;
  programNameOk =
    builtins.isString mainProgram && builtins.match "[A-Za-z0-9][A-Za-z0-9._+-]*" mainProgram != null;
  pnameOk = builtins.isString pname && builtins.match "[A-Za-z0-9][A-Za-z0-9._+-]*" pname != null;
  entryOk = entry == null || (builtins.isString entry && entry != "");
  entryArg = if entry == null then "" else " ${lib.escapeShellArg entry}";
  installPhase =
    if kind == "application" then
      ''
        runHook preInstall
        mkdir -p "$out/bin"
        install -m755 "$TMPDIR/blood-program" "$out/bin/${mainProgram}"
        runHook postInstall
      ''
    else
      ''
        runHook preInstall
        mkdir -p "$out/share/blood/${pname}"
        cp -R ./. "$out/share/blood/${pname}/"
        runHook postInstall
      '';
in
if
  !(builtins.elem kind [
    "application"
    "library"
  ])
then
  throw "buildBloodPackage: kind must be application or library, got ${builtins.toJSON kind}"
else if !pnameOk then
  throw "buildBloodPackage: pname must be a plain package name"
else if !entryOk then
  throw "buildBloodPackage: entry must be a non-empty Blood entry name"
else if kind == "library" && entry != null then
  throw "buildBloodPackage: library packages do not accept entry; they are source outputs, not executables"
else if kind == "application" && !programNameOk then
  throw "buildBloodPackage: meta.mainProgram must be a plain executable name"
else if compiler == null then
  throw "buildBloodPackage: no Blood compiler is available for ${compilerSystem}"
else if !compilerBuilderCapability then
  throw "buildBloodPackage: compiler ${compilerVersion} for ${compilerSystem} does not advertise the packageBuilder capability; install it as a standalone compiler or select a builder-compatible release"
else if compilerSchema != cacheSchema then
  throw "buildBloodPackage: compiler ${compilerVersion} for ${compilerSystem} declares package-cache schema ${builtins.toJSON compilerSchema}, but this builder supports schema ${toString cacheSchema}"
else if compilerLockSchema != lockSchema then
  throw "buildBloodPackage: compiler ${compilerVersion} for ${compilerSystem} declares package-lock schema ${builtins.toJSON compilerLockSchema}, but this reader supports schema ${toString lockSchema}"
else if compilerGitReceiptDomain != gitReceiptDomain then
  throw "buildBloodPackage: compiler ${compilerVersion} for ${compilerSystem} Git receipt domain ${builtins.toJSON compilerGitReceiptDomain} does not match ${gitReceiptDomain}"
else if compilerTagReceiptDomain != tagReceiptDomain then
  throw "buildBloodPackage: compiler ${compilerVersion} for ${compilerSystem} tag receipt domain ${builtins.toJSON compilerTagReceiptDomain} does not match ${tagReceiptDomain}"
else if compilerWorkspaceReceiptDomain != workspaceReceiptDomain then
  throw "buildBloodPackage: compiler ${compilerVersion} for ${compilerSystem} workspace receipt domain ${builtins.toJSON compilerWorkspaceReceiptDomain} does not match ${workspaceReceiptDomain}"
else
  stdenv.mkDerivation (
    builtins.removeAttrs args [
      "lockFile"
      "entry"
      "kind"
      "compiler"
      "blood"
      "passthru"
    ]
    // {
      inherit doCheck;
      nativeBuildInputs = [ compiler ] ++ nativeBuildInputs;
      buildInputs = buildInputs;
      configurePhase = ''
        runHook preConfigure
        export HOME="$TMPDIR/home"
        export XDG_CACHE_HOME="$TMPDIR/cache"
        export XDG_CONFIG_HOME="$TMPDIR/config"
        export XDG_DATA_HOME="$TMPDIR/data"
        export BLOOD_DB="$TMPDIR/blood-db"
        export BLOOD_OFFLINE=1
        export BLOOD_JOBS="''${NIX_BUILD_CORES:-1}"
        unset BLOOD_PKG_OFFICIAL_REPO BLOOD_TOOLCHAIN_REPO
        export BLOOD_PKG_CACHE="$TMPDIR/blood-pkg-cache"
        mkdir -p "$HOME" "$XDG_CACHE_HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$BLOOD_DB" "$BLOOD_PKG_CACHE"
        ${lib.optionalString (pkgCache != null) ''
          cp -R ${pkgCache}/. "$BLOOD_PKG_CACHE/"
          chmod -R u+w "$BLOOD_PKG_CACHE"
        ''}
        ${
          if lockPath == null then
            ''
              if [ -e package.lock ]; then
                echo "buildBloodPackage: package.lock is in a derivation-valued src; pass lockFile to avoid import-from-derivation" >&2
                exit 1
              fi
            ''
          else
            ''
              if [ -e package.lock ]; then
                if ! cmp -s package.lock ${lib.escapeShellArg (toString lockPath)}; then
                  echo "buildBloodPackage: package.lock in src differs from lockFile" >&2
                  exit 1
                fi
              else
                cp ${lib.escapeShellArg (toString lockPath)} package.lock
              fi
            ''
        }
        runHook postConfigure
      '';
      buildPhase = ''
        runHook preBuild
        blood check --offline
        ${lib.optionalString (kind == "application") ''
          blood build${entryArg} --offline -o "$TMPDIR/blood-program"
        ''}
        runHook postBuild
      '';
      checkPhase = lib.optionalString doCheck ''
        runHook preCheck
        blood test --offline
        runHook postCheck
      '';
      inherit installPhase;
      passthru = {
        inherit
          kind
          lockPath
          pkgCache
          compiler
          ;
      }
      // passthru;
      meta = {
        platforms = compiler.meta.platforms or [ stdenv.hostPlatform.system ];
      }
      // meta
      // lib.optionalAttrs (kind == "application") {
        mainProgram = mainProgram;
      };
    }
  )
