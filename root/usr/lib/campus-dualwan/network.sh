# Sourced by campus-dualwan. Function bodies are kept here to preserve the legacy shell behavior.

authstate() {
    printf '%s\n' "$1" | private_write "$RUN/auth.tmp" &&
        safe_replace "$RUN/auth.tmp" "$RUN/auth" || return 1
    date '+%Y-%m-%d %H:%M:%S' | private_write "$RUN/auth_time" || return 1
}

conntrack_mark_for_iface() {
    local iface=$1 n i=0
    name "$iface" || return 1
    for n in $(uci -q show mwan3 2>/dev/null | sed -n 's/^mwan3\.\([^.=]*\)=interface$/\1/p'); do
        i=$((i+1))
        [ "$n" = "$iface" ] && { printf '0x%x00/0x1f00\n' "$i"; return 0; }
    done
    return 1
}

conntrack_flush_iface() {
    local role=$1 iface iface6 mark did=0 family
    [ "$flush_conntrack" = 1 ] || return 0
    if ! command -v conntrack >/dev/null 2>&1; then
        CONNTRACK_STATUS="未安装 conntrack，未清理 $role 旧连接"
        return 0
    fi
    [ "$role" = campus ] && iface=$c4 || iface=$f4
    [ "$role" = campus ] && iface6=$c6 || iface6=$f6
    for family in 4 6; do
        [ "$family" = 4 ] && iface=$iface || iface=$iface6
        [ "$family" = 6 ] && [ "$m6" = disabled ] && continue
        mark=$(conntrack_mark_for_iface "$iface") || mark=''
        [ -n "$mark" ] || continue
        conntrack -D -f "ipv$family" --mark "$mark" >/dev/null 2>&1 && did=1
    done
    [ "$did" = 1 ] && CONNTRACK_STATUS="已按 $role 出口选择性清理旧连接" || CONNTRACK_STATUS="已检查 $role 旧连接，无需清理或 conntrack 未找到匹配项"
    return 0
}

policy_has_member_file() {
    local path=$1 fam=$2 role=$3
    [ -r "$path" ] || return 1
    awk -v policy="cdw$fam" -v member="c${fam}_${role}" '
        $1=="config" && $2=="policy" {inside=($3=="\047" policy "\047") ; next}
        inside && $1=="list" && $2=="use_member" && $3=="\047" member "\047" {found=1}
        END {exit !found}
    ' "$path"
}

conntrack_flush_departed() {
    local old=$1 new=$2 role family departed
    for role in campus f50; do
        departed=0
        for family in 4 6; do
            [ "$family" = 6 ] && [ "$m6" = disabled ] && continue
            policy_has_member_file "$old" "$family" "$role" || continue
            policy_has_member_file "$new" "$family" "$role" && continue
            departed=1
        done
        [ "$departed" = 1 ] && conntrack_flush_iface "$role"
    done
}

health_field() { sed -n "s/^$1=//p" "$RUN/health" 2>/dev/null | head -n 1; }

health_load() {
    health_state=$(health_field state); health_fail=$(health_field fail); health_success=$(health_field success); health_since=$(health_field since)
    case "$health_fail" in ''|*[!0-9]*) health_fail=0;; esac
    case "$health_success" in ''|*[!0-9]*) health_success=0;; esac
    case "$health_since" in ''|*[!0-9]*) health_since=0;; esac
}

health_save() {
    {
        printf 'state=%s\n' "${health_state:-offline}"
        printf 'fail=%s\n' "${health_fail:-0}"
        printf 'success=%s\n' "${health_success:-0}"
        printf 'since=%s\n' "${health_since:-0}"
    } | private_write "$RUN/health.tmp" && safe_replace "$RUN/health.tmp" "$RUN/health"
}

watch_f50_health() {
    local current previous
    current=$(cat "$MWRUN/iface_state/$f4" 2>/dev/null)
    case "$current" in online|offline) ;; *) return 0;; esac
    previous=$(sed -n 's/^state=//p' "$RUN/f50_health" 2>/dev/null | head -n 1)
    printf 'state=%s\n' "$current" | private_write "$RUN/f50_health.tmp" && safe_replace "$RUN/f50_health.tmp" "$RUN/f50_health"
    if [ "$previous" != "$current" ]; then
        [ "$previous" = online ] && [ "$current" = offline ] &&
            policy_has_member_file "$ETC/config/mwan3" 4 f50 && conntrack_flush_iface f50
        dns_failover_apply || note 'DNS 容灾片段未能随 F50 状态更新'
    fi
}

