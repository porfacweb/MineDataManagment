import tkinter as tk
from tkinter import scrolledtext
import socket
import threading
import subprocess
import time
import sys
import os
import json


BASE_DIR = os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, 'frozen', False) else os.path.dirname(os.path.abspath(__file__))
REQ_DIR = os.path.join(BASE_DIR, 'logs', 'request')
LOG_DIR = os.path.join(BASE_DIR, 'logs')
STATUS_FILE = os.path.join(LOG_DIR, 'status.txt')
OFF_FLAG = os.path.join(LOG_DIR, 'disabled.flag')
SCRIPT = os.path.join(BASE_DIR, 'engine_manager.ps1')
# NEW: پوشه‌ی فایل‌های تنظیمات. در ویندوز همین پوشه‌ی auto است؛
#      در لینوکس از بیرون روی پوشه‌ی auto همان پروژه مقداردهی می‌شود.
CONFIG_DIR = BASE_DIR


def is_disabled():
    return os.path.exists(OFF_FLAG)


def run_admin(action):
    CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
             "-Command",
             f"Start-Process -FilePath powershell.exe -Verb RunAs -WindowStyle Hidden -ArgumentList \"-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `\"{SCRIPT}`\" {action}\""],
            creationflags=CREATE_NO_WINDOW,
            shell=False)
    except Exception:
        pass


def read_pid_file(name):
    try:
        with open(os.path.join(LOG_DIR, f"{name}.pid")) as f:
            return int(f.read().strip())
    except Exception:
        return 0


def read_status_file(max_age=45):
    try:
        if (time.time() - os.path.getmtime(STATUS_FILE)) > max_age:
            return {}
    except Exception:
        return {}
    states = {}
    try:
        with open(STATUS_FILE) as f:
            text = f.read()
    except Exception:
        return {}
    for line in text.splitlines():
        name, _, value = line.partition("=")
        name = name.strip()
        if name not in ("sensor", "gps"):
            continue
        pid = value.split("pid=")[-1].strip() if "pid=" in value else ""
        if "RUNNING" in value:
            states[name] = ("RUNNING", pid)
        elif "STOPPED" in value:
            states[name] = ("STOPPED", "")
        else:
            states[name] = ("DOWN", "")
    return states


def engine_states(last_seen):
    states = {}
    reported = read_status_file()
    for name in ("sensor", "gps"):
        if (time.time() - last_seen.get(name, 0)) < 30:
            states[name] = ("RUNNING", reported.get(name, ("", ""))[1])
        elif name in reported:
            states[name] = reported[name]
        else:
            states[name] = ("STOPPED", "")
    return states


def load_config():
    # اگر نام فایل کانفیگ از طریق GUI ارسال شده باشد (مثلاً config_sensor.json)
    if len(sys.argv) > 1:
        config_path = sys.argv[1]
    else:
        base = os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, 'frozen', False) else os.path.dirname(os.path.abspath(__file__))
        config_path = os.path.join(base, 'config.json')
        if not os.path.exists(config_path):
            config_path = os.path.join(base, 'config_sensor.json')

    try:
        with open(config_path, 'r') as f:
            return json.load(f)
    except Exception as e:
        print(f"Error loading config ({config_path}): {e}")
        return {}


# بارگذاری تنظیمات در ابتدای برنامه
config = load_config()

PORTS = [int(p) for p in str(config.get('socket_ports', config.get('socket_port', 9999))).split(',') if p.strip()]

# NEW: نگاشت پورت → نام دستگاه؛ پیام‌های قرمز topic=error علاوه بر تب SYSTEM
# در تبِ جریان داده‌ی همان دستگاه (sensor/gps) هم با رنگ قرمز نمایش داده می‌شوند
# تا کاربری که تب داده را باز نگه داشته قطعی کانتینر را ببیند.
PORT_DEVICE = {}
for _dev in ("sensor", "gps"):
    try:
        with open(os.path.join(CONFIG_DIR, f"config_{_dev}.json")) as _f:
            PORT_DEVICE[int(json.load(_f).get("socket_port", ""))] = _dev
    except Exception:
        pass

