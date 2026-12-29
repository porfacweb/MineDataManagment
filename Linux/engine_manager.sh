#!/usr/bin/env bash
# ============================================================
#  Linux version of Windows/engine_manager.ps1
#  The Windows script (Windows/engine_manager.ps1) is NOT modified by this file.
#  Everything Linux specific lives in this Linux/ folder.
#
#  Usage:
#    ./engine_manager.sh start            start both engines
#    ./engine_manager.sh start sensor     start one engine
#    ./engine_manager.sh stop             stop both engines
#    ./engine_manager.sh restart sensor   restart one engine
#    ./engine_manager.sh status           show status
#    ./engine_manager.sh enable           enable system (auto start again)
#    ./engine_manager.sh disable          disable system (no auto start)
#    ./engine_manager.sh install          install systemd service (needs sudo)
#    ./engine_manager.sh uninstall        remove systemd service (needs sudo)
#    ./engine_manager.sh watch            run the watcher (service does this)
#    ./engine_manager.sh logs             show recent log lines
#    ./engine_manager.sh doctor            check everything (files, python, db, mqtt)
#    ./engine_manager.sh help             this list
# ============================================================

set -u

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="${MINE_PROJECT_ROOT:-$(dirname "$HERE")}"
WIN_DIR="$PROJECT_ROOT/Windows"
LOG_DIR="${MINE_LOGS:-$HERE/logs}"
REQ_DIR="$LOG_DIR/request"
OFF_FLAG="$LOG_DIR/disabled.flag"
STATUS_FILE="$LOG_DIR/status.txt"
WATCH_LOG="$LOG_DIR/watch.log"
WAKE_FIFO="$LOG_DIR/.wake"

# shared files (same as Windows, do not rebuild for Linux)
# NEW: اگر فقط پوشه‌ی Linux به دستگاه منتقل شود، ../Windows وجود ندارد.
#      در آن حالت از نسخه‌های همراهِ همین پوشه استفاده می‌شود
#      (Linux/data_ingestor.py و Linux/config_*.json) تا کل پوشه مستقل کار کند.
if [ -f "$WIN_DIR/data_ingestor.py" ]; then
    BACKEND_DEFAULT="$WIN_DIR/data_ingestor.py"
else
    BACKEND_DEFAULT="$HERE/data_ingestor.py"
fi
BACKEND_SRC="${MINE_BACKEND_SRC:-$BACKEND_DEFAULT}"

if [ -f "$WIN_DIR/config_sensor.json" ] || [ -f "$WIN_DIR/config_gps.json" ]; then
    CONFIG_DEFAULT="$WIN_DIR"
else
    CONFIG_DEFAULT="$HERE"
fi
CONFIG_DIR="${MINE_CONFIG_DIR:-$CONFIG_DEFAULT}"
PYTHON="${MINE_PYTHON:-python3}"

SERVICE_NAME="mine-ingest"
UNIT_SRC="$HERE/$SERVICE_NAME.service"
UNIT_DST="/etc/systemd/system/$SERVICE_NAME.service"
KEEP_LOGS="${MINE_KEEP_LOGS:-8}"

DEVICE_NAMES=(sensor gps)
declare -A DEVICE_CFG=( [sensor]="config_sensor.json" [gps]="config_gps.json" )

mkdir -p "$LOG_DIR" "$REQ_DIR" 2>/dev/null

# ---------------------------------------------------------------- helpers
# پورت UDP که ویور (log_viewer_ui) روی آن گوش می‌دهد، از همان config خوانده می‌شود
LOG_PORT="${MINE_LOG_PORT:-9999}"
__vp="$(python3 - "$CONFIG_DIR/config_sensor.json" <<'PYEOF' 2>/dev/null
import json, sys
try:
    d = json.load(open(sys.argv[1]))
    s = str(d.get("socket_port") or "").strip() or str(d.get("socket_ports", "9999")).split(",")[0].strip()
    print(int(s))
except Exception:
    print("")
