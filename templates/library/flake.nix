{
  description = "Blood library package built with Nix";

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
          library = pkgs.buildBloodPackage {
            pname = "blood-example-library";
            version = "0.1.0";
            src = ./.;
            kind = "library";
            compiler = pkgs.bloodVersions."0.0.30";
          };
        in
        {
          default = library;
          library = library;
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
