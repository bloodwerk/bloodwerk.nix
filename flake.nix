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
      packages = builtins.mapAttrs (
        system: discovered:
        let
          pkgs = import inputs.nixpkgs {
            inherit system;
            config.allowUnfree = true;
          };
          versions = builtins.attrNames registry.releases;
          supported = builtins.filter (
            version: builtins.hasAttr system registry.releases.${version}.sources
          ) versions;
          fixedNames = map (version: "blood_" + builtins.replaceStrings [ "." ] [ "_" ] version) supported;
          fixedPackages = builtins.listToAttrs (
            map (version: {
              name = "blood_" + builtins.replaceStrings [ "." ] [ "_" ] version;
              value = mkBlood {
                inherit pkgs;
                release = registry.releases.${version};
              };
            }) supported
          );
          latestName = "blood_" + builtins.replaceStrings [ "." ] [ "_" ] registry.latest;
          collisions = builtins.filter (name: builtins.hasAttr name discovered) fixedNames;
        in
        if !(builtins.hasAttr "blood" discovered) then
          discovered
        else if !(builtins.elem registry.latest supported) then
          throw "Latest Blood release ${registry.latest} has no archive for ${system}"
        else if builtins.hasAttr "blood_latest" discovered || collisions != [ ] then
          throw "Blood versioned package names collide with Blueprint packages for ${system}"
        else
          discovered
          // fixedPackages
          // {
            blood_latest = fixedPackages.${latestName};
            default = discovered.default or discovered.blood;
          }
      ) blueprintOutputs.packages;
      overlay = import ./overlays { inherit packages; };
      bloodwerkChecks = builtins.listToAttrs (
        map (system: {
          name = system;
          value =
            if
              builtins.elem system [
                "x86_64-linux"
                "aarch64-linux"
              ]
            then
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
        if
          builtins.elem system [
            "x86_64-linux"
            "aarch64-linux"
          ]
        then
          let
            pkgs = import inputs.nixpkgs {
              inherit system;
              config.allowUnfree = true;
              overlays = [ overlay ];
            };
            systemPackages = packages.${system};
            versions = builtins.attrNames registry.releases;
            supported = builtins.filter (
              version: builtins.hasAttr system registry.releases.${version}.sources
            ) versions;
            fixedNames = map (version: "blood_" + builtins.replaceStrings [ "." ] [ "_" ] version) supported;
          in
          assert builtins.all (name: builtins.hasAttr name systemPackages) fixedNames;
          assert pkgs.blood.drvPath == systemPackages.blood.drvPath;
          assert pkgs.blood_latest.drvPath == systemPackages.blood_latest.drvPath;
          assert builtins.all (name: pkgs.${name}.drvPath == systemPackages.${name}.drvPath) fixedNames;
          assert systemPackages.default.drvPath == systemPackages.blood.drvPath;
          current
          // {
            "blood-versioned-packages" = pkgs.runCommand "blood-versioned-packages-check" { } "touch $out";
          }
        else
          current
      ) blueprintOutputs.checks;
    in
    blueprintOutputs
    // {
      inherit packages checks bloodwerkChecks;
      overlays.default = overlay;
    };
}