PYEOF
)"
case "$__vp" in ''|*[!0-9]*) ;; *) LOG_PORT="$__vp" ;; esac

# ارسال مستقیم پیام به پنل SYSTEM / CONTROLS داخل خود ویور (بدون نیاز به باز کردن فایل)
vsend() {
    # $1 = تاپیک (sensor|gps|error)  $2 = متن
    { printf '%s|%s' "$1" "$2" > "/dev/udp/127.0.0.1/$LOG_PORT"; } 2>/dev/null || true
}

log() {
    local line
    line="$(printf '[%s] %s' "$(date '+%Y-%m-%d %H:%M:%S')" "$1")"
    printf '%s\n' "$line" >> "$WATCH_LOG" 2>/dev/null
    vsend "error" "$line"
}

hold_flag() { echo "$LOG_DIR/hold-$1"; }
pid_file()   { echo "$LOG_DIR/$1.pid"; }

is_disabled() { [ -f "$OFF_FLAG" ]; }

set_hold() {
    local name="$1" mode="$2" f
    f="$(hold_flag "$name")"
    case "$mode" in
        on)
            if [ ! -f "$f" ]; then
                : > "$f"
                log "$name STOPPED by user (hold ON)"
            fi
            ;;
        off)
            if [ -f "$f" ]; then
                rm -f "$f"
                log "$name hold OFF (start allowed)"
            fi
            ;;
        *)   log "bad hold mode '$mode' for $name" ;;
    esac
}

read_pid() {
    local f; f="$(pid_file "$1")"
    [ -f "$f" ] && head -n1 "$f" 2>/dev/null | tr -cd '0-9'
}

pid_alive() {
    local pid="$1"
    # OLD: [ -n "$pid" ] کافی نبود. در bash مقدار 0 یعنی «کل گروه پروسه‌ها»،
    #      پس kill -0 0 همیشه موفق می‌شد و start_engine فکر می‌کرد موتور از قبل
    #      روشن است و هیچ‌وقت آن را اجرا نمی‌کرد (فقط در لینوکس، چون ویندوز PowerShell است).
    # NEW: صفر و هر مقدار غیرعددی رد می‌شود.
    case "$pid" in
        ''|*[!0-9]*) return 1 ;;
    esac
    [ "$pid" -gt 0 ] || return 1
    kill -0 "$pid" 2>/dev/null
}

# all pids of a device engine (matched by its unique config path)
engine_pids() {
    local name="$1" cfg="$CONFIG_DIR/${DEVICE_CFG[$1]}"
    [ -f "$cfg" ] || return 0
    pgrep -f -- "$cfg" 2>/dev/null | sort -n
}

engine_pid() {
    local p; p="$(engine_pids "$1" | head -n1)"
    echo "${p:-0}"
}

write_status_file() {
    local s g sp gp watcher="True"
    sp="$(read_pid sensor)"; gp="$(read_pid gps)"
    if pid_alive "$sp"; then s="RUNNING pid=$sp"; else s="STOPPED"; fi
    if pid_alive "$gp"; then g="RUNNING pid=$gp"; else g="STOPPED"; fi
    {
        echo "sensor=$s"
        echo "gps=$g"
        echo "watcher=$watcher"
    } > "$STATUS_FILE" 2>/dev/null
}

# kill data_ingestor processes that are not the ones we started
remove_orphans() {
    local known=" $(read_pid sensor) $(read_pid gps) "
    local pid
    for pid in $(pgrep -f -- "$BACKEND_SRC" 2>/dev/null); do
        case "$known" in
            *" $pid "*) ;;
            *) kill -TERM "$pid" 2>/dev/null && log "orphan killed pid=$pid" ;;
        esac
    done
}

