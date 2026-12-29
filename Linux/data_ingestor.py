from datetime import datetime, timezone

import paho.mqtt.client as mqtt
import psycopg2
from psycopg2 import pool
import threading
import queue
import socket
import subprocess
import sys
import os
import json
import time


# --- تنظیمات لاگینگ گرافیکی ---
LOG_SERVER_IP = "127.0.0.1"
# LOG_SERVER_PORT = 9999
udp_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)


def load_config():
    base_dir = os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, 'frozen', False) else os.path.dirname(os.path.abspath(__file__))
    # اگر نام فایل کانفیگ از طریق GUI ارسال شده باشد (مثلاً config_sensor.json)
    if len(sys.argv) > 1:
        config_path = sys.argv[1]
        if not os.path.isabs(config_path):
            cand = os.path.join(base_dir, config_path)
            if not os.path.exists(cand):
                cand = os.path.join(os.path.dirname(base_dir), config_path)
            config_path = cand
    else:
        # در غیر این صورت از فایل پیش‌فرض استفاده کن
        config_path = os.path.join(base_dir, 'config.json')
        if not os.path.exists(config_path):
            config_path = os.path.join(os.path.dirname(base_dir), 'config.json')

    with open(config_path, 'r') as f:
        return json.load(f)

config = load_config()


def send_log(log_type, message):
    payload = f"{log_type}|{message}"
    try:
        udp_socket.sendto(payload.encode('utf-8'), (LOG_SERVER_IP, int(config['socket_port'])))#LOG_SERVER_PORT
    except Exception:
        pass
    print(message, flush=True)  # flush: لاگ فایلی بلافاصله به‌روز بماند (تشخیص سریع خطا)


TYPE = config.get("mqtt_type", "")#sensor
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


# --- چک استارت‌آپ: کانتینر EMQX (MQTT) و پورت دیتابیس --------------------------
# روی هر دو سیستم اجرا می‌شود؛ فقط در صورت خطا پیام قرمز مختصر «connected error»
# را به لاگ ویور می‌فرستد (متن کدگونه، بدون جزئیات فنی).
def emqx_is_running():
    """کانتینر docker که نامش شامل emqx است ران است؟ (اگر docker نبود با TCP چک می‌کند)"""
    try:
        out = subprocess.run(["docker", "ps", "--format", "{{.Names}}"],
                             capture_output=True, text=True, timeout=8)
        return "emqx" in out.stdout.lower()
    except Exception:
        try:
            with socket.create_connection((MQTT_BROKER, MQTT_PORT), timeout=4):
                return True
        except Exception:
            return False


def db_is_reachable():
    """اتصال TCP به هاست/پورت ثبت‌شده در تنظیمات"""
    try:
        with socket.create_connection((DB_CONFIG["host"], int(DB_CONFIG["port"])), timeout=4):
            return True
    except Exception:
        return False


# --- پایش لحظه‌ای (رویدادمحور + چک فقط در زمان سکوت داده) ----------------------
# ۱) قطع/وصل شدن MQTT از طریق callback های paho (on_disconnect / on_connect) ارسال
#     می‌شود؛ هیچ polling ای لازم نیست.
# ۲) برای DB و حالاتِ خاموش‌شدنِ بی‌صدای کانتینر، فقط وقتی داده‌ی MQTT نمی‌رسد
#     (به‌مدت CONNECTION_IDLE_SEC ثانیه) چک می‌گیریم؛ در حالت عادی هیچ باری ندارد.
CONNECTION_IDLE_SEC = 30       # چند ثانیه بدون داده → چک کنید
CONNECTION_POLL_SEC = 5        # فاصله‌ی چک وقتی سیستم در سکوت است
_last_data_time = time.time()
_mqtt_down = False
_db_down = False


# --- چک استارت‌آپ: کانتینر EMQX (MQTT) و پورت دیتابیس --------------------------
# روی هر دو سیستم اجرا می‌شود؛ فقط در صورت خطا پیام قرمز مختصر «connected error»
# را به لاگ ویور می‌فرستد (متن کدگونه، بدون جزئیات فنی). فلگ‌ها هم ست می‌شوند تا
# در بدو ورود، حالتِ «قطع» محسوب شده و recovery بعدی سبز (ok) ثبت شود.
if not emqx_is_running():
    _mqtt_down = True
    send_log("error", "connected error ***")
if not db_is_reachable():
    _db_down = True
    send_log("error", "connected error +++")


