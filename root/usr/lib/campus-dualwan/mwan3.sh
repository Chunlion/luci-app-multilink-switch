#!/bin/sh
# Modular campus-dualwan functions. Sourced by the thin dispatcher.

device() {
    local val parent
    val=$(l3 "$1")
    if ! devname "$val"; then
        val=$(uc "network.$1.device")
        case "$val" in @*) parent=${val#@}; name "$parent" || return 1; val=$(l3 "$parent"); [ -n "$val" ] || val=$(uc "network.$parent.device");; esac
    fi
    devname "$val" || return 1; printf '%s\n' "$val"
}
# CDC-NCM re-enumeration can leave a carrier with a stale DHCP address or no
# default route. Reset only the configured F50 interface and rate-limit it.

recover_f50_ipv4() {
    local iface st d up address route gw carrier physical has_carrier now retry fails
    local v6 vd v6route usb_path next_path authorized
    iface=$(cfg f50_iface)
    iface_name "$iface" || return 0
    st=$(nstat "$iface") || return 0
    d=$(printf '%s' "$st" | jf '@.l3_device')
    [ -n "$d" ] || d=$(device "$iface")
    devname "$d" || return 0
    up=$(printf '%s' "$st" | jf '@.up')
    address=$(printf '%s' "$st" | jf '@["ipv4-address"][0].address')
    route=$(ip -4 route show table main default dev "$d" 2>/dev/null)
    gw=$(printf '%s\n' "$route" | awk '$1=="default" {for(i=1;i<=NF;i++) if($i=="via") {print $(i+1); exit}}')
    now=$(cut -d. -f1 /proc/uptime); case "$now" in ''|*[!0-9]*) now=0;; esac
    if [ "$up" = true ] && [ -n "$address" ]; then
        case "$address" in
            0.*) ;;
            *)
                if printf '%s\n' "$route" | grep -q '^default '; then
                    if [ -n "$gw" ] && command -v ping >/dev/null 2>&1; then
                        if ping -I "$d" -c 1 -W 1 "$gw" >/dev/null 2>&1; then
                            safe_remove "$RUN/f50_recover"
                            return 0
                        fi
                        retry=$(cat "$RUN/f50_recover" 2>/dev/null)
                        case "$retry" in *'|'*) fails=${retry#*|};; *) fails=0;; esac
                        case "$fails" in ''|*[!0-9]*) fails=0;; esac
                        fails=$((fails+1))
                        [ "$fails" -lt 2 ] && {
                            printf '%s|%s\n' "$((now+2))" "$fails" | private_write "$RUN/f50_recover"
                            return 0
                        }
                    else
                        safe_remove "$RUN/f50_recover"
                        return 0
                    fi
                fi
            ;;
        esac
    fi
    carrier=$(ubus call network.device status "{\"name\":\"$d\"}" 2>/dev/null | jf '@.carrier')
    physical=$(cat "/sys/class/net/$d/carrier" 2>/dev/null)
    has_carrier=0
    if [ "$carrier" = true ] || [ "$physical" = 1 ]; then has_carrier=1; fi
    retry=$(cat "$RUN/f50_recover" 2>/dev/null)
    retry=${retry%%|*}; case "$retry" in ''|*[!0-9]*) retry=0;; esac
    [ "$now" -ge "$retry" ] || return 0
    if [ "$has_carrier" = 1 ] && command -v ifdown >/dev/null 2>&1 && command -v ifup >/dev/null 2>&1; then
        printf '%s\n' "$((now+30))" | private_write "$RUN/f50_recover" || return 0
        ifdown "$iface" >/dev/null 2>&1 || :
        sleep 1
        if ifup "$iface" >/dev/null 2>&1; then
            sleep 1
            st=$(nstat "$iface")
            d=$(printf '%s' "$st" | jf '@.l3_device'); devname "$d" || d=$d
            carrier=$(printf '%s' "$st" | jf '@.up')
            route=$(ip -4 route show table main default dev "$d" 2>/dev/null)
            gw=$(printf '%s\n' "$route" | awk '$1=="default" {for(i=1;i<=NF;i++) if($i=="via") {print $(i+1); exit}}')
            if [ "$carrier" = true ] && printf '%s\n' "$route" | grep -q '^default '; then
                if [ -z "$gw" ] || ! command -v ping >/dev/null 2>&1 || ping -I "$d" -c 1 -W 1 "$gw" >/dev/null 2>&1; then
                    v6=$(cfg f50_v6)
                    if iface_name "$v6"; then
                        vd=$(device "$v6" 2>/dev/null); [ -n "$vd" ] || vd=$d
                        v6route=$(ip -6 route show table main default dev "$vd" 2>/dev/null)
                        printf '%s\n' "$v6route" | grep -q '^default ' || { ifdown "$v6" >/dev/null 2>&1 || :; sleep 1; ifup "$v6" >/dev/null 2>&1 || :; }
                    fi
                    safe_remove "$RUN/f50_recover"
                    note 'F50 IPv4 接口未获得有效地址或默认路由，已重新获取 DHCP'
                    return 2
                fi
            fi
        fi
    fi
    # CDC-NCM devices can remain carrier-less after a DHCP retry. Re-authorize
    # only a confirmed USB device, with a five-minute cooldown.
    usb_device_like "$d" || { note 'F50 IPv4 接口恢复失败，已等待下一轮重试'; return 0; }
    usb_path=$(readlink -f "/sys/class/net/$d/device" 2>/dev/null)
    [ -n "$usb_path" ] || usb_path="/sys/class/net/$d/device"
    authorized=''
    while [ -n "$usb_path" ] && [ "$usb_path" != / ]; do
        if [ -w "$usb_path/authorized" ]; then authorized="$usb_path/authorized"; break; fi
        next_path=${usb_path%/*}; [ "$next_path" = "$usb_path" ] && break; usb_path=$next_path
    done
    [ -n "$authorized" ] || { note 'F50 IPv4 接口恢复失败，已等待下一轮重试'; return 0; }
    printf '%s\n' "$((now+300))" | private_write "$RUN/f50_recover" || return 0
    printf '0\n' >"$authorized" 2>/dev/null || return 0
    sleep 2
    printf '1\n' >"$authorized" 2>/dev/null || :
    note 'F50 USB 网卡未恢复，已尝试重新授权设备'
    return 0
}

zone() {
    local z nets found
    for z in $(uci -q show firewall | sed -n 's/^firewall\.\([^.=]*\)=zone$/\1/p'); do
        case "$(uc "firewall.$z.enabled")" in 0|off|no|false|disabled) continue;; esac
        nets=$(uc "firewall.$z.network"); case " $nets " in *" $1 "*) [ -z "$found" ] || return 1; found=$z;; esac
    done
    [ -n "$found" ] && printf '%s\n' "$found"
}

bind4() {
    local iface=$1 role=$2 z zn item d allow4=0 allow6=0
    iface_name "$iface" && [ "$(uc "network.$iface")" = interface ] || return 1
    z=$(zone "$iface") || return 1; zn=$(uc "firewall.$z.name")
    [ "$(uc "firewall.$z.family")" != ipv6 ] || return 1
    [ -n "$zn" ] && [ "$z" != "$zl" ] && flag_on "$(uc "firewall.$z.masq")" || return 1
    for item in $(uci -q show firewall | sed -n 's/^firewall\.\([^.=]*\)=forwarding$/\1/p'); do
        case "$(uc "firewall.$item.enabled")" in 0|off|no|false|disabled) continue;; esac
        [ "$(uc "firewall.$item.src")" = "$lan_zone" ] && [ "$(uc "firewall.$item.dest")" = "$zn" ] || continue
        case "$(uc "firewall.$item.family")" in
            ipv4) allow4=1;;
            ipv6) allow6=1;;
            ''|any|'*') allow4=1; allow6=1;;
        esac
    done
    [ "$allow4" = 1 ] || return 1
    if wants "$m6" "$role"; then [ "$allow6" = 1 ] || return 1; fi
    d=$(device "$iface") && [ "$d" != "$ld" ] && [ "$d" != lo ] || return 1
    printf '%s\n' "$d"
}
# First enable and any changed mwan3 layout require live IPv6 proof. After a
# successful application the same exact layout may boot with a netifd WAN
# explicitly down; mwan3 keeps that member offline until its own tracking passes.

approved_offline() {
    local dig; [ "$(jf '@.up')" = false ] || return 1
    [ -s "$STATE/installed.sha" ] && owns_config || return 1
    dig=$(render | sha256sum | awk '{print $1}')
    [ "$dig" = "$(cat "$STATE/installed.sha")" ] && [ "$dig" = "$(sha "$ETC/config/mwan3")" ]
}

fit6() {
    local iface=$1 parent=$2 dev=$3 kind=$4 z zone4 n6state ownpd lanpd entry
    name "$iface" && [ "$(uc "network.$iface")" = interface ] && [ "$(device "$iface")" = "$dev" ] || return 1
    z=$(zone "$iface") || return 1; zone4=$(zone "$parent"); [ "$z" = "$zone4" ] || return 1
    [ "$(uc "firewall.$z.family")" != ipv4 ] || return 1
    n6state=$(nstat "$iface") || return 1
    if printf '%s' "$n6state" | approved_offline; then
        flag_on "$(uc "firewall.$z.masq6")" && return 0
        # A down native single uplink cannot own a currently advertised GUA.
        [ "$kind" = single ] && [ -z "$(uc network.lan.ip6addr)" ] &&
            ! nstat lan | jf '@["ipv6-prefix-assignment"][*].address' | grep -Eq '^[23][[:xdigit:]]{3}:'
        return $?
    fi
    [ "$(printf '%s' "$n6state" | jf '@.up')" = true ] || return 1
    # Dual independent carriers require pre-existing IPv6 masquerading and a usable
    # non-source-specific default per egress. This software never enables NAT66.
    if flag_on "$(uc "firewall.$z.masq6")"; then
        ip -6 route show table main default dev "$dev" 2>/dev/null | grep -Eq '^default (via|dev|nhid) ' || return 1
        ip -6 addr show dev "$ld" scope global 2>/dev/null | grep -q 'inet6 ' || return 1
        return 0
    fi
    [ "$kind" = single ] || return 1
    # Native PD: require a global delegated prefix specifically assigned to LAN.
    ownpd=$(printf '%s' "$n6state" | jf '@["ipv6-prefix"][*].assigned.lan.address' | grep -E '^[23][[:xdigit:]]{3}:') || return 1
    lanpd=$(nstat lan | jf '@["ipv6-prefix-assignment"][*].address' | grep -E '^[23][[:xdigit:]]{3}:') || return 1
    for entry in $lanpd; do printf '%s\n' "$ownpd" | grep -Fx "$entry" >/dev/null || return 1; done
    [ -z "$(uc network.lan.ip6addr)" ] || return 1
    ip -6 route show table main default dev "$dev" | grep -q '^default '
}
# Compare the live LAN and uplink prefixes, including unequal masks.
# An unplugged DHCP device with no address remains a valid offline member.

separate_subnets() {
    local addresses
    addresses=$(ip -4 -o addr show scope global) || return 1
    printf '%s\n' "$addresses" | awk -v lan="$ld" -v campus="$cd4" -v mobile="$fd4" '
        $3=="inet" {
            sub(/@.*/, "", $2)
            if ($2!=lan && $2!=campus && $2!=mobile) next
            if (split($4,a,/[.\/]/)!=5 || a[5]>32) exit 1
            addr=((a[1]*256+a[2])*256+a[3])*256+a[4]
            span=1; for(i=a[5];i<32;i++) span*=2
            start=addr-addr%span
            for(i=1;i<=n;i++)
                if(dev[i]!=$2 && start<hi[i] && start+span>lo[i]) exit 1
            n++; dev[n]=$2; lo[n]=start; hi[n]=start+span
        }'
}

