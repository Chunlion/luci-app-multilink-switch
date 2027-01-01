# Sourced by campus-dualwan. Function bodies are kept here to preserve the legacy shell behavior.

active_path() {
    local fam=$1 cmd
    [ "$fam" = 4 ] && cmd=iptables || cmd=ip6tables
    if [ "$fam" = 6 ] && [ "$m6" = disabled ]; then printf '已阻止 LAN 经两条上联转发 IPv6'; return; fi
    local campus=$c4 mobile=$f4
    if [ "$fam" = 6 ]; then campus=$c6; mobile=$f6; fi
    "$cmd" -w 2 -t mangle -S "mwan3_policy_cdw$fam" 2>/dev/null | awk -v c="$campus" -v f="$mobile" '
        /--comment "/ {split($0,a,"\""); split(a[2],m," ")
            if(m[2]~/^[0-9]+$/ && m[3]~/^[0-9]+$/ && m[3]>0) {
                if(m[1]==c)cw=m[2]; else if(m[1]==f)fw=m[2]}}
        END {if(cw && fw){pct=int(cw*100/(cw+fw)+0.5); printf "线路 A %d%% / 线路 B %d%%",pct,100-pct}
             else if(cw)printf "线路 A"; else if(fw)printf "线路 B"; else printf "无已验证可用出口"}'
}
# Passive diagnostics only, never probe an unselected/cellular interface.
# Report netifd and tracker states separately from actual policy selection.

link_status() {
    local iface=$1 role=$2 st d carrier state
    if ! iface_name "$iface"; then echo '未选择接口'; return; fi
    st=$(nstat "$iface") || { echo '接口不可用'; return; }
    d=$(printf '%s' "$st" | jf '@.l3_device')
    if [ "$(printf '%s' "$st" | jf '@.up')" != true ] || ! devname "$d"; then
        d=$(device "$iface") || { echo '设备未就绪'; return; }
        carrier=$(ubus call network.device status "{\"name\":\"$d\"}" 2>/dev/null | jf '@.carrier')
        case "$carrier" in
            true) echo '已连接，接口尚未就绪，请检查 DHCP';;
            false) echo '设备未连接';;
            *) echo '设备未就绪，请检查接线或 USB 枚举';;
        esac
        return
    fi
    if [ -z "$(printf '%s' "$st" | jf '@["ipv4-address"][0].address')" ]; then echo '未获取 IPv4 地址，请检查 DHCP'; return; fi
    if ! ip -4 route show table main default dev "$d" 2>/dev/null | grep -q '^default '; then echo '缺少默认路由'; return; fi
    if [ "$managed" = 1 ] && wants "$m4" "$role"; then
        state=$(cat "$MWRUN/iface_state/$iface" 2>/dev/null)
        case "$state" in
            online) echo '外网检测通过'; return;;
            offline) echo '外网检测未通过或正在检测'; return;;
        esac
    fi
    echo '已获取地址和默认路由'
}

probe_ping6() {
    if command -v ping6 >/dev/null 2>&1; then
        ping6 "$@"
    else
        ping -6 "$@"
    fi
}