def mark_data_arrived():
    """با هر پیام MQTT صدا زده می‌شود تا ساعت آخرین داده به‌روز بماند."""
    global _last_data_time
    _last_data_time = time.time()


def monitor_connection_loop():
    global _mqtt_down, _db_down
    while True:
        time.sleep(CONNECTION_POLL_SEC)
        if time.time() - _last_data_time < CONNECTION_IDLE_SEC:
            continue  # داده هنوز می‌رسد → همه‌چیز سالم است، چک هم نگیر

        mqtt_ok = emqx_is_running()
        db_ok = db_is_reachable()

        if not mqtt_ok and not _mqtt_down:
            _mqtt_down = True
            send_log("error", "connected error ***")
        elif mqtt_ok and _mqtt_down:
            _mqtt_down = False
            send_log(TYPE, "MQTT connected ok")

        if not db_ok and not _db_down:
            _db_down = True
            send_log("error", "connected error +++")
        elif db_ok and _db_down:
            _db_down = False
            send_log(TYPE, "DB connected ok")

# --- تنظیمات اصلی سیستم ---
MQTT_TOPIC_IN = f"mine/{TYPE}/+/history/cmd"##
### DRIVER - Added by AI START: topic for driver messages
MQTT_TOPIC_DRIVER = "mine/driver/+/history/cmd"
### DRIVER - Added by AI END: topic for driver messages
MAX_THREADS = 10
QUEUE_SIZE = 1000
POOL_MIN = 5
POOL_MAX = 20

msg_queue = queue.Queue(maxsize=QUEUE_SIZE)
### DRIVER - Added by AI START: separate queue for driver messages
msg_queue_driver = queue.Queue(maxsize=QUEUE_SIZE)
### DRIVER - Added by AI END: separate queue for driver messages
mqtt_client_ref = None

# ایجاد Pool با تنظیمات خوانده شده از JSON
try:
    db_pool = psycopg2.pool.ThreadedConnectionPool(POOL_MIN, POOL_MAX, **DB_CONFIG)
    send_log(TYPE, "✅ Threaded Database Connection Pool Created using Config")
except Exception as e:
    send_log(TYPE, f"❌ Failed to create pool: {e}")
    exit()



def update_ecu_current(cur,message_id,device_id,metric_id,value_n,value_s,created_at_ad,server_timestamp,sequence):
    # ============================================================================
    # FIX 4 - Added by AI: مقایسه با "زمان داده" به‌جای "sequence"
    #
    # مشکل: شمارنده‌ی sequence در دیتابیس مبدأ (دامتاک) گاهی صفر/از نو شروع می‌شود.
    #        شرط قدیمی "sequence جدید > sequence ذخیره‌شده" در آن حالت همیشه نادرست
    #        می‌شد، پس UPSERT بی‌صدا رد می‌گردید و ecu_current ماه‌ها به‌روز نمی‌شد
    #        (نمونه: sequence ذخیره‌شده 386830 در برابر sequence ورودی 37949).
    #
    # OLD (قدیمی) - کلید تصمیم: sequence  +  بدون به‌روزرسانی message_id
    #     DO UPDATE SET
    #         value_n = EXCLUDED.value_n,
    #         value_s = EXCLUDED.value_s,
    #         created_at_ad = EXCLUDED.created_at_ad,
    #         server_timestamp = EXCLUDED.server_timestamp,
    #         sequence = EXCLUDED.sequence
    #     WHERE ecu_current.sequence < EXCLUDED.sequence;
    #
    # NEW (جدید) - کلید تصمیم: زمان خودِ داده (created_at_ad) و در نبود آن زمان
    #             دریافت در سرور (server_timestamp). چون هر دو ستون از نوع
    #             timestamp without time zone هستند، مقایسه سالم و یکنواخت است.
    #             message_id هم به‌روز می‌شود (قبلاً همیشه شناسه‌ی اولین پیام می‌ماند).
    #             اگر sequence صفر شود دیگر هیچ اثری ندارد.
    # ============================================================================
    update_query = """
    INSERT INTO ecu_current(message_id,device_id,metric_id,value_n,value_s,created_at_ad,server_timestamp,sequence)VALUES(%s,%s,%s,%s,%s,%s,%s,%s)
    ON CONFLICT (device_id, metric_id)
    DO UPDATE
    SET
        value_n = EXCLUDED.value_n,
        value_s = EXCLUDED.value_s,
        created_at_ad = EXCLUDED.created_at_ad,
        server_timestamp = EXCLUDED.server_timestamp,
        sequence = EXCLUDED.sequence,
        message_id = EXCLUDED.message_id
    WHERE COALESCE(EXCLUDED.created_at_ad, EXCLUDED.server_timestamp)
        > COALESCE(ecu_current.created_at_ad, ecu_current.server_timestamp);
    """
    cur.execute(update_query,(message_id,device_id,metric_id,value_n,value_s,created_at_ad,server_timestamp,sequence))


