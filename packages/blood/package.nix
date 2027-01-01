{
  lib,
  stdenvNoCC,
  fetchurl,
  fetchFromGitHub,
  autoPatchelfHook,
  makeWrapper,
  clang,
  lld,
  llvmPackages,
  release,
}:
let
  inherit (release) version;
  sourceRev = release.source.rev;
  sourceHash = release.source.hash;
  system = stdenvNoCC.hostPlatform.system;
  binarySource = release.platforms.${system};
  capabilities = binarySource.capabilities;
  source = fetchFromGitHub {
    owner = "anomalyco";
    repo = "blood";
    rev = sourceRev;
    hash = sourceHash;
  };
in
stdenvNoCC.mkDerivation {
  pname = "blood";
  inherit version;

  src = fetchurl {
    inherit (binarySource) url hash;
  };

  nativeBuildInputs = [
    autoPatchelfHook
    makeWrapper
  ];
  dontUnpack = true;
  dontStrip = true;
  dontPatchELF = true;
  dontAutoPatchelf = true;

  installPhase = ''
    runHook preInstall
    mkdir -p "$out/libexec/blood" "$out/bin"
    tar -xzf "$src" -C "$out/libexec/blood"
    autoPatchelf "$out/libexec/blood/blood" "$out/libexec/blood/blood-dev"
    wrapProgram "$out/libexec/blood/blood" \
      --set-default BLOOD_LIBLLVM ${llvmPackages.llvm.lib}/lib/libLLVM.so \
      --prefix PATH : ${
        lib.makeBinPath [
          clang
          lld
        ]
      }
    wrapProgram "$out/libexec/blood/blood-dev" \
      --set-default BLOOD_LIBLLVM ${llvmPackages.llvm.lib}/lib/libLLVM.so \
      --prefix PATH : ${
        lib.makeBinPath [
          clang
          lld
        ]
      }
    ln -s "$out/libexec/blood/blood" "$out/bin/blood"
    ln -s "$out/libexec/blood/blood-dev" "$out/bin/blood-dev"
    runHook postInstall
  '';

  doInstallCheck = true;
  installCheckPhase = ''
    runHook preInstallCheck
    export HOME="$TMPDIR/home"
    export XDG_CACHE_HOME="$TMPDIR/cache"
    export XDG_CONFIG_HOME="$TMPDIR/config"
    export XDG_DATA_HOME="$TMPDIR/data"
    mkdir -p "$HOME" "$XDG_CACHE_HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME"

    version_output="$($out/bin/blood --version)"
    case "$version_output" in
      "blood ${version} ("*) ;;
      *) echo "unexpected blood version: $version_output" >&2; exit 1 ;;
    esac
    dev_output="$($out/bin/blood-dev --version)"
    case "$dev_output" in
      "blood-dev "*) ;;
      *) echo "unexpected blood-dev version output: $dev_output" >&2; exit 1 ;;
    esac
    "$out/bin/blood" guide language >/dev/null
    runHook postInstallCheck
  '';

  passthru = {
    category = "Utilities";
    inherit
      sourceRev
      source
      release
      capabilities
      ;
    bloodPackageLockSchema =
      if capabilities.packageBuilder then builtins.head capabilities.lockSchemas else null;
    bloodPackageCacheSchema =
      if capabilities.packageBuilder then builtins.head capabilities.cacheSchemas else null;
    bloodPackageGitReceiptDomain =
      if capabilities.packageBuilder then capabilities.gitReceiptDomain else "";
    bloodPackageTagReceiptDomain =
      if capabilities.packageBuilder then capabilities.tagReceiptDomain else "";
    bloodPackageWorkspaceReceiptDomain =
      if capabilities.packageBuilder then capabilities.workspaceReceiptDomain else "";
  };

  meta = with lib; {
    description = "Blood programming language compiler";
    homepage = "https://blood-lang.org";
    changelog = "https://github.com/anomalyco/blood/releases/tag/v${version}";
    license = licenses.mit;
    sourceProvenance = with sourceTypes; [ binaryNativeCode ];
    platforms = builtins.attrNames release.platforms;
    mainProgram = "blood";
  };
}
