{
  packages,
}:
final: _prev: {
  blood = packages.${final.stdenv.hostPlatform.system}.blood;
}
