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
udp_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)


def load_config():
    if len(sys.argv) > 1:
        config_path = sys.argv[1]
    else:
        config_path = os.path.join(os.path.dirname(__file__), 'config.json')

    with open(config_path, 'r') as f:
        return json.load(f)


config = load_config()


def send_log(log_type, message):
    payload = f"{log_type}|{message}"
    try:
        udp_socket.sendto(
            payload.encode('utf-8'),
            (LOG_SERVER_IP, int(config['socket_port']))
        )
    except Exception:
        pass

    print(message)


TYPE = config.get("mqtt_type", "")
MQTT_BROKER = config.get("mqtt_broker", "localhost")
MQTT_PORT = int(config.get("mqtt_port", 1883))


DB_CONFIG = {
    "dbname": config.get("db_name", "mine"),
    "user": config.get("db_user", "postgres"),
    "password": config.get("db_pass", "66@Mehr$999"),
    "host": config.get("db_host", "localhost"),
    "port": config.get("port", "5432")
}


if "db_port" in config:
    DB_CONFIG["port"] = config["db_port"]


MQTT_TOPIC_IN = f"mine/{TYPE}/+/history/cmd"

MAX_THREADS = 10
QUEUE_SIZE = 1000
POOL_MIN = 5
POOL_MAX = 20


msg_queue = queue.Queue(maxsize=QUEUE_SIZE)
mqtt_client_ref = None


try:
    db_pool = psycopg2.pool.ThreadedConnectionPool(
        POOL_MIN,
        POOL_MAX,
        **DB_CONFIG
    )

    send_log(TYPE, "✅ Threaded Database Connection Pool Created using Config")

except Exception as e:
    send_log(TYPE, f"❌ Failed to create pool: {e}")
    exit()



def process_message_logic(payload):
    conn = None
    try:
        batch = json.loads(payload)
        batch_id = batch["batch_id"]
        device_id = batch["device_id"]
        items = batch["items"]
        first_sequence = batch["first_sequence"]
        last_sequence = batch["last_sequence"]
        expected_count = batch["count"]
        received_count = len(items)
        now = datetime.now(timezone.utc)
        conn = db_pool.getconn()
        cur = conn.cursor()
        #بررسی اینکه تعداد بچ درست هست
        if received_count != expected_count:
            raise Exception("Batch incomplete")
        # بررسی ترتیب بچ درست هست
        sequences = [
            item["sequence"]
            for item in items
        ]
        sequences.sort()
        expected_sequences = list(range(first_sequence,last_sequence + 1))
        if sequences != expected_sequences:
            raise Exception("Sequence gap detected")
        rows_affected = 0

        if TYPE == "sensor":
            insert_query = """
                INSERT INTO ecu (message_id,device_id,metric_id,value_n,value_s,created_at_ad,sequence,server_timestamp) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)ON CONFLICT (message_id) DO NOTHING;"""
            for data in items:
                message_id = data["message_id"]
                metric_id = data["metric_id"]
                value_n = data["value_n"]
                value_s = data["value_s"]
                created_at_ad = data["created_at_ad"]
                sequence = data["sequence"]
                cur.execute(insert_query,(message_id,device_id,metric_id,value_n,value_s,created_at_ad,sequence,now))
                if cur.rowcount > 0:
                    rows_affected += cur.rowcount
                    # rows_affected += 1
                    update_ecu_current(cur,device_id,metric_id,value_n,value_s,created_at_ad,now,sequence)
        elif TYPE == "gps":
            insert_query = """
                        INSERT INTO gps (device_id,latitude,longitude,altitude,speed,heading,satellites_count,accuracy,created_at,sequence,message_id,server_timestamp)
                        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)ON CONFLICT (message_id) DO NOTHING;"""
            for data in items:
                    message_id = data["message_id"]
                    latitude = data["latitude"]
                    longitude = data["longitude"]
                    altitude = data["altitude"]
                    speed = data["speed"]
                    heading = data["heading"]
                    satellites_count = data["satellites_count"]
                    accuracy = data["accuracy"]
                    created_at = data["created_at"]
                    sequence = data["sequence"]
                    cur.execute(insert_query,(device_id,latitude,longitude,altitude,speed,heading,satellites_count,accuracy,created_at,sequence,message_id,now))
                    rows_affected += cur.rowcount
            # ثبت کل Batch در یک تراکنش
        conn.commit()
        cur.close()
        # ACK فقط برای کل Batch
        ack_payload = json.dumps(
            {
                "batch_id": batch_id,
                "status": "COMMITTED"
            }
        )
        mqtt_client_ref.publish(
            f"mine/{TYPE}/{device_id}/ack",
            ack_payload,
            qos=1
        )
        send_log(TYPE,f"🚀 Batch {batch_id} committed | rows={rows_affected}/{len(items)}")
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
        send_log(
            TYPE,
            f"✅ Connected to Broker: {MQTT_BROKER}"
        )
        client.subscribe(
            MQTT_TOPIC_IN,
            qos=2
        )
    else:
        send_log(
            TYPE,
            f"❌ Connection failed with code {rc}"
        )


def on_message(client, userdata, msg):
    try:
        payload = msg.payload.decode()
        msg_queue.put_nowait(payload)
    except queue.Full:
        send_log(TYPE,"⚠️ [CRITICAL] Queue is FULL!")
    except Exception as e:
        send_log(TYPE,f"❌ [MQTT ERROR] {e}")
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
    send_log(TYPE,f"🧵 {MAX_THREADS} Worker Threads started.")
    try:
        server.connect(MQTT_BROKER,MQTT_PORT,60)
        send_log(TYPE,"📡 Starting MQTT Loop...")
        server.loop_forever()
    except KeyboardInterrupt:
        send_log(TYPE,"\n🛑 Stopping system...")
    except Exception as e:
        send_log(TYPE,f"❌ Main Loop Error: {e}")
    finally:
        send_log(TYPE,"🧹 Cleaning up...")
        for _ in range(MAX_THREADS):
            msg_queue.put(None)
        for t in threads:
            t.join()
        db_pool.closeall()
        send_log(TYPE,"👋 Done.")



def update_ecu_current(cur,device_id,metric_id,value_n,value_s,created_at_ad,server_timestamp,sequence):
    update_query = """
    INSERT INTO ecu_current(device_id,metric_id,value_n,value_s,created_at_ad,server_timestamp,sequence)VALUES(%s,%s,%s,%s,%s,%s,%s)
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
    cur.execute(update_query,(device_id,metric_id,value_n,value_s,created_at_ad,server_timestamp,sequence))




def publish_ecu_current(device_id):
        conn = None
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
                    "value_n": row[1],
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
