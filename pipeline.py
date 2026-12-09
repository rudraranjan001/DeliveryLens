"""Load a full snapshot into SQLite or a dedicated PostgreSQL schema."""
import argparse
import csv
import json
import os
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FIELDS = "order_id city carrier ordered promised amount_inr".split()


def parse(folder, cutoff):
    orders, events, rejects = {}, {}, []

    def reject(source, number, reason, raw):
        rejects.append((source, number, reason, raw))

    with (folder / "orders.csv").open(encoding="utf-8-sig", newline="") as file:
        reader = csv.reader(file, strict=True)
        if next(reader, None) != FIELDS:
            raise ValueError("Unexpected orders.csv header")
        for row in reader:
            try:
                key, city, carrier, start, due, amount = map(str.strip, row)
                start, due, amount = date.fromisoformat(start), date.fromisoformat(due), int(amount)
                if not all([key, city, carrier]) or any("\x00" in v for v in row):
                    raise ValueError("invalid identifier or dimension")
                if not 0 < amount <= 2147483647:
                    raise ValueError("invalid amount")
                if start > cutoff or due < start:
                    raise ValueError("invalid order dates")
                if key in orders:
                    raise ValueError("duplicate order")
                orders[key] = city, carrier, start, due, amount
            except ValueError as error:
                reject("orders.csv", reader.line_num, str(error), json.dumps(row))
    if not orders:
        raise ValueError("No valid orders, preserving previous snapshot")

    with (folder / "events.jsonl").open(encoding="utf8") as file:
        for number, raw in enumerate(file, 1):
            try:
                item = json.loads(raw)
                if not isinstance(item, dict) or not all(
                    isinstance(item.get(k), str) for k in ("order_id", "status", "day")
                ):
                    raise ValueError("invalid event fields")
                key, status = item["order_id"].strip(), item["status"]
                day = date.fromisoformat(item["day"])
                if key not in orders:
                    raise ValueError("unknown order")
                if status not in ("shipped", "delivered"):
                    raise ValueError("unknown status")
                if not orders[key][2] <= day <= cutoff:
                    raise ValueError("event outside snapshot")
                if (key, status) in events:
                    raise ValueError("duplicate event")
                events[key, status] = day, number, raw.strip()
            except ValueError as error:
                reject("events.jsonl", number, str(error), raw.strip().replace("\x00", "\\0"))
    for key in orders:
        ship = events.get((key, "shipped"))
        arrival = events.get((key, "delivered"))
        if ship and arrival and arrival[0] < ship[0]:
            reject("events.jsonl", arrival[1], "delivery before shipping", arrival[2])
            del events[key, "delivered"]
    return orders, events, rejects


def load(db, folder, cutoff, postgres=False):
    orders, events, rejects = parse(folder, cutoff)
    cities = {name: i for i, name in enumerate(sorted({v[0] for v in orders.values()}), 1)}
    carriers = {name: i for i, name in enumerate(sorted({v[1] for v in orders.values()}), 1)}
    cur = db.cursor()

    def insert(table, width, rows):
        params = ",".join(["%s" if postgres else "?"] * width)
        cur.executemany(f"INSERT INTO {table} VALUES ({params})", rows)

    try:
        if postgres:
            cur.execute("CREATE SCHEMA IF NOT EXISTS delivery_lens")
            cur.execute("SET search_path TO delivery_lens")
        else:
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("BEGIN IMMEDIATE")
        for statement in (ROOT / "warehouse.sql").read_text().split(";"):
            if statement.strip():
                cur.execute(statement)
        for table in ("fact_event", "fact_order", "dim_city", "dim_carrier", "rejected", "current_snapshot"):
            cur.execute(f"DELETE FROM {table}")
        insert("current_snapshot", 1, [(cutoff.isoformat(),)])
        insert("dim_city", 2, [(i, name) for name, i in cities.items()])
        insert("dim_carrier", 2, [(i, name) for name, i in carriers.items()])
        insert("fact_order", 6, [
            (key, cities[c], carriers[t], start.isoformat(), due.isoformat(), amount)
            for key, (c, t, start, due, amount) in orders.items()
        ])
        insert("fact_event", 3, [(k, s, v[0].isoformat()) for (k, s), v in events.items()])
        insert("rejected", 4, rejects)
        counts = len(orders), len(events), len(rejects)
        insert("run_history(snapshot_day,orders,events,rejects)", 4, [(cutoff.isoformat(), *counts)])
        db.commit()
        return counts
    except Exception:
        db.rollback()
        raise
    finally:
        cur.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=ROOT / "demo")
    parser.add_argument("--as-of", type=date.fromisoformat, default=date(2026, 7, 1))
    parser.add_argument("--postgres", action="store_true")
    args = parser.parse_args()
    out = ROOT / "output"
    out.mkdir(exist_ok=True)
    if args.postgres:
        import psycopg
        db = psycopg.connect(os.environ["DATABASE_URL"])
    else:
        db = sqlite3.connect(out / "delivery.db")
    with closing(db):
        counts = load(db, args.input, args.as_of, args.postgres)
        print("Orders %d | Events %d | Rejected %d" % counts)
        for view, order in [("lane_performance", "late_pct DESC NULLS LAST, city, carrier"),
                            ("rejected", "source, line_no")]:
            result = db.execute(f"SELECT * FROM {view} ORDER BY {order}")
            rows = result.fetchall()
            with (out / f"{view}.csv").open("w", newline="", encoding="utf8") as file:
                writer = csv.writer(file)
                writer.writerow([col[0] for col in result.description])
                writer.writerows(rows)
            if view == "lane_performance":
                for city, carrier, _, completed, late, overdue, value, rate in rows[:5]:
                    pct = f"{rate:.2f}%" if rate is not None else "N/A"
                    print(f"{city:12} {carrier:10} {late}/{completed} late ({pct}) | {overdue} overdue | INR {value:,}")


if __name__ == "__main__":
    main()
