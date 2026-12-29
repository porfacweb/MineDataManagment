import json
import paho.mqtt.client as mqtt
import psycopg2
from psycopg2 import pool
import threading
import queue
import time

# --- تنظیمات ---
# type='sensor'#Data stream
type='gpc'#Data frame
MQTT_TOPIC_IN = f"mine/{type}/#"#temp
MQTT_BROKER = "localhost"
MQTT_PORT = 1883

DB_CONFIG = {
    "dbname": "mine",
    "user": "postgres",
    "password": "66@Mehr$999",
    "host": "192.168.0.50",
    "port": "5432"
}

global mqtt_client_ref
# تنظیمات ظرفیت
MAX_THREADS = 10  # تعداد همزمان کارگرهایی که در دیتابیس می‌نویسند
QUEUE_SIZE = 1000  # حداکثر تعداد پیام‌های ذخیره شده در صف قبل از پر شدن
POOL_MIN = 5
POOL_MAX = 20

# ایجاد صف داخلی برای مدیریت ترافیک (Buffer)
msg_queue = queue.Queue(maxsize=QUEUE_SIZE)

# ایجاد Pool مخصوص محیط‌های Multi-threaded
try:
    db_pool = psycopg2.pool.ThreadedConnectionPool(POOL_MIN, POOL_MAX, **DB_CONFIG)
    print("✅ Threaded Database Connection Pool Created")
except Exception as e:
    print(f"❌ Failed to create pool: {e}")
    exit()

# یک شیء برای دسترسی به کلاینت MQTT در تردها (برای ارسال ACK)
mqtt_client_ref = None


def process_message_logic(payload):
    """منطق اصلی نوشتن در دیتابیس و ارسال ACK"""
    conn = None
    try:
        data = json.loads(payload)
        message_id = data['message_id']
        device_id = data['device_id']
        latitude = data['latitude']
        longitude = data['longitude']
        altitude = data['altitude']
        speed = data['speed']
        heading = data['heading']
        satellites_count = data['satellites_count']
        accuracy = data['accuracy']
        created_at_ad = data['created_at_ad']
        sequence = data['sequence']

        conn = db_pool.getconn()
        cur = conn.cursor()

        insert_query = """
            INSERT INTO ecu (message_id, device_id, latitude, longitude, altitude, speed, heading, satellites_count, accuracy, created_at_ad, sequence)			
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (message_id) DO NOTHING;
        """
        cur.execute(insert_query, (message_id, device_id, latitude, longitude, altitude, speed, heading, satellites_count, accuracy, created_at_ad, sequence))

        rows_affected = cur.rowcount
        conn.commit()
        cur.close()

        if rows_affected > 0:
            # ارسال ACK (چون این تابع در یک ترد جداست، مشکلی برای کلاینت اصلی ایجاد نمی‌کند)
            ack_payload = json.dumps({"message_id": message_id, "status": "COMMITTED"})
            mqtt_client_ref.publish(f"mine/ack/{device_id}", ack_payload, qos=1)
            print(f"🚀 [SUCCESS] {message_id} | metric={metric_id} | value={value_n}")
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


def on_connect(client, userdata, flags, rc):#Return Code یا همان Result Code
    if rc == 0:
        print(f"✅ Connected to Broker: {MQTT_BROKER}")
        client.subscribe(MQTT_TOPIC_IN, qos=2)
    else:
        print(f"❌ Connection failed with code {rc}")


def on_message(client, userdata, msg):
    """این تابع بسیار سریع اجرا می‌شود تا ترد اصلی قفل نشود"""
    try:
        payload = msg.payload.decode()
        # تلاش برای قرار دادن در صف بدون مسدود کردن (Non-blocking)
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

    # ذخیره کلاینت در یک متغیر سراسری برای دسترسی تردها در ارسال ACK

    mqtt_client_ref = server

    # ۲. راه‌اندازی Worker Threadها
    threads = []
    for i in range(MAX_THREADS):
        t = threading.Thread(target=worker_thread)
        t.daemon = True  # باعث می‌شود با بسته شدن برنامه اصلی، تردها هم بسته شوند
        t.start()
        threads.append(t)
    print(f"🧵 {MAX_THREADS} Worker Threads started.")

    # ۳. اتصال و شروع کار
    try:
        server.connect(MQTT_BROKER, MQTT_PORT, 60)
        print("📡 Starting MQTT Loop...")
        server.loop_forever()
    except KeyboardInterrupt:
        print("\n🛑 Stopping system...")
    except Exception as e:
        print(f"❌ Main Loop Error: {e}")
    finally:
        # ۴. پاکسازی (Graceful Shutdown)
        print("🧹 Cleaning up...")
        for _ in range(MAX_THREADS):
            msg_queue.put(None)  # ارسال سیگنال پایان به هر ترد
        for t in threads:
            t.join()
        db_pool.closeall()
        print("👋 Done.")
