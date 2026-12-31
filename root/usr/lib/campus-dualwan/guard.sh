#!/bin/sh
# Modular campus-dualwan functions. Sourced by the thin dispatcher.

guard_owned() {
    local rc
    regular_artifact "$RUN/guard" && regular_artifact "$RUN/guard.live" &&
        [ -s "$RUN/guard" ] && [ -s "$RUN/guard.live" ] || return 1
    nft_snapshot "$RUN/guard.probe" || return 1
    cmp -s "$RUN/guard.probe" "$RUN/guard.live"
    rc=$?
    safe_remove "$RUN/guard.probe" || return 1
    return "$rc"
}
# Capture nft output only when the producer itself succeeds. The temporary is
# created with noclobber/umask so a raced symlink or hardlink is rejected.

nft_snapshot() {
    local path=$1 rc
    [ -n "$path" ] || return 1
    safe_remove "$path" || return 1
    ( set -C; umask 077; nft -s list table inet campus_dualwan >"$path" 2>/dev/null )
    rc=$?
    if [ "$rc" -ne 0 ] || ! regular_artifact "$path" || [ ! -s "$path" ]; then
        safe_remove "$path" 2>/dev/null || :
        return 1
    fi
    return 0
}

guard_set() {
    # Install a transaction/selection guard only on LAN forwarding out the two managed
    # uplinks. Scope excludes router OUTPUT and wireless/LAN device configuration.
    local file=$1 exists=0 old_guard="$RUN/guard.rollback" old_live="$RUN/guard.live.rollback" restore="$RUN/guard.restore"
    safe_remove_all "$old_guard" "$old_live" "$restore" || return 1
    if nft list table inet campus_dualwan >/dev/null 2>&1; then
        guard_owned || return 1
        cmp -s "$file" "$RUN/guard" && return 0
        exists=1
        private_copy "$RUN/guard" "$old_guard" || return 1
        private_copy "$RUN/guard.live" "$old_live" || {
            safe_remove_all "$old_guard"
            return 1
        }
    fi
    private_copy "$file" "$RUN/guard.new" || {
        safe_remove_all "$old_guard" "$old_live"
        return 1
    }
    {
        if [ "$exists" = 1 ]; then
            printf '%s\n' 'delete table inet campus_dualwan'
        fi
        cat "$RUN/guard.new"
    } | private_write "$RUN/batch" || {
        safe_remove_all "$RUN/guard.new" "$RUN/batch" "$old_guard" "$old_live"
        return 1
    }
    if [ -s "$RUN/batch" ]; then
        nft -f "$RUN/batch" >/dev/null || {
            safe_remove_all "$RUN/guard.new" "$RUN/batch" "$old_guard" "$old_live"
            return 1
        }
    fi
    if [ -s "$file" ]; then
        if ! nft_snapshot "$RUN/guard.live.new"; then
            safe_remove_all "$RUN/guard.new" "$RUN/guard.live.new" "$RUN/batch"
            # Reinstall the previously proven table when possible. If this
            # recovery itself fails, mark the state unknown and remain blocked.
            if [ "$exists" = 1 ] && [ -s "$old_guard" ] && [ -s "$old_live" ] &&
               {
                   printf '%s\n' 'delete table inet campus_dualwan'
                   cat "$old_guard"
               } | private_write "$restore" &&
               nft -f "$restore" >/dev/null &&
               safe_remove "$RUN/guard" &&
               safe_remove "$RUN/guard.live" &&
               private_copy "$old_guard" "$RUN/guard" &&
               private_copy "$old_live" "$RUN/guard.live"; then
                safe_remove_all "$restore" "$old_guard" "$old_live"
                return 1
            fi
            safe_remove_all "$restore" "$old_guard" "$old_live"
            identity_fault_mark '保护规则快照失败，保护状态未确认，请重新应用'
            return 1
        fi
        safe_replace "$RUN/guard.new" "$RUN/guard" || {
            safe_remove_all "$RUN/guard.new" "$RUN/guard.live.new" "$RUN/batch" "$old_guard" "$old_live"
            identity_fault_mark '保护规则更新失败，保护状态未确认，请重新应用'
            return 1
        }
        safe_replace "$RUN/guard.live.new" "$RUN/guard.live" || {
            safe_remove_all "$RUN/guard.live.new" "$RUN/batch" "$old_guard" "$old_live"
            identity_fault_mark '保护规则快照提交失败，保护状态未确认，请重新应用'
            return 1
        }
    else
        safe_replace "$RUN/guard.new" "$RUN/guard" || {
            safe_remove_all "$RUN/guard.new" "$RUN/batch" "$old_guard" "$old_live"
            return 1
        }
        safe_remove "$RUN/guard.live" || return 1
    fi
    safe_remove_all "$RUN/batch" "$old_guard" "$old_live" "$restore"
}