probe_exit_ip() {
    local family=$1 iface=$2 device=$3 tmp=${4:-$RUN/probe.exit.tmp}
    local endpoint body candidate ip_family endpoints managed=0
    PROBE_EXIT_IP=''
    command -v curl >/dev/null 2>&1 || return 0
    if [ "$family" = 4 ]; then ip_family=-4; endpoints='myip.ipip.net api.ipify.org ifconfig.me/ip'; else ip_family=-6; endpoints='myip.ipip.net api6.ipify.org ifconfig.me/ip'; fi
    if [ "$(uc "mwan3.$iface.enabled" 2>/dev/null)" = 1 ] &&
       [ "$(uc "mwan3.$iface.family" 2>/dev/null)" = "ipv$family" ]; then
        managed=1
    fi
    for endpoint in $endpoints; do
        if [ "$managed" = 1 ]; then
            safe_remove "$tmp" 2>/dev/null || return 0
            mwan3 use "$iface" curl -q --noproxy '*' -fsS "$ip_family" --interface "if!$device" --connect-timeout 2 --max-time 4 --output "$tmp" "https://$endpoint" >/dev/null 2>&1 || {
                safe_remove "$tmp" 2>/dev/null || :
                continue
            }
            body=$(cat "$tmp" 2>/dev/null)
            safe_remove "$tmp" 2>/dev/null || :
        else
            body=$(curl -q --noproxy '*' -fsS "$ip_family" --interface "if!$device" --connect-timeout 2 --max-time 4 "https://$endpoint" 2>/dev/null) || continue
        fi
        candidate=$(printf '%s' "$body" | sed 's/[[:space:]]//g')
        if [ "$family" = 4 ]; then
            if printf '%s' "$candidate" | grep -Eq '^[0-9]+([.][0-9]+){3}$'; then PROBE_EXIT_IP=$candidate; return 0; fi
            candidate=$(printf '%s' "$body" | grep -Eo '[0-9]{1,3}([.][0-9]{1,3}){3}' | sed -n '1p')
            if printf '%s' "$candidate" | grep -Eq '^[0-9]+([.][0-9]+){3}$'; then PROBE_EXIT_IP=$candidate; return 0; fi
        else
            if printf '%s' "$candidate" | grep -Eq '^[0-9A-Fa-f:]+$' && printf '%s' "$candidate" | grep -q ':'; then PROBE_EXIT_IP=$candidate; return 0; fi
            candidate=$(printf '%s' "$body" | grep -Eo '([0-9A-Fa-f]{1,4}:){2,}[0-9A-Fa-f]{1,4}' | sed -n '1p')
            if printf '%s' "$candidate" | grep -Eq '^[0-9A-Fa-f:]+$' && printf '%s' "$candidate" | grep -q ':'; then PROBE_EXIT_IP=$candidate; return 0; fi
        fi
    done
}

probe_result() {
    local status=$1 device=$2 target=$3 detail=$4 latency=$5 exit_ip=$6
    json_add_string status "$status"
    json_add_string device "$device"
    json_add_string target "$target"
    if [ -n "$latency" ]; then json_add_int latency_ms "$latency"; else json_add_null latency_ms; fi
    if [ -n "$exit_ip" ]; then json_add_string exit_ip "$exit_ip"; else json_add_null exit_ip; fi
    json_add_string measured_at "$PROBE_TIME"
    json_add_string detail "$detail"
}

