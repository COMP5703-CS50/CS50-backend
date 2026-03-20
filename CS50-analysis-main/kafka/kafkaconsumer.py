from confluent_kafka import Consumer

c = Consumer(
    {
        "bootstrap.servers": "localhost:9092",
        "group.id": "debug-consumer",
        "auto.offset.reset": "latest",
    }
)

c.subscribe(["financial-prices"])

print("Waiting for messages...")
while True:
    msg = c.poll(5.0)
    if msg is None:
        continue
    if msg.error():
        print("Error:", msg.error())
        continue
    print("KEY:", msg.key().decode() if msg.key() else None)
    print("VAL:", msg.value().decode())
