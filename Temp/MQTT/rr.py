import paho.mqtt.client as mqtt

# استفاده از نسخه جدید Callback API
def on_connect(client, userdata, flags, rc, properties=None):
    if rc == 0:
        print("Connected successfully!")
        client.subscribe("mine/sensor/temp")
    else:
        print(f"Failed to connect, return code {rc}")

def on_message(client, userdata, msg):
    print(f"Message received: {msg.payload.decode()}")

# تعریف کلاینت با نسخه جدید
client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION1, client_id="sub_android_monitor")
client.on_connect = on_connect
client.on_message = on_message

# حتما از آی‌پی واقعی استفاده کنید
client.connect("127.0.0.1", 1883, 60)

client.loop_forever()