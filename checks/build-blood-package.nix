{
  inputs,
  flake,
  system,
  pkgs,
  ...
}:

let
  supportedSystems = [
    "x86_64-linux"
    "aarch64-linux"
  ];
in
if !(builtins.elem system supportedSystems) then
  pkgs.runCommand "blood-build-package-check" { meta.platforms = supportedSystems; } ''
    touch "$out"
  ''
else
  let
    pkgs = import inputs.nixpkgs {
      inherit system;
      config.allowUnfree = true;
      overlays = [ flake.overlays.default ];
    };
    blood = pkgs.blood;
    buildBloodPackage = pkgs.buildBloodPackage;
    fixtureBlood = import ../lib/blood-test-compiler.nix { inherit pkgs; };
    fixtures = ../lib/build-blood-package/tests;

    application = buildBloodPackage {
      pname = "blood-builder-app";
      version = "0.1.0";
      src = "${fixtures}/app";
    };

    fixedCompiler = buildBloodPackage {
      pname = "blood-builder-fixed-compiler";
      version = "0.1.0";
      src = "${fixtures}/app";
      blood = pkgs.blood_0_0_30;
    };

    olderCompiler = buildBloodPackage {
      pname = "blood-builder-older-compiler";
      version = "0.1.0";
      src = "${fixtures}/app";
      compiler = pkgs.blood_0_0_28;
    };

    olderLibrary = buildBloodPackage {
      pname = "blood-builder-older-library";
      version = "0.1.0";
      src = "${fixtures}/library";
      kind = "library";
      compiler = pkgs.blood_0_0_28;
    };

    isolated28 = buildBloodPackage {
      pname = "blood-builder-isolated-28";
      version = "0.1.0";
      src = "${fixtures}/git-dep";
      lockFile = "${fixtures}/git-dep/package.lock";
      compiler = pkgs.blood_0_0_28;
    };

    isolated30 = buildBloodPackage {
      pname = "blood-builder-isolated-30";
      version = "0.1.0";
      src = "${fixtures}/git-dep";
      lockFile = "${fixtures}/git-dep/package.lock";
      compiler = pkgs.blood_0_0_30;
    };

    library = buildBloodPackage {
      pname = "blood-builder-library";
      version = "0.1.0";
      src = "${fixtures}/library";
      kind = "library";
    };

    workspace = buildBloodPackage {
      pname = "blood-builder-workspace";
      version = "0.1.0";
      src = "${fixtures}/workspace";
      entry = "app.main";
    };

    native = buildBloodPackage {
      pname = "blood-builder-native";
      version = "0.1.0";
      src = "${fixtures}/native";
      entry = "app.main";
    };

    compilerOverride = pkgs.symlinkJoin {
      name = "blood-compatible-test-compiler";
      inherit (fixtureBlood) version meta;
      paths = [ fixtureBlood ];
      passthru = fixtureBlood.passthru;
    };

    external = buildBloodPackage {
      pname = "blood-builder-external";
      version = "0.1.0";
      src = "${fixtures}/external";
      lockFile = "${fixtures}/external/package.lock";
      compiler = compilerOverride;
    };

    generatedSource = pkgs.runCommand "blood-builder-generated-source" { } ''
      mkdir -p "$out"
      cp -R ${fixtures}/external/. "$out/"
    '';

    generatedSourcePackage = buildBloodPackage {
      pname = "blood-builder-generated-source";
      version = "0.1.0";
      src = generatedSource;
      lockFile = "${fixtures}/external/package.lock";
      compiler = fixtureBlood;
    };

    noCacheFailure = pkgs.testers.testBuildFailure (
      pkgs.runCommand "blood-builder-no-cache"
        {
          nativeBuildInputs = [ fixtureBlood ];
        }
        ''
          export HOME="$TMPDIR/home"
          export XDG_CACHE_HOME="$TMPDIR/xdg-cache"
          export XDG_CONFIG_HOME="$TMPDIR/xdg-config"
          export XDG_DATA_HOME="$TMPDIR/xdg-data"
          export BLOOD_DB="$TMPDIR/db"
          export BLOOD_PKG_CACHE="$TMPDIR/empty-pkg-cache"
          export BLOOD_OFFLINE=1
          mkdir -p "$HOME" "$XDG_CACHE_HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$BLOOD_DB" "$BLOOD_PKG_CACHE" "$TMPDIR/src"
          cp -R ${fixtures}/external/. "$TMPDIR/src/"
          cd "$TMPDIR/src"
          blood check --offline
          touch "$out"
        ''
    );

    tamperedBloodSource = pkgs.runCommand "blood-builder-tampered-source" { } ''
      mkdir -p "$out"
      cp -R ${fixtureBlood.source}/. "$out/"
      chmod -R u+w "$out"
      printf '\n// deliberately modified package tree\n' >> "$out/pkg/http/package.blood"
    '';

    tamperedCompiler = fixtureBlood // {
      source = tamperedBloodSource;
    };

    tamperedTreeFailure = pkgs.testers.testBuildFailure (buildBloodPackage {
      pname = "blood-builder-tampered-tree";
      version = "0.1.0";
      src = "${fixtures}/external";
      lockFile = "${fixtures}/external/package.lock";
      compiler = tamperedCompiler;
    });

    staleCommit = builtins.tryEval (
      (buildBloodPackage {
        pname = "blood-builder-stale-commit";
        version = "0.1.0";
        src = "${fixtures}/external";
        lockFile = "${fixtures}/external-stale-commit.lock";
        compiler = fixtureBlood;
      }).drvPath
    );

    unsupportedSchemaCompiler = blood // {
      bloodPackageCacheSchema = 2;
    };

    unsupportedLockSchemaCompiler = blood // {
      bloodPackageLockSchema = 2;
    };

    unsupportedLockSchema = builtins.tryEval (
      (buildBloodPackage {
        pname = "blood-builder-unsupported-lock-schema";
        version = "0.1.0";
        src = "${fixtures}/app";
        compiler = unsupportedLockSchemaCompiler;
      }).drvPath
    );

    unsupportedReceiptCompiler = blood // {
      bloodPackageGitReceiptDomain = "blood.pkg.git.v4";
    };

    unsupportedReceipt = builtins.tryEval (
      (buildBloodPackage {
        pname = "blood-builder-unsupported-receipt";
        version = "0.1.0";
        src = "${fixtures}/app";
        compiler = unsupportedReceiptCompiler;
      }).drvPath
    );

    unsupportedTagReceiptCompiler = blood // {
      bloodPackageTagReceiptDomain = "blood.pkg.tag.v2";
    };

    unsupportedTagReceipt = builtins.tryEval (
      (buildBloodPackage {
        pname = "blood-builder-unsupported-tag-receipt";
        version = "0.1.0";
        src = "${fixtures}/app";
        compiler = unsupportedTagReceiptCompiler;
      }).drvPath
    );
    compilerOnlyCompiler = blood // {
      capabilities = blood.capabilities // {
        packageBuilder = false;
        offlineBuilds = false;
        lockSchemas = [ ];
        cacheSchemas = [ ];
        gitReceiptDomain = "";
        tagReceiptDomain = "";
        workspaceReceiptDomain = "";
      };
      bloodPackageCacheSchema = null;
      bloodPackageLockSchema = null;
      bloodPackageGitReceiptDomain = "";
      bloodPackageTagReceiptDomain = "";
      bloodPackageWorkspaceReceiptDomain = "";
    };

    compilerOnly = builtins.tryEval (
      (buildBloodPackage {
        pname = "blood-builder-compiler-only";
        version = "0.1.0";
        src = "${fixtures}/app";
        compiler = compilerOnlyCompiler;
      }).drvPath
    );

    unsupportedSchema = builtins.tryEval (
      (buildBloodPackage {
        pname = "blood-builder-unsupported-schema";
        version = "0.1.0";
        src = "${fixtures}/app";
        compiler = unsupportedSchemaCompiler;
      }).drvPath
    );
  in
  assert fixedCompiler.passthru.compiler.drvPath == pkgs.blood_0_0_30.drvPath;
  assert isolated28.passthru.pkgCache.drvPath != isolated30.passthru.pkgCache.drvPath;
  assert !compilerOnly.success;
  assert !staleCommit.success;
  assert !unsupportedSchema.success;
  assert !unsupportedLockSchema.success;
  assert !unsupportedReceipt.success;
  assert !unsupportedTagReceipt.success;
  pkgs.runCommand "blood-build-package-check"
    {
      nativeBuildInputs = [
        application
        fixedCompiler
        olderCompiler
        library
        workspace
        native
        external
        generatedSourcePackage
      ];
      inherit noCacheFailure tamperedTreeFailure;
      meta.platforms = supportedSystems;
    }
    ''
      test "$(blood-builder-app)" = "hello from bloodwerk"
      test "$(blood-builder-fixed-compiler)" = "hello from bloodwerk"
      test "$(blood-builder-older-compiler)" = "hello from bloodwerk"
      test -f ${olderLibrary}/share/blood/blood-builder-older-library/lib.blood
      test "$(blood-builder-workspace)" = "area=12"
      grep -E '^crc [0-9]+$' <(blood-builder-native)
      test "$(blood-builder-external)" = "hello from http_app"
      test "$(blood-builder-generated-source)" = "hello from http_app"
      test -f ${library}/share/blood/blood-builder-library/lib.blood
      grep -F 'missing or invalid package provenance receipt for html' "$noCacheFailure/testBuildFailure.log"
      grep -E 'hash|integrity|mismatch' "$tamperedTreeFailure/testBuildFailure.log"
      touch "$out"
    ''
