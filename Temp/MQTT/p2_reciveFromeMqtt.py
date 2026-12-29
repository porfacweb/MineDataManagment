import datetime
import paho.mqtt.client as mqtt
import time
import json
import os
import sys

# --- Configuration ---
BROKER_ADDRESS = "localhost"
PORT = 1883
TOPIC = "mine/sensor/temp"

# --- Message Status Management (Very Important) ---
# This dictionary acts as a local database.
# Key: Message ID (The real MID from paho) | Value: Message Content
pending_acks = {}
sequence_counter = 0


# این قطعه کد قابلیت رنگ را در CMD ویندوز فعال می‌کند
if sys.platform == "win32":
    os.system('')
    
# تعریف کدهای رنگ برای راحتی کار
RED = '\033[31m'
GREEN = '\033[32m'
YELLOW = '\033[33m'
BLUE = '\033[34m'
RESET = '\033[0m'  # بسیار مهم: برای بازگشت به رنگ سفید معمولی



def on_connect(client, userdata, flags, rc):
    if rc == 0:
        print(f"{YELLOW}🟢 Connected to EMQ. Checking for pending messages...")
        # As soon as connected, attempt to resend messages that were not acknowledged
        resend_pending_messages(client)
    else:
        print(f"{BLUE}🔴 Connection error: {rc}")


def on_publish(client, userdata, mid):
    """
    This function is executed when an ACK is received from EMQ.
    'mid' is exactly the identifier Python assigned to that message.
    """
    if mid in pending_acks:
        print(f"{RED}✅ [ACK Received] Message with ID {mid} successfully acknowledged. Removing from pending queue.")
        del pending_acks[mid]  # Finds and deletes exactly that message
    else:
        print(f"⚠️ Message {mid} acknowledged but was not in the pending list (likely a duplicate).")


def resend_pending_messages(client):
    """Resend messages that did not receive an ACK before disconnection"""
    if not pending_acks:
        return

    print(f"{BLUE}🔄 Attempting to resend {len(pending_acks)} pending messages...")
    for msg_id, payload in list(pending_acks.items()):
        try:
            # Attempt to resend
            # Note: resending will trigger on_publish when ACK arrives
            client.publish(TOPIC, json.dumps(payload), qos=2)
        except Exception as e:
            print(f"❌ Error while resending {msg_id}: {e}")


# Create client
client = mqtt.Client(client_id="Mine_Worker_01", clean_session=False)
client.on_connect = on_connect
client.on_publish = on_publish

client.connect(BROKER_ADDRESS, PORT, keepalive=60)
client.loop_start()

try:
    while True:
        sequence_counter += 1
        # Note: sequence_counter is used inside the payload for your own tracking,
        # but we will use msg_info.mid for the pending_acks dictionary to ensure synchronization.

        data = {
            "message_id": f"msg_{sequence_counter}",
            "sequence": sequence_counter,
            "timestamp": str(datetime.datetime.now()),
            "sensor_id": "python_test_unit",
            "temp": int(round(25.0 + (sequence_counter % 10), 2)),
            "rpm": 1200 + (sequence_counter * 5),
            "status": "active"
        }

        # 2. Attempt to send
        try:
            # Send message and capture the message info object
            msg_info = client.publish(TOPIC, json.dumps(data), qos=2)

            # 1. Wait a tiny bit for the library to assign the mid (usually instant)
            # and then save using the REAL mid assigned by the library
            real_mid = msg_info.mid

            # Save in "Waiting for ACK" list using the ACTUAL mid from the library
            pending_acks[real_mid] = data
            print(f"{GREEN}📦 Message sent with MID {real_mid}. (Waiting for ACK. Queue size: {len(pending_acks)})")

        except Exception as e:
            print(f"❌ Error sending message: {e}")

        time.sleep(5)  # Interval between data generation

except KeyboardInterrupt:
    print("🛑 Stopped by user")
finally:
    client.disconnect()
    client.loop_stop()
