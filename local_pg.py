"""Run a password-protected development PostgreSQL cluster on loopback."""
import os
from pathlib import Path
import secrets
import subprocess
import time

import psycopg

OUT = Path(__file__).resolve().parent / "output"
BIN = OUT / "pg-verified/package/native/bin"
DATA = OUT / "pgdata"
PASSWORD = OUT / "pg-password"
PORT = 55439


def start():
    if not PASSWORD.exists():
        with PASSWORD.open("x") as file:
            file.write(secrets.token_urlsafe(36))
    config = dict(host="127.0.0.1", port=PORT, user="lens", dbname="postgres",
                  password=PASSWORD.read_text().strip(), connect_timeout=3)
    if not (DATA / "PG_VERSION").exists():
        subprocess.run([BIN / "initdb.exe", "-D", DATA, "-U", "lens", "-E", "UTF8",
                        "--locale=C", "--auth=scram-sha-256", "--pwfile", PASSWORD], check=True)
    if not (DATA / "postmaster.pid").exists():
        subprocess.run([BIN / "pg_ctl.exe", "-D", DATA, "-l", OUT / "postgres.log",
                        "-o", f"-h 127.0.0.1 -p {PORT}", "-w", "start"], check=True)
    for _ in range(30):
        try:
            with psycopg.connect(**config) as db:
                if Path(db.execute("SHOW data_directory").fetchone()[0]).resolve() != DATA.resolve():
                    raise RuntimeError("Port is occupied by another cluster")
                return psycopg.conninfo.make_conninfo(**config)
        except psycopg.OperationalError:
            time.sleep(.5)
    raise RuntimeError("PostgreSQL startup failed. Check output/postgres.log")


if __name__ == "__main__":
    os.environ["DELIVERY_DATABASE_URL"] = start()
    import web
    web.serve()
