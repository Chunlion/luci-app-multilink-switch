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
pkg_version=$(sed -n 's/^PKG_VERSION:=//p' "$repo/Makefile" | head -n 1)
pkg_release=$(sed -n 's/^PKG_RELEASE:=//p' "$repo/Makefile" | head -n 1)
: "${pkg_version:?PKG_VERSION is missing from $repo/Makefile}"
: "${pkg_release:?PKG_RELEASE is missing from $repo/Makefile}"
if ! source_commit=$(git -C "$repo" rev-parse HEAD 2>/dev/null); then
  echo "Refusing to build: source directory is not a Git checkout" >&2
  exit 1
fi
source_status=$(git -C "$repo" status --porcelain=v1 --untracked-files=all)
if [[ -n "$source_status" ]]; then
  echo "Refusing to build from a dirty source tree; commit or remove local changes first" >&2
  printf '%s\n' "$source_status" >&2
  exit 1
fi
source_clean=true
if ! source_date_epoch=$(git -C "$repo" show -s --format=%ct "$source_commit"); then
  echo "Refusing to build: cannot determine the source commit timestamp" >&2
  exit 1
fi
if [[ ! "$source_date_epoch" =~ ^[0-9]+$ ]]; then
  echo "Refusing to build: source commit timestamp is not a Unix epoch" >&2
  exit 1
fi
if [[ -n "${SOURCE_DATE_EPOCH:-}" && "$SOURCE_DATE_EPOCH" != "$source_date_epoch" ]]; then
  echo "Refusing to build: SOURCE_DATE_EPOCH does not match source commit timestamp" >&2
  exit 1
fi
export SOURCE_DATE_EPOCH="$source_date_epoch"
archive="immortalwrt-sdk-${version}-ramips-mt7621_gcc-${gcc}_musl.Linux-x86_64.tar.zst"
url="https://downloads.immortalwrt.org/releases/$version/targets/ramips/mt7621/$archive"
cache="${SDK_CACHE_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/campus-dualwan}"
mkdir -p "$cache" "$repo/dist"
cache=$(cd "$cache" && pwd)
work=$(mktemp -d "${TMPDIR:-/tmp}/campus-dualwan-sdk.XXXXXXXX")
publish=$(mktemp -d "$repo/dist/.${version}.publish.XXXXXXXX")
version_dir="$repo/dist/$version"
backup_root=
backup=
cleanup() {
  rc=$?
  if (( rc != 0 )) && [[ -n "$backup" ]] &&
     [[ -e "$backup" || -L "$backup" ]] &&
     [[ ! -e "$version_dir" && ! -L "$version_dir" ]]; then
    if ! mv -- "$backup" "$version_dir"; then
      echo "Failed to restore the previous build at $version_dir" >&2
      rc=1
    fi
  fi
  rm -rf -- "$work" "$publish"
  if [[ -n "$backup_root" ]]; then
    rm -rf -- "$backup_root"
  fi
  exit "$rc"
}
trap cleanup EXIT
backup_root=$(mktemp -d "$repo/dist/.${version}.backup.XXXXXXXX")
backup="$backup_root/old"
export LC_ALL=C

verify_archive() {
  test "$(wc -c <"$1")" -eq "$bytes" &&
    echo "$digest  $1" | sha256sum --status -c -
}
if [[ ! -s "$cache/$archive" ]]; then
  # Bound both connection setup and total transfer time so a stalled
  # download cannot consume the whole package job.
  curl --proto '=https' --proto-redir '=https' --fail --show-error --location \
    --connect-timeout 30 --max-time 1800 --retry 3 "$url" -o "$work/$archive"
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
package_sha256=$(sha256sum "$out/$package" | awk '{print $1}')
cat >"$publish/BUILDINFO" <<EOF
format=1
source_commit=$source_commit
package_name=$name
package_version=$pkg_version
package_release=$pkg_release
sdk_archive=$archive
sdk_url=$url
sdk_sha256=$digest
package_file=$package
package_sha256=$package_sha256
clean=$source_clean
source_date_epoch=$source_date_epoch
EOF
python3 "$repo/tests/check_buildinfo.py" "$publish/BUILDINFO" \
  --package "$out/$package" \
  --makefile "$repo/Makefile" \
  --source-commit "$source_commit" \
  --source-date-epoch "$source_date_epoch"
cp -R "$out/." "$publish/"
# Publish only after all checks and metadata generation succeeded. Move the
# previous directory aside first so a failed switch can restore it without loss.
if [[ -e "$version_dir" || -L "$version_dir" ]]; then
  mv -- "$version_dir" "$backup"
fi
if ! mv -- "$publish" "$version_dir"; then
  echo "Failed to switch the new build into $version_dir" >&2
  exit 1
fi
printf 'Built and checked: %s/dist/%s/%s\n' "$repo" "$version" "$package"
