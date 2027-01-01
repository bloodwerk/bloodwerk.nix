# Frozen Blood compiler used to build fixtures that pin external dependency
# state (source revisions, package.lock commits). Pinning the compiler keeps
# those fixtures deterministic across Blood release updates, which move the
# candidate `blood` forward. Self-contained fixtures use the candidate instead.
{ pkgs }:

let
  system = pkgs.stdenv.hostPlatform.system;
in
pkgs.blood.overrideAttrs (old: {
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
})