dns_failover_remove() {
    local changed=0 managed=0 tmp
    if [ -e "$DNS_FRAGMENT" ] || [ -L "$DNS_FRAGMENT" ]; then
        regular_artifact "$DNS_FRAGMENT" || return 1
        if grep -Fq '# Managed by campus-dualwan.' "$DNS_FRAGMENT"; then
            managed=1
            if [ -e "$RUN/dns.original" ]; then
                regular_artifact "$RUN/dns.original" || return 1
                tmp="${DNS_FRAGMENT}.restore"
                private_copy "$RUN/dns.original" "$tmp" || return 1
                chmod 644 "$tmp" || { safe_remove "$tmp"; return 1; }
                safe_replace "$tmp" "$DNS_FRAGMENT" || { safe_remove "$tmp" 2>/dev/null || :; return 1; }
                safe_remove "$RUN/dns.original" || return 1
            else
                safe_remove "$DNS_FRAGMENT" || return 1
            fi
            changed=1
        fi
    fi
    if [ "$managed" = 0 ] && [ ! -e "$DNS_FRAGMENT" ] && [ -e "$RUN/dns.original" ]; then
        private_copy "$RUN/dns.original" "$DNS_FRAGMENT" || return 1
        chmod 644 "$DNS_FRAGMENT" || return 1
        safe_remove "$RUN/dns.original" || return 1
        changed=1
    elif [ "$managed" = 1 ]; then
        safe_remove "$RUN/dns.original" 2>/dev/null || :
    fi
    [ "$changed" = 1 ] || return 0
    [ ! -x /etc/init.d/dnsmasq ] || /etc/init.d/dnsmasq reload >/dev/null 2>&1
}

f50_gateway_online() {
    local d gw state
    d=$(device "$f4") || return 1
    gw=$(gateway4 "$d") || gw=192.168.0.1
    state=$(cat "$MWRUN/iface_state/$f4" 2>/dev/null)
    [ "$state" != offline ] || return 1
    ip -4 route get "$gw" oif "$d" >/dev/null 2>&1 || return 1
    if command -v ping >/dev/null 2>&1; then
        ping -I "$d" -c 1 -W 1 "$gw" >/dev/null 2>&1 || return 1
    fi
    return 0
}

dns_failover_apply() {
    if [ "$dns_failover" != 1 ] || f50_gateway_online; then
        dns_failover_remove
        return $?
    fi
    command -v dnsmasq >/dev/null 2>&1 || return 0
    [ -d "${DNS_FRAGMENT%/*}" ] || mkdir -p "${DNS_FRAGMENT%/*}" || return 1
    if [ -e "$DNS_FRAGMENT" ] || [ -L "$DNS_FRAGMENT" ]; then
        regular_artifact "$DNS_FRAGMENT" || return 1
        if ! grep -Fq '# Managed by campus-dualwan.' "$DNS_FRAGMENT"; then
            note '发现用户自有 DNS 片段，未覆盖；请保留原 DNS 设计' || return 1
            return 0
        fi
    fi
    local tmp="${DNS_FRAGMENT}.new"
    if [ -e "$tmp" ] || [ -L "$tmp" ]; then regular_artifact "$tmp" || return 1; safe_remove "$tmp" || return 1; fi
    private_write "$tmp" <<EOF || return 1
# Managed by campus-dualwan. Both public resolvers follow the active mwan3 policy.
server=223.5.5.5
server=1.1.1.1
EOF
    chmod 644 "$tmp" || return 1
    if [ -e "$DNS_FRAGMENT" ] && cmp -s "$tmp" "$DNS_FRAGMENT"; then
        safe_remove "$tmp"
        return 0
    fi
    safe_replace "$tmp" "$DNS_FRAGMENT" || return 1
    [ ! -x /etc/init.d/dnsmasq ] || /etc/init.d/dnsmasq reload >/dev/null 2>&1
}

uses_campus() {
    wants "$m4" campus || wants "$m6" campus || device_rule_uses campus
}

ready() {
    [ "$enabled" = 1 ] && [ ! -e "$RUN/identity_fault" ] &&
        committed campus_dualwan && committed network &&
        committed mwan3 && recovery_ready && owns_config &&
        "$MW" running >/dev/null 2>&1 && guard_owned &&
        guard_identity_matches && render | cmp -s - "$ETC/config/mwan3" &&
        postcheck
}

same_generation() {
    [ ! -f "$RUN/recheck" ] && [ "$1" = "$(sha "$ETC/config/campus_dualwan")" ] &&
        recovery_ready && ready
}