validate() {
    local kind v cm fm iface
    committed network && committed firewall || { bad '网络或防火墙存在未提交的更改，请先处理'; return 1; }
    [ "$enabled" = 1 ] && mode "$m4" && { [ "$m6" = disabled ] || mode "$m6"; } && number "$cw" 1 100 && number "$fw" 1 100 && number "$gap" 5 3600 && quota_number "${qcm:-0}" && quota_number "${qfm:-0}" && quota_number "${qmonth_free:-0}" && quota_number "${qmonth_cap:-0}" && quota_flag "${quota_auto:-0}" && quota_direction_valid "$quota_direction" && quota_flag "${flush_conntrack:-1}" && quota_flag "${dns_failover:-1}" && number "${down_threshold:-3}" 1 10 && number "${up_threshold:-2}" 1 10 && seconds "${min_hold_sec:-60}" 0 86400 && campus_nets_valid && device_rules_valid || { bad '配置值无效'; return 1; }
    for v in ip nft iptables ip6tables flock jsonfilter mwan3; do command -v "$v" >/dev/null || { bad "缺少组件：$v"; return 1; }; done
    [ -x "$MW" ] && [ -r "$HOOK" ] || { bad '请先安装匹配固件的 mwan3 2.x'; return 1; }
    nft list table inet fw4 >/dev/null 2>&1 || { bad '本插件需要正在运行的 firewall4'; return 1; }
    if flag_on "$(uc 'firewall.@defaults[0].flow_offloading')" || flag_on "$(uc 'firewall.@defaults[0].flow_offloading_hw')"; then bad '请先在防火墙关闭流量分载，否则旧流可能绕过切换'; return 1; fi
    ld=$(l3 lan); devname "$ld" || { bad 'LAN 尚未就绪'; return 1; }
    zl=$(zone lan) && lan_zone=$(uc "firewall.$zl.name") || { bad '找不到 LAN 防火墙区域'; return 1; }
    cd4=$(bind4 "$c4" campus) && fd4=$(bind4 "$f4" f50) && [ "$c4" != "$f4" ] && [ "$cd4" != "$fd4" ] || { bad '请选择两个不同的 IPv4 上联，并检查 NAT 及所选地址族的 LAN 转发'; return 1; }
    separate_subnets || { bad '请检查 LAN 和两条上联的 IPv4 地址，网段不能重叠'; return 1; }
    # mwan3 mirrors main-table defaults per device; equal network metrics can
    # suppress either DHCP default. Do not edit network settings on behalf of user.
    cm=$(uc "network.$c4.metric"); fm=$(uc "network.$f4.metric")
    number "${cm:-0}" 0 9999 && number "${fm:-0}" 0 9999 && [ "${cm:-0}" != "${fm:-0}" ] || { bad '请先给两条 IPv4 上联设置不同的路由跃点（如 10 和 20）'; return 1; }
    case "$m6" in disabled) return 0;; campus|f50) kind=single;; *) kind=dual;; esac
    # A dormant selection may refer to a removed interface. Only validate
    # interfaces that will actually become mwan3 sections.
    for v in campus f50; do
        wants "$m6" "$v" || continue
        if [ "$v" = campus ]; then iface=$c6; else iface=$f6; fi
        iface_name "$iface" && [ "$iface" != "$c4" ] && [ "$iface" != "$f4" ] ||
            { bad 'IPv6 必须选择独立的逻辑接口'; return 1; }
    done
    [ "$kind" != dual ] || [ "$c6" != "$f6" ] || { bad '两个 IPv6 上联不可相同'; return 1; }
    if wants "$m6" campus; then fit6 "$c6" "$c4" "$cd4" "$kind" || { bad '线路 A IPv6 不满足条件：需要此链路向 LAN 分配公网前缀，双线须已有 NAT66 和独立默认路由'; return 1; }; fi
    if wants "$m6" f50; then fit6 "$f6" "$f4" "$fd4" "$kind" || { bad '线路 B IPv6 不满足条件：需要此链路向 LAN 分配公网前缀，双线须已有 NAT66 和独立默认路由'; return 1; }; fi
}