probe_one() {
    local family=$1 iface=$2 target=$3 st d address routes output latency rc
    PROBE_STATUS=unconfigured PROBE_DEVICE= PROBE_DETAIL='interface not configured' PROBE_LATENCY='' PROBE_EXIT_IP=''
    [ -n "$iface" ] || return 0
    iface_name "$iface" || { PROBE_STATUS=unconfigured; return 0; }
    st=$(nstat "$iface") || { PROBE_STATUS=unready; PROBE_DETAIL='interface status unavailable'; return 0; }
    d=$(printf '%s' "$st" | jf '@.l3_device')
    PROBE_DEVICE=$d
    if [ "$(printf '%s' "$st" | jf '@.up')" != true ] || ! devname "$d"; then
        PROBE_STATUS=unready; PROBE_DETAIL='interface is down or has no live l3_device'; return 0
    fi
    if [ "$family" = 4 ]; then
        address=$(printf '%s' "$st" | jf '@["ipv4-address"][0].address')
        routes=$(ip -4 route show table main default dev "$d" 2>/dev/null)
    else
        address=$(printf '%s' "$st" | jf '@["ipv6-address"][*].address' | grep -E '^[23][[:xdigit:]]{3}:')
        routes=$(ip -6 route show table main default dev "$d" 2>/dev/null)
    fi
    [ -n "$address" ] || { PROBE_STATUS=unready; PROBE_DETAIL="no global IPv$family address"; return 0; }
    printf '%s\n' "$routes" | grep -q '^default ' || { PROBE_STATUS=unready; PROBE_DETAIL="no IPv$family default route on l3_device"; return 0; }
    if [ "$family" = 4 ]; then
        command -v ping >/dev/null 2>&1 || { PROBE_STATUS=unsupported; PROBE_DETAIL='ping is unavailable'; return 0; }
        output=$(ping -I "$d" -c 1 -W 2 "$target" 2>&1); rc=$?
    else
        if ! command -v ping6 >/dev/null 2>&1 && ! command -v ping >/dev/null 2>&1; then
            PROBE_STATUS=unsupported; PROBE_DETAIL='ping6 is unavailable'; return 0
        fi
        output=$(probe_ping6 -I "$d" -c 1 -W 2 "$target" 2>&1); rc=$?
    fi
    latency=$(printf '%s\n' "$output" | awk '
        /min\/avg\/max/ {
            line=$0; sub(/^.*= */, "", line); split(line, a, "/")
            if (a[2] ~ /^[0-9]+([.][0-9]+)?$/) { printf "%.0f\n", a[2]; found=1; exit }
        }
        END { if (!found) exit 1 }
    ' 2>/dev/null)
    if [ "$rc" -ne 0 ]; then
        PROBE_STATUS=offline; PROBE_DETAIL="ping failed on l3_device (exit $rc)"; return 0
    fi
    [ -n "$latency" ] || { PROBE_STATUS=error; PROBE_DETAIL='ping returned no measurable latency'; return 0; }
    PROBE_STATUS=online; PROBE_LATENCY=$latency; PROBE_DETAIL='measured successfully'
    probe_exit_ip "$family" "$iface" "$d" "${PROBE_TMP_FILE:-$RUN/probe.exit.tmp}"
}

probe_worker() {
    local role=$1 family=$2 iface=$3 target=$4 file curl_file result_file
    case "$role:$family" in campus:4) file=$RUN/probe.campus4;; campus:6) file=$RUN/probe.campus6;; f50:4) file=$RUN/probe.f504;; f50:6) file=$RUN/probe.f506;; *) return 1;; esac
    curl_file=${file}.curl; result_file=${file}.tmp
    safe_remove_all "$curl_file" "$result_file" || return 1
    PROBE_TMP_FILE=$curl_file
    probe_one "$family" "$iface" "$target"
    {
        printf 'status=%s\n' "$PROBE_STATUS"
        printf 'device=%s\n' "$PROBE_DEVICE"
        printf 'target=%s\n' "$target"
        printf 'detail=%s\n' "$PROBE_DETAIL"
        printf 'latency=%s\n' "$PROBE_LATENCY"
        printf 'exit_ip=%s\n' "$PROBE_EXIT_IP"
    } | private_write "$result_file" && safe_replace "$result_file" "$file"
    safe_remove "$curl_file" 2>/dev/null || :
    safe_remove "$result_file" 2>/dev/null || :
}

probe_field() { sed -n "s/^$1=//p" "$2" 2>/dev/null | head -n 1; }

probe_line() {
    local role=$1 file4 file6 status device target detail latency exit_ip
    [ "$role" = campus ] && file4=$RUN/probe.campus4 || file4=$RUN/probe.f504
    [ "$role" = campus ] && file6=$RUN/probe.campus6 || file6=$RUN/probe.f506
    json_add_object "$role"
    for family in 4 6; do
        [ "$family" = 4 ] && file=$file4 || file=$file6
        [ "$family" = 4 ] && target=223.5.5.5 || target=2400:3200::1
        status=$(probe_field status "$file"); device=$(probe_field device "$file")
        detail=$(probe_field detail "$file"); latency=$(probe_field latency "$file"); exit_ip=$(probe_field exit_ip "$file")
        [ -n "$status" ] || { status=unready; device=''; detail='probe timed out'; latency=''; exit_ip=''; }
        [ "$family" = 4 ] && json_add_object ipv4 || json_add_object ipv6
        probe_result "$status" "$device" "$target" "$detail" "$latency" "$exit_ip"
        json_close_object
    done
    json_close_object
}

