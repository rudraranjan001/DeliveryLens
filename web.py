"""Local-only engineering console. Run with python web.py."""
import json
import os
import time
import threading
from contextlib import nullcontext
import sqlite3
import uuid
from contextlib import closing
from datetime import date, datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from shutil import rmtree

from pipeline import ROOT, load
from olist import TABLES
from incremental import refresh

DSN = os.getenv("DELIVERY_DATABASE_URL")
ENGINE = "PostgreSQL" if DSN else "SQLite"
LOCK = threading.Lock()


def warehouse(db, pg):
    if not pg:
        return nullcontext(db)
    import psycopg
    return psycopg.connect(DSN, connect_timeout=5)


OUT = ROOT / "output"
HOST = "127.0.0.1:8765"


def connect():
    OUT.mkdir(exist_ok=True)
    db = sqlite3.connect(OUT / "console.db")
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS jobs (
        id INTEGER PRIMARY KEY, started TEXT, source TEXT, cutoff TEXT,
        orders INTEGER, events INTEGER, rejects INTEGER, error TEXT)""")
    columns = {row[1] for row in db.execute("PRAGMA table_info(jobs)")}
    for field, kind in {"engine":"TEXT DEFAULT 'SQLite'", "triggered":"TEXT DEFAULT 'Manual'",
                        "duration_ms":"INTEGER", "changes_count":"INTEGER", "logs":"TEXT"}.items():
        if field not in columns:
            db.execute(f"ALTER TABLE jobs ADD COLUMN {field} {kind}")
    db.execute("CREATE TABLE IF NOT EXISTS schedule(slot INTEGER PRIMARY KEY, minutes INTEGER, due INTEGER)")
    db.execute("INSERT OR IGNORE INTO schedule VALUES(1,0,0)")
    db.commit()
    return db


def run(db, body, triggered="Manual"):
    if not LOCK.acquire(blocking=False):
        return "A pipeline is already running"
    try:
        return execute(db, body, triggered)
    finally:
        LOCK.release()


def execute(db, body, triggered):
    begin = time.monotonic()
    logs = []
    changes = None

    def log(message):
        logs.append(f"{time.monotonic()-begin:.3f}s  {message}")

    folder = ROOT / "demo"
    custom = body.get("source") == "upload"
    real = body.get("source") == "olist"
    started = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    cutoff = body["date"] if custom else "2026-07-01"
    if custom:
        folder = OUT / uuid.uuid4().hex
        folder.mkdir()
    counts = (0, 0, 0)
    error = None
    try:
        if custom:
            for name in ("orders.csv", "events.jsonl"):
                (folder / name).write_text(body[name], encoding="utf8", newline="")
        if real:
            cutoff = None
            log("Opening " + ENGINE)
            with warehouse(db, bool(DSN)) as dest:
                counts, cutoff, changes = refresh(dest, OUT / "olist.zip", log, bool(DSN))
                dest.commit()
            log("Checkpoint confirmed")
        else:
            log("Validating custom input and loading SQLite")
            counts = load(db, folder, date.fromisoformat(cutoff))
            log("Snapshot committed")
    except Exception as exc:
        db.rollback()
        error = type(exc).__name__ + " · " + str(exc)[:250]
        log(error)
    finally:
        if custom:
            rmtree(folder)
    db.execute("""INSERT INTO jobs(started,source,cutoff,orders,events,rejects,error,engine,
               triggered,duration_ms,changes_count,logs) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
               (started, "Olist" if real else "Upload" if custom else "Demo", cutoff, *counts, error,
                ENGINE if real else "SQLite", triggered, round(1000*(time.monotonic()-begin)),
                changes, "\n".join(logs)))
    db.commit()
    return error


