import json
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path

from demo import generate
from pipeline import FIELDS, load


class PipelineTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        generate(self.folder, 100)

    def refresh(self):
        return load(self.db, self.folder, date(2026, 7, 1))

    def rows(self, table):
        return self.db.execute(f"SELECT * FROM {table} ORDER BY 1,2").fetchall()

    def test_replay(self):
        orders, events, rejects = self.refresh()
        self.assertEqual((orders, rejects), (100, 5))
        report = self.rows("lane_performance")
        self.refresh()
        self.assertEqual(report, self.rows("lane_performance"))
        self.assertEqual(len(self.rows("fact_event")), events)
        self.assertEqual(len(self.rows("run_history")), 2)
        self.assertEqual(sum(row[2] for row in report), 100)

    def test_rollback(self):
        self.refresh()
        before = self.rows("fact_order")
        self.db.execute("CREATE TRIGGER fail BEFORE INSERT ON fact_event "
                        "BEGIN SELECT RAISE(ABORT, 'test failure'); END")
        generate(self.folder, 20)
        with self.assertRaises(sqlite3.IntegrityError):
            self.refresh()
        self.assertEqual(before, self.rows("fact_order"))
        self.assertEqual(len(self.rows("run_history")), 1)

    def test_boundaries_and_unordered_events(self):
        (self.folder / "orders.csv").write_text(",".join(FIELDS) + "\n" +
            "".join(f"{k},{city},C,2026-06-20,{due},100\n" for k, city, due in [
                ("a","X","2026-06-30"), ("b","X","2026-06-30"),
                ("c","Y","2026-07-01"), ("d","Y","2026-06-30")]))
        (self.folder / "events.jsonl").write_text("\n".join(
            json.dumps(dict(order_id=k, status=s, day=d)) for k, s, d in [
                ("a","delivered","2026-06-30"), ("a","shipped","2026-06-29"),
                ("b","delivered","2026-07-01"), ("d","delivered","2026-06-25"),
                ("d","shipped","2026-06-26"), ("c","delivered","2026-07-02")]))
        self.assertEqual(self.refresh(), (4, 4, 2))
        self.assertEqual(self.rows("lane_performance"), [
            ("X","C",2,2,1,0,100,50.0), ("Y","C",2,0,0,1,0,None)])

    def test_bad_header(self):
        self.refresh()
        (self.folder / "orders.csv").write_text("wrong\n")
        with self.assertRaises(ValueError):
            self.refresh()
        self.assertEqual(len(self.rows("fact_order")), 100)
