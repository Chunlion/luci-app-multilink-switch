# Common helpers
# Functions moved from campus-dualwan without behavior changes.

cfg() { uci -q get "campus_dualwan.main.$1"; }

uc() { uci -q get "$1"; }

nstat() { ubus call "network.interface.$1" status 2>/dev/null; }

jf() { jsonfilter -e "$1" 2>/dev/null; }

l3() { nstat "$1" | jf '@.l3_device'; }

sha() { sha256sum "$1" 2>/dev/null | awk '{print $1}'; }
# State proof files must be private, regular, single-link files. A symlink,
# hardlink, directory, FIFO, or missing stat utility is never trusted.

regular_artifact() {
    local links
    [ -e "$1" ] && [ ! -L "$1" ] && [ -f "$1" ] || return 1
    command -v stat >/dev/null 2>&1 || return 1
    links=$(stat -c '%h' "$1" 2>/dev/null) || return 1
    case "$links" in ''|*[!0-9]*) return 1;; esac
    [ "$links" -eq 1 ]
}

state_artifacts_safe() {
    local path
    for path in "$STATE/original" "$STATE/was_running" "$STATE/installed.sha" "$STATE/next.sha"; do
        if [ -e "$path" ] || [ -L "$path" ]; then
            regular_artifact "$path" || return 1
        fi
    done
}
# RUN is a private state directory. Never open a pre-existing name through
# shell redirection: noclobber rejects symlink/hardlink races, and the
# post-write stat proves a regular single-link file before it is published.

safe_remove() {
    local path=$1
    if [ -e "$path" ] || [ -L "$path" ]; then
        regular_artifact "$path" || return 1
        rm -f -- "$path" || return 1
    fi
}

safe_remove_all() {
    local path
    for path in "$@"; do safe_remove "$path" || return 1; done
}

private_write() {
    local path=$1
    [ -n "$path" ] || return 1
    if [ -e "$path" ] || [ -L "$path" ]; then
        safe_remove "$path" || return 1
    fi
    ( set -C; umask 077; cat >"$path" ) || {
        safe_remove "$path" 2>/dev/null || :
        return 1
    }
    regular_artifact "$path" || {
        safe_remove "$path" 2>/dev/null || :
        return 1
    }
}

private_copy() {
    local src=$1 dst=$2
    regular_artifact "$src" || return 1
    if [ -e "$dst" ] || [ -L "$dst" ]; then
        safe_remove "$dst" || return 1
    fi
    ( set -C; umask 077; cat "$src" >"$dst" ) || {
        safe_remove "$dst" 2>/dev/null || :
        return 1
    }
    regular_artifact "$dst" || {
        safe_remove "$dst" 2>/dev/null || :
        return 1
    }
}

private_replace() {
    local path=$1
    if [ -e "$path" ] || [ -L "$path" ]; then
        safe_remove "$path" || return 1
    fi
    private_write "$path"
}

safe_replace() {
    local src=$1 dst=$2
    regular_artifact "$src" || return 1
    if [ -e "$dst" ] || [ -L "$dst" ]; then
        safe_remove "$dst" || return 1
    fi
    mv "$src" "$dst" || return 1
    regular_artifact "$dst"
}

run_artifacts_safe() {
    local path entry
    set +f
    for path in "$RUN"/* "$RUN"/.[!.]* "$RUN"/..?*; do
        [ -e "$path" ] || [ -L "$path" ] || continue
        entry=${path##*/}
        case "$entry" in
            controller.lock|probe.lock|detail.tmp|detail|guard.rollback|guard.live.rollback|guard.restore|guard.new|guard.live.new|guard.probe|guard|guard.live|batch|old.guard|before|candidate|transition|active.guard|empty|renew.guard|rebind.guard|dns.original|dns.original.tmp|quarantine.guard.new|quarantine.batch|identity_fault.tmp|identity_fault|quarantine.tmp|quarantine|auth.tmp|auth|auth_time|backoff|retry|health_retry|login|recheck|quiet_active|quota.tmp|quota|health.tmp|health|f50_health.tmp|f50_health|rebind_until|f50_recover|probe.exit.tmp|probe.campus4|probe.campus6|probe.f504|probe.f506|probe.campus4.curl|probe.campus6.curl|probe.f504.curl|probe.f506.curl|probe.campus4.tmp|probe.campus6.tmp|probe.f504.tmp|probe.f506.tmp) ;;
            *) return 1;;
        esac
        regular_artifact "$path" || return 1
    done
}

rpc_guard_prepare() {
    # RPCGUARD is a private lock artifact. Refuse symlinks, directories,
    # FIFOs, and hardlinks before any descriptor is opened.
    if [ -e "$RPCGUARD" ] || [ -L "$RPCGUARD" ]; then
        regular_artifact "$RPCGUARD" || return 1
    else
        : | private_write "$RPCGUARD" || return 1
    fi
    regular_artifact "$RPCGUARD"
}