def state(db):
    def rows(sql):
        return [dict(r) for r in db.execute(sql)]
    current = db.execute("""SELECT * FROM jobs WHERE error IS NULL AND
        (source!='Olist' OR engine=?) ORDER BY id DESC LIMIT 1""", (ENGINE,)).fetchone()
    result = dict(jobs=rows("SELECT * FROM jobs ORDER BY id DESC LIMIT 50"),
                  current=dict(current) if current else None, engine=ENGINE,
                  schedule=rows("SELECT * FROM schedule")[0], busy=LOCK.locked(),
                  rejects=[], tables=[])
    if not current:
        return result
    real = current["source"] == "Olist"
    rejects = "olist_rejected" if real else "rejected"
    tables = TABLES if real else ("fact_order", "fact_event", "dim_city", "dim_carrier")
    pg = real and bool(DSN)
    try:
        with warehouse(db, pg) as dest:
            if pg:
                dest.execute("SET LOCAL search_path TO delivery_lens")
            cur = dest.execute(f"SELECT * FROM {rejects} ORDER BY source,line_no LIMIT 200")
            result["rejects"] = [dict(zip([c[0] for c in cur.description], row)) for row in cur]
            for table in tables:
                fields = dest.execute(f"SELECT * FROM {table} LIMIT 0").description
                count = dest.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                result["tables"].append(dict(name=table, count=count, columns=[f[0] for f in fields]))
    except Exception as exc:
        result["error"] = "Warehouse unavailable. " + type(exc).__name__
    return result


def configure(db, minutes):
    if minutes not in (0, 15, 60, 360, 1440):
        raise ValueError("Unknown interval")
    db.execute("UPDATE schedule SET minutes=?, due=? WHERE slot=1",
               (minutes, int(time.time()) + minutes*60 if minutes else 0))
    db.commit()


def tick(db):
    now = int(time.time())
    if LOCK.locked():
        return
    claim = db.execute("""UPDATE schedule SET due=?+minutes*60
                          WHERE slot=1 AND minutes>0 AND due<=?""", (now, now))
    db.commit()
    if claim.rowcount:
        run(db, {"source":"olist"}, "Scheduled")


def scheduler():
    while True:
        try:
            with closing(connect()) as db:
                tick(db)
        except Exception as exc:
            print("Scheduler error", type(exc).__name__, flush=True)
        time.sleep(10)


class Handler(BaseHTTPRequestHandler):
    def reply(self, data, code=200):
        html = isinstance(data, bytes)
        if not html:
            data = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Host") != HOST:
            return self.send_error(403)
        if self.path == "/":
            return self.reply((ROOT / "console.html").read_bytes())
        if self.path == "/state":
            with closing(connect()) as db:
                return self.reply(state(db))
        self.send_error(404)

    def do_POST(self):
        if (self.path not in ("/run", "/schedule") or self.headers.get("Host") != HOST or
                self.headers.get("Origin") != "http://" + HOST or
                self.headers.get("Content-Type") != "application/json"):
            return self.send_error(403)
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 12_000_000:
                return self.reply({"error": "Request must be under 12 MB."}, 413)
            body = json.loads(self.rfile.read(size))
            with closing(connect()) as db:
                if self.path == "/schedule":
                    configure(db, body["minutes"])
                    return self.reply(state(db))
                if body.get("source") not in ("olist", "upload"):
                    raise ValueError("Unknown source")
                error = run(db, body)
                result = state(db)
                if error:
                    result["error"] = error
                self.reply(result)
        except (ValueError, KeyError, TypeError, AttributeError):
            self.reply({"error": "Invalid request."}, 400)


def serve():
    server = HTTPServer(("127.0.0.1", 8765), Handler)
    with closing(connect()) as db:
        if not db.execute("SELECT 1 FROM jobs WHERE source='Olist' AND engine=? AND error IS NULL", (ENGINE,)).fetchone():
            error = run(db, {"source": "olist"})
            if error:
                print(error)
    print("http://" + HOST, flush=True)
    threading.Thread(target=scheduler, daemon=True).start()
    server.serve_forever()


if __name__ == "__main__":
    serve()
