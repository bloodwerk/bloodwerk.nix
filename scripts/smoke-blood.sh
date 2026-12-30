#!/usr/bin/env bash
set -euo pipefail

package=${1:?usage: smoke-blood.sh PACKAGE-OUT EXPECTED-VERSION}
expected_version=${2:?usage: smoke-blood.sh PACKAGE-OUT EXPECTED-VERSION}
blood="$package/bin/blood"
blood_dev="$package/bin/blood-dev"

for executable in "$blood" "$blood_dev"; do
  if [[ ! -x "$executable" ]]; then
    printf 'missing executable: %s\n' "$executable" >&2
    exit 1
  fi
done

version_output=$("$blood" --version)
case "$version_output" in
  "blood $expected_version ("*) ;;
  *) printf 'unexpected blood version: %s\n' "$version_output" >&2; exit 1 ;;
esac

dev_output=$("$blood_dev" --version)
case "$dev_output" in
  "blood-dev "*) ;;
  *) printf 'unexpected blood-dev version output: %s\n' "$dev_output" >&2; exit 1 ;;
esac
"$blood" guide language >/dev/null

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export HOME="$tmp/home"
export XDG_CACHE_HOME="$tmp/cache"
export XDG_CONFIG_HOME="$tmp/config"
export XDG_DATA_HOME="$tmp/data"
export BLOOD_OFFLINE=1
mkdir -p "$HOME" "$XDG_CACHE_HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME"

"$blood" new "$tmp/hello"
sed -i "/^}/i\\    toolchain: \"$expected_version\"" "$tmp/hello/package.blood"
cd "$tmp/hello"
"$blood" check
"$blood" test
"$blood" build -o "$tmp/hello-bin"

output=$("$tmp/hello-bin")
if [[ "$output" != 'hello from hello' ]]; then
  printf 'unexpected built program output: %s\n' "$output" >&2
  exit 1
fi
run_output=$("$blood" run)
if [[ "$run_output" != 'hello from hello' ]]; then
  printf 'unexpected blood run output: %s\n' "$run_output" >&2
  exit 1
fi

interpreter=$(readelf -l "$tmp/hello-bin" | sed -n 's/.*Requesting program interpreter: \([^]]*\).*/\1/p')
if [[ "$interpreter" != /nix/store/* ]]; then
  printf 'generated binary does not use a Nix store interpreter: %s\n' "$interpreter" >&2
  exit 1
fi
if ldd "$tmp/hello-bin" | grep -q 'not found'; then
  printf 'generated binary has unresolved runtime dependencies\n' >&2
  exit 1
fi

IFS=. read -r major minor patch <<<"$expected_version"
mismatch_version="$major.$minor.$((10#$patch + 1))"
sed -i "s/toolchain: \"$expected_version\"/toolchain: \"$mismatch_version\"/" package.blood
if "$blood" check >"$tmp/mismatch.log" 2>&1; then
  printf 'Blood accepted a project pin for an unavailable compiler\n' >&2
  exit 1
fi
if ! grep -q 'is not installed' "$tmp/mismatch.log"; then
  cat "$tmp/mismatch.log" >&2
  printf 'unexpected unavailable-toolchain diagnostic\n' >&2
  exit 1
fi

sed -i "/toolchain:/d" package.blood
printf 'namespace invalid\npub fn incomplete( -> str {\n' > main.blood
if "$blood" check >"$tmp/invalid.log" 2>&1; then
  printf 'Blood accepted an invalid program\n' >&2
  exit 1
fi

printf 'Blood %s native smoke checks passed on %s\n' "$expected_version" "$(uname -m)"
