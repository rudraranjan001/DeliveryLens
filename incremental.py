"""Incremental merges for complete Olist exports, with content-based replay detection."""
import hashlib
import sqlite3
from contextlib import closing

from olist import TABLES, load_olist

KEYS = {"olist_customers": 1, "olist_orders": 1, "olist_items": 2, "olist_events": 2}


def merge(dest, staging, table, pg):
    columns = [row[1] for row in staging.execute(f"PRAGMA table_info({table})")]
    keys = columns[:KEYS[table]]
    fields = columns[len(keys):]
    temp = "incoming_" + table
    dest.execute(f"CREATE TEMP TABLE {temp} AS SELECT * FROM {table} WHERE 1=0")
    records = staging.execute(f"SELECT * FROM {table}")
    if pg:
        with dest.cursor() as cur, cur.copy(f"COPY {temp} FROM STDIN") as stream:
            for row in records:
                stream.write_row(row)
    else:
        dest.executemany(f"INSERT INTO {temp} VALUES ({','.join('?' for _ in columns)})", records)
    on = " AND ".join(f"t.{k}=s.{k}" for k in keys)
    dest.execute(f"CREATE UNIQUE INDEX idx_{temp} ON {temp} ({','.join(keys)})")
    missing = f"NOT EXISTS (SELECT 1 FROM {temp} s WHERE {on})"
    if table == "olist_events":
        # Corrections can remove a scan. Never delete orders from a partial export.
        removed = dest.execute(f"DELETE FROM {table} AS t WHERE {missing}").rowcount
    else:
        if dest.execute(f"SELECT 1 FROM {table} t WHERE {missing} LIMIT 1").fetchone():
            raise ValueError(f"Incomplete snapshot, previously loaded keys missing in {table}")
        removed = 0
    assignment = ",".join(f"{f}=excluded.{f}" for f in fields)
    changed = " OR ".join(f"{table}.{f} IS DISTINCT FROM excluded.{f}" for f in fields)
    writes = dest.execute(f"""INSERT INTO {table} SELECT * FROM {temp} WHERE 1=1
        ON CONFLICT ({','.join(keys)}) DO UPDATE SET {assignment} WHERE {changed}""").rowcount
    dest.execute(f"DROP TABLE {temp}")
    return writes, removed


def refresh(dest, path, log, pg=False):
    with path.open("rb") as source, closing(sqlite3.connect(":memory:")) as stage:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
        log("Archive SHA-256 " + digest)
        if pg:
            dest.execute("CREATE SCHEMA IF NOT EXISTS delivery_lens")
            dest.execute("SET LOCAL search_path TO delivery_lens")
            dest.execute("SELECT pg_advisory_xact_lock(71548762)")
        else:
            dest.execute("PRAGMA foreign_keys=ON")
            dest.execute("BEGIN IMMEDIATE")
        dest.execute("""CREATE TABLE IF NOT EXISTS olist_checkpoint(
            slot INTEGER PRIMARY KEY, digest TEXT, orders INTEGER, events INTEGER,
            issues INTEGER, cutoff TEXT)""")
        last = dest.execute("SELECT digest,orders,events,issues,cutoff FROM olist_checkpoint WHERE slot=1").fetchone()
        if last and last[0] == digest:
            log("Unchanged archive. Skipped parsing and warehouse writes.")
            return tuple(last[1:4]), last[4], 0
        source.seek(0)
        log("Validating customers, orders, shipment timestamps and item prices")
        counts, cutoff = load_olist(stage, source)
        log(f"Staged {counts[0]:,} orders and isolated {counts[2]:,} event issues")
        total = 0
        for name in (*KEYS, "olist_rejected"):
            ddl = stage.execute("SELECT sql FROM sqlite_master WHERE name=?", (name,)).fetchone()[0]
            dest.execute(ddl.replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1))
            if name == "olist_rejected":
                dest.execute("DELETE FROM olist_rejected")
                with closing(dest.cursor()) as cur:
                    marks = ",".join(["%s" if pg else "?"] * 4)
                    cur.executemany(f"INSERT INTO olist_rejected VALUES ({marks})",
                                    list(stage.execute("SELECT * FROM olist_rejected")))
                continue
            writes, removed = merge(dest, stage, name, pg)
            total += writes + removed
            log(f"{name} · {writes:,} inserted or updated · {removed:,} removed")
        dest.execute("DELETE FROM olist_checkpoint")
        marks = ",".join(["%s" if pg else "?"] * 5)
        dest.execute(f"INSERT INTO olist_checkpoint VALUES (1,{marks})", (digest, *counts, cutoff))
        return counts, cutoff, total
