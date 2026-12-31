# Quota state and accounting
# Functions moved from campus-dualwan without behavior changes.

quota_field_file() { sed -n "s/^$1=//p" "$2" 2>/dev/null | head -n 1; }

quota_state_defaults() {
    q_date= q_month= q_campus_device= q_f50_device=
    q_direction=
    q_campus_base=0 q_f50_base=0 q_campus_used=0 q_f50_used=0
    q_campus_month_used=0 q_f50_month_used=0 q_month_used=0
    q_campus_exhausted=0 q_f50_exhausted=0 q_month_exhausted=0
    q_last_epoch=0 q_last_persist_epoch=0 q_last_persist_total=0 q_time_untrusted=0
    q_pending_switch=0
}

quota_load_file() {
    local path=$1 value
    regular_artifact "$path" || return 1
    q_date=$(quota_field_file date "$path"); q_month=$(quota_field_file month "$path")
    q_campus_device=$(quota_field_file campus_device "$path"); q_f50_device=$(quota_field_file f50_device "$path")
    q_campus_base=$(quota_field_file campus_base "$path"); q_f50_base=$(quota_field_file f50_base "$path")
    q_campus_used=$(quota_field_file campus_used "$path"); q_f50_used=$(quota_field_file f50_used "$path")
    q_campus_month_used=$(quota_field_file campus_month_used "$path"); q_f50_month_used=$(quota_field_file f50_month_used "$path")
    q_month_used=$(quota_field_file month_used "$path")
    q_campus_exhausted=$(quota_field_file campus_exhausted "$path"); q_f50_exhausted=$(quota_field_file f50_exhausted "$path")
    q_month_exhausted=$(quota_field_file month_exhausted "$path")
    q_last_epoch=$(quota_field_file last_epoch "$path"); q_last_persist_epoch=$(quota_field_file last_persist_epoch "$path")
    q_last_persist_total=$(quota_field_file last_persist_total "$path")
    q_time_untrusted=$(quota_field_file time_untrusted "$path")
    q_direction=$(quota_field_file direction "$path")
    q_pending_switch=$(quota_field_file pending_switch "$path")
    [ -n "$q_campus_base" ] || q_campus_base=0; [ -n "$q_f50_base" ] || q_f50_base=0
    [ -n "$q_campus_used" ] || q_campus_used=0; [ -n "$q_f50_used" ] || q_f50_used=0
    [ -n "$q_campus_month_used" ] || q_campus_month_used=0; [ -n "$q_f50_month_used" ] || q_f50_month_used=0
    [ -n "$q_month_used" ] || q_month_used=0; [ -n "$q_campus_exhausted" ] || q_campus_exhausted=0
    [ -n "$q_f50_exhausted" ] || q_f50_exhausted=0; [ -n "$q_month_exhausted" ] || q_month_exhausted=0
    [ -n "$q_last_epoch" ] || q_last_epoch=0; [ -n "$q_last_persist_epoch" ] || q_last_persist_epoch=0
    [ -n "$q_last_persist_total" ] || q_last_persist_total=0
    [ -n "$q_time_untrusted" ] || q_time_untrusted=0
    [ -n "$q_pending_switch" ] || q_pending_switch=0
    case "$q_date" in ????-??-??|'') ;; *) return 1;; esac
    case "$q_month" in ????-??|'') ;; *) return 1;; esac
    case "$q_direction" in ''|rx|rxtx) ;; *) return 1;; esac
    for value in "$q_campus_base" "$q_f50_base" "$q_campus_used" "$q_f50_used" "$q_campus_month_used" "$q_f50_month_used" "$q_month_used" "$q_last_epoch" "$q_last_persist_epoch" "$q_last_persist_total"; do
        case "$value" in ''|*[!0-9]*) return 1;; esac
    done
    quota_devices_valid "$q_campus_device" || return 1; quota_devices_valid "$q_f50_device" || return 1
    quota_flag "$q_campus_exhausted" && quota_flag "$q_f50_exhausted" && quota_flag "$q_month_exhausted" && quota_flag "$q_time_untrusted" && quota_flag "$q_pending_switch"
}

quota_load() {
    QUOTA_INVALID=0
    QUOTA_TIME_UNTRUSTED=0
    QUOTA_HAS_STATE=0
    QUOTA_SAMPLED=0
    quota_state_defaults
    if [ -e "$QUOTA_RUNTIME" ] || [ -L "$QUOTA_RUNTIME" ]; then
        quota_load_file "$QUOTA_RUNTIME" || { QUOTA_INVALID=1; return 0; }
        QUOTA_HAS_STATE=1
    elif [ -e "$QUOTA" ] || [ -L "$QUOTA" ]; then
        quota_load_file "$QUOTA" || { QUOTA_INVALID=1; return 0; }
        QUOTA_HAS_STATE=1
    fi
    [ -n "$q_month" ] || [ -z "$q_date" ] || q_month=${q_date%-*}
    # The school's monthly allowance applies to campus traffic only. Keep the
    # F50 field for backwards-compatible state display, but never include it
    # in the monthly counter or cap.
    q_month_used=$q_campus_month_used
}

