import paho.mqtt.client as mqtt
import time

# تنظیمات اتصال
broker_address = "localhost" # یا آی‌پی سرور شما
client_id = "subscriber_123" # یک شناسه منحصر به فرد برای این کلاینت
client = mqtt.Client(client_id=client_id)

# تابع callback هنگام دریافت پیام
def on_message(client, userdata, msg):
    print(f"Received message on topic {msg.topic}: {msg.payload.decode()}")

# تابع callback هنگام اتصال موفق
def on_connect(client, userdata, flags, rc):
    if rc == 0:
        print("Connected successfully to MQTT Broker!")
        client.subscribe("mine/sensor/temp") # سابسکرایب به موضوع مورد نظر
    else:
        print("Connection failed with code", rc)

client.on_connect = on_connect
client.on_message = on_message

client.connect(broker_address, 1883)

print("Starting subscriber...")
client.loop_forever() # حلقه بی‌نهایت برای دریافت پیام‌ها