rpc_guarded() (
    rpc_guard_prepare || return 1
    # Keep the only RPCGUARD descriptor open in this helper. Callers never
    # attach a redirection to the hostile path themselves.
    exec 8>>"$RPCGUARD" || return 1
    "$@"
)

name() { case "$1" in ''|[0-9]*|*[!A-Za-z0-9_]*) return 1;; esac; [ "${#1}" -le 15 ]; }

devname() { case "$1" in ''|-*|*[!A-Za-z0-9_.-]*) return 1;; esac; [ "${#1}" -le 15 ]; }

number() { case "$1" in ''|0[0-9]*|*[!0-9]*) return 1;; esac; [ "${#1}" -le 4 ] && [ "$1" -ge "$2" ] && [ "$1" -le "$3" ]; }

seconds() { case "$1" in ''|*[!0-9]*) return 1;; esac; [ "${#1}" -le 5 ] && [ "$1" -ge "$2" ] && [ "$1" -le "$3" ]; }

quota_number() { case "$1" in ''|*[!0-9]*) return 1;; esac; [ "${#1}" -le 7 ] && [ "$1" -le 1048576 ]; }

quota_flag() { case "$1" in 0|1) return 0;; *) return 1;; esac; }

quota_direction_valid() { case "$1" in rx|rxtx) return 0;; *) return 1;; esac; }

quota_devices_valid() {
    local list=$1 d
    [ -n "$list" ] || return 0
    list=$(printf '%s' "$list" | tr ',' ' ')
    for d in $list; do devname "$d" || return 1; done
}

mode() { case "$1" in campus|f50|campus_first|f50_first|balance) return 0;; *) return 1;; esac; }

wants() { case "$1:$2" in disabled:*|campus:f50|f50:campus) return 1;; *) return 0;; esac; }

note() { printf '%s\n' "$1" | private_write "$RUN/detail.tmp" && safe_replace "$RUN/detail.tmp" "$RUN/detail"; }

bad() { note "$1"; printf '%s\n' "$1" >&2; return 1; }

prep() {
    if [ -e "$RUN" ] || [ -L "$RUN" ]; then
        [ -d "$RUN" ] && [ ! -L "$RUN" ] || return 1
    else
        mkdir "$RUN" || return 1
    fi
    chmod 700 "$RUN" || return 1
    run_artifacts_safe || return 1
    rpc_guard_prepare || return 1
}
# BusyBox flock has no -w. Bound contention without requiring GNU flock.

locked() (
    local left=5
    until flock -x -n 9; do
        [ "$left" -gt 0 ] || { echo '网络切换正在进行，请稍后再试' >&2; exit 1; }
        left=$((left-1))
        sleep 1
    done
    "$@"
) 9>>"$RUN/controller.lock"

committed() {
    local changes
    changes=$(uci -q changes "$1") && [ -z "$changes" ]
}

flag_on() { case "$1" in 1|yes|on|true|enabled) return 0;; *) return 1;; esac; }

iface_name() {
    name "$1" || return 1
    # Interface, member, policy and rule share one UCI section namespace.
    case "$1" in lan|loopback|globals|cdw*|c[46]_campus|c[46]_f50) return 1;; esac
}
# Never log the full UCI config. Only these non-secret options are read here.

options() {
    c4=$(cfg campus_iface); f4=$(cfg f50_iface); c6=$(cfg campus_v6); f6=$(cfg f50_v6)
    m4=$(cfg mode4); m6=$(cfg mode6); cw=$(cfg campus_weight); fw=$(cfg f50_weight)
    gap=$(cfg interval); enabled=$(cfg enabled); qcm=$(cfg campus_quota_mb); qfm=$(cfg f50_quota_mb)
    device_rules=$(cfg device_rules)
    quota_auto=$(cfg quota_auto_switch); quota_direction=$(cfg quota_direction)
    qmonth_free=$(cfg quota_month_free_mb); qmonth_cap=$(cfg quota_month_cap_mb)
    flush_conntrack=$(cfg flush_conntrack_on_switch); down_threshold=$(cfg down_threshold)
    up_threshold=$(cfg up_threshold); min_hold_sec=$(cfg min_hold_sec)
    dns_failover=$(cfg dns_failover); campus_allow_nets=$(cfg campus_allow_nets)
    # Missing legacy quota fields mean unlimited. The packaged default file
    # carries the school defaults explicitly, while upgraded configurations
    # keep their existing values.
    [ -n "$qcm" ] || qcm=0; [ -n "$qfm" ] || qfm=0; [ -n "$quota_auto" ] || quota_auto=1
    [ -n "$quota_direction" ] || quota_direction=rx
    [ -n "$qmonth_free" ] || qmonth_free=0; [ -n "$qmonth_cap" ] || qmonth_cap=0
    [ -n "$flush_conntrack" ] || flush_conntrack=1; [ -n "$down_threshold" ] || down_threshold=3
    [ -n "$up_threshold" ] || up_threshold=2; [ -n "$min_hold_sec" ] || min_hold_sec=60
    [ -n "$dns_failover" ] || dns_failover=0
    if ! uci -q get campus_dualwan.main.campus_allow_nets >/dev/null 2>&1; then
        campus_allow_nets=172.18.3.3/32
    fi
    quota_load
}

