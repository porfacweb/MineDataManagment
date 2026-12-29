MineDataManagment - Linux folder (standalone)
=============================================

این پوشه از این به بعد مستقل است: کافی است فقط همین پوشه‌ی Linux را به
لینوکس منتقل کنید. دیگر به ../Windows نیاز ندارد، چون نسخه‌های همراه
داخل همین پوشه هستند:

    log_viewer_ui.py         نسخه‌ی کپی‌شده از Windows/log_viewer_ui.py  (رابط گرافیکی)
    log_viewer_launcher.py   لانچر لینوکس (همین کد مشترک را با تنظیمات لینوکس اجرا می‌کند)
    data_ingestor.py         نسخه‌ی کپی‌شده از Windows/data_ingestor.py  (موتور سنسور/GPS)
    config_sensor.json       تنظیمات سنسور (بروکر MQTT، دیتابیس، پورت سوکت)
    config_gps.json          تنظیمات GPS
    engine_manager.sh        واتچر/کنترل موتورها (start/stop/status/doctor/install)
    open_log_viewer.sh       میان‌بر باز کردن پنجره‌ی لاگ
    logs/                    لاگ‌ها و فایل‌های request (خودکار ساخته می‌شود)

اگر کل پروژه (پوشه‌ی والد) هم روی لینوکس موجود باشد، فایل‌های مشترک از
../Windows خوانده می‌شوند؛ در غیر این صورت از همین پوشه.

نکته‌ی نام‌گذاری: فایل‌های رابط گرافیکی مشترک (log_viewer_ui.py) و لانچر
لینوکس (log_viewer_launcher.py) نام‌های متفاوت دارند تا روی ویندوز (که به
بزرگی/کوچکی حروف حساس نیست) تداخلی پیش نیاید.


نصب روی لینوکس
--------------
بسته‌های سیستمی (یک بار):

    sudo apt install -y python3 python3-tk libpq-dev mosquitto postgresql
    python3 -m pip install -r requirements-linux.txt

اجرا:

    cd ~/Linux
    chmod +x ./open_log_viewer.sh ./engine_manager.sh        # اگر بیت اجرا در انتقال از ویندوز از بین رفت
    ./open_log_viewer.sh

نکته‌ی مهم: ویور را با sudo اجرا نکنید. فایل‌های logs/ و config_*.json
مالکشان root می‌شود و اجرای بعدی با کاربر عادی خطای دسترسی می‌دهد.
دکمه‌های DISABLE ALL / ENABLE ALL خودشان رمز را می‌پرسند (sudo/pkexec).

اگر قبلاً با sudo اجرا کرده‌اید، یک بار مالکیت را برگردانید:

    sudo chown -R "$USER":"$USER" ~/Linux


به‌روزرسانی نسخه‌های همراه (روی ویندوز)
---------------------------------------
بعد از تغییر در Windows/log_viewer_ui.py یا Windows/data_ingestor.py:

    sync_from_windows.cmd

سپس پوشه‌ی Linux را دوباره به لینوکس کپی کنید. این اسکریپت config_*.json
را بازنویسی نمی‌کند تا تنظیمات دیتابیس/بروکر که روی لینوکس وارد کرده‌اید
از بین نرود.


باز شدن خودکار پنجره هنگام ورود به دسکتاپ:

    ./open_log_viewer.sh autostart          # روشن (فایل autostart با مسیر واقعی همین پوشه ساخته می‌شود)
    ./open_log_viewer.sh no-autostart       # خاموش
    ./open_log_viewer.sh autostart-status   # وضعیت


تنظیمات
-------
دکمه‌ی SETTINGS داخل ویور همان تنظیماتی را ذخیره می‌کند که engine_manager.sh
می‌خواند (همان پوشه‌ای که config_*.json در آن است). بعد از Save، دکمه‌ی
Save + Restart موتور همان دستگاه را دوباره بالا می‌آورد.

بررسی سلامت کل سیستم:

    ./engine_manager.sh doctor