# Keep only the actual directly attached private gateway (typically the secondary uplink UI)
# reachable through the unselected uplink. Never exempt a whole RFC1918 block.

gateway4() {
    local d=$1 gw
    gw=$(ip -4 route show table main default dev "$d" | awk '$1=="default" && $2=="via" {print $3; exit}')
    case "$gw" in ''|*[!0-9.]*) return 1;; esac
    printf '%s\n' "$gw" | awk -F. 'NF==4 && ($1==10 || ($1==172 && $2>=16 && $2<=31) || ($1==192 && $2==168)) {ok=1;for(i=1;i<=4;i++)if($i!~/^[0-9]+$/ || $i>255)ok=0} END {exit !ok}' || return 1
    ip -4 route get "$gw" oif "$d" | awk -v d="$d" -v g="$gw" '$1==g {for(i=1;i<NF;i++){if($i=="via")exit 1; if($i=="dev" && $(i+1)==d)ok=1}} END{if(!ok)exit 1}' || return 1
    printf '%s\n' "$gw"
}

guard_file() {
    local kind=$1 family m other nf item role ip net gw
    printf '# %s %s %s %s\n' "$kind" "$ld" "$cd4" "$fd4"
    printf 'table inet campus_dualwan {\n chain cdw_forward {\n type filter hook forward priority -5; policy accept;\n'
    for family in 4 6; do
        if [ "$family" = 4 ]; then m=$m4; nf=ipv4; else m=$m6; nf=ipv6; fi
        case "$kind:$m" in
            full:*|*:disabled) printf ' iifname "%s" oifname { "%s", "%s" } meta nfproto %s counter drop\n' "$ld" "$cd4" "$fd4" "$nf";;
            *:campus|*:f50)
                if [ "$family" = 4 ]; then
                    [ "$m" = campus ] && other=$fd4 || other=$cd4
                else
                    if [ "$m" = campus ]; then
                        other=$(device "$f6" 2>/dev/null)
                        [ -n "$other" ] || other=$fd4
                    else
                        other=$(device "$c6" 2>/dev/null)
                        [ -n "$other" ] || other=$cd4
                    fi
                    devname "$other" || continue
                fi
                if [ "$family" = 4 ]; then
                    for item in $(active_device_rule_items); do
                        ip=${item%%|*}; role=${item#*|}
                        if [ "$m" = campus ] && [ "$role" = f50 ]; then
                            printf ' iifname "%s" oifname "%s" ip saddr %s counter accept\n' "$ld" "$other" "$ip"
                        elif [ "$m" = f50 ] && [ "$role" = campus ]; then
                            printf ' iifname "%s" oifname "%s" ip saddr %s counter accept\n' "$ld" "$other" "$ip"
                        fi
                    done
                    if [ "$m" = campus ]; then
                        printf ' iifname "%s" oifname "%s" ip daddr 198.18.0.0/16 counter accept\n' "$ld" "$other"
                    else
                        for net in $(printf '%s' "$campus_allow_nets" | tr ',' ' '); do
                            private_cidr "$net" && printf ' iifname "%s" oifname "%s" ip daddr %s counter accept\n' "$ld" "$other" "$net"
                        done
                    fi
                    gw=$(gateway4 "$other")
                else
                    if [ "$m" = campus ]; then
                        printf ' iifname "%s" oifname "%s" ip6 daddr 2001:2::/64 counter accept\n' "$ld" "$other"
                    fi
                    gw=''
                fi
                if [ -n "$gw" ]; then
                    printf ' iifname "%s" oifname "%s" meta nfproto ipv4 ip daddr != %s counter drop\n' "$ld" "$other" "$gw"
                else printf ' iifname "%s" oifname "%s" meta nfproto %s counter drop\n' "$ld" "$other" "$nf"; fi;;
        esac
    done
    printf ' }\n'
    if [ "$kind" = quarantine ] && devname "$fd4" && [ "$fd4" != "$ld" ]; then
        printf ' chain cdw_quarantine { type filter hook forward priority -4; policy accept; iifname "%s" oifname "%s" counter drop; }\n' "$ld" "$fd4"
    fi
    printf '}\n'
}