quota_bytes() { awk -v mb="$1" 'BEGIN { printf "%.0f\n", mb * 1048576 }'; }

quota_mb() { awk -v bytes="${1:-0}" 'BEGIN { printf "%.2f", bytes / 1048576 }'; }

quota_read_bytes() {
    local d=$1 rx tx
    devname "$d" || return 1
    rx=$(cat "/sys/class/net/$d/statistics/rx_bytes" 2>/dev/null)
    case "$rx" in ''|*[!0-9]*) return 1;; esac
    if [ "$quota_direction" = rxtx ]; then
        tx=$(cat "/sys/class/net/$d/statistics/tx_bytes" 2>/dev/null)
        case "$tx" in ''|*[!0-9]*) return 1;; esac
        awk -v rx="$rx" -v tx="$tx" 'BEGIN { printf "%.0f\n", rx + tx }'
    else
        printf '%s\n' "$rx"
    fi
}

quota_update_line() {
    local role=$1 iface=$2 iface6=$3 d d6 now second olddev base used month_used next next_month delta
    d=$(device "$iface") || return 0
    now=$(quota_read_bytes "$d") || return 0
    d6=$(device "$iface6" 2>/dev/null)
    if [ -n "$d6" ] && [ "$d6" != "$d" ]; then
        second=$(quota_read_bytes "$d6") || second=0
        now=$(awk -v first="$now" -v second="$second" 'BEGIN { printf "%.0f\n", first + second }')
        d="$d,$d6"
    fi
    if [ "$role" = campus ]; then olddev=$q_campus_device; base=$q_campus_base; used=$q_campus_used; month_used=$q_campus_month_used
    else olddev=$q_f50_device; base=$q_f50_base; used=$q_f50_used; month_used=$q_f50_month_used; fi
    delta=0
    case "$base" in ''|*[!0-9]*) base=$now;;
        *) if [ "$olddev" = "$d" ] && [ "${QUOTA_NEW_PERIOD:-0}" != 1 ]; then
               delta=$(awk -v now="$now" -v base="$base" 'BEGIN {d=now-base; if(d<0)d=now; printf "%.0f\n",d}')
           else base=$now; fi;;
    esac
    next=$(awk -v used="$used" -v delta="$delta" 'BEGIN {printf "%.0f\n",used+delta}')
    next_month=$(awk -v used="$month_used" -v delta="$delta" 'BEGIN {printf "%.0f\n",used+delta}')
    if [ "$role" = campus ]; then
        q_campus_device=$d; q_campus_base=$now; q_campus_used=$next; q_campus_month_used=$next_month
    else
        q_f50_device=$d; q_f50_base=$now; q_f50_used=$next; q_f50_month_used=$next_month
    fi
}

quota_state_write() {
    local path=$1 tmp=${2:-$QUOTA_TMP}
    [ "$path" = "$QUOTA_RUNTIME" ] && tmp=$QUOTA_RUNTIME_TMP
    if [ -e "$tmp" ] || [ -L "$tmp" ]; then regular_artifact "$tmp" || return 1; safe_remove "$tmp" || return 1; fi
    private_write "$tmp" <<EOF
date=$q_date
month=$q_month
campus_device=$q_campus_device
f50_device=$q_f50_device
campus_base=$q_campus_base
f50_base=$q_f50_base
campus_used=$q_campus_used
f50_used=$q_f50_used
campus_month_used=$q_campus_month_used
f50_month_used=$q_f50_month_used
month_used=$q_month_used
campus_exhausted=$q_campus_exhausted
f50_exhausted=$q_f50_exhausted
month_exhausted=$q_month_exhausted
last_epoch=$q_last_epoch
last_persist_epoch=$q_last_persist_epoch
last_persist_total=$q_last_persist_total
time_untrusted=$q_time_untrusted
direction=$q_direction
pending_switch=$q_pending_switch
EOF
    chmod 600 "$tmp" || return 1
    safe_replace "$tmp" "$path"
}

quota_save() {
    local force=${1:-0} now total persisted delta elapsed
    [ "${QUOTA_INVALID:-0}" = 1 ] && return 1
    if [ "${QUOTA_SAMPLED:-0}" != 1 ]; then
        quota_update_line campus "$c4" "$c6"
        quota_update_line f50 "$f4" "$f6"
        q_month_used=$q_campus_month_used
        QUOTA_SAMPLED=1
    fi
    quota_state_write "$QUOTA_RUNTIME" || return 1
    now=$(date '+%s' 2>/dev/null); case "$now" in ''|*[!0-9]*) now=0;; esac
    total=$q_campus_month_used
    persisted=${q_last_persist_total:-0}; case "$persisted" in ''|*[!0-9]*) persisted=0;; esac
    delta=$(awk -v a="$total" -v b="$persisted" 'BEGIN {d=a-b; if(d<0)d=0; printf "%.0f\n",d}')
    elapsed=$(awk -v a="$now" -v b="${q_last_persist_epoch:-0}" 'BEGIN {d=a-b; if(d<0)d=0; printf "%.0f\n",d}')
    [ "$force" = 1 ] || [ ! -e "$QUOTA" ] || [ "${QUOTA_PERIOD_CHANGED:-0}" = 1 ] ||
        [ "$elapsed" -ge 900 ] 2>/dev/null || [ "$delta" -ge "$(quota_bytes 256)" ] 2>/dev/null || return 0
    q_last_persist_epoch=$now; q_last_persist_total=$total
    quota_state_write "$QUOTA" || return 1
    quota_state_write "$QUOTA_RUNTIME"
}