# --- نیازمندی‌های موتور (paho-mqtt و psycopg2) ---------------------------------
# روی ویندوز این ماژول‌ها داخل Log_Viewer.exe / backend4.exe فریز شده‌اند،
# ولی روی لینوکس موتور با پایتون اجرا می‌شود و این دو پکیج باید نصب باشند.
ENGINE_REQUIREMENTS = [
    ("paho-mqtt",      "paho.mqtt.client", "paho-mqtt>=1.6"),
    ("psycopg2-binary", "psycopg2",         "psycopg2-binary>=2.9"),
]
PY_REQ = sys.executable if not getattr(sys, 'frozen', False) else None


def req_mod_ok(py, import_name):
    try:
        r = subprocess.run([py, "-c", "import " + import_name],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
        return r.returncode == 0
    except Exception:
        return False


def req_install(py, pip_name, win):
    base = [py, "-m", "pip", "install", "--disable-pip-version-check", "--no-input"]
    if not win:
        base += ["--user", "--break-system-packages"]  # PEP 668 روی دبیان/اوبونتو
    base.append(pip_name)
    try:
        r = subprocess.run(base, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=300)
        return r.returncode == 0
    except Exception:
        return False


def requirements_report():
    """بررسی و نصب خودکار پکیج‌ها؛ نتیجه را به‌صورت چند خط برمی‌گرداند."""
    lines = []
    win = os.name == "nt"
    if getattr(sys, 'frozen', False):
        # exe ویندوز خودش پکیج‌ها را دارد (فرست نشده‌اند)
        for name, _imp, _pip in ENGINE_REQUIREMENTS:
            lines.append(f"✔ {name}: ok (bundled in the exe)")
        return lines
    for name, imp, pip in ENGINE_REQUIREMENTS:
        if req_mod_ok(PY_REQ, imp):
            lines.append(f"✔ {name}: already installed")
            continue
        lines.append(f"• {name}: not found - installing ...")
        if req_install(PY_REQ, pip, win):
            if req_mod_ok(PY_REQ, imp):
                lines.append(f"✔ {name}: installed now")
            else:
                lines.append(f"✘ {name}: pip says installed but import still fails")
        else:
            hint = "sudo apt install -y python3-paho-mqtt python3-psycopg2" if not win else \
                   "run: <your python> -m pip install " + pip
            lines.append(f"✘ {name}: install failed - run manually: {hint}")
    if not win:
        lines.append("hint: after installing, press RESTART in the main window")
    return lines

# NEW: نشانگر "در حال تغییر" برای دکمه‌های START/STOP/RESTART.
#      چون تعویض برچسب وضعیت چند ثانیه طول می‌کشد، تا آن لحظه نقطه‌های متحرک نشان داده می‌شود.
BUSY_WORDS = {"start": "starting", "stop": "stopping", "restart": "restarting"}
BUSY_EXPECTED = {"start": "RUNNING", "stop": "STOPPED", "restart": "RUNNING"}
BUSY_TIMEOUT = 25


class Tooltip:
    """نمایش راهنمای شناور (tooltip) هنگام قرار گرفتن موس روی دکمه‌های آیکونی."""

    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.tip = None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _show(self, _event=None):
        if self.tip or not self.text:
            return
        x = self.widget.winfo_rootx() + self.widget.winfo_width() // 2
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self.tip = tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x}+{y}")
        tk.Label(tw, text=self.text, bg="#1c2833", fg="white",
                 font=("Arial", 9), padx=6, pady=3, relief="solid", bd=1).pack()

    def _hide(self, _event=None):
        if self.tip:
            try:
                self.tip.destroy()
            except Exception:
                pass
            self.tip = None