iface_block() {
    local net=$1 fam=$2 active=$3 role=$4
    printf "config interface '%s'\n\toption enabled '%s'\n\toption family 'ipv%s'\n\toption initial_state 'offline'\n" "$net" "$active" "$fam"
    # Line A v4 is checked by the TLS/portal helper when it carries ordinary
    # traffic. In fixed-F50 mode it is also kept as a tracked member so the
    # Portal/private-network exception and Fake-IP fallback have a live route.
    if [ "$active" = 1 ] && { [ "$role:$fam" != campus:4 ] || [ "$m4" = f50 ]; }; then
        if [ "$fam" = 4 ]; then printf "\tlist track_ip '223.5.5.5'\n\tlist track_ip '119.29.29.29'\n"; else printf "\tlist track_ip '2400:3200::1'\n\tlist track_ip '2606:4700:4700::1111'\n"; fi
        printf "\toption reliability '1'\n\toption count '1'\n\toption timeout '2'\n\toption interval '4'\n\toption down '%s'\n\toption up '%s'\n" "$down_threshold" "$up_threshold"
    fi
}

member_block() {
    local fam=$1 role=$2 iface=$3 weight=$4 metric=$5
    printf "config member 'c%s_%s'\n\toption interface '%s'\n\toption weight '%s'\n\toption metric '%s'\n" "$fam" "$role" "$iface" "$weight" "$metric"
}

