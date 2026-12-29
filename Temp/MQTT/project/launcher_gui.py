import tkinter as tk
from tkinter import messagebox
import json
import subprocess
import os


class LauncherApp:
    def __init__(self, root):
        self.root = root
        self.root.title("IoT Ingestion Control Panel")
        self.root.geometry("400x450")

        # تعریف متغیرها
        self.vars = {
            "mqtt_broker": tk.StringVar(value="localhost"),
            "mqtt_port": tk.StringVar(value="1883"),
            "mqtt_type": tk.StringVar(value="truck"),
            "db_host": tk.StringVar(value="localhost"),
            "db_name": tk.StringVar(value="iot_db"),
            "db_user": tk.StringVar(value="postgres"),
            "db_pass": tk.StringVar(value="password")
        }

        self.create_widgets()
        self.load_existing_config()

    def create_widgets(self):
        # ساخت فیلدها به صورت خودکار
        for i, (label_text, var) in enumerate(self.vars.items()):
            tk.Label(self.root, text=label_text.replace("_", " ").title() + ":").grid(row=i, column=0, padx=10, pady=5,
                                                                                      sticky="w")
            tk.Entry(self.root, textvariable=var).grid(row=i, column=1, padx=10, pady=5)

        # دکمه ذخیره و استارت
        tk.Button(self.root, text="Save & Start Engine", command=self.save_and_start, bg="green", fg="white", height=2,
                  width=20).grid(row=len(self.vars), column=0, columnspan=2, pady=20)

        # دکمه استاپ (حالا تابع آن وجود دارد)
        tk.Button(self.root, text="Stop Engine (Kill Process)", command=self.stop_engine, bg="red", fg="white").grid(
            row=len(self.vars) + 1, column=0, columnspan=2)

    def load_existing_config(self):
        if os.path.exists('config.json'):
            with open('config.json', 'r') as f:
                data = json.load(f)
                for key in data:
                    if key in self.vars:
                        self.vars[key].set(data[key])

    def save_and_start(self):
        # ۱. ذخیره تنظیمات
        config_data = {key: var.get() for key, var in self.vars.items()}
        with open('config.json', 'w') as f:
            json.dump(config_data, f, indent=4)

        messagebox.showinfo("Success", "Configuration Saved! Starting Engine...")

        # پیدا کردن مسیر دقیق فایل‌ها
        current_dir = os.path.dirname(os.path.abspath(__file__))
        engine_script = os.path.join(current_dir, "backend4.py")
        log_viewer_script = os.path.join(current_dir, "Log_Viewer.py")

        try:
            # ۲. اجرای موتور اصلی - کاملاً مخفی (بدون هیچ CMD)
            subprocess.Popen(
                ["python", engine_script],
                creationflags=subprocess.CREATE_NO_WINDOW
            )

            # ۳. اجرای لاگ ویور - فقط یک پنجره برای مشاهده لاگ‌ها
            # حذف shell=True باعث می‌شود فقط یک CMD باز شود
            subprocess.Popen(
                ["python", log_viewer_script],
                creationflags=subprocess.CREATE_NEW_CONSOLE
            )

            messagebox.showinfo("Success", "Engine (Hidden) and Log Viewer started!")
        except Exception as e:
            messagebox.showerror("Error", f"Failed to start processes: {e}")

    def stop_engine(self):
        # این تابع دوباره اضافه شد تا خطای AttributeError رفع شود
        os.system("taskkill /f /im python.exe /t")
        messagebox.showwarning("Warning", "All Python processes attempted to stop.")


if __name__ == "__main__":
    root = tk.Tk()
    app = LauncherApp(root)
    root.mainloop()
