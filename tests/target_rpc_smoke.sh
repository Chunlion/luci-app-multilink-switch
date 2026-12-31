#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Optional: 24.10 target rootfs with this IPK installed + a static qemu-mipsel.
# Uses real MIPS ucode and libuci. Only the apply/status shell command is a stub.
# The read-only rootfs and disposable UCI config never modify router settings.
set -euo pipefail

# Opt in through arguments locally, or through CI variables. CI always invokes
# this entry point so an unavailable disposable rootfs is visible as skipped.
if [[ $# -eq 0 ]]; then
  if [[ -n ${CDW_TARGET_ROOTFS:-} && -n ${CDW_STATIC_QEMU_MIPSEL:-} ]]; then
    set -- "$CDW_TARGET_ROOTFS" "$CDW_STATIC_QEMU_MIPSEL"
  else
    echo "target MIPS RPC smoke skipped: set CDW_TARGET_ROOTFS and CDW_STATIC_QEMU_MIPSEL to run it."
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
raw='{"config":{"enabled":true,"auto_login":true,"mode4":"balance","mode6":"disabled","campus_iface":"campus","f50_iface":"usbwan","campus_v6":"","f50_v6":"","campus_weight":2,"f50_weight":1,"campus_quota_mb":0,"f50_quota_mb":0,"quota_auto_switch":true,"quota_direction":"rx","quota_month_free_mb":0,"quota_month_cap_mb":0,"campus_month_free_mb":0,"f50_month_free_mb":0,"campus_month_quota_mb":0,"f50_month_quota_mb":0,"flush_conntrack_on_switch":true,"down_threshold":3,"up_threshold":2,"min_hold_sec":60,"dns_failover":false,"campus_allow_nets":"172.18.3.3/32","interval":30,"portal_ip":"172.18.3.3","username":"fixture"},"password_action":"set","password":"fixture-only"}'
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
