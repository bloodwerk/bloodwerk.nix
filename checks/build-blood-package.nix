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
    fixtureBlood = blood.overrideAttrs (old: {
      version = "0.0.28";
      doInstallCheck = false;
      src = pkgs.fetchurl {
        url = "https://github.com/anomalyco/blood/releases/download/v0.0.28/blood-0.0.28-linux-${
          if system == "x86_64-linux" then "x86_64" else "arm64"
        }.tar.gz";
        hash =
          if system == "x86_64-linux" then
            "sha256-ZyL0jsBAcBdZXAU5aCB3EyOFYHcQ8WV+N2aISmSDNls="
          else
            "sha256-ZXYQ82osCwQUimUfLxMI9Y7zBOEfKZGkt+CtIgfbG84=";
      };
      passthru = old.passthru // {
        sourceRev = "c3b7430d145ebedb7248e0b92a86780d14c8c211";
        source = pkgs.fetchFromGitHub {
          owner = "anomalyco";
          repo = "blood";
          rev = "c3b7430d145ebedb7248e0b92a86780d14c8c211";
          hash = "sha256-zrrGGLIhVESmj6Yd/4zyQJtJrrpoHn4gO2+DwNsaMEE=";
        };
      };
    });
    fixtures = ../lib/build-blood-package/tests;

    application = buildBloodPackage {
      pname = "blood-builder-app";
      version = "0.1.0";
      src = "${fixtures}/app";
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
    unsupportedSchema = builtins.tryEval (
      (buildBloodPackage {
        pname = "blood-builder-unsupported-schema";
        version = "0.1.0";
        src = "${fixtures}/app";
        compiler = unsupportedSchemaCompiler;
      }).drvPath
    );
  in
  assert !staleCommit.success;
  assert !unsupportedSchema.success;
  assert !unsupportedLockSchema.success;
  assert !unsupportedReceipt.success;
  assert !unsupportedTagReceipt.success;
  pkgs.runCommand "blood-build-package-check"
    {
      nativeBuildInputs = [
        application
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
      test "$(blood-builder-workspace)" = "area=12"
      grep -E '^crc [0-9]+$' <(blood-builder-native)
      test "$(blood-builder-external)" = "hello from http_app"
      test "$(blood-builder-generated-source)" = "hello from http_app"
      test -f ${library}/share/blood/blood-builder-library/lib.blood
      grep -F 'missing or invalid package provenance receipt for html' "$noCacheFailure/testBuildFailure.log"
      grep -E 'hash|integrity|mismatch' "$tamperedTreeFailure/testBuildFailure.log"
      touch "$out"
    ''
