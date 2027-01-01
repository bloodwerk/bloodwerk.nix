{
  description = "Blood application built with Nix";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixpkgs-unstable";
    bloodwerk = {
      url = "github:bloodwerk/bloodwerk.nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs =
    {
      self,
      nixpkgs,
      bloodwerk,
    }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];
      forEachSystem =
        f:
        nixpkgs.lib.genAttrs systems (
          system:
          let
            pkgs = import nixpkgs {
              inherit system;
              overlays = [ bloodwerk.overlays.default ];
            };
          in
          f pkgs
        );
    in
    {
      packages = forEachSystem (
        pkgs:
        let
          app = pkgs.buildBloodPackage {
            pname = "hello-blood";
            version = "0.1.0";
            src = ./.;
            entry = "app.main";
            compiler = pkgs.bloodVersions."0.0.30";
          };
        in
        {
          default = app;
          hello = app;
        }
      );

      checks = forEachSystem (pkgs: {
        default = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
      });

      devShells = forEachSystem (pkgs: {
        default = pkgs.mkShellNoCC {
          packages = [
            pkgs.bloodVersions."0.0.30"
            pkgs.git
          ];
        };
      });
    };
}
