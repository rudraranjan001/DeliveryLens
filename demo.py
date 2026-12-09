"""Generate a reproducible set of fictional Indian retail shipments."""
import csv
import json
import random
from datetime import date, timedelta
from pathlib import Path


def generate(folder, count=5000):
    folder.mkdir(parents=True, exist_ok=True)
    rng = random.Random(42)
    events = []
    with (folder / "orders.csv").open("w", newline="", encoding="utf8") as file:
        writer = csv.writer(file)
        writer.writerow("order_id city carrier ordered promised amount_inr".split())
        for i in range(count):
            key = f"O{i:06d}"
            city = rng.choice(["Pune", "Delhi", "Mumbai", "Bengaluru", "Hyderabad"])
            carrier = rng.choice(["SwiftBox", "ParcelBee", "BlueCart"])
            day = date(2026, 6, 1) + timedelta(days=rng.randrange(30))
            due = day + timedelta(days=rng.randint(2, 5))
            row = [key, city, carrier, day, due, rng.randint(150, 8000)]
            writer.writerow(row)
            events.append(dict(order_id=key, status="shipped", day=str(day + timedelta(days=1))))
            risk = 0.42 if (city, carrier) == ("Pune", "ParcelBee") else 0.12
            delay = rng.randint(1, 4) if rng.random() < risk else rng.choice([-1, 0])
            arrival = due + timedelta(days=delay)
            if arrival <= date(2026, 7, 1):
                events.append(dict(order_id=key, status="delivered", day=str(arrival)))
        writer.writerow(row)
        writer.writerow(["BAD", "Pune", "BlueCart", day, due, -5])
    events.extend([events[0], dict(order_id="UNKNOWN", status="shipped", day=str(day))])
    rng.shuffle(events)
    with (folder / "events.jsonl").open("w", encoding="utf8") as file:
        for event in events:
            print(json.dumps(event), file=file)
        print("{broken", file=file)


if __name__ == "__main__":
    generate(Path(__file__).resolve().parent / "demo")
