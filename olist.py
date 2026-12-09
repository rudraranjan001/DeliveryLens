"""Build an isolated staging database directly from Olist's Kaggle ZIP."""
import csv
import json
from datetime import datetime
from decimal import Decimal
from io import TextIOWrapper
from zipfile import ZipFile

TABLES = ("olist_orders", "olist_customers", "olist_items", "olist_events")


def rows(archive, name):
    with TextIOWrapper(archive.open(f"olist_{name}_dataset.csv"), encoding="utf-8-sig") as stream:
        yield from csv.DictReader(stream, strict=True)


def cents(value):
    amount = Decimal(value) * 100
    if amount != int(amount) or amount < 0:
        raise ValueError("Invalid BRL amount")
    return int(amount)


def load_olist(db, path):
    db.execute("PRAGMA foreign_keys=ON")
    with ZipFile(path) as archive, db:
        db.execute("BEGIN IMMEDIATE")
        for table in ("olist_events", "olist_items", "olist_orders", "olist_customers", "olist_rejected"):
            db.execute(f"DROP TABLE IF EXISTS {table}")
        db.execute("""CREATE TABLE olist_customers(
            customer_id TEXT PRIMARY KEY CHECK(length(customer_id)>0), customer_unique_id TEXT NOT NULL,
            city TEXT NOT NULL, state TEXT NOT NULL)""")
        db.execute("""CREATE TABLE olist_orders(
            order_id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES olist_customers,
            status TEXT NOT NULL, purchased_at TEXT NOT NULL, estimated_delivery TEXT NOT NULL)""")
        db.execute("""CREATE TABLE olist_items(
            order_id TEXT REFERENCES olist_orders, item_no INTEGER CHECK(item_no>0), product_id TEXT, seller_id TEXT,
            price_centavos INTEGER, freight_centavos INTEGER, PRIMARY KEY(order_id,item_no))""")
        db.execute("""CREATE TABLE olist_events(
            order_id TEXT REFERENCES olist_orders, event_type TEXT, occurred_at TEXT NOT NULL,
            PRIMARY KEY(order_id,event_type))""")
        db.execute("CREATE TABLE olist_rejected(source TEXT,line_no INTEGER,reason TEXT,raw_record TEXT)")
        db.executemany("INSERT INTO olist_customers VALUES(?,?,?,?)", (
            (r["customer_id"], r["customer_unique_id"], r["customer_city"], r["customer_state"])
            for r in rows(archive, "customers")))
        for line, r in enumerate(rows(archive, "orders"), 2):
            key = r["order_id"]
            if not key or not r["order_status"]:
                raise ValueError(f"Missing key or status at order line {line}")
            datetime.fromisoformat(r["order_estimated_delivery_date"])
            purchase = datetime.fromisoformat(r["order_purchase_timestamp"])
            db.execute("INSERT INTO olist_orders VALUES(?,?,?,?,?)",
                       (key, r["customer_id"], r["order_status"], r["order_purchase_timestamp"],
                        r["order_estimated_delivery_date"]))
            for kind, field in (("shipped", "order_delivered_carrier_date"),
                                ("delivered", "order_delivered_customer_date")):
                stamp = r[field]
                if not stamp:
                    if kind != "delivered" or r["order_status"] != "delivered":
                        continue
                    reason = "Delivered status without delivery timestamp"
                elif datetime.fromisoformat(stamp) < purchase:
                    reason = kind + " timestamp before purchase"
                elif kind == "delivered" and r["order_delivered_carrier_date"] and datetime.fromisoformat(r["order_delivered_carrier_date"]) > datetime.fromisoformat(stamp):
                    reason = "Delivery before carrier handoff"
                else:
                    db.execute("INSERT INTO olist_events VALUES(?,?,?)", (key, kind, stamp))
                    continue
                db.execute("INSERT INTO olist_rejected VALUES(?,?,?,?)",
                           ("olist_orders_dataset.csv", line, reason, json.dumps(r)))
        db.executemany("INSERT INTO olist_items VALUES(?,?,?,?,?,?)", (
            (r["order_id"], int(r["order_item_id"]), r["product_id"], r["seller_id"],
             cents(r["price"]), cents(r["freight_value"])) for r in rows(archive, "order_items")))
        counts = [db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                  for table in (*TABLES, "olist_rejected")]
        if not all(counts[:3]):
            raise ValueError("Incomplete Olist snapshot")
        cutoff = db.execute("SELECT date(max(purchased_at)) FROM olist_orders").fetchone()[0]
        return (counts[0], counts[3], counts[4]), cutoff