class LogViewerApp:
    def __init__(self, root):
        self.last_seen = {}
        self.root = root
        self.root.title(f"IoT Live Log Monitor - UDP {', '.join(str(p) for p in PORTS)}")
        self.root.geometry("820x640")

        # OLD: bar مستقیم روی root بود و قبل از پنل‌های لاگ جا می‌گرفت،
        #      برای همین پنل تنظیمات که بعدا ساخته می‌شد هیچ فضایی باقی نمی‌ماند
        #      (پنل‌های لاگ expand=True هستند و کل فضا را می‌گیرند).
        # NEW: یک قاب بالایی که قبل از پنل‌های لاگ pack می‌شود و شامل کنترل
        #      موتورها، دکمه‌های آیکونی گوشه‌ی بالا، نوار جداگانه‌ی سرویس سیستم،
        #      و پنل تاشوی تنظیمات است.
        self.top = tk.Frame(self.root)
        self.top.pack(side="top", fill="x")

        bar = tk.Frame(self.top)
        bar.pack(fill="x", padx=10, pady=(8, 4))

        # بخش چپ: کنترل روزمره‌ی هر موتور (SENSOR / GPS)
        engines_frame = tk.Frame(bar)
        engines_frame.pack(side="left", fill="x", expand=True)
        self.state_labels = {}

        for row, name in enumerate(("sensor", "gps")):
            line = tk.Frame(engines_frame)
            line.pack(fill="x", pady=2)
            tk.Label(line, text=name.upper(), font=("Arial", 10, "bold"), width=8, anchor="w").pack(side="left")
            tk.Button(line, text="START", command=lambda n=name: self.send("start", n),
                      bg="#1e8449", fg="white", width=9, font=("Arial", 9, "bold"),
                      cursor="hand2").pack(side="left", padx=(0, 4))
            tk.Button(line, text="STOP", command=lambda n=name: self.send("stop", n),
                      bg="#922b21", fg="white", width=9, font=("Arial", 9, "bold"),
                      cursor="hand2").pack(side="left", padx=(0, 4))
            # NEW: RESTART = kill the process then start it again (OLD: no such button)
            tk.Button(line, text="RESTART", command=lambda n=name: self.send("restart", n),
                      bg="#7d6608", fg="white", width=9, font=("Arial", 9, "bold"),
                      cursor="hand2").pack(side="left", padx=(0, 12))
            lbl = tk.Label(line, text="checking...", font=("Consolas", 10, "bold"), fg="#7f8c8d")
            lbl.pack(side="left")
            self.state_labels[name] = lbl
        # NEW: وضعیت «در حال تغییر» هر موتور تا وقتی برچسب واقعی به‌روز شود
        self.busy = {}
        self.busy_since = {}

        # بخش گوشه‌ی بالا-راست: آیکون‌های سریع (Restart All / Clear / Settings)
        quick_frame = tk.Frame(bar)
        quick_frame.pack(side="right", anchor="n", padx=(8, 0), pady=2)

        restart_all_btn = tk.Button(
            quick_frame, text="↻", command=lambda: self.send("restart"),
            bg="#7d6608", fg="white", width=3, font=("Arial", 13, "bold"),
            relief="flat", bd=1, cursor="hand2"
        )
        restart_all_btn.pack(side="left", padx=(0, 6))
        Tooltip(restart_all_btn, "Restart All Engines (Sensor + GPS)")

        clear_btn = tk.Button(
            quick_frame, text="⌫", command=self.clear_logs,
            bg="#566573", fg="white", width=3, font=("Arial", 13, "bold"),
            relief="flat", bd=1, cursor="hand2"
        )
        clear_btn.pack(side="left", padx=(0, 6))
        Tooltip(clear_btn, "Clear All Logs")

        self.settings_btn = tk.Button(
            quick_frame, text="⚙", command=self.toggle_settings,
            bg="#1b4f72", fg="white", width=3, font=("Arial", 13, "bold"),
            relief="flat", bd=1, cursor="hand2"
        )
        self.settings_btn.pack(side="left")
        Tooltip(self.settings_btn, "Settings")

        # بخش جداگانه‌ی سرویس/مدیریت سیستم (INSTALL SERVICE / DISABLE ALL / STATUS)
        sys_bar = tk.LabelFrame(self.top, text="SYSTEM / SERVICE",
                                font=("Arial", 8, "bold"), fg="#5d6d7e",
                                padx=8, pady=5)
        sys_bar.pack(fill="x", padx=10, pady=(2, 4))

        install_btn = tk.Button(
            sys_bar, text="INSTALL SERVICE", command=self.activate,
            bg="#1b4f72", fg="white", width=16, font=("Arial", 9, "bold"),
            cursor="hand2"
        )
        install_btn.pack(side="left", padx=(0, 8))
        Tooltip(install_btn, "Install / repair background service (at boot)")

        self.master_btn = tk.Button(
            sys_bar, text="DISABLE ALL", command=self.toggle_master,
            bg="#922b21", fg="white", width=13, font=("Arial", 9, "bold"),
            cursor="hand2"
        )
        self.master_btn.pack(side="left")
        Tooltip(self.master_btn, "Disable all engines & remove boot schedule, or re-enable")

        status_btn = tk.Button(
            sys_bar, text="STATUS", command=self.refresh_status,
            bg="#1f618d", fg="white", width=9, font=("Arial", 9, "bold"),
            cursor="hand2"
        )
        status_btn.pack(side="right")
        Tooltip(status_btn, "Refresh engine status from status.txt")

        self.tabs = {}
        self.create_log_panel("sensor", "SENSOR DATA STREAM")
        self.create_log_panel("gps", "GPC DATA FRAME")
        self.create_log_panel("error", "SYSTEM / CONTROLS")

        self.last_status = ""
        self.last_seen = {}
        self.repair_sent = False
        self.start_socket_listener()
        self.update_master_button()
        if is_disabled():
            self.append_to_ui("error", "system is DISABLED (schedule removed) - click ENABLE ALL to turn back on")
        # OLD: self.root.after(1000, lambda: self.send("start"))
        #      باز شدن Viewer خودش یک "start all" می‌فرستاد و holdِ STOP را برمی‌داشت،
        #      برای همین چند ثانیه بعد از STOP دوباره START می‌شد.
        # NEW: هیچ درخواستی در لحظه‌ی باز شدن فرستاده نمی‌شود.
        #      watcher خودش موتورها را روشن نگه می‌دارد و STOP پایدار می‌ماند.
        self.root.after(1500, self.update_state_labels)
        self.root.after(2500, self.refresh_status)
        self.root.after(20000, self.health_check)
        # NEW: پنل تنظیمات دقیقا مثل gui/main.py (همان فیلدها، همان ظاهر، همان فایل ذخیره)
        #      کنار دکمه‌های START/STOP قرار می‌گیرد و با دکمه‌ی فلش‌دار باز می‌شود.
        #      دکمه‌های Test و Send مثل gui ندارد.
        self.settings_frame = tk.Frame(self.top)
        self.settings_panel = SettingsPanel(self.settings_frame, self)

    def toggle_settings(self):
        if self.settings_frame.winfo_manager():
            self.settings_frame.pack_forget()
            self.settings_btn.config(bg="#1b4f72", relief="flat")
        else:
            self.settings_frame.pack(side="top", fill="x", padx=10, pady=(6, 0))
            self.settings_btn.config(bg="#2e86c1", relief="sunken")

    def toggle_master(self):
        if is_disabled():
            self.append_to_ui("error", "enabling everything (approve the admin prompt)")
            run_admin("enable")
        else:
            self.append_to_ui("error", "disabling everything (approve the admin prompt)")
            run_admin("disable")
        self.root.after(6000, self.update_master_button)

    def update_master_button(self):
        self.root.after(3000, self.update_master_button)
        if is_disabled():
            self.master_btn.config(text="ENABLE ALL", bg="#1e8449")
        else:
            self.master_btn.config(text="DISABLE ALL", bg="#922b21")

    def health_check(self):
        self.root.after(25000, self.health_check)
        if self.repair_sent:
            return
        try:
            path = os.path.join(LOG_DIR, "watch.log")
            size = os.path.getsize(path)
            with open(path, "rb") as f:
                f.seek(max(0, size - 2500))
                tail = f.read().decode("utf-8", "ignore")
            kills = tail.count("orphan engine killed")
            if kills >= 3 and (time.time() - os.path.getmtime(path)) < 120:
                self.repair_sent = True
                self.append_to_ui("error", "watcher is restarting engines in a loop - requesting admin repair")
                self.activate()
        except Exception:
            pass

    def update_state_labels(self):
        states = engine_states(self.last_seen)
        for name, lbl in self.state_labels.items():
            state, pid = states.get(name, ("DOWN", ""))
            action = self.busy.get(name)
            if action:
                # NEW: تا رسیدن وضعیت واقعی به حالت مورد انتظار، برچسب در حالت
                #      «starting... / stopping...» می‌ماند تا کاربر بفهمد کاری در جریان است.
                if state == BUSY_EXPECTED.get(action) or \
                        (time.time() - self.busy_since.get(name, 0)) > BUSY_TIMEOUT:
                    self.busy.pop(name, None)
                    self.busy_since.pop(name, None)
                else:
                    continue
            if state == "RUNNING":
                lbl.config(text=f"RUNNING{f' (pid {pid})' if pid else ''}", fg="#1e8449")
            elif state == "STOPPED":
                lbl.config(text="STOPPED", fg="#922b21")
            else:
                lbl.config(text="DOWN", fg="#b9770e")
        self.root.after(2000, self.update_state_labels)

    def mark_busy(self, action, device=""):
        """بعد از کلیک روی START/STOP/RESTART، نقطه‌های متحرک را نشان می‌دهد."""
        names = ("sensor", "gps") if device in ("", "all") else (device,)
        for name in names:
            if name in self.state_labels:
                self.busy[name] = action
                self.busy_since[name] = time.time()
        self.paint_busy()
        self.root.after(200, self.paint_busy)

    def paint_busy(self):
        if not self.busy:
            return
        dots = "." * (1 + int(time.time() * 3) % 3)
        for name, action in list(self.busy.items()):
            lbl = self.state_labels.get(name)
            if lbl:
                lbl.config(text=f"{BUSY_WORDS.get(action, action)}{dots}", fg="#b9770e")
        self.root.after(200, self.paint_busy)

    def activate(self):
        self.append_to_ui("error", "asking for Administrator rights to install service ...")
        run_admin("install")
        self.root.after(15000, lambda: self.append_to_ui("error", "service installed? check the labels above"))

    def clear_logs(self):
        for area in self.tabs.values():
            area.delete("1.0", tk.END)

    def send(self, action, device=""):
        label = f"{action} {device or 'both'}".strip()

        def task():
            try:
                os.makedirs(REQ_DIR, exist_ok=True)
                stamp = f"{time.strftime('%H%M%S')}_{int(time.time() * 1000) % 10000}"
                path = os.path.join(REQ_DIR, f"{action}_{device or 'all'}_{stamp}.req")
                with open(path, "w") as f:
                    f.write(f"{action} {device}".strip())
                self.append_to_ui("error", f"[{time.strftime('%H:%M:%S')}] {label} -> sent to watcher")
            except Exception as e:
                self.append_to_ui("error", f"[{time.strftime('%H:%M:%S')}] {label} -> failed: {e}")

        threading.Thread(target=task, daemon=True).start()
        # NEW: همان لحظه کلیک، نشانگر «در حال تغییر» را نشان می‌دهد
        self.mark_busy(action, device)
        self.root.after(2500, self.refresh_status)

    def refresh_status(self):
        try:
            with open(STATUS_FILE, "r") as f:
                text = f.read().strip()
        except Exception:
            text = "watcher not reporting yet"

        if text != self.last_status:
            self.last_status = text
            for line in text.splitlines():
                self.append_to_ui("error", f"[{time.strftime('%H:%M:%S')}] {line}")
        self.root.after(4000, self.refresh_status)

    def create_log_panel(self, topic_key, title):
        """ایجاد یک پنل با اسکرول برای هر تاپیک"""
        frame = tk.LabelFrame(self.root, text=title, font=("Arial", 10, "bold"), fg="blue")
        frame.pack(fill="both", expand=True, padx=10, pady=5)

        text_area = scrolledtext.ScrolledText(frame, bg="black", fg="lime", font=("Consolas", 9))
        text_area.pack(fill="both", expand=True)
        text_area.tag_configure("red", foreground="#ff5555")
        self.tabs[topic_key] = text_area

    def start_socket_listener(self):
        for port in PORTS:
            threading.Thread(target=self.listen_for_logs, args=(port,), daemon=True).start()

    def listen_for_logs(self, port):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

        try:
            sock.bind(("127.0.0.1", port))
        except OSError as e:
            print(f"Cannot bind UDP {port}: {e}")
            return

        while True:
            try:
                data, addr = sock.recvfrom(4096)
                message = data.decode('utf-8')
                self.last_seen[message.split("|", 1)[0].strip()] = time.time()

                if "|" in message:
                    topic, content = message.split("|", 1)
                    if topic in self.tabs:
                        self.append_to_ui(topic, f"[{port}] {content}")
                        if topic == "error":
                            self._mirror_error(port, f"[{port}] {content}")
                    else:
                        line = f"[{port}][{topic}] {content}"
                        self.append_to_ui("error", line)
                        self._mirror_error(port, line)
                else:
                    line = f"[{port}] {message}"
                    self.append_to_ui("error", line)
                    self._mirror_error(port, line)
            except Exception as e:
                print(f"Listener Error: {e}")

    def _mirror_error(self, port, line):
        """NEW: پیام قرمز را در تب جریان داده‌ی همان پورت هم قرمز نشان بده
        تا کاربری که تب sensor/gps را باز دارد قطعی کانتینر را ببیند."""
        dev = PORT_DEVICE.get(port)
        if dev:
            self.append_to_ui(dev, line, red=True)

    def append_to_ui(self, topic, content, red=False):
        """به‌روزرسانی رابط گرافیکی در ترد اصلی"""

        def task():
            area = self.tabs.get(topic)
            if area:
                area.insert(tk.END, content + "\n", "red" if (red or topic == "error") else None)
                area.see(tk.END)  # اسکرول خودکار به پایین

        self.root.after(0, task)