device_rule_items() {
    [ -n "${device_rules:-}" ] || return 0
    printf '%s\n' "$device_rules" | tr ';' ' '
}

private_ipv4() {
    printf '%s\n' "$1" | awk -F. 'NF==4 && ($1==10 || ($1==192 && $2==168) || ($1==172 && $2>=16 && $2<=31)) {ok=1;for(i=1;i<=4;i++)if($i !~ /^[0-9]+$/ || $i>255)ok=0} END {exit !ok}'
}

private_cidr() {
    local net=${1%/*} bits=${1#*/}
    [ "$net" != "$1" ] || return 1
    case "$bits" in ''|*[!0-9]*) return 1;; esac
    [ "$bits" -le 32 ] 2>/dev/null || return 1
    private_ipv4 "$net"
}

campus_nets_valid() {
    local net
    for net in $(printf '%s' "$campus_allow_nets" | tr ',' ' '); do private_cidr "$net" || return 1; done
}

mac_address() {
    case "$1" in
        [0-9A-Fa-f][0-9A-Fa-f]:[0-9A-Fa-f][0-9A-Fa-f]:[0-9A-Fa-f][0-9A-Fa-f]:[0-9A-Fa-f][0-9A-Fa-f]:[0-9A-Fa-f][0-9A-Fa-f]:[0-9A-Fa-f][0-9A-Fa-f]) return 0;;
        *) return 1;;
    esac
}

normalize_mac() { printf '%s\n' "$1" | tr '[:upper:]' '[:lower:]'; }

lease_ipv4_for_mac() {
    local mac=$1 ip
    mac_address "$mac" || return 1
    mac=$(normalize_mac "$mac")
    ip=$(awk -v mac="$mac" 'tolower($2)==mac && NF>=3 && $3 ~ /^[0-9]+([.][0-9]+){3}$/ { print $3; exit }' /tmp/dhcp.leases 2>/dev/null)
    if private_ipv4 "$ip"; then
        printf '%s\n' "$ip"
        return 0
    fi
    # A configured static host may not appear in the active dnsmasq lease file.
    # Resolve it from UCI so a MAC rule remains usable while the client is
    # offline or has not renewed its lease yet.
    ip=$(uci -q show dhcp 2>/dev/null | awk -F= -v mac="$mac" '
        function unquote(v) {
            if (substr(v,1,1)=="\047" && substr(v,length(v),1)=="\047")
                return substr(v,2,length(v)-2)
            return v
        }
        $1 ~ /^dhcp\..*\.mac$/ {
            section=$1; sub(/\.mac$/, "", section)
            macs[section]=tolower(unquote($2))
        }
        $1 ~ /^dhcp\..*\.ip$/ {
            section=$1; sub(/\.ip$/, "", section)
            ips[section]=unquote($2)
        }
        END {
            for (section in macs)
                if (macs[section]==mac && ips[section] ~ /^[0-9]+([.][0-9]+){3}$/) {
                    print ips[section]
                    exit
                }
        }
    ')
    private_ipv4 "$ip" && printf '%s\n' "$ip"
}

active_device_rule_items() {
    local item key role ip seen=''
    for item in $(device_rule_items); do
        key=${item%%|*}; role=${item#*|}; ip=''
        if private_ipv4 "$key"; then
            ip=$key
        elif mac_address "$key"; then
            ip=$(lease_ipv4_for_mac "$key")
        fi
        private_ipv4 "$ip" || continue
        case " $seen " in *" $ip "*) continue;; esac
        seen="$seen $ip"
        printf '%s|%s\n' "$ip" "$role"
    done
}

device_rules_valid() {
    local item identity line key seen=''
    for item in $(device_rule_items); do
        identity=${item%%|*}; line=${item#*|}
        [ "$item" != "$identity" ] || return 1
        if private_ipv4 "$identity"; then
            key="ip:$identity"
        elif mac_address "$identity"; then
            key="mac:$(normalize_mac "$identity")"
        else
            return 1
        fi
        case "$line" in campus|f50) ;; *) return 1;; esac
        case " $seen " in *" $key "*) return 1;; esac
        seen="$seen $key"
    done
}

device_rule_uses() {
    local role=$1 item
    for item in $(device_rule_items); do [ "${item#*|}" = "$role" ] && return 0; done
    return 1
}