device_policy_block() {
    local fam=$1 index=0 item ip role policy
    [ "$fam" = 4 ] || return 0
    for item in $(active_device_rule_items); do
        ip=${item%%|*}; role=${item#*|}
        policy="cdw4d$index"
        printf "config policy '%s'\n\toption last_resort 'unreachable'\n" "$policy"
        quota_member_allowed "$role" && printf "\tlist use_member 'c4_%s'\n" "$role"
        printf "config rule 'cdw4r%s'\n\toption src_iface 'lan'\n\toption src_ip '%s'\n\toption family 'ipv4'\n\toption proto 'all'\n\toption use_policy '%s'\n" "$index" "$ip" "$policy"
        index=$((index+1))
    done
}

device_rules_dynamic() {
    local item key
    for item in $(device_rule_items); do
        key=${item%%|*}
        mac_address "$key" && return 0
    done
    return 1
}

device_rules_changed() {
    device_rules_dynamic || return 1
    render | cmp -s - "$ETC/config/mwan3" && return 1
    return 0
}

fake_ip_policy_block() {
    local fam=$1 active_f=$2 network
    [ "$active_f" = 1 ] || return 0
    if [ "$fam" = 4 ]; then network='198.18.0.0/16'; else network='2001:2::/64'; fi
    printf "config policy 'cdw_fake%s'\n\toption last_resort 'unreachable'\n" "$fam"
    if quota_member_allowed f50; then printf "\tlist use_member 'c%s_f50'\n" "$fam"; fi
    printf "config rule 'cdw_fake_r%s'\n\toption dest_ip '%s'\n\toption family 'ipv%s'\n\toption proto 'all'\n\toption use_policy 'cdw_fake%s'\n" "$fam" "$network" "$fam" "$fam"
}

campus_exception_block() {
    local fam=$1 ca=$2 net index=0 added=0
    [ "$fam" = 4 ] && [ -n "$ca" ] || return 0
    for net in $(printf '%s' "$campus_allow_nets" | tr ',' ' '); do
        private_cidr "$net" || continue
        [ "$added" = 1 ] || {
            printf "config member 'cdw_ce_m'\n\toption interface '%s'\n\toption metric '1'\n" "$ca"
            printf "config policy 'cdw_ce_p'\n\toption last_resort 'unreachable'\n\tlist use_member 'cdw_ce_m'\n"
            added=1
        }
        printf "config rule 'cdw_ce_r%s'\n\toption src_iface 'lan'\n\toption dest_ip '%s'\n\toption family 'ipv4'\n\toption proto 'all'\n\toption use_policy 'cdw_ce_p'\n" "$index" "$net"
        index=$((index+1))
    done
}

policy_block() {
    local fam=$1 m=$2 ca=$3 fb=$4 active_c=${5:-0} active_f=${6:-0} role members='' target campus_metric=1 f50_metric=1 campus_weight=1 f50_weight=1
    case "$m" in campus_first) f50_metric=2;; f50_first) campus_metric=2;; esac
    if [ "$m" = balance ]; then campus_weight=$cw; f50_weight=$fw; fi
    [ "$active_c" = 1 ] && member_block "$fam" campus "$ca" "$campus_weight" "$campus_metric"
    [ "$active_f" = 1 ] && member_block "$fam" f50 "$fb" "$f50_weight" "$f50_metric"
    if [ "$m" != disabled ]; then
        for role in campus f50; do
            wants "$m" "$role" || continue
            quota_member_allowed "$role" || continue
            members="$members c${fam}_${role}"
        done
        target="cdw$fam"
        printf "config policy '%s'\n\toption last_resort 'unreachable'\n" "$target"
        for iface in $members; do printf "\tlist use_member '%s'\n" "$iface"; done
    else target=unreachable; fi
    fake_ip_policy_block "$fam" "$active_f"
    [ "$fam" = 4 ] && campus_exception_block 4 "$ca"
    device_policy_block "$fam"
    printf "config rule 'cdw_lan%s'\n\toption src_iface 'lan'\n\toption family 'ipv%s'\n\toption proto 'all'\n\toption use_policy '%s'\n" "$fam" "$fam" "$target"
}