identity_fault_mark() {
    local msg="$1"
    [ -n "$msg" ] || msg='接口身份发生变化，保护状态未确认，请重新应用'
    printf '%s\n' "$msg" | private_write "$RUN/identity_fault.tmp" &&
        safe_replace "$RUN/identity_fault.tmp" "$RUN/identity_fault" || return 1
    note "$msg" || return 1
    return 1
}

quarantine_mark() {
    local msg='F50 USB 身份无法自动恢复，已单侧隔离；请重新插拔 USB 或重新应用'
    printf '%s\n' "$msg" | private_write "$RUN/identity_fault.tmp" &&
        safe_replace "$RUN/identity_fault.tmp" "$RUN/identity_fault" || return 1
    if ! : | private_write "$RUN/quarantine.tmp" ||
       ! safe_replace "$RUN/quarantine.tmp" "$RUN/quarantine"; then
        identity_fault_mark '接口身份发生变化，保护状态未确认，请重新应用'
        return 1
    fi
    note "$msg" || return 1
    return 1
}

quarantine_file() {
    local oldld=$ld oldcd=$cd4 oldfd=$fd4
    ld=$1; cd4=$(device "$c4" 2>/dev/null); fd4=$2
    guard_file quarantine
    ld=$oldld; cd4=$oldcd; fd4=$oldfd
}

quarantine_identity() {
    local lan=$1 f50=$2 oldfd
    [ -n "$lan" ] || { identity_fault_mark; return 1; }
    if ! devname "$f50"; then f50=$(device "$f4" 2>/dev/null); fi
    if ! devname "$f50"; then
        oldfd=$(sed -n 's/^# active [^ ]* [^ ]* \([^ ]*\).*$/\1/p' "$RUN/guard" 2>/dev/null)
        devname "$oldfd" && f50=$oldfd
    fi
    # Once blocked, preserve an owned quarantine exactly, but still recheck
    # ownership so a later foreign edit is never silently trusted.
    if [ -e "$RUN/identity_fault" ]; then
        if guard_owned; then return 1; fi
        safe_remove "$RUN/quarantine" || return 1
        identity_fault_mark '接口身份变化或保护表被外部修改，保护状态未确认，请重新应用'
        return 1
    fi
    # Ownership is checked before any nft write. A foreign or untracked table
    # is never deleted, flushed, or adopted; only the blocked marker is written.
    guard_owned || { identity_fault_mark; return 1; }
    quarantine_file "$lan" "$f50" | private_write "$RUN/quarantine.guard.new" || {
        identity_fault_mark
        return 1
    }
    {
        echo 'delete table inet campus_dualwan'
        cat "$RUN/quarantine.guard.new"
    } | private_write "$RUN/quarantine.batch" || {
        safe_remove_all "$RUN/quarantine.guard.new" "$RUN/quarantine.batch"
        identity_fault_mark
        return 1
    }
    # nft -f applies one transaction: an error rolls back delete+replacement.
    if ! nft -f "$RUN/quarantine.batch" >/dev/null; then
        safe_remove_all "$RUN/quarantine.guard.new" "$RUN/quarantine.batch"
        identity_fault_mark
        return 1
    fi
    safe_replace "$RUN/quarantine.guard.new" "$RUN/guard" || {
        safe_remove "$RUN/quarantine.batch"
        identity_fault_mark
        return 1
    }
    if ! nft_snapshot "$RUN/guard.live.new"; then
        safe_remove_all "$RUN/quarantine.batch" "$RUN/guard.live.new"
        identity_fault_mark
        return 1
    fi
    safe_replace "$RUN/guard.live.new" "$RUN/guard.live" || {
        safe_remove "$RUN/quarantine.batch"
        identity_fault_mark
        return 1
    }
    safe_remove "$RUN/quarantine.batch"
    quarantine_mark
}

