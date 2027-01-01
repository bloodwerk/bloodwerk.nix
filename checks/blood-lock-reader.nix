{
  pkgs,
  system,
  ...
}:

let
  supportedSystems = [
    "x86_64-linux"
    "aarch64-linux"
  ];
in
if !(builtins.elem system supportedSystems) then
  pkgs.runCommand "blood-lock-reader-check" { meta.platforms = supportedSystems; } ''
    touch "$out"
  ''
else
  let
    lib = pkgs.lib;
    fixtureCommit = "c3b7430d145ebedb7248e0b92a86780d14c8c211";
    reader = import ../lib/build-blood-package/lock.nix { inherit lib; };
    validCommit = "0123456789abcdef0123456789abcdef01234567";
    validHash = "blake3:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
    goodEntry = commit: ''
      LockedDep {
        name: "dependency"
        url: "https://example.com/dependency.git"
        commit: "${commit}"
        hash: "${validHash}"
        path: "packages/dependency"
        caps: [.Fs, .Net]
        allow_ffi: true
        allow_callbacks: ["callback"]
      }
    '';
    goodLock = ''
      Lock {
        schema_version: 1
        root_digest: "${validHash}"
        deps: [${goodEntry validCommit}]
      }
    '';
    parses = text: (builtins.tryEval (builtins.deepSeq (reader.readText "fixture" text) true)).success;
    base = goodEntry validCommit;
    invalidLocks = [
      "Lock { schema_version: 2, deps: [] }"
      "Lock { unknown: true, deps: [] }"
      "Lock { deps: [${base}${base}] }"
      ''Lock { deps: [LockedDep { name: "dependency", url: "https://example.com/dependency.git", hash: "${validHash}" }] }''
      (builtins.replaceStrings [ validCommit ] [ "not-a-commit" ] goodLock)
      (builtins.replaceStrings [ validHash ] [ "blake3:short" ] goodLock)
      (builtins.replaceStrings
        [ "https://example.com/dependency.git" ]
        [ "http://example.com/dependency.git" ]
        goodLock
      )
      (builtins.replaceStrings
        [ "https://example.com/dependency.git" ]
        [ "https://user@example.com/dependency.git" ]
        goodLock
      )
      (builtins.replaceStrings [ "packages/dependency" ] [ "../dependency" ] goodLock)
      (builtins.replaceStrings [ "packages/dependency" ] [ "/absolute/dependency" ] goodLock)
      (builtins.replaceStrings [ "allow_ffi: true" ] [ "unknown: true" ] goodLock)
      ''Lock { deps: [LockedDep { name: "unterminated" }''
    ];
    external = reader.read ../lib/build-blood-package/tests/external/package.lock;
    git = reader.read ../lib/build-blood-package/tests/git-dep/package.lock;
    stale = reader.read ../lib/build-blood-package/tests/external-stale-commit.lock;
    byName = entries: name: lib.findFirst (entry: entry.name == name) null entries;
    http = byName external "http";
    tlsIo = byName external "tls.io";
    tlsEntries = lib.filter (entry: entry.name == "tls") external;
  in
  assert parses goodLock;
  assert lib.all (text: !(parses text)) invalidLocks;
  assert (builtins.length external) == 5;
  assert lib.all (entry: entry.commit == fixtureCommit) external;
  assert lib.elem "tls" http.deps;
  assert lib.elem "tls" tlsIo.deps;
  assert builtins.length tlsEntries == 1;
  assert (builtins.head git).rev == (builtins.head git).commit;
  assert (builtins.head git).allow_ffi;
  assert (builtins.head stale).commit != fixtureCommit;
  pkgs.runCommand "blood-lock-reader-check" { meta.platforms = supportedSystems; } ''
    touch "$out"
  ''