render() {
    local a4=0 b4=0 a6=0 b6=0 item role
    printf "# Managed by campus-dualwan. Disable in LuCI to restore.\nconfig globals 'globals'\n\toption mmx_mask '0x1F00'\n\toption source_routing '1'\n"
    if [ -x "$ETC/init.d/tailscale" ]; then printf "\tlist rt_table_lookup '52'\n"; fi
    if wants "$m4" campus; then a4=1; fi
    if wants "$m4" f50; then b4=1; fi
    # A fixed-F50 policy still needs the campus interface present for the
    # Portal/private-network exception.
    [ -n "$f4" ] && b4=1
    [ "$b4" = 1 ] && [ -n "$campus_allow_nets" ] && a4=1
    if wants "$m6" campus; then a6=1; fi
    if wants "$m6" f50; then b6=1; fi
    for item in $(device_rule_items); do
        role=${item#*|}; [ "$role" = campus ] && a4=1 || [ "$role" = f50 ] && b4=1
    done
    iface_block "$c4" 4 "$a4" campus; iface_block "$f4" 4 "$b4" f50
    if [ "$a6" = 1 ]; then iface_block "$c6" 6 1 campus; fi
    if [ "$b6" = 1 ]; then iface_block "$f6" 6 1 f50; fi
    policy_block 4 "$m4" "$c4" "$f4" "$a4" "$b4"; policy_block 6 "$m6" "$c6" "$f6" "$a6" "$b6"
}
# mwan3 clears tables up to (2^mask_bits - 4) and priorities 1000..3999.
# A running stock instance still owns the wider range until stopped.

routing_safe() {
    local fam allowed=0 specs i n d rules routes limit=28
    "$MW" running >/dev/null 2>&1 && allowed=1
    if [ "$allowed" = 1 ]; then
        if stock_config || [ "$(cat "$MWRUN/mmx_mask" 2>/dev/null)" = 0x3f00 ]; then limit=60; fi
    fi
    for fam in 4 6; do
        specs=''; i=0
        if [ "$allowed" = 1 ]; then
            for n in $(uci -q show mwan3 | sed -n 's/^mwan3\.\([^.=]*\)=interface$/\1/p'); do
                i=$((i+1)); [ "$(uc "mwan3.$n.family")" = "ipv$fam" ] && [ "$(uc "mwan3.$n.enabled")" = 1 ] || continue
                d=$(device "$n"); devname "$d" || continue
                specs="$specs $i:$d"
            done
        fi
        rules=$(ip -N -"$fam" rule list) && routes=$(ip -N -"$fam" route show table all) || return 1
        printf '%s\n' "$rules" | awk -v specs="$specs" -v up="$allowed" -v limit="$limit" '
          function hex(s,  k,j,v){s=tolower(s); if(substr(s,1,2)!="0x")return s+0;s=substr(s,3);v=0;for(k=1;k<=length(s);k++){j=index("0123456789abcdef",substr(s,k,1)); if(!j)return -1;v=v*16+j-1}return v}
          BEGIN{n=split(specs, ss," ");for(i=1;i<=n;i++){split(ss[i],pair,":"); if(pair[1]!="") dev[pair[1]]=pair[2]}
                suffix=sprintf("/0x%x",(limit+3)*256)}
          {p=$1+0; r=""; for(i=2;i<=NF;i++){if($i=="proto" || $i=="protocol")break; r=r (r?" ":"") $i}
           if(p>=1000 && p<=3999){
             ok=0
             if(up && (p==2001+limit || p==2002+limit)){
               prefix=sprintf("from all fwmark 0x%x",(p-2000)*256) suffix
               if(p==2001+limit && (r==prefix" blackhole" || r==prefix" 6"))ok=1
               if(p==2002+limit && (r==prefix" unreachable" || r==prefix" 7"))ok=1
             }
             for(i in dev){m=sprintf("0x%x",i*256) suffix
               if(p==1000+i && r=="from all iif " dev[i] " lookup " i)ok=1
               if(p==2000+i && r=="from all fwmark " m " lookup " i)ok=1
               if(p==3000+i && (r=="from all fwmark " m " unreachable" || r=="from all fwmark " m " 7"))ok=1}
             if(!ok || seen[p]++)exit 1; next
           }
           for(i=1;i<NF;i++){
             if(($i=="lookup" || $i=="table") && $(i+1)~/^[0-9]+$/ && $(i+1)>0 && $(i+1)+0<=limit)exit 1
             if($i=="fwmark"){n=split($(i+1),f,"/");mask=n==1?4294967295:hex(f[2]); if(int(mask/256)%64)exit 1}
           }
          }' || return 1
        # mwan3 copies the sanitized main-table route line verbatim into each
        # managed table. Keep every meaningful route token (metric/proto/scope/
        # onlink/src included), while removing only the table selector and the
        # modifiers mwan3 deliberately strips before replaying a route.
        printf '%s\n' "$routes" | awk -v specs="$specs" -v limit="$limit" -v extra="$(uc mwan3.globals.rt_table_lookup)" '
          function route_key(    i,j,out,has_path) {
            has_path=0
            for (j=1;j<=NF;j++)
                if ($j=="via" || $j=="dev") has_path=1
            out=""
            for (i=1;i<=NF;i++) {
                if ($i=="table" && i<NF && $(i+1)~/^(main|default|[0-9]+)$/) {
                    i++
                    continue
                }
                if ($i=="offload" || $i=="dead" || $i=="linkdown") continue
                if ($i=="expires" && i<NF && $(i+1)~/^[0-9]+sec$/) {
                    i++
                    continue
                }
                if ($i=="error" && i<NF && $(i+1)~/^[0-9]+$/) {
                    i++
                    continue
                }
                if ($i=="nhid" && has_path && i<NF && $(i+1)~/^[0-9]+$/) {
                    i++
                    continue
                }
                out=out (out?" ":"") $i
            }
            return out
          }
          BEGIN {
            n=split(specs,s," ")
            for (i=1;i<=n;i++) {
                split(s[i],a,":")
                if (a[1]!="") owned[a[1]]=1
            }
          }
          NF {
            t=254
            has_table=0
            for (i=1;i<=NF;i++) {
                if ($i=="table") {
                    has_table=1
                    t=(i<NF) ? $(i+1) : ""
                    break
                }
            }
            key=route_key()
            if (key=="") exit 1
            # No selector and explicit main/254 are the main table. Any other
            # selector (including local/default/symbolic tables) is not main.
            if (!has_table || t=="main" || t==254 || t=="254") main[key]++
            else if (limit<52 && extra=="52" && t=="52") {
                main[key]++
                if (key ~ /^[0-9.]+ dev tailscale0$/) main[key " scope 253"]++
            }
            else if (t~/^[0-9]+$/ && t+0>0 && t+0<=limit) {
                if (!owned[t]) exit 1
                # Count per table: each managed table may carry one copy of a
                # main route, while the same route is valid in multiple tables.
                used[t SUBSEP key]++
            }
          }
          END {
            for (pair in used) {
                split(pair,parts,SUBSEP)
                key=parts[2]
                if (!main[key] || used[pair] > main[key]) exit 1
            }
          }' || return 1
    done
}
# nft normalises rule syntax when listing a table. Compare its own stateless
# output so packet counters can advance but external edits are never deleted.

owns_config() {
    [ ! -L "$ETC/config/mwan3" ] && [ -f "$ETC/config/mwan3" ] || return 1
    [ ! -L "$STATE" ] && [ -d "$STATE" ] || return 1
    state_artifacts_safe || return 1
    local digest; digest=$(sha "$ETC/config/mwan3"); [ "${#digest}" = 64 ] || return 1
    [ "$digest" = "$(cat "$STATE/installed.sha" 2>/dev/null)" ] ||
        [ "$digest" = "$(cat "$STATE/next.sha" 2>/dev/null)" ]
}

stock_config() { [ ! -L "$ETC/config/mwan3" ] && [ -s "$ETC/config/mwan3" ] && [ "$(sha "$ETC/config/mwan3")" = "$STOCK" ]; }

putconfig() {
    local src=$1 tmp="$ETC/config/.campus-dualwan-new"
    private_copy "$src" "$tmp" || return 1
    safe_replace "$tmp" "$ETC/config/mwan3"
}

postcheck() {
    local f t rules mark ld
    ld=$(l3 lan); devname "$ld" || return 1
    for f in 4 6; do
        t=iptables; [ "$f" = 4 ] || t=ip6tables
        rules=$("$t" -w 2 -t mangle -S mwan3_rules 2>/dev/null) || return 1
        "$t" -w 2 -t mangle -C PREROUTING -j mwan3_hook >/dev/null 2>&1 || return 1
        if [ "$f:$m6" != 6:disabled ]; then mark="-j mwan3_policy_cdw$f"
        else mark='-j MARK --set-xmark 0x1e00/0x1f00'; fi
        printf '%s\n' "$rules" | awk -v d="$ld" -v j="$mark" '
            index(" " $0 " "," -i "d" ") && index(" " $0 " "," "j" ") {ok=1}
            END{exit !ok}' || return 1
        ip -"$f" rule list | grep -F 'fwmark 0x1e00/0x1f00' | grep -q unreachable || return 1
    done
}
# Only the explicit apply command starts procd. Boot reconciliation runs
# inside that very service and must not recursively start it.

start_monitor() {
    local newly_enabled=0
    [ "$1" = apply ] || return 0
    if ! "$SELF" enabled >/dev/null 2>&1; then
        "$SELF" enable || return 1
        newly_enabled=1
    fi
    "$SELF" running >/dev/null 2>&1 && return 0
    "$SELF" start && "$SELF" running >/dev/null 2>&1 && return 0
    [ "$newly_enabled" = 0 ] || "$SELF" disable
    return 1
}

save_original() {
    # Never publish or recycle a pre-existing transaction artifact. A stale,
    # partial, or symlinked state.new must be investigated rather than removed.
    local tmp="$STATE.new"
    if [ -e "$tmp" ] || [ -L "$tmp" ]; then
        return 1
    fi
    mkdir "$tmp" && cp -p "$1" "$tmp/original" &&
        [ "$(sha "$tmp/original")" = "$STOCK" ] &&
        printf '%s\n' "$2" >"$tmp/was_running" &&
        printf '%s\n' "$STOCK" >"$tmp/installed.sha" && mv "$tmp" "$STATE"
}

valid_backup() {
    [ ! -L "$STATE" ] && [ -d "$STATE" ] || return 1
    state_artifacts_safe || return 1
    [ "$(sha "$STATE/original")" = "$STOCK" ] || return 1
    case "$(cat "$STATE/was_running" 2>/dev/null)" in 0|1) return 0;; *) return 1;; esac
}
# A running generation may be used for status, probing, or credential submission
# only while its complete restore proof is valid. STATE.new is an unfinished
# transaction, never an active generation.

