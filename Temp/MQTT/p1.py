import datetime

import paho.mqtt.client as mqtt
import time
import json

# تنظیمات اتصال
broker_address = "localhost" # یا آی‌پی سرور شما
client = mqtt.Client()
client.connect(broker_address, 1883)

print("شروع ارسال داده سنسور...")

# ارسال داده به صورت مداوم
try:
    i=0
    while True:
        i=i+1
        # payload = "25.5" # داده فرضی سنسور
        # ایجاد دیکشنری داده
        data = {
            "timestamp": str(datetime.datetime.now()),
            "sensor_id": f"python_publisher {i}",
            "status": "active"
        }
        payload = json.dumps(data)
        client.publish("mine/sensor/temp", payload)
        print(f"data {payload} is sended")
        time.sleep(5) # هر ۵ ثانیه یکبار ارسال شود
except KeyboardInterrupt:
    client.disconnect()