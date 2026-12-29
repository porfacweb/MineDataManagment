#!/usr/bin/env python3
"""
Linux launcher for the log viewer.

The viewer code itself (Windows/log_viewer_ui.py) is shared between Windows and
Linux, so it is NOT rebuilt here. This file only loads it and redirects it to
the Linux folders:

  Windows/log_viewer_ui.py       -> shared UI (unchanged, still the Windows file)
  Linux/log_viewer_ui.py      -> the same file, kept inside Linux for standalone use
  Linux/log_viewer_launcher.py         -> this Linux-only launcher
  Linux/logs/                 -> log folder used on Linux

The folder is portable again. The viewer is looked up in this order:
  1. ../Windows/log_viewer_ui.py (full project is present -> newest shared file)
  2. ./log_viewer_ui.py       (only the Linux folder was copied to the machine)

The settings folder is chosen with the same rule, so the values the SETTINGS
panel writes are exactly the ones engine_manager.sh reads:

  1. ../Windows               if config_sensor.json / config_gps.json is there
  2. .                        (Linux folder itself)

Run:  ./open_log_viewer.sh            (never with sudo - see the warning below)
"""
import fcntl
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(HERE)
INGEST = os.path.join(HERE, "engine_manager.sh")

# اول نسخه‌ی پروژه، بعد نسخه‌ی همراهِ همین پوشه (انتقال فقط پوشه‌ی Linux)
VIEWER_CANDIDATES = [
    os.path.join(PROJECT_ROOT, "Windows", "log_viewer_ui.py"),
    os.path.join(HERE, "log_viewer_ui.py"),
]
CONFIG_CANDIDATES = [
    os.path.join(PROJECT_ROOT, "Windows"),
    HERE,
]


def pick_viewer():
    for path in VIEWER_CANDIDATES:
        if os.path.isfile(path):
            return path
    return None


def pick_config_dir():
    for path in CONFIG_CANDIDATES:
        if (os.path.isfile(os.path.join(path, "config_sensor.json")) or
                os.path.isfile(os.path.join(path, "config_gps.json"))):
            return path
    return HERE


def load_shared_viewer(path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("shared_log_viewer", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["shared_log_viewer"] = module
    spec.loader.exec_module(module)
    return module


def patch_for_linux(module, config_dir):
    log_dir = os.path.join(HERE, "logs")
    module.BASE_DIR = HERE
    module.LOG_DIR = log_dir
    module.REQ_DIR = os.path.join(log_dir, "request")
    module.STATUS_FILE = os.path.join(log_dir, "status.txt")
    module.OFF_FLAG = os.path.join(log_dir, "disabled.flag")
    module.SCRIPT = INGEST
    module.CONFIG_DIR = config_dir

    def run_admin(action):
        """Linux: passwordless sudo -> pkexec (polkit) -> a terminal with sudo.

        OLD: only pkexec was tried and Popen success was treated as success, so
        when polkit had no authentication agent (server / SSH / no desktop) the
        DISABLE ALL / ENABLE ALL buttons did nothing and never fell back.
        NEW: use sudo first when it is passwordless, then pkexec, and as a last
        resort open a terminal so the user can type the password.
        """
        import shutil

        def _launch(cmd):
            try:
                subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
                return True
            except FileNotFoundError:
                return False

        # 1) passwordless sudo: one-time setup /etc/sudoers.d/mine-ingest
        if shutil.which("sudo"):
            rc = subprocess.call(["sudo", "-n", "true"],
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
            if rc == 0 and _launch(["sudo", "-n", INGEST, action]):
                return

        # 2) pkexec (polkit password dialog)
        if shutil.which("pkexec") and _launch(["pkexec", INGEST, action]):
            return

        # 3) last resort: sudo inside a terminal so the password can be typed
        for term, opt in (("x-terminal-emulator", "-e"),
                          ("gnome-terminal", "--"),
                          ("konsole", "-e"),
                          ("xfce4-terminal", "-e"),
                          ("xterm", "-e")):
            if shutil.which(term) and _launch([term, opt, "sudo", INGEST, action]):
                return

    module.run_admin = run_admin


def single_instance():
    # اگر قبلاً با sudo اجرا شده باشد، فایل قفل در /tmp مال root است و باز
    # کردنش PermissionError می‌دهد؛ در آن حالت فقط قفل را رد می‌کنیم.
    try:
        lock = open(os.path.join(tempfile.gettempdir(), "MineLogViewerLinux.lock"), "a+b")
    except OSError as e:
        print("warning: cannot use the single-instance lock (%s) - continuing" % e,
              file=sys.stderr)
        return None
    try:
        fcntl.lockf(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        try:
            import tkinter as tk
            from tkinter import messagebox
            root = tk.Tk()
            root.withdraw()
            messagebox.showinfo("Mine Log Viewer", "Log Viewer is already open.")
            root.destroy()
        except Exception:
            print("Log Viewer is already open.")
        sys.exit(0)
    return lock


def main():
    try:
        os.makedirs(os.path.join(HERE, "logs", "request"), exist_ok=True)
    except OSError as e:
        sys.exit(
            "the logs folder is not writable (%s)\n"
            "if you ran the viewer with sudo before, fix the ownership once:\n"
            "  sudo chown -R \"$USER\":\"$USER\" %s" % (e, HERE)
        )

    # OLD: only ../Windows/log_viewer_ui.py was accepted, so copying just the Linux
    #      folder to the machine failed with "shared viewer not found".
    viewer = pick_viewer()
    if not viewer:
        sys.exit(
            "cannot find the log viewer code. Looked for:\n  "
            + "\n  ".join(VIEWER_CANDIDATES)
            + "\n\nFix it in one of these ways:\n"
              "  - copy the whole project (at least Windows/log_viewer_ui.py), or\n"
              "  - put the shared viewer in this folder as log_viewer_ui.py\n"
              "    (on Windows: run sync_from_windows.cmd inside the Linux folder)."
        )
    config_dir = pick_config_dir()

    # هشدار: با sudo اجرا نکنید. فایل‌های logs/ و config_*.json مال root می‌شوند
    # و پنجره‌ی بعدی (با کاربر عادی) اجازه‌ی نوشتن در آن‌ها را ندارد.
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        print("warning: do not run the viewer with sudo - run ./open_log_viewer.sh as your normal user.\n"
              "         (DISABLE ALL / ENABLE ALL ask for the password by themselves)",
              file=sys.stderr)

    try:
        import tkinter as tk
    except ImportError:
        sys.exit("tkinter is missing -> run: sudo apt install -y python3-tk")

    lock = single_instance()
    module = load_shared_viewer(viewer)
    patch_for_linux(module, config_dir)
    print("viewer : %s\nconfig : %s" % (viewer, config_dir))

    try:
        root = tk.Tk()
    except tk.TclError as e:
        sys.exit("cannot open a window (%s)\n"
                 "run it inside the desktop session, not over SSH without DISPLAY" % e)
    module.LogViewerApp(root)
    root.mainloop()
    return lock


if __name__ == "__main__":
    main()
