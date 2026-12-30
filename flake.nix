{
  description = "Nix package for Blood";

  nixConfig = {
  };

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
      overlay = import ./overlays {
        packages = blueprintOutputs.packages;
      };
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
    in
    blueprintOutputs
    // {
      overlays.default = overlay;
      inherit bloodwerkChecks;
    };
}