recovery_ready() {
    if [ -e "$STATE.new" ] || [ -L "$STATE.new" ]; then recover_state_new || return 1; fi
    valid_backup
}

recover_state_new() {
    local path entry
    [ -d "$STATE.new" ] && [ ! -L "$STATE.new" ] || return 1
    [ ! -e "$STATE" ] && [ ! -L "$STATE" ] || return 1
    set +f
    for path in "$STATE.new"/* "$STATE.new"/.[!.]* "$STATE.new"/..?*; do
        [ -e "$path" ] || [ -L "$path" ] || continue
        entry=${path##*/}
        case "$entry" in original|was_running|installed.sha) ;;
            *) return 1;;
        esac
        regular_artifact "$path" || return 1
    done
    regular_artifact "$STATE.new/original" && regular_artifact "$STATE.new/was_running" &&
        regular_artifact "$STATE.new/installed.sha" || return 1
    [ "$(sha "$STATE.new/original")" = "$STOCK" ] || return 1
    case "$(cat "$STATE.new/was_running" 2>/dev/null)" in 0|1) ;; *) return 1;; esac
    [ "$(cat "$STATE.new/installed.sha" 2>/dev/null)" = "$STOCK" ] || return 1
    mv "$STATE.new" "$STATE" && sync
}
# If power failed just after the config rename, preserve its ownership
# before recycling next.sha for another transaction.