# ---------------------------------------------------------------- engines
start_engine() {
    local name="$1" quiet="$2" pid stamp
    is_disabled && return 0
    [ -f "$(hold_flag "$name")" ] && return 0
    [ -f "$CONFIG_DIR/${DEVICE_CFG[$name]}" ] || { [ -n "$quiet" ] || log "$name config missing (looked for $CONFIG_DIR/${DEVICE_CFG[$name]})"; return 0; }
    pid="$(engine_pid "$name")"
    if pid_alive "$pid"; then
        [ -n "$quiet" ] || log "$name already running pid=$pid"
        return 0
    fi
    stamp="$(date '+%Y%m%d_%H%M%S')"
    setsid nohup "$PYTHON" "$BACKEND_SRC" "$CONFIG_DIR/${DEVICE_CFG[$name]}" \
        >> "$LOG_DIR/$name-$stamp.log" 2>> "$LOG_DIR/$name-$stamp.err.log" &
    for _ in $(seq 1 40); do
        sleep 0.25
        pid="$(engine_pid "$name")"
        pid_alive "$pid" && break
    done
    if pid_alive "$pid"; then
        echo "$pid" > "$(pid_file "$name")"
        rm -f "$LOG_DIR/$name.lasterr"
        [ -n "$quiet" ] || log "$name started pid=$pid"
        [ -n "$quiet" ] || vsend "$name" "[watcher] $name engine started pid=$pid"
    else
        # علت واقعی مرگ موتور (خطای پایتون) را از آخرین لاگ خطا بگیر و در
        # خود ویور (پنل SYSTEM / CONTROLS) نشان بده تا مجبور به باز کردن فایل نباشی.
        # فقط وقتی علت عوض شد دوباره لاگ می‌شود تا هر ۲ ثانیه تکرار نشود.
        local errf detail="" prev=""
        errf="$(ls -t "$LOG_DIR/$name-"*.err.log 2>/dev/null | head -n1)"
        if [ -n "$errf" ] && [ -f "$errf" ]; then
            detail="$(tail -n 4 "$errf" 2>/dev/null | tr '\n' ' ' | tr -s ' ')"
        fi
        prev="$(cat "$LOG_DIR/$name.lasterr" 2>/dev/null || true)"
        if [ "$detail" != "$prev" ]; then
            printf '%s' "$detail" > "$LOG_DIR/$name.lasterr" 2>/dev/null
            log "$name FAILED to start${detail:+ :: $detail}"
        fi
    fi
}

stop_engine() {
    local name="$1" quiet="$2" pid pids
    pids="$(engine_pids "$name")"
    pid="$(read_pid "$name")"
    if [ -z "$pids" ] && ! pid_alive "$pid"; then
        rm -f "$(pid_file "$name")"
        [ -n "$quiet" ] || log "$name already stopped"
        return 0
    fi
    for p in $pids; do kill -TERM "$p" 2>/dev/null; done
    for _ in $(seq 1 20); do
        sleep 0.25
        [ -z "$(engine_pids "$name")" ] && break
    done
    for p in $(engine_pids "$name"); do kill -KILL "$p" 2>/dev/null; done
    rm -f "$(pid_file "$name")"
    [ -n "$quiet" ] || log "$name stopped"
}

rotate_logs() {
    local name="$1" f n=0
    for f in $(ls -1t "$LOG_DIR/$name"-*.log 2>/dev/null); do
        n=$((n+1))
        [ "$n" -gt "$KEEP_LOGS" ] && rm -f "$f"
    done
    true
}

