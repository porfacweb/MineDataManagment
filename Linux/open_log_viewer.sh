#!/usr/bin/env bash
# دستور کوتاه برای باز کردن پنجره لاگ
# استفاده:  ./open_log_viewer.sh
#
# کنترل مخفی خودکار باز شدن هنگام ورود به دسکتاپ:
#   ./open_log_viewer.sh autostart          روشن  -> از دفعه بعد، با ورود به دسکتاپ خودش باز می‌شود
#   ./open_log_viewer.sh no-autostart       خاموش -> فقط با ./open_log_viewer.sh باز می‌شود (پیش‌فرض)
#   ./open_log_viewer.sh autostart-status   وضعیت فعلی
#
# این پوشه (Linux) مستقل است: فقط همین پوشه را به لینوکس منتقل کنید.

HERE="$(cd "$(dirname "$0")" && pwd)"
AUTOSTART_DIR="$HOME/.config/autostart"
DESKTOP_DST="$AUTOSTART_DIR/mine-logviewer.desktop"

case "${1:-}" in
    autostart|on|--autostart)
        mkdir -p "$AUTOSTART_DIR"
        # OLD: فایل آماده کپی می‌شد و مسیر Exec داخل آن ثابت بود
        #      (/home/c/MineDataManagment/Linux/open_log_viewer.sh) و روی هر مسیر دیگری کار نمی‌کرد.
        # NEW: مسیر واقعی همین پوشه در فایل نوشته می‌شود.
        cat > "$DESKTOP_DST" <<EOF
[Desktop Entry]
Type=Application
Name=Mine Log Viewer
Comment=Open the mine log viewer automatically at login
Exec="$HERE/open_log_viewer.sh"
Terminal=false
Hidden=false
X-GNOME-Autostart-enabled=true
EOF
        chmod +x "$DESKTOP_DST" 2>/dev/null
        echo "autostart ON - from next login the log window opens by itself"
        exit 0
        ;;
    no-autostart|off|--no-autostart)
        rm -f "$DESKTOP_DST"
        echo "autostart OFF - open the log window manually with ./open_log_viewer.sh"
        exit 0
        ;;
    autostart-status|status)
        if [ -f "$DESKTOP_DST" ]; then
            echo "log window autostart: ON"
        else
            echo "log window autostart: OFF"
        fi
        exit 0
        ;;
esac

# روی لینوکس ویور با python3 سیستمی اجرا می‌شود (نه با sudo)
# آرگومان‌ها عمداً منتقل نمی‌شوند: کلیدواژه‌های بالا همان‌جا مدیریت شدند و
# ویور اگر آرگومان بگیرد آن را مسیر فایل کانفیگ فرض می‌کند.
exec "${MINE_PYTHON:-python3}" "$HERE/log_viewer_launcher.py"
