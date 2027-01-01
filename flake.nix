{
  description = "Nix package for Blood";

  nixConfig = { };

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixpkgs-unstable";
    systems.url = "github:nix-systems/default";
    blueprint = {
      url = "github:numtide/blueprint";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.systems.follows = "systems";
    };
    treefmt-nix = {
      url = "github:numtide/treefmt-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    flake-parts = {
      url = "github:hercules-ci/flake-parts";
      inputs.nixpkgs-lib.follows = "nixpkgs";
    };
  };

  outputs =
    inputs:
    let
      blueprintOutputs = inputs.blueprint {
        inherit inputs;
        nixpkgs.config.allowUnfree = true;
      };
      registry = import ./packages/blood/versions.nix;
      mkBlood = import ./packages/blood/mk-blood.nix;
      overlay = import ./overlays;
      supportedSystems = [
        "x86_64-linux"
        "aarch64-linux"
      ];
      hostVersions =
        system:
        builtins.filter (version: registry.releases.${version}.platforms ? ${system}) registry.versions;
      packageName = version: "blood_" + builtins.replaceStrings [ "." ] [ "_" ] version;
      packages = builtins.mapAttrs (
        system: discovered:
        let
          pkgs = import inputs.nixpkgs {
            inherit system;
            config.allowUnfree = true;
          };
          supported = hostVersions system;
          versioned = builtins.listToAttrs (
            map (version: {
              name = version;
              value = mkBlood {
                inherit pkgs;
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
                value = versioned.${version};
              in
              [
                {
                  name = packageName version;
                  value = value;
                }
                {
                  name = "blood-${version}";
                  value = value;
                }
              ]
            ) supported
          );
          generatedNames =
            builtins.attrNames fixed
            ++ (
              if latest == null then
                [ ]
              else
                [
                  "blood"
                  "blood_latest"
                  "blood-latest"
                ]
            );
          collisions = builtins.filter (
            name: name != "blood" && builtins.hasAttr name discovered
          ) generatedNames;
        in
        if !(builtins.hasAttr "blood" discovered) then
          discovered
        else if collisions != [ ] then
          throw "Blood versioned package names collide with Blueprint packages for ${system}: ${builtins.concatStringsSep ", " collisions}"
        else
          discovered
          // fixed
          // (
            if latest == null then
              { }
            else
              {
                blood = latest;
                blood_latest = latest;
                blood-latest = latest;
                default = latest;
              }
          )
      ) blueprintOutputs.packages;
      bloodwerkChecks = builtins.listToAttrs (
        map (system: {
          name = system;
          value =
            if builtins.elem system supportedSystems then
              let
                pkgs = import inputs.nixpkgs {
                  inherit system;
                  config.allowUnfree = true;
                  overlays = [ overlay ];
                };
              in
              {
                git-dependency = import ./nix-tests/build-blood-git-dependency.nix { inherit pkgs; };
              }
            else
              { };
        }) (import inputs.systems)
      );
      checks = builtins.mapAttrs (
        system: current:
        if builtins.elem system supportedSystems then
          let
            pkgs = import inputs.nixpkgs {
              inherit system;
              config.allowUnfree = true;
              overlays = [ overlay ];
            };
            systemPackages = packages.${system};
            supported = hostVersions system;
            latest = builtins.elemAt supported (builtins.length supported - 1);
            fixedNames = map packageName supported;
            dashNames = map (version: "blood-${version}") supported;
            allAliases = fixedNames ++ dashNames;
          in
          assert supported != [ ];
          assert builtins.all (name: builtins.hasAttr name systemPackages) (
            allAliases
            ++ [
              "blood"
              "blood_latest"
              "blood-latest"
              "default"
            ]
          );
          assert systemPackages.blood.drvPath == systemPackages.blood_latest.drvPath;
          assert systemPackages.blood.drvPath == systemPackages.blood-latest.drvPath;
          assert systemPackages.blood.drvPath == systemPackages.default.drvPath;
          assert builtins.all (
            name: systemPackages.${name}.drvPath == systemPackages.${name}.drvPath
          ) allAliases;
          assert builtins.all (name: pkgs.${name}.drvPath == systemPackages.${name}.drvPath) allAliases;
          assert pkgs.blood.drvPath == systemPackages.blood.drvPath;
          assert pkgs.blood_latest.drvPath == systemPackages.blood_latest.drvPath;
          assert pkgs.bloodVersions.${latest}.drvPath == systemPackages.blood.drvPath;
          assert builtins.all (
            version: pkgs.bloodVersions.${version}.drvPath == systemPackages.${packageName version}.drvPath
          ) supported;
          assert builtins.all (
            version:
            systemPackages.${packageName version}.version
            == (builtins.fromJSON (builtins.readFile ./packages/blood/versions/${version}.json)).version
          ) supported;
          assert
            registry.latest == (builtins.elemAt registry.versions (builtins.length registry.versions - 1));
          current
          // {
            "blood-versioned-packages" = pkgs.runCommand "blood-versioned-packages-check" { } "touch $out";
            "blood-registry-tests" =
              pkgs.runCommand "blood-registry-tests"
                {
                  nativeBuildInputs = [ pkgs.python313 ];
                }
                ''
                  mkdir -p tests scripts packages/blood
                  cp -R ${./tests}/. tests/
                  cp -R ${./scripts}/. scripts/
                  cp ${./packages/blood/schema.json} packages/blood/schema.json
                  cp -R ${./packages/blood/versions} packages/blood/versions
                  python3 -m unittest discover -s tests -q
                  touch $out
                '';
          }
        else
          current
      ) blueprintOutputs.checks;
    in
    blueprintOutputs
    // {
      inherit packages checks bloodwerkChecks;
      overlays.default = overlay;
      templates = (blueprintOutputs.templates or { }) // {
        default = {
          path = ./templates/default;
          description = "Minimal Blood development shell with a pinned compiler";
        };
        application = {
          path = ./templates/application;
          description = "Blood application with Nix build, checks and development shell";
        };
        library = {
          path = ./templates/library;
          description = "Blood source library with Nix build, checks and development shell";
        };
      };
    };
}