# ---------------------------------------------------------------- requests
process_requests() {
    local f line action device
    for f in "$REQ_DIR"/*.req; do
        [ -f "$f" ] || continue
        line="$(head -n1 "$f" 2>/dev/null | tr -d '\r\n')"
        rm -f "$f"
        action="$(echo "$line" | awk '{print tolower($1)}')"
        device="$(echo "$line" | awk '{print tolower($2)}')"
        case "$action" in
            start|stop|restart)
                log "request: $line"
                if [ -n "$device" ] && [ "$device" != "all" ]; then
                    do_action "$action" "$device"
                else
                    do_action "$action" sensor
                    do_action "$action" gps
                fi
                ;;
            *)
                log "request ignored: $line"
                ;;
        esac
    done
    return 0
}

do_action() {
    local action="$1" device="$2"
    case "$device" in
        all) device="sensor gps" ;;
        sensor|gps) ;;
        *) log "unknown device '$device'"; return 0 ;;
    esac
    local d
    for d in $device; do
        do_one "$action" "$d"
    done
    write_status_file
}

do_one() {
    local action="$1" device="$2"
    case "$action" in
        start)
            # کاربر خواسته روشن شود → پرچم hold را بردار تا واتچر دوباره نگهش دارد
            set_hold "$device" off
            start_engine "$device" ""
            rotate_logs "$device"
            ;;
        stop)
            # کاربر خواسته خاموش شود → اول پرچم hold بگذار، وگرنه حلقه‌ی
            # واتچر در همان ثانیه دوباره موتور را روشن می‌کند (باگ استاپ)
            set_hold "$device" on
            stop_engine "$device" ""
            ;;
        restart)
            set_hold "$device" off
            stop_engine "$device" ""
            sleep 0.7
            remove_orphans
            start_engine "$device" ""
            ;;
    esac
    return 0
}

# ---------------------------------------------------------------- system
# no autostart entry on purpose: the log viewer is opened by hand only
enable_system() {
    rm -f "$OFF_FLAG"
    set_hold sensor off
    set_hold gps off
    if [ -f "$UNIT_DST" ]; then
        systemctl enable "$SERVICE_NAME" >/dev/null 2>&1 || true
        systemctl start "$SERVICE_NAME" >/dev/null 2>&1 || true
    elif [ "$(id -u)" -eq 0 ] && [ -f "$UNIT_SRC" ]; then
        install_service >/dev/null 2>&1 || true
    else
        start_engine sensor ""
        start_engine gps ""
    fi
    log "system ENABLED"
}

disable_system() {
    : > "$OFF_FLAG"
    set_hold sensor on
    set_hold gps on
    stop_engine sensor ""
    stop_engine gps ""
    if [ -f "$UNIT_DST" ] || systemctl list-unit-files "$SERVICE_NAME.service" >/dev/null 2>&1; then
        systemctl stop "$SERVICE_NAME" >/dev/null 2>&1 || true
        systemctl disable "$SERVICE_NAME" >/dev/null 2>&1 || true
        if [ "$(id -u)" -eq 0 ] && [ -f "$UNIT_DST" ]; then
            rm -f "$UNIT_DST"
            systemctl daemon-reload >/dev/null 2>&1 || true
        fi
    fi
    log "system DISABLED (service removed)"
}

install_service() {
    if [ "$(id -u)" -ne 0 ]; then
        echo "install needs root: sudo ./engine_manager.sh install"
        return 1
    fi
    [ -f "$UNIT_SRC" ] || { echo "missing $UNIT_SRC"; return 1; }
    # سرویس باید با حساب خود کاربر اجرا شود تا همان محیط پایتون (پکیج‌های نصب‌شده) را ببیند
    local run_user="${SUDO_USER:-}"
    [ -n "$run_user" ] || run_user="root"
    sed "s|__PROJECT_ROOT__|$PROJECT_ROOT|g; s|__LOG_DIR__|$LOG_DIR|g; s|__INGEST__|$HERE/engine_manager.sh|g; s|__USER__|$run_user|g" \
        "$UNIT_SRC" > "$UNIT_DST"
    systemctl daemon-reload
    systemctl enable "$SERVICE_NAME" >/dev/null 2>&1
    systemctl restart "$SERVICE_NAME" >/dev/null 2>&1
    # اگر قبلاً با root لاگ ها ساخته شده بود، مالکیت را به کاربر برگردان
    chown -R "$run_user" "$LOG_DIR" 2>/dev/null || true
    chmod -R u+rwX "$LOG_DIR" 2>/dev/null || true
    echo "installed and started: $SERVICE_NAME (user=$run_user)"
    echo "open the log window with: $HERE/open_log_viewer.sh"
}

uninstall_service() {
    if [ "$(id -u)" -ne 0 ]; then
        echo "uninstall needs root: sudo ./engine_manager.sh uninstall"
        return 1
    fi
    systemctl stop    "$SERVICE_NAME" >/dev/null 2>&1
    systemctl disable "$SERVICE_NAME" >/dev/null 2>&1
    rm -f "$UNIT_DST"
    systemctl daemon-reload
    echo "removed: $SERVICE_NAME"
}

# اگر موتور قبلاً بالا بوده و حالا مرده، علت را از لاگ خطا بخوان و در ویور نشان بده
detect_death() {
    local name="$1" pid errf detail=""
    pid="$(read_pid "$name")"
    if [ -n "$pid" ] && ! pid_alive "$pid"; then
        errf="$(ls -t "$LOG_DIR/$name-"*.err.log 2>/dev/null | head -n1)"
        if [ -n "$errf" ] && [ -f "$errf" ]; then
            detail="$(tail -n 4 "$errf" 2>/dev/null | tr '\n' ' ' | tr -s ' ')"
        fi
        log "$name DIED unexpectedly (pid=$pid)${detail:+ :: $detail}"
        rm -f "$(pid_file "$name")"
    fi
    return 0
}

# ---------------------------------------------------------------- watcher
watch_loop() {
    local lock="$LOG_DIR/watcher.lock"
    if ! : > "$lock" 2>/dev/null; then
        echo "cannot write $lock (folder owned by another user - run: sudo chown -R $USER $LOG_DIR)" >&2
        exit 1
    fi
    exec 9>"$lock"
    if ! flock -n 9; then
        echo "watcher already running (another mine-ingest is active - stop it: sudo systemctl stop mine-ingest)" >&2
        exit 1
    fi
    log "watcher started src=$BACKEND_SRC cfg=$CONFIG_DIR python=$PYTHON"
    write_status_file

    # wake channel: real filesystem event when inotifywait exists, else 2s poll
    local use_fifo=0
    if command -v inotifywait >/dev/null 2>&1; then
        rm -f "$WAKE_FIFO"
        if mkfifo "$WAKE_FIFO" 2>/dev/null; then
            exec 8<>"$WAKE_FIFO"
            inotifywait -m -q -e create "$REQ_DIR" 2>/dev/null \
                | while read -r _; do echo wake > "$WAKE_FIFO"; done &
            use_fifo=1
            log "request watcher active (inotify event driven)"
        fi
    fi
    if [ "$use_fifo" -eq 0 ]; then
        log "request watcher fallback (2s poll, inotifywait not found)"
    fi

    local first=1
    while :; do
        if is_disabled; then
            log "watcher exiting: system disabled"
            exit 0
        fi
        if [ "$first" -eq 1 ]; then
            first=0
        elif [ "$use_fifo" -eq 1 ]; then
            read -t 2 -u 8 || true
        else
            sleep 2
        fi
        process_requests
        detect_death sensor
        detect_death gps
        remove_orphans
        start_engine sensor "Quiet"
        start_engine gps    "Quiet"
        write_status_file
    done
}

# ---------------------------------------------------------------- doctor
port_open() { timeout 2 bash -c "exec 3<>/dev/tcp/$1/$2" 2>/dev/null; }

doc_line() {
    local state="$1" label="$2" detail="${3:-}" mark
    if [ "$state" = "ok" ]; then mark="OK  "; else mark="FAIL"; fi
    local msg="[$mark] $label${detail:+ - $detail}"
    printf '%s\n' "$msg"
    log "doctor $msg"
}

# بررسی عمیق: آیا این آدرس دیتابیس واقعاً کار می‌کند و جدول های پروژه دارد؟
# خروجی: SCHEMA_OK / SCHEMA_EMPTY / DB_FAIL <دلیل>
db_probe() {   # $1=host $2=port $3=db $4=user $5=pass
    "$PYTHON" - "$1" "$2" "$3" "$4" "$5" <<'PYEOF' 2>/dev/null
import sys
import psycopg2
try:
    c = psycopg2.connect(host=sys.argv[1], port=int(sys.argv[2]), dbname=sys.argv[3],
                         user=sys.argv[4], password=sys.argv[5], connect_timeout=3)
    cur = c.cursor()
    cur.execute("select to_regclass('ecu_current'), to_regclass('gps_current')")
    a, b = cur.fetchone()
    print("SCHEMA_OK" if (a and b) else "SCHEMA_EMPTY %s,%s" % (a, b))
    c.close()
except Exception as e:
    print("DB_FAIL " + str(e).replace("\n", " ")[:160])
PYEOF
}

doctor() {
    local cfg="$CONFIG_DIR/config_sensor.json" host port db user pass mqtt mport
    printf '=== mine-ingest doctor ===\n'

    [ -f "$BACKEND_SRC" ] && doc_line ok  "data_ingestor.py" "$BACKEND_SRC" \
                          || doc_line fail "data_ingestor.py" "MISSING: $BACKEND_SRC"
    [ -f "$cfg" ]         && doc_line ok  "config sensor" "$cfg" \
                          || doc_line fail "config sensor" "MISSING: $cfg"
    [ -f "$CONFIG_DIR/config_gps.json" ] && doc_line ok "config gps" \
                          || doc_line fail "config gps" "MISSING: $CONFIG_DIR/config_gps.json"

    command -v "$PYTHON"  >/dev/null 2>&1 && doc_line ok "python3" "$("$PYTHON" -V 2>&1)" \
                          || doc_line fail "python3" "not found"
    command -v pgrep      >/dev/null 2>&1 && doc_line ok "pgrep" \
                          || doc_line fail "pgrep" "sudo apt install procps"
    command -v setsid     >/dev/null 2>&1 && doc_line ok "setsid" \
                          || doc_line fail "setsid" "sudo apt install util-linux"
    command -v flock      >/dev/null 2>&1 && doc_line ok "flock" \
                          || doc_line fail "flock" "sudo apt install util-linux"
    command -v inotifywait >/dev/null 2>&1 && doc_line ok "inotifywait" "event driven" \
                          || doc_line fail "inotifywait" "optional: sudo apt install inotify-tools"

    if "$PYTHON" -c "import paho.mqtt.client, psycopg2" 2>/dev/null; then
        doc_line ok "python deps" "paho-mqtt + psycopg2"
    else
        doc_line fail "python deps" "sudo apt install python3-paho-mqtt python3-psycopg2"
    fi

    [ -w "$LOG_DIR" ] && doc_line ok "log dir writable" "$LOG_DIR" \
                      || doc_line fail "log dir writable" "sudo chown -R \$USER $LOG_DIR"

    # تنظیمات خوانده شده از config (دقیقاً همان چیزی که موتور استفاده می‌کند)
    host="$(python3 -c "import json;d=json.load(open('$cfg'));print(d.get('db_host',''))" 2>/dev/null)"
    port="$(python3 -c "import json;d=json.load(open('$cfg'));print(d.get('db_port') or d.get('port') or 5432)" 2>/dev/null)"
    db="$(python3 -c "import json;d=json.load(open('$cfg'));print(d.get('db_name',''))" 2>/dev/null)"
    user="$(python3 -c "import json;d=json.load(open('$cfg'));print(d.get('db_user',''))" 2>/dev/null)"
    pass="$(python3 -c "import json;d=json.load(open('$cfg'));print(d.get('db_pass',''))" 2>/dev/null)"
    mqtt="$(python3 -c "import json;d=json.load(open('$cfg'));print(d.get('mqtt_broker','127.0.0.1'))" 2>/dev/null)"
    mport="$(python3 -c "import json;d=json.load(open('$cfg'));print(d.get('mqtt_port',1883))" 2>/dev/null)"

    port_open "$mqtt" "$mport" && doc_line ok "mqtt $mqtt:$mport" \
              || doc_line fail "mqtt $mqtt:$mport" "EMQX port closed"

    local probe
    probe="$(db_probe "$host" "${port:-5432}" "$db" "$user" "$pass")"
    case "$probe" in
        SCHEMA_OK*)    doc_line ok "database $host:$port" "$probe" ;;
        SCHEMA_EMPTY*) doc_line fail "database $host:$port" "$probe (tables missing)" ;;
        *)             doc_line fail "database $host:$port" "$probe" ;;
    esac

    # اگر دیتابیسِ config مرده، بقیه‌ی آدرس های ممکن را امتحان کن
    if [ "$probe" != "SCHEMA_OK" ]; then
        local cand cprobe fixed=""
        for cand in 127.0.0.1 192.168.0.30 192.168.0.50 2.186.118.56 localhost; do
            [ "$cand" = "$host" ] && continue
            port_open "$cand" "${port:-5432}" || { doc_line fail "db candidate $cand:${port:-5432}" "port closed"; continue; }
            cprobe="$(db_probe "$cand" "${port:-5432}" "$db" "$user" "$pass")"
            if [ "$cprobe" = "SCHEMA_OK" ]; then
                doc_line ok "db candidate $cand:${port:-5432}" "FOUND schema - fixing config"
                fixed="$cand"
                break
            fi
            doc_line fail "db candidate $cand:${port:-5432}" "$cprobe"
        done
        if [ -n "$fixed" ]; then
            "$PYTHON" - "$fixed" "$CONFIG_DIR/config_sensor.json" "$CONFIG_DIR/config_gps.json" <<'PYEOF' 2>/dev/null
import json, sys, os
host, files = sys.argv[1], sys.argv[2:]
for f in files:
    if not os.path.exists(f):
        continue
    d = json.load(open(f))
    d["db_host"] = host
    json.dump(d, open(f, "w"), ensure_ascii=False, indent=4)
PYEOF
            doc_line ok "AUTO-FIX db_host" "config set to $fixed"
        else
            doc_line fail "database" "no working db found - set db_host in the settings panel"
        fi
    fi

    printf '=== done: open ./open_log_viewer.sh and look at SYSTEM / CONTROLS ===\n'
    log "doctor finished - see SYSTEM / CONTROLS panel in ./open_log_viewer.sh"
    return 0
}

# ---------------------------------------------------------------- views
show_status() {
    printf 'disabled flag : %s\n' "$(is_disabled && echo yes || echo no)"
    printf 'sensor        : %s\n' "$(pid_alive "$(read_pid sensor)" && echo "RUNNING pid=$(read_pid sensor)" || echo STOPPED)"
    printf 'gps           : %s\n' "$(pid_alive "$(read_pid gps)"    && echo "RUNNING pid=$(read_pid gps)"    || echo STOPPED)"
    printf 'sensor hold   : %s\n' "$([ -f "$(hold_flag sensor)" ] && echo yes || echo no)"
    printf 'gps hold      : %s\n' "$([ -f "$(hold_flag gps)" ]    && echo yes || echo no)"
    printf 'backend src   : %s\n' "$BACKEND_SRC"
    printf 'config dir    : %s\n' "$CONFIG_DIR"
    printf 'log dir       : %s\n' "$LOG_DIR"
    printf 'service       : %s\n' "$(systemctl is-enabled "$SERVICE_NAME" 2>/dev/null || echo not-installed)"
}

show_logs() {
    tail -n 25 "$WATCH_LOG" 2>/dev/null
}

show_help() {
    sed -n '2,21p' "${BASH_SOURCE[0]}" | sed 's/^#//'
}

# ---------------------------------------------------------------- main
cmd="${1:-help}"
target="${2:-all}"

case "$cmd" in
    start)   do_action start   "$target" ;;
    stop)    do_action stop    "$target" ;;
    restart) do_action restart "$target" ;;
    enable)  enable_system ;;
    disable) disable_system ;;
    install) install_service ;;
    uninstall) uninstall_service ;;
    watch)   watch_loop ;;
    doctor|diag|check) doctor ;;
    status)  show_status ;;
    logs)    show_logs ;;
    help|-h|--help) show_help ;;
    *) echo "unknown command: $cmd (try ./engine_manager.sh help)"; exit 1 ;;
esac