# --- NEW - Added by AI: update_gps_current keeps the latest GPS record per device in gps_current (like ecu_current) ---
def update_gps_current(cur, device_id, latitude, longitude, altitude, speed, heading, satellites_count, accuracy, created_at, server_timestamp, sequence, message_id):
    # ============================================================================
    # FIX 5 - Added by AI: همان تغییر FIX 4 ولی برای GPS
    #
    # OLD (قدیمی) - کلید تصمیم: sequence  (با صفر شدن شمارنده‌ی مبدأ، gps_current
    #             به‌روز نمی‌شد؛ نمونه: sequence ذخیره‌شده 178380 در برابر 13475)
    #     WHERE gps_current.sequence < EXCLUDED.sequence;
    #
    # NEW (جدید) - کلید تصمیم: زمان داده (created_at) و در نبود آن زمان دریافت در
    #             سرور (server_timestamp). هر دو ستون از نوع timestamp without
    #             time zone هستند، پس مقایسه سالم است.
    #
    # ⚠ نکته: کامنت‌ها باید بیرون از رشته‌ی SQL باشند؛ داخل """ """ به‌عنوان بخشی
    #          از کوئری اجرا می‌شوند و خطای "syntax error at or near" می‌دهند.
    # ============================================================================
    update_query = """
    INSERT INTO gps_current(device_id, latitude, longitude, altitude, speed, heading, satellites_count, accuracy, created_at, server_timestamp, sequence, message_id)
    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    ON CONFLICT (device_id)
    DO UPDATE
    SET
        latitude = EXCLUDED.latitude,
        longitude = EXCLUDED.longitude,
        altitude = EXCLUDED.altitude,
        speed = EXCLUDED.speed,
        heading = EXCLUDED.heading,
        satellites_count = EXCLUDED.satellites_count,
        accuracy = EXCLUDED.accuracy,
        created_at = EXCLUDED.created_at,
        server_timestamp = EXCLUDED.server_timestamp,
        sequence = EXCLUDED.sequence,
        message_id = EXCLUDED.message_id
    WHERE COALESCE(EXCLUDED.created_at, EXCLUDED.server_timestamp)
        > COALESCE(gps_current.created_at, gps_current.server_timestamp);
    """
    cur.execute(update_query, (device_id, latitude, longitude, altitude, speed, heading, satellites_count, accuracy, created_at, server_timestamp, sequence, message_id))
# --- END NEW ---



def publish_ecu_current(device_id):
    conn = None
    if TYPE == 'sensor':
        try:
            conn = db_pool.getconn()
            cur = conn.cursor()
            cur.execute("""
                SELECT metric_id,value_n,value_s,created_at_ad,server_timestamp,sequence
                FROM ecu_current
                WHERE device_id = %s
                ORDER BY metric_id;
            """, (device_id,))
            rows = cur.fetchall()
            payload = {
                "device_id": device_id,
                "items": []
            }
            for row in rows:
                payload["items"].append({
                    "metric_id": row[0],
                    "value_n": float(row[1]) if row[1] is not None else None,
                    "value_s": row[2],
                    "created_at_ad": row[3].isoformat() if row[3] else None,
                    "server_timestamp": row[4].isoformat() if row[4] else None,
                    "sequence": row[5]
                })
            mqtt_client_ref.publish(
                f"mine/{TYPE}/{device_id}/ack-db",
                json.dumps(payload),
                qos=1
            )
        except Exception as e:
            send_log(TYPE, f"❌ publish_ecu_current : {e}")
        finally:
            if conn:
                db_pool.putconn(conn)
    elif TYPE == 'gps':
        try:
            conn = db_pool.getconn()
            cur = conn.cursor()

            # --- CHANGED - Added by AI: read from gps_current (latest record per device) instead of gps history ---
            cur.execute("""
                SELECT
                    device_id,
                    latitude,
                    longitude,
                    altitude,
                    speed,
                    heading,
                    satellites_count,
                    accuracy,
                    created_at,
                    sequence,
                    message_id,
                    server_timestamp
                FROM gps_current
                WHERE device_id = %s;
            """, (device_id,))
            # --- END CHANGED ---

            row = cur.fetchone()

            if row is None:
                return

            payload = {
                "device_id": row[0],
                "latitude": float(row[1]) if row[1] is not None else None,
                "longitude": float(row[2]) if row[2] is not None else None,
                "altitude": float(row[3]) if row[3] is not None else None,
                "speed": float(row[4]) if row[4] is not None else None,
                "heading": float(row[5]) if row[5] is not None else None,
                "satellites_count": row[6],
                "accuracy": float(row[7]) if row[7] is not None else None,
                "created_at": row[8].isoformat() if row[8] else None,
                "sequence": row[9],
                "message_id": row[10],
                "server_timestamp": row[11].isoformat() if row[11] else None
            }

            mqtt_client_ref.publish(
                f"mine/{TYPE}/{device_id}/ack-db",
                json.dumps(payload),
                qos=1
            )
        except Exception as e:
            send_log(TYPE, f"❌ publish_gps_current : {e}")
        finally:
            if conn:
                db_pool.putconn(conn)



