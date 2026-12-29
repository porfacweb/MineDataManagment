import tkinter as tk
from tkinter import scrolledtext
import socket
import threading


class LogViewerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("IoT Multi-Topic Live Monitor")
        self.root.geometry("800x600")

        # ایجاد بخش‌های جداگانه برای هر نوع داده
        # هرچه در ingestion_engine مقدار 'type' را عوض کنید، اینجا باید اضافه شود
        self.tabs = {}
        self.create_log_panel("sensor", "SENSOR DATA STREAM")
        self.create_log_panel("gpc", "GPC DATA FRAME")
        self.create_log_panel("error", "SYSTEM ERRORS")

        # استارت زدن ترد شنونده سوکت
        self.start_socket_listener()

    def create_log_panel(self, topic_key, title):
        """ایجاد یک پنل با اسکرول برای هر تاپیک"""
        frame = tk.LabelFrame(self.root, text=title, font=("Arial", 10, "bold"), fg="blue")
        frame.pack(fill="both", expand=True, padx=10, pady=5)

        text_area = scrolledtext.ScrolledText(frame, bg="black", fg="lime", font=("Consolas", 9))
        text_area.pack(fill="both", expand=True)
        self.tabs[topic_key] = text_area

    def start_socket_listener(self):
        thread = threading.Thread(target=self.listen_for_logs, daemon=True)
        thread.start()

    def listen_for_logs(self):
        """گوش دادن به پورت 9999 برای دریافت لاگ‌های UDP"""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 9999))

        while True:
            try:
                data, addr = sock.recvfrom(4096)
                message = data.decode('utf-8')

                # تجزیه پیام (فرمت: topic|message)
                if "|" in message:
                    topic, content = message.split("|", 1)
                    if topic in self.tabs:
                        self.append_to_ui(topic, content)
                    else:
                        # اگر تاپیکی تعریف نشده بود، در بخش error بریز
                        self.append_to_ui("error", f"[{topic}] {content}")
                else:
                    self.append_to_ui("error", message)
            except Exception as e:
                print(f"Listener Error: {e}")

    def append_to_ui(self, topic, content):
        """به‌روزرسانی رابط گرافیکی در ترد اصلی"""

        def task():
            area = self.tabs.get(topic)
            if area:
                area.insert(tk.END, content + "\n")
                area.see(tk.END)  # اسکرول خودکار به پایین

        self.root.after(0, task)


if __name__ == "__main__":
    root = tk.Tk()
    app = LogViewerApp(root)
    root.mainloop()
