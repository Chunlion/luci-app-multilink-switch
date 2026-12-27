#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Optional: 24.10 R3G rootfs with this IPK installed + a static qemu-mipsel.
# Uses real MIPS ucode and libuci. Only the apply/status shell command is a stub.
# The read-only rootfs and disposable UCI config never modify router settings.
set -euo pipefail

# The smoke test is intentionally opt-in: it needs a disposable 24.10
# rootfs and a trusted static qemu-mipsel binary. CI invokes this script on
# every run so the check is visible, but skips cleanly until both paths are
# provisioned (for example on a self-hosted runner).
if [[ $# -eq 0 ]]; then
  if [[ -n ${CDW_R3G_ROOTFS:-} && -n ${CDW_STATIC_QEMU_MIPSEL:-} ]]; then
    set -- "$CDW_R3G_ROOTFS" "$CDW_STATIC_QEMU_MIPSEL"
  else
    echo "R3G MIPS RPC smoke skipped: set CDW_R3G_ROOTFS and CDW_STATIC_QEMU_MIPSEL to run it."
    exit 0
  fi
fi
if [[ $# -ne 2 ]]; then
  echo "usage: $0 ROOTFS STATIC_QEMU_MIPSEL" >&2
  exit 2
fi
r=$(realpath "$1")
p=$(realpath "$2")
[ -x "$r/usr/bin/ucode" ] && [ -x "$p" ] && [ -x "$r/usr/libexec/rpcd/campus-dualwan" ]
w=$(mktemp -d)
trap 'rm -rf -- "$w"' EXIT
mkdir -p "$w/config" "$w/tmp/lock"
cp "$r/etc/config/campus_dualwan" "$w/config/campus_dualwan"
printf '%s\n' "config interface 'campus'" "config interface 'usbwan'" > "$w/config/network"
# Actual MIPS ucode/libuci write/rename/lock. Stub only the successful or unsuccessful backend apply.
# Do not run network services or user/host shell inside the fixture.
cc -static -Os -s -x c -o "$w/sh" - <<'CC'
#include <string.h>
#include <unistd.h>
int main(int argc,char **argv){
 return argc==3 && !strcmp(argv[1],"-c") && !strcmp(argv[2],"/usr/libexec/campus-dualwan apply >/dev/null 2>&1") && access("/tmp/fail",F_OK)!=0 ? 0 : 1;
}
CC
B=(bwrap --unshare-user --uid 0 --gid 0 --ro-bind "$r" / --proc /proc --dev /dev --bind "$w/tmp" /tmp --bind "$w/config" /etc/config --ro-bind "$w/sh" /bin/busybox --ro-bind "$p" /tmp/qemu-mipsel /tmp/qemu-mipsel /usr/bin/ucode /usr/libexec/rpcd/campus-dualwan)
raw='{"config":{"enabled":true,"auto_login":true,"mode4":"balance","mode6":"disabled","campus_iface":"campus","f50_iface":"usbwan","campus_v6":"","f50_v6":"","campus_weight":2,"f50_weight":1,"interval":30,"portal_ip":"172.18.3.3","username":"fixture"},"password_action":"set","password":"fixture-only"}'
ok=$(printf '%s\n' "$raw" | "${B[@]}" transaction)
echo "$ok" | python3 -c 'import json,sys; v=json.load(sys.stdin); assert v["ok"], v'
get=$(printf '{}\n' | "${B[@]}" call get)
echo "$get" | python3 -c 'import json,sys; d=json.load(sys.stdin); assert sorted(d["interfaces"])==["campus","usbwan"]; v=d["config"]; assert v["enabled"] and v["has_password"] and "password" not in v and v["campus_weight"]==2 and v["mode4"]=="balance" and v["mode6"]=="disabled", v'
src=$(sha256sum "$w/config/campus_dualwan")
touch "$w/tmp/fail"
bad=$(printf '%s\n' "${raw/fixture-only/second-fixture}" | "${B[@]}" transaction)
echo "$bad" | python3 -c 'import json,sys; v=json.load(sys.stdin); assert v["ok"] is False, v'
test "$src" = "$(sha256sum "$w/config/campus_dualwan")"
echo "Official 24.10.7 MIPS ucode+uci writes/redacts credentials, selects independent modes, rolls back failed mock apply: PASS"