quota_prepare() {
    local today month epoch year old_campus old_f50 old_month old_direction limit trusted=1
    quota_load
    [ "$QUOTA_INVALID" = 0 ] || return 1
    today=$(date '+%Y-%m-%d'); month=$(date '+%Y-%m'); year=$(date '+%Y'); epoch=$(date '+%s' 2>/dev/null)
    case "$epoch" in ''|*[!0-9]*) trusted=0;; esac
    case "$today" in ????-??-??) ;; *) trusted=0;; esac
    case "$month" in ????-??) ;; *) trusted=0;; esac
    case "$year" in 20[2-9][0-9]|2[1-9][0-9][0-9]) ;; *) trusted=0;; esac
    [ "$trusted" = 1 ] && [ "${q_last_epoch:-0}" -gt 0 ] 2>/dev/null && [ "$epoch" -lt "$q_last_epoch" ] 2>/dev/null && trusted=0
    QUOTA_TIME_UNTRUSTED=0; QUOTA_NEW_PERIOD=0; QUOTA_PERIOD_CHANGED=0; QUOTA_SAMPLED=0
    old_direction=$q_direction
    if [ -n "$old_direction" ] && [ "$old_direction" != "$quota_direction" ]; then
        q_campus_base=0; q_f50_base=0; QUOTA_PERIOD_CHANGED=1
    fi
    q_direction=$quota_direction
    if [ "$trusted" = 1 ]; then
        if [ -z "$q_date" ]; then q_date=$today; QUOTA_NEW_PERIOD=1; QUOTA_PERIOD_CHANGED=1
        elif [ "$q_date" != "$today" ]; then q_date=$today; q_campus_base=0; q_f50_base=0; q_campus_used=0; q_f50_used=0; QUOTA_NEW_PERIOD=1; QUOTA_PERIOD_CHANGED=1; fi
        if [ -z "$q_month" ]; then q_month=$month; q_campus_month_used=0; q_f50_month_used=0; QUOTA_PERIOD_CHANGED=1
        elif [ "$q_month" != "$month" ]; then q_month=$month; q_campus_month_used=0; q_f50_month_used=0; q_month_exhausted=0; QUOTA_PERIOD_CHANGED=1; fi
        q_last_epoch=$epoch; q_time_untrusted=0
    else
        QUOTA_TIME_UNTRUSTED=1; q_time_untrusted=1
    fi
    old_campus=$q_campus_exhausted; old_f50=$q_f50_exhausted; old_month=$q_month_exhausted
    quota_update_line campus "$c4" "$c6"; quota_update_line f50 "$f4" "$f6"
    q_month_used=$q_campus_month_used
    q_campus_exhausted=0; q_f50_exhausted=0; q_month_exhausted=0
    limit=$(quota_bytes "${qcm:-0}"); [ "$limit" -gt 0 ] 2>/dev/null && [ "$q_campus_used" -ge "$limit" ] 2>/dev/null && q_campus_exhausted=1
    limit=$(quota_bytes "${qfm:-0}"); [ "$limit" -gt 0 ] 2>/dev/null && [ "$q_f50_used" -ge "$limit" ] 2>/dev/null && q_f50_exhausted=1
    limit=$(quota_bytes "${qmonth_cap:-0}"); [ "$limit" -gt 0 ] 2>/dev/null && [ "$q_month_used" -ge "$limit" ] 2>/dev/null && q_month_exhausted=1
    # Do not cut either uplink while the clock is still untrusted. Counters
    # remain intact and will be evaluated again after NTP establishes a date.
    if [ "$QUOTA_TIME_UNTRUSTED" = 1 ]; then
        q_campus_exhausted=0; q_f50_exhausted=0; q_month_exhausted=0
    fi
    [ "$quota_auto" = 1 ] || { q_campus_exhausted=0; q_f50_exhausted=0; }
    # The monthly cap follows the campus-only school accounting rule.
    QUOTA_CHANGED=0
    [ "$old_campus" = "$q_campus_exhausted" ] && [ "$old_f50" = "$q_f50_exhausted" ] && [ "$old_month" = "$q_month_exhausted" ] || QUOTA_CHANGED=1
    [ "$q_pending_switch" = 1 ] && QUOTA_CHANGED=1
    quota_save
}

quota_member_allowed() {
    [ "$quota_auto" = 1 ] || return 0
    [ "$1" = campus ] && [ "$q_month_exhausted" = 1 ] && return 1
    [ "$1" = campus ] && [ "$q_campus_exhausted" = 1 ] && return 1
    [ "$1" = f50 ] && [ "$q_f50_exhausted" = 1 ] && return 1
    return 0
}
# Accept a configured WAN device while unplugged, but do not infer one from its name.
