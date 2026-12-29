import json
import paho.mqtt.client as mqtt
import psycopg2
from psycopg2 import pool  # استفاده از پول برای سرعت بالا بدون ایجاد مشکل در ACK

# --- تنظیمات ---
type='sensor'#Data stream
# type='gpc'#Data frame
MQTT_TOPIC_IN = f"mine/{type}/#"#temp
DB_CONFIG = {
    "dbname": "mine", "user": "postgres", "password": "66@Mehr$999",
    "host": "192.168.0.50", "port": "5432"
}

# ایجاد یک Pool از اتصالات. این کار باعث می‌شود اتصال همیشه باز باشد و سرعت بسیار بالا برود.
# اما چون هر پیام یک اتصال از پول می‌گیرد، مشکل Retry کلاینت حل می‌شود.
try:
    db_pool = psycopg2.pool.SimpleConnectionPool(1, 20, **DB_CONFIG)
    print("✅ Database Connection Pool Created")
except Exception as e:
    print(f"❌ Failed to create pool: {e}")
    exit()


def process_message(client, payload):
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

        # گرفتن یک اتصال آماده از Pool (بسیار سریع‌تر از connect کردن مجدد)
        conn = db_pool.getconn()
        cur = conn.cursor()

        insert_query = """
            INSERT INTO ecu (message_id, device_id, metric_id, value_n, value_s, created_at_ad, sequence)			
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (message_id) DO NOTHING;
        """
        cur.execute(insert_query, (message_id, device_id, metric_id, value_n, value_s, created_at_ad, sequence))

        conn.commit()  # ثبت در دیتابیس
        rows_affected = cur.rowcount
        cur.close()

        # دقیقاً همان منطق شما: ارسال ACK بلافاصله بعد از Commit
        if rows_affected > 0:
            ack_payload = json.dumps({"message_id": message_id, "status": "COMMITTED"})
            client.publish(f"mine/ack/{device_id}", ack_payload, qos=1)
            print(f"🚀 [SUCCESS] {message_id} committed and ACK sent. *** metric_id={metric_id} ***** value_n={value_n} ***** value_s={value_s}")
        else:
            print(f"ℹ️ [INFO] {message_id} already exists (Duplicate).")

    except Exception as e:
        print(f"❌ [ERROR] {e}")
        if conn:
            conn.rollback()
    finally:
        if conn:
            # برگرداندن اتصال به Pool (بستن اتصال نیست، فقط برای استفاده بعدی آماده می‌شود)
            db_pool.putconn(conn)


def on_connect(client, userdata, flags, rc):
    print("Connected to Broker")
    client.subscribe(MQTT_TOPIC_IN, qos=2)


def on_message(client, userdata, msg):
    process_message(client, msg.payload.decode())


if __name__ == "__main__":
    server = mqtt.Client()
    server.on_connect = on_connect
    server.on_message = on_message
    server.connect("localhost", 1883, 60)
    server.loop_forever()