recover_digest() {
    owns_config && valid_backup || return 1
    if [ -f "$STATE/next.sha" ]; then
        if [ "$(sha "$ETC/config/mwan3")" = "$(cat "$STATE/next.sha")" ]; then
            mv "$STATE/next.sha" "$STATE/installed.sha"
        else
            rm -f "$STATE/next.sha"
        fi
    fi
}

stage_digest() {
    local digest
    digest=$(sha "$1")
    [ "${#digest}" = 64 ] && printf '%s\n' "$digest" >"$STATE/next.sha"
}
# Stop/start can take several seconds. Check ownership on both sides, even
# during rollback. Never replace a file edited by another configuration tool.

unchanged() {
    committed mwan3 && owns_config && cmp -s "$1" "$ETC/config/mwan3"
}

rollback() {
    local previous=$1 running=$2
    committed mwan3 && owns_config && routing_safe || return 1
    if "$MW" running >/dev/null 2>&1; then "$MW" stop >/dev/null 2>&1 || return 1; fi
    committed mwan3 && owns_config && putconfig "$previous" || return 1
    if [ "$running" = 1 ]; then "$MW" start >/dev/null 2>&1 || return 1; fi
    unchanged "$previous" && guard_set "$RUN/old.guard" && rm -f "$STATE/next.sha"
}

snapshot() {
    private_copy "$ETC/config/mwan3" "$RUN/before" || return 1
    if [ -e "$RUN/guard" ] || [ -L "$RUN/guard" ]; then
        regular_artifact "$RUN/guard" || return 1
        private_copy "$RUN/guard" "$RUN/old.guard" || return 1
    else
        : | private_write "$RUN/old.guard" || return 1
    fi
}

