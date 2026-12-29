from datetime import datetime, timezone

import paho.mqtt.client as mqtt
import psycopg2
from psycopg2 import pool
import threading
import queue
import socket
import sys
import os
import json


# --- تنظیمات لاگینگ گرافیکی ---
LOG_SERVER_IP = "127.0.0.1"
# LOG_SERVER_PORT = 9999
udp_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)


def load_config():
    # اگر نام فایل کانفیگ از طریق GUI ارسال شده باشد (مثلاً config_sensor.json)
    if len(sys.argv) > 1:
        config_path = sys.argv[1]
    else:
        # در غیر این صورت از فایل پیش‌فرض استفاده کن
        config_path = os.path.join(os.path.dirname(__file__), 'config.json')

    with open(config_path, 'r') as f:
        return json.load(f)

config = load_config()


def send_log(log_type, message):
    payload = f"{log_type}|{message}"
    try:
        udp_socket.sendto(payload.encode('utf-8'), (LOG_SERVER_IP, int(config['socket_port'])))#LOG_SERVER_PORT
    except Exception:
        pass
    print(message)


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

# --- تنظیمات اصلی سیستم ---
MQTT_TOPIC_IN = f"mine/{TYPE}/+/history/cmd"##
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



def update_ecu_current(cur,message_id,device_id,metric_id,value_n,value_s,created_at_ad,server_timestamp,sequence):
    update_query = """
    INSERT INTO ecu_current(message_id,device_id,metric_id,value_n,value_s,created_at_ad,server_timestamp,sequence)VALUES(%s,%s,%s,%s,%s,%s,%s,%s)
    ON CONFLICT (device_id, metric_id)
    DO UPDATE
    SET
        value_n = EXCLUDED.value_n,
        value_s = EXCLUDED.value_s,
        created_at_ad = EXCLUDED.created_at_ad,
        server_timestamp = EXCLUDED.server_timestamp,
        sequence = EXCLUDED.sequence
    WHERE ecu_current.sequence < EXCLUDED.sequence;
    """
    cur.execute(update_query,(message_id,device_id,metric_id,value_n,value_s,created_at_ad,server_timestamp,sequence))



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

            cur.execute("""SELECT device_id, latitude,longitude,altitude,speed,heading,satellites_count,accuracy,created_at,sequence,message_id,server_timestamp
                FROM gps WHERE device_id = %s ORDER BY sequence DESC LIMIT 1;""", (device_id,))#created_at DESC,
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
            cur.execute(insert_query, (message_id, device_id, metric_id, value_n, value_s, created_at_ad, sequence,now))
            update_ecu_current(cur, message_id, device_id, metric_id, value_n, value_s, created_at_ad, now, sequence)
            publish_ecu_current(device_id)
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
            publish_ecu_current(device_id)
        rows_affected = cur.rowcount
        conn.commit()
        cur.close()

        if rows_affected > 0:
            ack_payload = json.dumps({"message_id": message_id, "status": "COMMITTED"})
            mqtt_client_ref.publish(f"mine/{TYPE}/{device_id}/ack", ack_payload, qos=1)
            send_log(TYPE, f"🚀 [SUCCESS] {message_id} |")# metric={metric_id} | value={value_n}
        else:
            send_log(TYPE, f"ℹ️ [DUPLICATE] {message_id} already exists.")

    except Exception as e:
        send_log(TYPE, f"❌ [DB ERROR] {e}")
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