probe_json() {
    options
    PROBE_TIME=$(date '+%Y-%m-%d %H:%M:%S')
    safe_remove_all "$RUN/probe.campus4" "$RUN/probe.campus6" "$RUN/probe.f504" "$RUN/probe.f506"
    probe_worker campus 4 "$c4" 223.5.5.5 & p1=$!
    probe_worker campus 6 "$c6" 2400:3200::1 & p2=$!
    probe_worker f50 4 "$f4" 223.5.5.5 & p3=$!
    probe_worker f50 6 "$f6" 2400:3200::1 & p4=$!
    local deadline now ready=0
    now=$(cut -d. -f1 /proc/uptime); case "$now" in ''|*[!0-9]*) now=0;; esac
    deadline=$((now+25))
    while [ "$ready" = 0 ]; do
        [ -f "$RUN/probe.campus4" ] && [ -f "$RUN/probe.campus6" ] &&
            [ -f "$RUN/probe.f504" ] && [ -f "$RUN/probe.f506" ] && ready=1 && break
        now=$(cut -d. -f1 /proc/uptime); case "$now" in ''|*[!0-9]*) now=$deadline;; esac
        [ "$now" -ge "$deadline" ] && break
        sleep 1
    done
    [ "$ready" = 1 ] || { kill "$p1" "$p2" "$p3" "$p4" 2>/dev/null || :; }
    wait "$p1" 2>/dev/null || :; wait "$p2" 2>/dev/null || :
    wait "$p3" 2>/dev/null || :; wait "$p4" 2>/dev/null || :
    . /usr/share/libubox/jshn.sh
    json_init; json_add_string measured_at "$PROBE_TIME"
    probe_line campus; probe_line f50
    json_dump
    safe_remove_all "$RUN/probe.campus4" "$RUN/probe.campus6" "$RUN/probe.f504" "$RUN/probe.f506"
}

