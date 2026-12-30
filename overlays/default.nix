{
  packages,
}:
final: _prev: {
  blood = packages.${final.stdenv.hostPlatform.system}.blood;
  buildBloodPackage = final.callPackage ../lib/build-blood-package { blood = final.blood; };
}