usb_device_like() {
    case "$1" in usb*|wwan*|enx*) return 0;; esac
    [ -e "/sys/class/net/$1/device" ] || return 1
    grep -Eiq 'usb|cdc[_-](ether|ncm)|wwan' "/sys/class/net/$1/device/uevent" "/sys/class/net/$1/device/driver/uevent" 2>/dev/null
}

try_rebind_f50() {
    local newld=$1 newcd=$2 newfd=$3 oldld oldcd oldfd state changed now retry line
    line=$(grep -E '^# (active|quarantine) ' "$RUN/guard" "$RUN/guard.live" 2>/dev/null | sed -n '1p')
    line=${line#*:}
    set -- $line
    state=$2; oldld=$3; oldcd=$4; oldfd=$5
    [ -n "$oldfd" ] && [ "$newld" = "$oldld" ] && [ "$newcd" = "$oldcd" ] || return 1
    if [ "$newfd" = "$oldfd" ]; then
        [ "$state" = quarantine ] || return 1
        changed=0
    else
        changed=1
    fi
    usb_device_like "$newfd" || return 1
    now=$(cut -d. -f1 /proc/uptime); case "$now" in ''|*[!0-9]*) now=0;; esac
    retry=$(cat "$RUN/rebind_until" 2>/dev/null); case "$retry" in ''|*[!0-9]*) retry=0;; esac
    [ "$now" -ge "$retry" ] || return 1
    printf '%s\n' "$((now+60))" | private_write "$RUN/rebind_until" || return 1
    ld=$newld; cd4=$newcd; fd4=$newfd
    # The logical interface and the USB characteristic are already checked by
    # the active generation. A transient DHCP/zone query must not turn a valid
    # re-enumeration into a whole-house quarantine.
    if ! bind4 "$f4" f50 >/dev/null 2>&1; then
        [ "$changed" = 1 ] && [ "$newfd" != "$newld" ] && [ "$newfd" != "$newcd" ] || return 1
    fi
    guard_file active | private_write "$RUN/rebind.guard" && guard_set "$RUN/rebind.guard" || return 1
    safe_remove "$RUN/rebind.guard" || return 1
    safe_remove_all "$RUN/identity_fault" "$RUN/quarantine"
    note "F50 USB 网卡已自动重新绑定为 $newfd，已安全重应用"
    return 0
}

guard_identity_matches() {
    local ld cd4 fd4
    regular_artifact "$RUN/guard" && regular_artifact "$RUN/guard.live" || return 1
    ld=$(l3 lan); cd4=$(device "$c4"); fd4=$(device "$f4")
    devname "$ld" && devname "$cd4" && devname "$fd4" &&
        grep -Fxq "# active $ld $cd4 $fd4" "$RUN/guard"
}

refresh_guard() {
    local ld cd4 fd4
    # Renew only the private gateway exception on DHCP/USB changes. Do not
    # silently move forwarding rules or credentials onto another device.
    ld=$(l3 lan); cd4=$(device "$c4"); fd4=$(device "$f4")
    if ! devname "$ld"; then
        identity_fault_mark
        return 1
    fi
    if ! devname "$cd4" || ! devname "$fd4" ||
       ! grep -Fxq "# active $ld $cd4 $fd4" "$RUN/guard"; then
        if devname "$cd4" && devname "$fd4" && try_rebind_f50 "$ld" "$cd4" "$fd4"; then return 0; fi
        quarantine_identity "$ld" "$fd4"
        return 1
    fi
    guard_file active | private_write "$RUN/renew.guard" && guard_set "$RUN/renew.guard"
}
