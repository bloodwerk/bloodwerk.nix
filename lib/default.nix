{ inputs, ... }:
inputs.nixpkgs.lib.extend (
  _final: prev: {
    bloodwerk = {
      buildBloodPackage = pkgs: pkgs.buildBloodPackage;
    };
    maintainers = prev.maintainers // {
      holgern = {
        github = "holgern";
        name = "holgern";
      };
    };
  }
)
