import json
import paho.mqtt.client as mqtt
import psycopg2

# --- تنظیمات ---
MQTT_BROKER = "localhost"
MQTT_PORT = 1883
MQTT_TOPIC_IN = "mine/sensor/temp"
DB_CONFIG = {
    "dbname": "mine",
    "user": "postgres",
    "password": "66@Mehr$999",
    "host": "192.168.0.50",
    "port": "5432"
}


def get_db_connection():
    return psycopg2.connect(**DB_CONFIG)


def process_message(client, payload):
    conn = None
    try:
        data = json.loads(payload)

        # استخراج فیلدها دقیقاً طبق ساختار شما
        # message_id = data['message_id']
        # seq = data['sequence']
        # metric_id = data['sensor_id']
        # temp = data['temp']
        # rpm = data['rpm']
        # status = data['status']

        message_id = data['message_id']
        device_id = data['device_id']
        metric_id = data['metric_id']
        value_n = data['value_n']
        value_s = data['value_s']
        created_at_ad = data['created_at_ad']
        sequence = data['sequence']
        conn = get_db_connection()
        cur = conn.cursor()

        # کوئری دقیق با فیلدهای شما + Idempotency
        # insert_query = """
        #     INSERT INTO ecu_temp (message_id, sequence, sensor_id, temp, rpm, status)
        #     VALUES (%s, %s, %s, %s, %s, %s)
        #     ON CONFLICT (message_id) DO NOTHING;
        # """


        # کوئری دقیق با فیلدهای شما + Idempotency
        insert_query = """
            INSERT INTO ecu (message_id, device_id, metric_id, value_n, value_s, created_at_ad,sequence)			
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (message_id) DO NOTHING;
        """
        cur.execute(insert_query, (message_id, device_id, metric_id, value_n, value_s, created_at_ad,sequence))

        rows_affected = cur.rowcount
        conn.commit()
        cur.close()
        conn.close()

        if rows_affected > 0:
            print(f"[SUCCESS] New Data Stored: ID={message_id}")
        else:
            print(f"[DUPLICATE] Ignored: ID={message_id}")

        # ارسال ACK به تاپیک اختصاصی کامیون (بسیار مهم برای تضمین End-to-End)
        ack_payload = json.dumps({"message_id": message_id, "status": "COMMITTED"})
        client.publish(f"mine/ack/{device_id}", ack_payload, qos=1)
        return True

    except Exception as e:
        print(f"[ERROR] Failed to process: {e}")
        if conn:
            conn.rollback()
            conn.close()
        return False


def on_connect(client, userdata, flags, rc):
    print(f"Backend connected. Subscribing to {MQTT_TOPIC_IN}")
    client.subscribe(MQTT_TOPIC_IN, qos=2)


def on_message(client, userdata, msg):
    process_message(client, msg.payload.decode())


if __name__ == "__main__":
    server = mqtt.Client()
    server.on_connect = on_connect
    server.on_message = on_message
    server.connect(MQTT_BROKER, MQTT_PORT, 60)
    print("Backend Service is running...")
    server.loop_forever()