# --- NEW: پنل تنظیمات -------------------------------------------------------
# همان فیلدها و همان رفتار ذخیره‌سازی gui/main.py:
#   نام کلیدها دقیقا یکی است و در config_{device}.json نوشته می‌شود.
SETTINGS_FIELDS = [
    ("mqtt_broker", "MQTT Broker", False),
    ("mqtt_port", "MQTT Port", False),
    ("mqtt_type", "MQTT Type", False),
    ("db_host", "Database IP", False),
    ("db_name", "Database Name", False),
    ("db_user", "Database User", False),
    ("db_pass", "Database Password", True),
    ("socket_port", "Socket Port", False),
]


class SettingsPanel:
    """پنل تنظیمات تاشو. ظاهر و فیلدها دقیقا مثل gui/main.py."""

    def __init__(self, parent, app):
        self.app = app
        self.parent = parent
        self.device_type = tk.StringVar(value="sensor")
        self.vars = {key: tk.StringVar() for key, _label, _secret in SETTINGS_FIELDS}

        # OLD: gui/main.py از یک قاب جدا با گرید کامل استفاده می‌کرد.
        # NEW: همان چیدمان، فقط داخل قاب جمع‌شونده‌ی همین پنجره.
        tk.Label(parent, text="Select Device Mode:",
                 font=('Arial', 10, 'bold')).grid(row=0, column=0, columnspan=2,
                                                  pady=(10, 0))
        radio_frame = tk.Frame(parent)
        radio_frame.grid(row=1, column=0, columnspan=2, pady=5)
        tk.Radiobutton(radio_frame, text="Sensor", variable=self.device_type,
                       value="sensor", command=self.load_existing_config).pack(side=tk.LEFT, padx=10)
        tk.Radiobutton(radio_frame, text="GPS", variable=self.device_type,
                       value="gps", command=self.load_existing_config).pack(side=tk.LEFT, padx=10)

        start_row = 3
        for i, (key, _label, _secret) in enumerate(SETTINGS_FIELDS):
            tk.Label(parent, text=key.replace("_", " ").title() + ":").grid(
                row=start_row + i, column=0, padx=10, pady=5, sticky="w")
            tk.Entry(parent, textvariable=self.vars[key]).grid(
                row=start_row + i, column=1, padx=10, pady=5)

        # دکمه‌ی Save دقیقا مثل gui (سبز، عرض 10، ارتفاع 2)
        current_row = start_row + len(SETTINGS_FIELDS)
        tk.Button(parent, text="Save", command=self.save, bg="green", fg="white",
                  height=2, width=10).grid(row=current_row, column=2,
                                           columnspan=5, pady=10)
        # NEW: دو دکمه‌ی کمکی که در gui نبود
        tk.Button(parent, text="Reload", command=self.load_existing_config,
                  width=10).grid(row=current_row, column=1, pady=10)
        tk.Button(parent, text="Save + Restart", command=self.save_and_restart,
                  bg="#7d6608", fg="white", width=14).grid(
            row=current_row + 1, column=2, columnspan=5, pady=6)

        self.hint = tk.Label(parent, text="", fg="#7f8c8d", anchor="w")
        self.hint.grid(row=current_row + 2, column=0, columnspan=7,
                       sticky="w", padx=10, pady=(0, 8))

        # NEW: بررسی/نصب نیازمندی‌های موتور (فقط روی لینوکس لازم است؛
        #      exe ویندوز پکیج‌ها را داخل خودش دارد)
        req_row = current_row + 3
        self.req_btn = tk.Button(parent, text="Check / Install Requirements",
                                 command=self.install_requirements,
                                 bg="#1f618d", fg="white", width=22)
        self.req_btn.grid(row=req_row, column=0, columnspan=3,
                          sticky="w", padx=10, pady=(6, 0))
        self.req_label = tk.Label(parent, text="", fg="#1e8449", anchor="w",
                                  justify="left", font=("Consolas", 9))
        self.req_label.grid(row=req_row, column=3, columnspan=4,
                            sticky="w", padx=10, pady=(6, 0))
        self.load_existing_config()

    def install_requirements(self):
        self.req_btn.config(state=tk.DISABLED)
        self.req_label.config(text="checking engine packages ...")

        def work():
            lines = requirements_report()
            self.app.root.after(0, lambda: (
                self.req_label.config(text="\n".join(lines)),
                self.req_btn.config(state=tk.NORMAL)))

        threading.Thread(target=work, daemon=True).start()

    def get_base_path(self):
        return CONFIG_DIR

    def load_existing_config(self):
        device = self.device_type.get()
        config_path = os.path.join(self.get_base_path(), f"config_{device}.json")
        try:
            with open(config_path, 'r') as f:
                data = json.load(f)
        except Exception as e:
            self.hint.config(text=f"Cannot read {config_path}: {e}")
            return
        for key, _label, _secret in SETTINGS_FIELDS:
            self.vars[key].set(str(data.get(key, "")))
        self.hint.config(text=f"loaded: {config_path}")

    def _write(self):
        from tkinter import messagebox

        device = self.device_type.get()
        config_path = os.path.join(self.get_base_path(), f"config_{device}.json")
        data = {}
        if os.path.exists(config_path):
            try:
                with open(config_path, 'r') as f:
                    data = json.load(f)
            except Exception:
                data = {}
        for key, _label, _secret in SETTINGS_FIELDS:
            data[key] = self.vars[key].get()
        try:
            with open(config_path, 'w') as f:
                json.dump(data, f, indent=4)
        except Exception as e:
            messagebox.showerror("Config Error", f"Cannot write config: {e}")
            return None
        self.hint.config(text=f"saved: {config_path}")
        return config_path

    def save(self):
        from tkinter import messagebox
        if self._write():
            messagebox.showinfo("Save Operation", "Operation is success")

    def save_and_restart(self):
        from tkinter import messagebox
        device = self.device_type.get()
        if self._write():
            messagebox.showinfo("Save Operation", f"saved, restarting {device}")
            self.app.send("restart", device)


if __name__ == "__main__":
    import msvcrt
    import tempfile

    _lock = open(os.path.join(tempfile.gettempdir(), "MineLogViewer.lock"), "a+b")
    try:
        msvcrt.locking(_lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, "Log Viewer is already open.", "Mine Log Viewer", 0x40)
        except Exception:
            pass
        sys.exit(0)

    root = tk.Tk()
    app = LogViewerApp(root)
    root.mainloop()