quiet_day_matches() {
    local day=$1 token first last
    for token in $(printf '%s' "${quiet_days:-}" | tr ',' ' '); do
        case "$token" in
            *-*)
                first=${token%-*}; last=${token#*-}
                case "$first:$last" in *[!0-9:]*|'') continue;; esac
                [ "$first" -le 6 ] 2>/dev/null && [ "$last" -le 6 ] 2>/dev/null &&
                    [ "$day" -ge "$first" ] 2>/dev/null && [ "$day" -le "$last" ] 2>/dev/null && return 0
                ;;
            *) case "$token" in ''|*[!0-9]*) continue;; esac
               [ "$token" -le 6 ] 2>/dev/null && [ "$token" = "$day" ] && return 0;;
        esac
    done
    return 1
}

quiet_clock_minutes() {
    local value=$1 hour minute
    case "$value" in
        [0-9][0-9]:[0-9][0-9]) ;;
        *) return 1;;
    esac
    hour=${value%:*}; minute=${value#*:}
    hour=${hour#0}; minute=${minute#0}
    [ -n "$hour" ] || hour=0
    [ -n "$minute" ] || minute=0
    [ "$hour" -le 23 ] 2>/dev/null && [ "$minute" -le 59 ] 2>/dev/null || return 1
    printf '%s\n' $((hour * 60 + minute))
}

quiet_hours_active() {
    local enabled=${campus_quiet_hours:-0} days=${quiet_days:-0-4}
    local start=${quiet_start:-23:00} end=${quiet_end:-06:00}
    local day clock start_min end_min now_min previous_day
    [ "$enabled" = 1 ] || return 1
    [ "${QUOTA_TIME_UNTRUSTED:-${q_time_untrusted:-0}}" != 1 ] || return 1
    day=$(date '+%w' 2>/dev/null); clock=$(date '+%H:%M' 2>/dev/null)
    case "$day" in 0|1|2|3|4|5|6) ;; *) return 1;; esac
    start_min=$(quiet_clock_minutes "$start") || return 1
    end_min=$(quiet_clock_minutes "$end") || return 1
    now_min=$(quiet_clock_minutes "$clock") || return 1
    if [ "$start_min" -lt "$end_min" ]; then
        quiet_day_matches "$day" || return 1
        [ "$now_min" -ge "$start_min" ] && [ "$now_min" -lt "$end_min" ]
    elif [ "$start_min" -gt "$end_min" ]; then
        if [ "$now_min" -ge "$start_min" ]; then
            quiet_day_matches "$day"
        elif [ "$now_min" -lt "$end_min" ]; then
            previous_day=$(((day + 6) % 7))
            quiet_day_matches "$previous_day"
        else
            return 1
        fi
    else
        return 1
    fi
}

guarded_login_inner() {
    # Revalidate under both locks before letting the helper read credentials.
    exec 9>>"$RUN/controller.lock" || return 15
    flock -s -n 8 && flock -s -n 9 || return 15
    recovery_ready && same_generation "$generation" && uses_campus &&
        { [ "$manual" = 1 ] || [ "$(cfg auto_login)" = 1 ]; } || return 15
    "$AUTH" login "$c4"
}

guarded_login() { rpc_guarded guarded_login_inner; }

rpc_idle_inner() { flock -s -n 8; }

rpc_idle() { rpc_guarded rpc_idle_inner; }

