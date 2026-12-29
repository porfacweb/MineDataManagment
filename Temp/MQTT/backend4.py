import json
import paho.mqtt.client as mqtt
import psycopg2
from psycopg2 import pool
import threading
import queue
import time
import socket
import os  # اضافه شد برای چک کردن وجود فایل

# --- تنظیمات لاگینگ گرافیکی ---
LOG_SERVER_IP = "127.0.0.1"
LOG_SERVER_PORT = 9999
udp_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)


def send_log(log_type, message):
    payload = f"{log_type}|{message}"
    try:
        udp_socket.sendto(payload.encode('utf-8'), (LOG_SERVER_IP, LOG_SERVER_PORT))
    except Exception:
        pass
    print(message)


# --- بخش حیاتی: خواندن تنظیمات از فایل JSON ---
# این بخش تنظیمات را از فایل ساخته شده توسط Launcher می‌خواند
CONFIG_FILE = 'config.json'


def load_config():
    if not os.path.exists(CONFIG_FILE):
        print(f"❌ Error: {CONFIG_FILE} not found! Run Launcher first.")
        exit()

    with open(CONFIG_FILE, 'r') as f:
        return json.load(f)


# بارگذاری تنظیمات در ابتدای اجرای برنامه
config = load_config()

# استخراج متغیرها از دیکشنری config (مطابق با فیلدهای Launcher شما)
# نکته: نام کلیدها باید دقیقاً با آنچه در Launcher ذخیره کردید یکی باشد
TYPE = config.get("mqtt_type", "sensor")
MQTT_BROKER = config.get("mqtt_broker", "localhost")
MQTT_PORT = int(config.get("mqtt_port", 1883))

DB_CONFIG = {
    "dbname": config.get("db_name", "mine"),
    "user": config.get("db_user", "postgres"),
    "password": config.get("db_pass", "66@Mehr$999"),
    "host": config.get("db_host", "localhost"),
    "port": config.get("port", "5432")  # توجه: اگر در لانچر نام فیلد را تغییر دادید اینجا اصلاح کنید
}

# اگر در لانچر فیلد پورت دیتابیس را نداشتید، مقدار پیش‌فرض را می‌گیرد
if "db_port" in config:
    DB_CONFIG["port"] = config["db_port"]

# --- تنظیمات اصلی سیستم ---
MQTT_TOPIC_IN = f"mine/{TYPE}/#"
MAX_THREADS = 10
QUEUE_SIZE = 1000
POOL_MIN = 5
POOL_MAX = 20

msg_queue = queue.Queue(maxsize=QUEUE_SIZE)
mqtt_client_ref = None

# ایجاد Pool با تنظیمات خوانده شده از JSON
try:
    db_pool = psycopg2.pool.ThreadedConnectionPool(POOL_MIN, POOL_MAX, **DB_CONFIG)
    send_log(TYPE, "✅ Threaded Database Connection Pool Created using Config")
except Exception as e:
    send_log(TYPE, f"❌ Failed to create pool: {e}")
    exit()


def process_message_logic(payload):
    conn = None
    try:
        data = json.loads(payload)
        message_id = data['message_id']
        device_id = data['device_id']
        metric_id = data['metric_id']
        value_n = data['value_n']
        value_s = data['value_s']
        created_at_ad = data['created_at_ad']
        sequence = data['sequence']

        conn = db_pool.getconn()
        cur = conn.cursor()

        insert_query = """
            INSERT INTO ecu (message_id, device_id, metric_id, value_n, value_s, created_at_ad, sequence)			
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (message_id) DO NOTHING;
        """
        cur.execute(insert_query, (message_id, device_id, metric_id, value_n, value_s, created_at_ad, sequence))

        rows_affected = cur.rowcount
        conn.commit()
        cur.close()

        if rows_affected > 0:
            ack_payload = json.dumps({"message_id": message_id, "status": "COMMITTED"})
            mqtt_client_ref.publish(f"mine/ack/{device_id}", ack_payload, qos=1)
            send_log(TYPE, f"🚀 [SUCCESS] {message_id} | metric={metric_id} | value={value_n}")
        else:
            send_log(TYPE, f"ℹ️ [DUPLICATE] {message_id} already exists.")

    except Exception as e:
        send_log(TYPE, f"❌ [DB ERROR] {e}")
        if conn:
            conn.rollback()
    finally:
        if conn:
            db_pool.putconn(conn)






def worker_thread():
    while True:
        payload = msg_queue.get()
        if payload is None:
            break
        process_message_logic(payload)
        msg_queue.task_done()


def on_connect(client, userdata, flags, rc):
    if rc == 0:
        send_log(TYPE, f"✅ Connected to Broker: {MQTT_BROKER}")
        client.subscribe(MQTT_TOPIC_IN, qos=2)
    else:
        send_log(TYPE, f"❌ Connection failed with code {rc}")


def on_message(client, userdata, msg):
    try:
        payload = msg.payload.decode()
        msg_queue.put_nowait(payload)
    except queue.Full:
        send_log(TYPE, "⚠️ [CRITICAL] Queue is FULL!")
    except Exception as e:
        send_log(TYPE, f"❌ [MQTT ERROR] {e}")


if __name__ == "__main__":
    server = mqtt.Client()
    server.on_connect = on_connect
    server.on_message = on_message
    mqtt_client_ref = server

    threads = []
    for i in range(MAX_THREADS):
        t = threading.Thread(target=worker_thread)
        t.daemon = True
        t.start()
        threads.append(t)
    send_log(TYPE, f"🧵 {MAX_THREADS} Worker Threads started.")

    try:
        server.connect(MQTT_BROKER, MQTT_PORT, 60)
        send_log(TYPE, "📡 Starting MQTT Loop...")
        server.loop_forever()
    except KeyboardInterrupt:
        send_log(TYPE, "\n🛑 Stopping system...")
    except Exception as e:
        send_log(TYPE, f"❌ Main Loop Error: {e}")
    finally:
        send_log(TYPE, "🧹 Cleaning up...")
        for _ in range(MAX_THREADS):
            msg_queue.put(None)
        for t in threads:
            t.join()
        db_pool.closeall()
        send_log(TYPE, "👋 Done.")
