# ==========================================================================
#  sync_from_windows.cmd  -  روی ویندوز اجرا کنید (نه روی لینوکس)
#
#  پوشه‌ی Linux به‌تنهایی و مستقل روی لینوکس کار می‌کند، ولی کدِ مشترک
#  (ویور و موتور) داخل همین پوشه کپی شده است. بعد از هر تغییری که در پروژه‌ی
#  ویندوز می‌دهید، این فایل را اجرا کنید تا نسخه‌های همراه به‌روز شوند:
#
#     Windows\log_viewer_ui.py   ->  Linux\log_viewer_ui.py
#     Windows\data_ingestor.py   ->  Linux\data_ingestor.py
#     Windows\config_*.json      ->  Linux\config_*.json      (فقط اگر نبود)
#
#  نکته: لانچر لینوکس نام متفاوتی دارد (Linux\log_viewer_launcher.py)
#  تا روی ویندوز با Linux\log_viewer_ui.py تداخل نداشته باشد.
#
#  فایل‌های config روی لینوکس دست‌نخورده می‌مانند (مقادیر دیتابیس/بروکر
#  را در خود لینوکس داخل پنل SETTINGS تنظیم می‌کنید).
# ==========================================================================
@echo off
setlocal
cd /d "%~dp0"
set "ROOT=.."

if not exist "%ROOT%\Windows\log_viewer_ui.py" (
    echo [sync] %ROOT%\Windows\log_viewer_ui.py not found.
    echo [sync] run this file from the project's Linux folder.
    exit /b 1
)

copy /Y "%ROOT%\Windows\log_viewer_ui.py" "log_viewer_ui.py" >nul
if errorlevel 1 (echo [sync] FAILED: log_viewer_ui.py) else (echo [sync] log_viewer_ui.py updated)

rem NOTE: shared UI is log_viewer_ui.py; Linux launcher is log_viewer_launcher.py (no case collision).

if exist "%ROOT%\Windows\data_ingestor.py" (
    copy /Y "%ROOT%\Windows\data_ingestor.py" "data_ingestor.py" >nul
    if errorlevel 1 (echo [sync] FAILED: data_ingestor.py) else (echo [sync] data_ingestor.py   updated)
)

if exist "config_sensor.json" (
    echo [sync] config_sensor.json kept as is
) else (
    if exist "%ROOT%\Windows\config_sensor.json" copy /Y "%ROOT%\Windows\config_sensor.json" "." >nul
    echo [sync] config_sensor.json copied
)

if exist "config_gps.json" (
    echo [sync] config_gps.json kept as is
) else (
    if exist "%ROOT%\Windows\config_gps.json" copy /Y "%ROOT%\Windows\config_gps.json" "." >nul
    echo [sync] config_gps.json copied
)

echo.
echo [sync] done. now copy the whole "Linux" folder to the linux machine, then run:
echo        chmod +x ./open_log_viewer.sh ./engine_manager.sh
echo        ./open_log_viewer.sh
endlocal