publish_health_inner() {
    local portal=${1:-0} target=offline current dev action now delay elapsed fresh=0
    flock -s -n 8 && same_generation "$generation" || return 0
    if [ "$attempted" = 1 ] && [ "$rc" != 0 ]; then
        now=$(cut -d. -f1 /proc/uptime)
        delay=$(cat "$RUN/backoff" 2>/dev/null)
        case "$rc:$delay" in
            12:*) delay=1800;;
            14:) delay=30;;
            14:30) delay=60;;
            14:60) delay=120;;
            14:120) delay=300;;
            14:300) delay=600;;
            14:600|14:*) delay=600;;
            *) number "$delay" 30 1800 || delay=30
               delay=$((delay*2)); [ "$delay" -le 1800 ] || delay=1800;;
        esac
        printf '%s\n' "$delay" | private_write "$RUN/backoff" || return 1
        printf '%s\n' "$((now+delay))" | private_write "$RUN/retry" || return 1
    fi
    now=$(cut -d. -f1 /proc/uptime); case "$now" in ''|*[!0-9]*) now=0;; esac
    current=$(cat "$MWRUN/iface_state/$c4" 2>/dev/null)
    [ -s "$RUN/health" ] || fresh=1
    health_load
    if [ "$health_since" = 0 ]; then
        if [ "$fresh" = 1 ]; then
            # mwan3 may publish online during ifup before the first TLS probe.
            # Keep the new generation offline until the authenticated probe
            # reaches the configured recovery threshold.
            health_state=offline; health_since=$now
        else
            health_state=${current:-offline}; health_since=$now
        fi
    elif [ -n "$current" ] && [ "$health_state" != "$current" ]; then
        health_state=$current; health_since=$now
    fi
    case "$rc" in
        0)
            authstate '外网 HTTPS 验证通过'; health_fail=0; health_success=$((health_success+1))
            elapsed=$((now-health_since)); [ "$elapsed" -lt 0 ] && elapsed=0
            if { [ "$current" = online ] && [ "$fresh" != 1 ]; } ||
               { [ "$health_success" -ge "$up_threshold" ] && { [ "$fresh" = 1 ] || [ "$elapsed" -ge "$min_hold_sec" ]; }; }; then
                target=online
            fi
            safe_remove_all "$RUN/retry" "$RUN/backoff" "$RUN/health_retry";;
        10) if [ "$waiting" = 1 ]; then authstate '需要线路 A 认证，等待重试'; else authstate '需要线路 A 认证'; fi;;
        12) authstate '认证未通过，已延后重试';;
        13) authstate '凭据、配置或认证页不匹配';;
        14) authstate '已提交认证，外网尚未验证，已延后重试';;
        *) authstate '外网未验证，请检查线路 A 连接';;
    esac
    if [ "$rc" != 0 ]; then
        health_success=0
        if [ "$portal" = 1 ] || [ "$rc" = 10 ]; then
            health_fail=$down_threshold
            target=offline
        else
            health_fail=$((health_fail+1)); elapsed=$((now-health_since)); [ "$elapsed" -lt 0 ] && elapsed=0
            [ "$current" = online ] && target=online
            [ "$health_fail" -ge "$down_threshold" ] && target=offline
            [ "$current" = offline ] && target=offline
        fi
    fi
    # Start the hold timer at every published state transition. Without this,
    # the next probe could recover immediately after a portal/outage change
    # because health_since still belonged to the previous state.
    [ "$target" = "$health_state" ] || health_since=$now
    health_state=$target; health_save || return 1
    if [ "$rc" != 0 ] && [ "$portal" != 1 ] && [ "$target" != offline ]; then
        printf '%s\n' "$((now+4))" | private_write "$RUN/health_retry" || return 1
    elif [ "$target" = offline ]; then
        safe_remove "$RUN/health_retry"
    fi
    [ -n "$current" ] && [ "$current" != "$target" ] || return 0
    dev=$(l3 "$c4"); devname "$dev" || return 0
    [ "$target" = online ] && action=connected || action=disconnected
    [ "$current" = online ] && [ "$target" = offline ] && conntrack_flush_iface campus
    dns_failover_apply || note 'DNS 容灾片段未能随线路状态更新'
    if [ "${dual_stack_link:-1}" = 1 ] && [ -n "$c6" ] && wants "$m6" campus && command -v mwan3 >/dev/null 2>&1; then
        if [ "$target" = online ]; then mwan3 ifup "$c6" >/dev/null 2>&1 || :
        else mwan3 ifdown "$c6" >/dev/null 2>&1 || :; fi
    fi
    ACTION=$action INTERFACE=$c4 DEVICE=$dev sh "$HOOK" >/dev/null 2>&1
}

publish_health() { rpc_guarded publish_health_inner "$@"; }