def process_message_logic(payload):
    conn = None
    try:
        data = json.loads(payload)
        now = datetime.now(timezone.utc)
        if TYPE=='sensor':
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
                INSERT INTO ecu (message_id, device_id, metric_id, value_n, value_s, created_at_ad, sequence,server_timestamp)			
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (message_id) DO NOTHING;
            """
            # --- NEW FIX - Added by AI: captured inserted rowcount BEFORE update_ecu_current overwrites cur.rowcount ---
            cur.execute(insert_query, (message_id, device_id, metric_id, value_n, value_s, created_at_ad, sequence,now))
            inserted = cur.rowcount          # NEW: save the INSERT result BEFORE calling update_ecu_current
            update_ecu_current(cur, message_id, device_id, metric_id, value_n, value_s, created_at_ad, now, sequence)
            publish_ecu_current(device_id)
            # --- END NEW FIX ---
        elif TYPE=='gps':
            message_id = data['message_id']
            device_id = data['device_id']
            latitude = data['latitude']
            longitude = data['longitude']
            altitude = data['altitude']
            speed = data['speed']
            heading = data['heading']
            satellites_count = data['satellites_count']
            accuracy = data['accuracy']
            created_at = data['created_at']
            sequence = data['sequence']
            conn = db_pool.getconn()
            cur = conn.cursor()
            insert_query = """
                INSERT INTO gps (device_id, latitude, longitude, altitude, speed, heading,satellites_count,accuracy,created_at,sequence,message_id,server_timestamp)			
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (message_id) DO NOTHING;
            """
            cur.execute(insert_query, (device_id, latitude, longitude, altitude, speed, heading,satellites_count,accuracy,created_at,sequence,message_id,now))
            inserted = cur.rowcount          # NEW: save the INSERT result BEFORE calling update_gps_current
            # --- NEW - Added by AI: like sensor flow, update gps_current and republish after each GPS message ---
            update_gps_current(cur, device_id, latitude, longitude, altitude, speed, heading, satellites_count, accuracy, created_at, now, sequence, message_id)
            publish_ecu_current(device_id)
            # --- END NEW ---
        rows_affected = cur.rowcount
        conn.commit()
        cur.close()

        # --- FIX 2 - Added by AI: rows_affected must come from the INSERT result ---
        # OLD (قدیمی): فقط لاگ موفق/تکراری درست بود، ولی rows_affected از cur.rowcount
        #               بعد از update_ecu_current خوانده می‌شد (که آن را بازنویسی می‌کند)
        # NEW (جدید) : inserted که بلافاصله بعد از INSERT ذخیره شده ملاک است.
        if TYPE == 'sensor' or TYPE == 'gps':
            rows_affected = inserted
        # --- END FIX 2 ---

        # ============================================================================
        # FIX 3 - Added by AI: پیام تکراری هم باید ACK بگیرد
        #
        # OLD (قدیمی) - ACK فقط برای رکورد جدید، تکراری بدون ACK:
        #     if rows_affected > 0:
        #         ack_payload = json.dumps({"message_id": message_id, "status": "COMMITTED"})
        #         mqtt_client_ref.publish(f"mine/{TYPE}/{device_id}/ack", ack_payload, qos=1)
        #         send_log(TYPE, f"🚀 [SUCCESS] {message_id} |")
        #     else:
        #         send_log(TYPE, f"ℹ️ [DUPLICATE] {message_id} already exists.")
        #
        #     نتیجه‌ی بد: فرستنده (انتقال دیتابیس دامتاک) برای پیام تکراری تاییدی
        #     نمی‌گرفت، پس آن رکورد را «انتقال‌نشده» می‌دانست و بی‌نهایت دوباره
        #     منتشرش می‌کرد → انتقال روی همان چند رکورد قفل می‌شد و رکورد جدیدی
        #     وارد جدول ecu/gps نمی‌شد.
        #
        # NEW (جدید) - تکراری هم ACK می‌گیرد:
        #     تکراری یعنی رکورد از قبل در جدول هست (ON CONFLICT (message_id) DO NOTHING)،
        #     پس از نظر فرستنده داده در مقصد COMMIT شده است. بنابراین همان ACK با
        #     status "COMMITTED" ارسال می‌شود تا فرستنده فیلدش را 1 کند و جلو برود.
        #     (اگر فرستنده status جداگانه‌ای بخواهد، فقط مقدار "status" را عوض کنید.)
        # ============================================================================
        if rows_affected > 0:
            ack_payload = json.dumps({"message_id": message_id, "status": "COMMITTED"})
            mqtt_client_ref.publish(f"mine/{TYPE}/{device_id}/ack", ack_payload, qos=1)
            send_log(TYPE, f"🚀 [SUCCESS] {message_id} |")# metric={metric_id} | value={value_n}
        else:
            # NEW: تکراری هم ACK می‌فرستد (OLD: اینجا فقط لاگ بود و ACK نمی‌رفت)
            ack_payload = json.dumps({"message_id": message_id, "status": "COMMITTED"})
            mqtt_client_ref.publish(f"mine/{TYPE}/{device_id}/ack", ack_payload, qos=1)
            send_log(TYPE, f"ℹ️ [DUPLICATE] {message_id} already exists. | ACK sent")

    except Exception as e:
        send_log("error", "connected error +++")
        if conn:
            conn.rollback()
        # if 'batch_id' in locals() and 'device_id' in locals():
        #     nack_payload = json.dumps({
        #         "batch_id": batch_id,
        #         "status": "FAILED"
        #     })
        #
        #     mqtt_client_ref.publish(
        #         f"mine/{TYPE}/{device_id}/ack",
        #         nack_payload,
        #         qos=1
        #     )
    finally:
        if conn:
            db_pool.putconn(conn)


### DRIVER - Added by AI START: process incoming driver message and save to DB
### Expected JSON payload: {"Id": ..., "device_id": "...", "driver_id": "...", "datetime": "..."}
def process_driver_message(payload):
    conn = None
    try:
        data = json.loads(payload)
        now = datetime.now(timezone.utc)
        message_id = data['message_id']
        device_id = data['device_id']
        driver_id = data['driver_id']
        event_id = data['event_id']
        event_type_id = data['event_type_id']
        action_type = data['action_type']
        action_date = data['action_date']
        created_at = data['created_at']
        description = data['description']

        conn = db_pool.getconn()
        cur = conn.cursor()
        insert_query = """
            INSERT INTO driver (device_id, driver_id, event_id,event_type_id,action_type,action_date, created_at, server_timestamp, message_id,description)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (id) DO NOTHING;
        """
        cur.execute(insert_query, (device_id, driver_id, event_id, event_type_id, action_type, action_date, created_at, now, message_id,description))
        rows_affected = cur.rowcount
        conn.commit()
        cur.close()

        if rows_affected > 0:
            ack_payload = json.dumps({"Id": message_id, "status": "COMMITTED"})
            mqtt_client_ref.publish(f"mine/driver/{driver_id}/ack", ack_payload, qos=1)
            send_log("driver", f"🚀 [DRIVER SUCCESS] {message_id} | device={device_id} | driver={driver_id}")
        else:
            send_log("driver", f"ℹ️ [DRIVER DUPLICATE] {message_id} already exists.")

    except Exception as e:
        send_log("error", "connected error +++")
        if conn:
            conn.rollback()
    finally:
        if conn:
            db_pool.putconn(conn)
### DRIVER - Added by AI END: process incoming driver message and save to DB


### DRIVER - Added by AI START: worker thread for driver queue
def worker_thread_driver():
    while True:
        payload = msg_queue_driver.get()
        if payload is None:
            break
        process_driver_message(payload)
        msg_queue_driver.task_done()
### DRIVER - Added by AI END: worker thread for driver queue


def worker_thread():
    while True:
        payload = msg_queue.get()
        if payload is None:
            break
        process_message_logic(payload)
        msg_queue.task_done()


def on_connect(client, userdata, flags, rc):
    global _mqtt_down, _last_data_time
    if rc == 0:
        _last_data_time = time.time()
        if _mqtt_down:
            _mqtt_down = False
            send_log(TYPE, "MQTT connected ok")
        send_log(TYPE, f"✅ Connected to Broker: {MQTT_BROKER}")
        client.subscribe(MQTT_TOPIC_IN, qos=2)
        ### DRIVER - Added by AI START: subscribe to driver topic
        client.subscribe(MQTT_TOPIC_DRIVER, qos=2)
        ### DRIVER - Added by AI END: subscribe to driver topic
    else:
        send_log(TYPE, f"❌ Connection failed with code {rc}")


def on_connect_fail(client, userdata):
    """اتصال اولیه (یا دوباره) برقرار نشد؛ معادل قطعی قرمز؛ به‌صورت transition ثبت می‌شود"""
    global _mqtt_down
    if not _mqtt_down:
        _mqtt_down = True
        send_log("error", "connected error ***")
    mark_data_arrived()


def on_disconnect(client, userdata, rc):
    """قطع ناگهانی اتصال (مثلاً متوقف‌شدن کانتینر) را فوراً و قرمز گزارش می‌کند"""
    global _mqtt_down
    if rc != 0:  # rc==0 یعنی قطعِ خواسته‌شده توسط خود کلاینت
        _mqtt_down = True
        send_log("error", "connected error ***")
    mark_data_arrived()  # تا لوپِ سکوت بلافاصله وضعیت DB را هم چک کند


def on_message(client, userdata, msg):
    mark_data_arrived()
    try:
        payload = msg.payload.decode()
        ### DRIVER - Added by AI START: route driver messages to separate queue
        if msg.topic.startswith("mine/driver/"):
            msg_queue_driver.put_nowait(payload)
        else:
            msg_queue.put_nowait(payload)
        ### DRIVER - Added by AI END: route driver messages to separate queue
    except queue.Full:
        send_log(TYPE, "⚠️ [CRITICAL] Queue is FULL!")
    except Exception as e:
        send_log(TYPE, f"❌ [MQTT ERROR] {e}")


if __name__ == "__main__":
    server = mqtt.Client()
    server.reconnect_delay_set(min_delay=0.5, max_delay=5)
    server.on_connect = on_connect
    server.on_message = on_message
    server.on_disconnect = on_disconnect
    server.on_connect_fail = on_connect_fail
    mqtt_client_ref = server

    threading.Thread(target=monitor_connection_loop, daemon=True).start()

    threads = []
    for i in range(MAX_THREADS):
        t = threading.Thread(target=worker_thread)
        t.daemon = True
        t.start()
        threads.append(t)
    ### DRIVER - Added by AI START: start worker threads for driver messages
    for i in range(MAX_THREADS):
        t = threading.Thread(target=worker_thread_driver)
        t.daemon = True
        t.start()
        threads.append(t)
    ### DRIVER - Added by AI END: start worker threads for driver messages
    send_log(TYPE, f"🧵 {MAX_THREADS} Worker Threads started.")

    try:
        while True:
            try:
                server.connect(MQTT_BROKER, MQTT_PORT, 60)
                send_log(TYPE, "📡 Starting MQTT Loop...")
                server.loop_forever()
                break
            except KeyboardInterrupt:
                raise
            except Exception:
                on_connect_fail(server, None)
                send_log(TYPE, "🔄 MQTT Broker is down; waiting to reconnect...")
                time.sleep(2)
    except KeyboardInterrupt:
        send_log(TYPE, "\n🛑 Stopping system...")
    finally:
        send_log(TYPE, "🧹 Cleaning up...")
        for _ in range(MAX_THREADS):
            msg_queue.put(None)
        ### DRIVER - Added by AI START: stop driver worker threads
        for _ in range(MAX_THREADS):
            msg_queue_driver.put(None)
        ### DRIVER - Added by AI END: stop driver worker threads
        for t in threads:
            t.join()
        db_pool.closeall()
        send_log(TYPE, "👋 Done.")