apply_locked() {
    local source=${1-} first=0 was=0 old="$RUN/before" err='' cmd
    CONNTRACK_STATUS=''
    committed campus_dualwan || { bad '插件配置有未提交的更改'; return 1; }
    options
    if [ -e "$STATE.new" ] || [ -L "$STATE.new" ]; then
        recover_state_new || { bad '发现未完成的状态事务，未应用'; return 1; }
    fi
    [ "$enabled" = 1 ] || { [ "$enabled" = 0 ] && restore_locked; return $?; }
    validate || return 1
    quota_prepare || { bad '无法保存流量限额状态'; return 1; }
    for cmd in iptables ip6tables; do "$cmd" -V 2>/dev/null | grep -q 'nf_tables' || { bad '需要与 firewall4 匹配的 iptables-nft / ip6tables-nft'; return 1; }; done
    committed mwan3 || { bad 'mwan3 有未提交修改，不覆盖'; return 1; }
    if [ -e "$STATE" ] || [ -L "$STATE" ]; then
        [ -d "$STATE" ] && [ ! -L "$STATE" ] ||
            { bad '托管状态路径异常，保留现状'; return 1; }
        recover_digest || { bad 'mwan3 配置或备份已变更，保留现状'; return 1; }
    else
        stock_config || { bad '只接管未经修改的官方 mwan3 默认配置，不覆盖自定义配置'; return 1; }
        first=1
    fi
    if nft list table inet campus_dualwan >/dev/null 2>&1 && ! guard_owned; then
        bad '转发保护表有外部修改，已保留原配置和备份'; return 1
    fi
    render | private_write "$RUN/candidate" &&
        guard_file active | private_write "$RUN/active.guard" || return 1
    routing_safe || { bad '路由表、优先级或 mark 与 mwan3 冲突，已保留现有配置'; return 1; }
    "$MW" running >/dev/null 2>&1 && was=1
    if [ "$first" = 0 ] && [ "$was" = 1 ] && unchanged "$RUN/candidate" && postcheck; then
        start_monitor "$source" || { bad '无法启动线路检测服务'; return 1; }
        guard_set "$RUN/active.guard" || { bad '防火墙保护规则未安装'; return 1; }
        safe_remove_all "$RUN/identity_fault" "$RUN/quarantine"
        dns_failover_apply || note 'DNS 容灾片段未能更新，保留原 dnsmasq 配置'
        note '已应用；仅管理 LAN 转发的新连接'
        return 0
    fi
    snapshot || return 1
    if [ "$first" = 1 ]; then
        save_original "$old" "$was" || { bad '无法保存原始 mwan3 配置'; return 1; }
    fi
    if ! unchanged "$old" ||
       ! guard_file full | private_write "$RUN/transition" ||
       ! guard_set "$RUN/transition"; then
        if [ "$first" = 1 ] && ! cmp -s "$RUN/transition" "$RUN/guard"; then clean_state; fi
        bad '原配置已改变或不能安装过渡期转发保护，未应用'
        return 1
    fi
    [ "$was" = 0 ] || "$MW" stop >/dev/null 2>&1 || err='停止 mwan3 失败'
    if [ -z "$err" ]; then
        stage_digest "$RUN/candidate" && unchanged "$old" && putconfig "$RUN/candidate" &&
            "$MW" start >/dev/null 2>&1 && postcheck && unchanged "$RUN/candidate" &&
            guard_set "$RUN/active.guard" || err='应用检查失败'
    fi
    if [ -z "$err" ]; then
        start_monitor "$source" || err='无法启动线路检测服务'
    fi
    if [ -z "$err" ]; then mv "$STATE/next.sha" "$STATE/installed.sha" || err='无法写入托管状态'; fi
    if [ -z "$err" ]; then safe_remove_all "$RUN/identity_fault" "$RUN/quarantine"; fi
    if [ -n "$err" ]; then
        if rollback "$old" "$was"; then
            [ "$first" = 0 ] || clean_state
            bad "$err，上一份配置已恢复"
        else bad "$err，回滚未完成；已保留备份，请用 LAN 管理页面排查"; fi
        return 1
    fi
    if [ "$first" = 0 ] && [ "$was" = 1 ]; then
        conntrack_flush_departed "$RUN/before" "$RUN/candidate"
    fi
    dns_failover_apply || note 'DNS 容灾片段未能更新，保留原 dnsmasq 配置'
    if [ -n "$CONNTRACK_STATUS" ]; then note "已应用；仅管理 LAN 转发的新连接；$CONNTRACK_STATUS"
    else note '已应用；仅管理 LAN 转发的新连接'; fi
}

clean_state() (
    local path entry
    # Preflight unknown entries before removing any ownership proof. Keep all
    # recovery artifacts intact when a foreign file prevents directory cleanup.
    set +f
    for path in "$STATE"/* "$STATE"/.[!.]* "$STATE"/..?*; do
        [ -e "$path" ] || [ -L "$path" ] || continue
        entry=${path##*/}
        case "$entry" in
            original|was_running|installed.sha|next.sha) ;;
            *) return 1;;
        esac
    done
    rm -f "$STATE/original" "$STATE/was_running" "$STATE/installed.sha" "$STATE/next.sha" || return 1
    rmdir "$STATE" || return 1
)

restore_locked() {
    local prev=0
    if [ -e "$STATE.new" ] || [ -L "$STATE.new" ]; then
        recover_state_new || { bad '发现未完成的状态事务，未还原'; return 1; }
    fi
    if [ ! -e "$STATE" ] && [ ! -L "$STATE" ]; then
        return 0
    fi
    [ -d "$STATE" ] && [ ! -L "$STATE" ] ||
        { bad '托管状态路径异常，未还原'; return 1; }
    committed mwan3 && recover_digest || { bad '发现外部修改或备份异常，未覆盖；原始备份保留'; return 1; }
    routing_safe || { bad '现有策略路由不符合恢复条件'; return 1; }
    if nft list table inet campus_dualwan >/dev/null 2>&1 && ! guard_owned; then
        bad '转发保护表有外部修改，已保留原配置和备份'; return 1
    fi
    snapshot && unchanged "$RUN/before" && stage_digest "$STATE/original" || return 1
    "$MW" running >/dev/null 2>&1 && prev=1
    if { [ "$prev" = 0 ] || "$MW" stop >/dev/null 2>&1; } &&
       unchanged "$RUN/before" && putconfig "$STATE/original" &&
       { [ "$(cat "$STATE/was_running")" != 1 ] || "$MW" start >/dev/null 2>&1; } &&
       unchanged "$STATE/original" && : | private_write "$RUN/empty" && guard_set "$RUN/empty"; then
        safe_remove_all "$RUN/identity_fault" "$RUN/quarantine"
        if dns_failover_remove && clean_state; then
            note '已恢复启用前的 mwan3 配置'
            return 0
        fi
        bad '还原已完成，但 DNS 片段或托管状态清理失败；请检查状态目录'
        return 1
    fi
    if rollback "$RUN/before" "$prev"; then
        bad '还原失败，已回到上一份托管配置'
    else bad '还原未完成，请通过 LAN 检查备份'; fi
    return 1
}