tick_inner() {
    local manual=0 rc now retry generation attempted=0 waiting=0 portal=0 quota_ok=1 quiet_state quiet_previous
    exec 7>>"$RUN/probe.lock" || return 0
    flock -x -n 7 && flock -s -n 8 || return 0
    options
    [ -n "${campus_quiet_hours:-}" ] || campus_quiet_hours=$(cfg campus_quiet_hours)
    [ -n "${quiet_days:-}" ] || quiet_days=$(cfg quiet_days)
    [ -n "${quiet_start:-}" ] || quiet_start=$(cfg quiet_start)
    [ -n "${quiet_end:-}" ] || quiet_end=$(cfg quiet_end)
    [ -n "${dual_stack_link:-}" ] || dual_stack_link=$(cfg dual_stack_link)
    [ -n "${campus_quiet_hours:-}" ] || campus_quiet_hours=0
    [ -n "${quiet_days:-}" ] || quiet_days=0-4
    [ -n "${quiet_start:-}" ] || quiet_start=23:00
    [ -n "${quiet_end:-}" ] || quiet_end=06:00
    [ -n "${dual_stack_link:-}" ] || dual_stack_link=1
    [ "$enabled" = 1 ] || { safe_remove_all "$RUN/login" "$RUN/auth_time"; return 0; }
    safe_remove "$RUN/recheck"
    # Refresh the owned forwarding guard before evaluating the authentication
    # gate. A postcheck failure must block probes/logins without skipping guard
    # maintenance for an otherwise healthy generation.
    # Validate the restore proof before any guard refresh. An invalid
    # generation must not be allowed to quarantine or rewrite live forwarding
    # rules while it is already unable to restore the previous configuration.
    if ! recovery_ready || ! locked refresh_guard || ! ready; then
        safe_remove_all "$RUN/login" "$RUN/auth_time"
        authstate '配置、接口或保护规则有变，请检查后重新应用'
        return 0
    fi
    generation=$(sha "$ETC/config/campus_dualwan")
    # Network probes do not block a save. Only publish results for this
    # exact generation, including when a slow probe overlaps a mode change.
    flock -u 8 || return 1
    if ! quota_prepare; then
        quota_ok=0
        note '流量限额状态无法保存，暂不执行限额切换'
    fi
    watch_f50_health
    quiet_state=0
    quiet_hours_active && quiet_state=1
    quiet_previous=$(cat "$RUN/quiet_active" 2>/dev/null)
    if [ "$quiet_state" = 1 ]; then
        if [ "$quiet_previous" != 1 ]; then
            printf '1\n' | private_write "$RUN/quiet_active" || return 1
            safe_remove_all "$RUN/login" "$RUN/auth_time" "$RUN/retry" "$RUN/backoff" "$RUN/health_retry"
            conntrack_flush_iface campus
            rc=10; portal=1
            locked publish_health "$portal"
        fi
        return 0
    elif [ "$quiet_previous" = 1 ]; then
        safe_remove_all "$RUN/quiet_active" "$RUN/retry" "$RUN/backoff" "$RUN/health_retry"
        : | private_write "$RUN/recheck" || return 1
    fi
    if [ "$quota_ok" = 1 ] && { [ "$QUOTA_CHANGED" = 1 ] || [ "$q_pending_switch" = 1 ]; }; then
        if [ "$quota_auto" = 1 ]; then
            q_pending_switch=1
            quota_save 1 >/dev/null 2>&1 || :
            note '流量限额已变化，正在切换新连接出口'
            if "$0" apply >/dev/null 2>&1; then
                q_pending_switch=0
                quota_save 1 >/dev/null 2>&1 || :
            else
                note '流量限额切换失败，保留当前出口并等待下次检查'
            fi
        else
            q_pending_switch=0
            quota_save 1 >/dev/null 2>&1 || :
        fi
        return 0
    fi
    if ! uses_campus; then safe_remove "$RUN/login"; return 0; fi
    [ ! -f "$RUN/login" ] || { manual=1; safe_remove "$RUN/login"; }
    if "$AUTH" check "$c4" >/dev/null 2>&1; then rc=0; else rc=$?; fi
    if [ "$rc" = 10 ]; then
        # Portal interception is an explicit offline signal even when the
        # operator has disabled automatic credential submission.
        portal=1
    fi
    if [ "$rc" = 10 ] && { [ "$manual" = 1 ] || [ "$(cfg auto_login)" = 1 ]; }; then
        now=$(cut -d. -f1 /proc/uptime)
        retry=$(cat "$RUN/retry" 2>/dev/null); case "$retry" in ''|*[!0-9]*) retry=0;; esac
        if [ "$manual" = 1 ] || [ "$now" -ge "$retry" ]; then
            attempted=1
            if guarded_login >/dev/null 2>&1; then rc=0; else rc=$?; fi
            [ "$rc" != 15 ] || return 0
        else waiting=1; fi
    fi
    locked publish_health "$portal"
}

tick() { rpc_guarded tick_inner; }

queue_login_inner() {
    flock -s -n 8 || return 1
    options
    recovery_ready && ready && uses_campus &&
        "$SELF" running >/dev/null 2>&1 || return 1
    : | private_write "$RUN/login"
}

queue_login() { rpc_guarded queue_login_inner; }