status_json() {
    run_artifacts_safe || return 1
    options
    local v4='未托管' v6='未托管' a detail updated checked='' campus f50 managed=0 month_free_total month_cap_total
    detail=$(cat "$RUN/detail" 2>/dev/null)
    if [ "$enabled" = 1 ]; then
        if [ -e "$RUN/identity_fault" ]; then
            # A marker alone is not proof that the live nft table is still the
            # owned quarantine. Revalidate both ownership and the quarantine
            # shape before reporting the LAN as isolated.
            if regular_artifact "$RUN/quarantine" && [ -e "$RUN/quarantine" ] && guard_owned &&
                grep -Fq 'cdw_quarantine' "$RUN/guard.live" &&
                grep -Fq 'policy accept' "$RUN/guard.live"; then
                v4='F50 接口异常，已单侧隔离'; v6=$v4
                a='F50 接口身份已变化，已单侧隔离；可重新插拔 USB 或重新应用'
            else
                v4='接口身份异常，保护状态未确认'; v6=$v4
                a='接口身份变化，保护状态未确认，请重新应用'
            fi
            detail=$(cat "$RUN/identity_fault" 2>/dev/null)
        elif [ -e "$RUN/guard" ] && ! guard_identity_matches; then
            v4='接口身份异常，请重新应用'; v6=$v4
            a='接口身份已变化，请重新应用'
            detail='检测到接口身份变化，尚未重新应用'
        elif recovery_ready && owns_config &&
             "$MW" running >/dev/null 2>&1 && guard_owned && postcheck; then
            managed=1
            v4=$(active_path 4); v6=$(active_path 6)
        else
            v4='规则异常，未确认出口'; v6=$v4
        fi
        if [ -z "$a" ] && ! uses_campus; then a='未选用线路 A'
        elif [ -z "$a" ] && [ "$managed" != 1 ]; then a='策略未就绪'
        elif [ -z "$a" ] && ! "$SELF" running >/dev/null 2>&1; then a='检测服务未运行'
        elif [ -z "$a" ] && { [ -f "$RUN/login" ] || [ -f "$RUN/recheck" ]; }; then a='等待检测'
        elif [ -z "$a" ]; then
            a=$(cat "$RUN/auth" 2>/dev/null)
            checked=$(cat "$RUN/auth_time" 2>/dev/null)
        fi
    else
        a='未启用'
        if [ -e "$STATE" ] || [ -L "$STATE" ] ||
           [ -e "$STATE.new" ] || [ -L "$STATE.new" ]; then
            detail="仍有托管状态或未完成事务，请检查还原状态。$detail"
        fi
    fi
    campus=$(link_status "$c4" campus); f50=$(link_status "$f4" f50)
    # A previous USB/DHCP retry can outlive the fault. Keep status read-only.
    case "$detail" in
        'F50 IPv4 接口恢复失败，已等待下一轮重试'|'F50 USB 网卡未恢复，已尝试重新授权设备')
            [ "$f50" = '外网检测通过' ] && detail='F50 已恢复，外网检测通过'
            ;;
    esac
    updated=$(date '+%Y-%m-%d %H:%M:%S')
    . /usr/share/libubox/jshn.sh
    json_init; json_add_string v4 "$v4"; json_add_string v6 "$v6"; json_add_string auth "${a:-未检测}"
    json_add_string campus "$campus"; json_add_string f50 "$f50"; json_add_string checked "$checked"
    json_add_string detail "${detail:-未更改线路}"; json_add_string updated "$updated"
    json_add_object quota
    json_add_string date "${q_date:-}"
    json_add_string campus_limit_mb "${qcm:-0}"; json_add_string f50_limit_mb "${qfm:-0}"
    json_add_string campus_used_mb "$(quota_mb "$q_campus_used")"; json_add_string f50_used_mb "$(quota_mb "$q_f50_used")"
    json_add_string campus_month_used_mb "$(quota_mb "$q_campus_month_used")"; json_add_string f50_month_used_mb "$(quota_mb "$q_f50_month_used")"
    month_free_total=${qmonth_free:-0}
    month_cap_total=${qmonth_cap:-0}
    json_add_string month_used_mb "$(quota_mb "$q_month_used")"; json_add_string month_free_mb "$month_free_total"; json_add_string month_cap_mb "$month_cap_total"
    json_add_string direction "$quota_direction"
    if [ "$QUOTA_INVALID" = 1 ]; then q_campus_status='状态无效'; q_f50_status='状态无效'
    else q_campus_status="$([ "$q_campus_exhausted" = 1 ] && echo 已达限额 || echo 使用中)"; q_f50_status="$([ "$q_f50_exhausted" = 1 ] && echo 已达限额 || echo 使用中)"; fi
    json_add_string campus_status "$q_campus_status"; json_add_string f50_status "$q_f50_status"
    if [ "$QUOTA_TIME_UNTRUSTED" = 1 ] || [ "$q_time_untrusted" = 1 ]; then q_month_status='等待校时，保留上次日期累计'
    elif [ "$q_month_exhausted" = 1 ]; then q_month_status='已达月度上限'
    elif [ "$(quota_bytes "${qmonth_free:-0}")" -gt 0 ] 2>/dev/null && [ "$q_month_used" -lt "$(quota_bytes "${qmonth_free:-0}")" ] 2>/dev/null; then q_month_status='月度免计额度内'
    else q_month_status='月度累计中'; fi
    json_add_string month_status "$q_month_status"
    json_add_string auto_switch "$([ "$quota_auto" = 1 ] && echo 1 || echo 0)"
    json_close_object; json_dump
}
