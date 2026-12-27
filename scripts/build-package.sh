#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail

case "${1:-}" in
  24.10.7) version=$1; gcc=13.3.0; ext=ipk; bytes=209012665
    digest=2665de309600ae30e4d64f8d9142bd2ccef831b8ce42b1f66bde225c0e7995b7 ;;
  25.12.2) version=$1; gcc=14.3.0; ext=apk; bytes=237455314
    digest=8b8c6a61c8f62ad984895607d7b7f4893d46a1528212e3460b5b6c60f85d3d35 ;;
  *) echo "Usage: $0 24.10.7|25.12.2" >&2; exit 2 ;;
esac
repo=$(cd "$(dirname "$0")/.." && pwd)
name=luci-app-campus-dualwan
archive="immortalwrt-sdk-${version}-ramips-mt7621_gcc-${gcc}_musl.Linux-x86_64.tar.zst"
url="https://downloads.immortalwrt.org/releases/$version/targets/ramips/mt7621/$archive"
cache="${SDK_CACHE_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/campus-dualwan}"
mkdir -p "$cache" "$repo/dist"
cache=$(cd "$cache" && pwd)
work=$(mktemp -d "${TMPDIR:-/tmp}/campus-dualwan-sdk.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
export LC_ALL=C

verify_archive() {
  test "$(wc -c <"$1")" -eq "$bytes" &&
    echo "$digest  $1" | sha256sum --status -c -
}
if [[ ! -s "$cache/$archive" ]]; then
  curl --proto '=https' --proto-redir '=https' --fail --show-error --location \
    --retry 3 "$url" -o "$work/$archive"
  verify_archive "$work/$archive" || { echo "SDK checksum/size mismatch" >&2; exit 1; }
  cp -- "$work/$archive" "$cache/$archive"
fi
verify_archive "$cache/$archive" || { echo "Invalid cached SDK: $cache/$archive" >&2; exit 1; }
tar -I zstd -xf "$cache/$archive" -C "$work"
sdk="$work/${archive%.tar.zst}"
cd "$sdk"
mkdir -p "package/$name"
cp -R "$repo/Makefile" "$repo/root" "package/$name/"

# This package contains only shell/JS/configs. Runtime dependencies are kept
# in package metadata; they need not be cross-compiled to assemble the files.
printf '%s\n' '# CONFIG_ALL is not set' '# CONFIG_ALL_KMODS is not set' \
  '# CONFIG_ALL_NONSHARED is not set' "CONFIG_PACKAGE_$name=m" > .config
make -j2 defconfig
make -j2 "package/$name/compile" V=s

out="$work/output"
mkdir "$out"
shopt -s nullglob
packages=(bin/packages/mipsel_24kc/base/"$name"*."$ext")
[[ ${#packages[@]} == 1 ]] || { echo "Expected exactly one $ext package" >&2; exit 1; }
package=$(basename "${packages[0]}")
cp "${packages[0]}" "$out/$package"
check_args=("$out/$package")
if [[ $ext == apk ]]; then
  apkbin="$sdk/staging_dir/host/bin/apk"
  # SDK signs the repository index by default. Sign the .apk itself as well.
  mkdir "$out/keys"
  cp public-key.pem "$out/keys/campus-dualwan-build.pem"
  "$apkbin" adbsign --allow-untrusted --sign-key private-key.pem "$out/$package"
  "$apkbin" verify --keys-dir "$out/keys" "$out/$package"
  check_args+=("$apkbin" "$out/keys")
fi
python3 "$repo/tests/check_package.py" "${check_args[@]}"
(
  cd "$out"
  if [[ $ext == apk ]]; then sha256sum "$package" keys/*.pem >SHA256SUMS
  else sha256sum "$package" >SHA256SUMS; fi
)
mkdir -p "$repo/dist/$version"
cp -R "$out/." "$repo/dist/$version/"
printf 'Built and checked: %s/dist/%s/%s\n' "$repo" "$version" "$package"
