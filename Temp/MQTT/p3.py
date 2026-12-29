import json
import time
import uuid
import paho.mqtt.client as mqtt

# --- تنظیمات ---
MQTT_BROKER = "localhost"
MQTT_PORT = 1883
SENSOR_ID = "TRUCK_001"
PUB_TOPIC = "mine/sensor/temp"
SUB_TOPIC = f"mine/ack/{SENSOR_ID}"

pending_acks = {}
# اضافه شده: پرچم برای تشخیص وضعیت اتصال جهت ارسال فوری
is_connected = False


def on_connect(client, userdata, flags, rc):
    global is_connected
    if rc == 0:
        print("✅ Connected to MQTT Broker!")
        is_connected = True
        client.subscribe(SUB_TOPIC, qos=1)

        # --- تغییر استاندارد: به محض اتصال، پیام‌های باقی‌مانده را فوراً ارسال کن ---
        if pending_acks:
            print(f"🚀 Connection restored! Flushing {len(pending_acks)} pending messages...")
            for m_id, info in list(pending_acks.items()):
                print(f"🔄 [FLUSHING] Resending Seq={info['payload']['sequence']}, ID={m_id}")
                client.publish(PUB_TOPIC, json.dumps(info['payload']), qos=2)
                info['sent_at'] = time.time()  # آپدیت زمان برای مدیریت در حلقه اصلی
    else:
        is_connected = False
        print(f"❌ Connection failed with code {rc}")


def on_disconnect(client, userdata, rc):
    global is_connected
    is_connected = False
    print("🔌 Disconnected from broker")


def on_message(client, userdata, msg):
    payload = json.loads(msg.payload.decode())
    msg_id = payload['message_id']
    if msg_id in pending_acks:
        print(f"✅ [DB CONFIRMED] Message {msg_id} saved in Postgres.")
        del pending_acks[msg_id]


def run_truck():
    global is_connected
    client = mqtt.Client()
    client.on_connect = on_connect
    client.on_message = on_message
    client.on_disconnect = on_disconnect  # اضافه شده برای مانیتورینگ دقیق‌تر
    client.connect(MQTT_BROKER, MQTT_PORT, 60)
    client.loop_start()

    sequence_counter = 0

    try:
        while True:
            # --- بخش ۱: ارسال پیام‌های جدید ---
            sequence_counter += 1
            msg_id = str(uuid.uuid4())

            payload = {
                "message_id": msg_id,
                "sequence": sequence_counter,
                "sensor_id": SENSOR_ID,
                "temp": 42.5 + (time.time() % 3),
                "rpm": 1800 + int(time.time() % 200),
                "status": "OPERATIONAL"
            }

            print(f"📤 Sending Seq={sequence_counter}, ID={msg_id}")
            pending_acks[msg_id] = {
                "payload": payload,
                "sent_at": time.time()
            }

            # فقط اگر متصل بودیم publish کن (برای جلوگیری از خطا در برخی نسخه‌ها)
            if is_connected:
                client.publish(PUB_TOPIC, json.dumps(payload), qos=2)
            else:
                print(f"⚠️ Not connected. Message {msg_id} stored for later.")

            # --- بخش ۲: مدیریت پیام‌های قدیمی و ارسال مجدد (Resend Logic) ---
            now = time.time()
            for m_id, info in list(pending_acks.items()):
                # اگر زمان از ۱۰ ثانیه گذشته بود
                if now - info['sent_at'] > 10:
                    if is_connected:
                        print(f"🔄 [RETRYING] Resending Seq={info['payload']['sequence']}, ID={m_id}")
                        client.publish(PUB_TOPIC, json.dumps(info['payload']), qos=2)
                        pending_acks[m_id]['sent_at'] = now
                    else:
                        # اگر هنوز وصل نشده، فقط زمان را آپدیت نمی‌کنیم تا در چرخه بعدی دوباره چک شود
                        pass

            time.sleep(5)

    except KeyboardInterrupt:
        client.disconnect()


if __name__ == "__main__":
    run_truck()
