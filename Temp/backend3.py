import json
import paho.mqtt.client as mqtt
import psycopg2
from psycopg2 import pool
import threading
import queue
import time
import sys
import os


# --- بارگذاری تنظیمات از فایل JSON ---
def load_config():
    config_file = '../config.json'
    if not os.path.exists(config_file):
        print(f"❌ Error: '{config_file}' not found! Please run the Launcher GUI first.")
        sys.exit(1)

    with open(config_file, 'r') as f:
        return json.load(f)


config = load_config()

# --- استخراج تنظیمات از کانفیگ ---
# تنظیمات MQTT
MQTT_BROKER = config.get("mqtt_broker", "localhost")
MQTT_PORT = int(config.get("mqtt_port", 1883))
mqtt_type = config.get("mqtt_type", "sensor")
MQTT_TOPIC_IN = f"mine/{mqtt_type}/#"

# تنظیمات دیتابیس
DB_CONFIG = {
    "dbname": config.get("db_name", "mine"),
    "user": config.get("db_user", "postgres"),
    "password": config.get("db_pass", "66@Mehr$999"),
    "host": config.get("db_host", "localhost"),
    "port": config.get("db_port", "5432")
}

# --- متغیرهای سراسری و تنظیمات ظرفیت ---
global mqtt_client_ref
MAX_THREADS = 10
QUEUE_SIZE = 1000
POOL_MIN = 5
POOL_MAX = 20

msg_queue = queue.Queue(maxsize=QUEUE_SIZE)
mqtt_client_ref = None

# --- ایجاد Pool مخصوص محیط‌های Multi-threaded ---
try:
    db_pool = psycopg2.pool.ThreadedConnectionPool(POOL_MIN, POOL_MAX, **DB_CONFIG)
    print(f"✅ Threaded Database Connection Pool Created (Host: {DB_CONFIG['host']})")
except Exception as e:
    print(f"❌ Failed to create pool: {e}")
    sys.exit(1)


def process_message_logic(payload):
    """منطق اصلی نوشتن در دیتابیس و ارسال ACK"""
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
            # ارسال ACK
            ack_payload = json.dumps({"message_id": message_id, "status": "COMMITTED"})
            mqtt_client_ref.publish(f"mine/ack/{device_id}", ack_payload, qos=1)
            print(f"🚀 [SUCCESS] {message_id} | metric={metric_id}  value={value_n}")
        else:
            print(f"ℹ️ [DUPLICATE] {message_id} already exists.")

    except Exception as e:
        print(f"❌ [DB ERROR] {e}")
        if conn:
            conn.rollback()
    finally:
        if conn:
            db_pool.putconn(conn)


def worker_thread():
    """تابع اجرا شونده در تردها برای تخلیه صف"""
    while True:
        payload = msg_queue.get()
        if payload is None:  # سیگنال توقف
            break
        process_message_logic(payload)
        msg_queue.task_done()


def on_connect(client, userdata, flags, rc):
    if rc == 0:
        print(f"✅ Connected to Broker: {MQTT_BROKER}")
        client.subscribe(MQTT_TOPIC_IN, qos=2)
        print(f"📡 Subscribed to Topc: {MQTT_TOPIC_IN}")
    else:
        print(f"❌ Connection failed with code {rc}")


def on_message(client, userdata, msg):
    """این تابع بسیار سریع اجرا می‌شود تا ترد اصلی قفل نشود"""
    try:
        payload = msg.payload.decode()
        msg_queue.put_nowait(payload)
    except queue.Full:
        print("⚠️ [CRITICAL] Queue is FULL! Dropping incoming messages to prevent crash.")
    except Exception as e:
        print(f"❌ [MQTT ERROR] {e}")


if __name__ == "__main__":
    # ۱. راه‌اندازی کلاینت MQTT
    server = mqtt.Client()
    server.on_connect = on_connect
    server.on_message = on_message

    # ذخیره کلاینت برای دسترسی در ارسال ACK
    mqtt_client_ref = server

    # ۲. راه‌اندازی Worker Threadها
    threads = []
    for i in range(MAX_THREADS):
        t = threading.Thread(target=worker_thread)
        t.daemon = True
        t.start()
        threads.append(t)
    print(f"🧵 {MAX_THREADS} Worker Threads started.")

    # ۳. اتصال و شرو کار
    try:
        server.connect(MQTT_BROKER, MQTT_PORT, 60)
        print("📡 Starting MQTT Loop...")
        server.loop_forever()
    except KeyboardInterrupt:
        print("\n🛑 Stopping system...")
    # except Exceptio as e:
    #     print(f"❌ Main Loop Error: {e}")
    # finally:
    #     # ۴. پاکسازی (Graceful Shutdown)
    #     print("🧹 Cleaning up...")
    # for _ in range(MAX_THREADS):
    #     msg_queue.put(None)
    # for t in threads:
    #     t.join()
    # db_pool.closeall()
    # print("👋 Done.")
