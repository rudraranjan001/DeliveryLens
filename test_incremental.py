import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import web
from incremental import refresh


class WarehouseTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        out = Path(folder.name)
        self.path = out / "olist.zip"
        patches = patch.multiple(web, OUT=out, DSN=None, ENGINE="SQLite")
        patches.start()
        self.addCleanup(patches.stop)
        self.db = web.connect()
        self.addCleanup(self.db.close)
        self.archive()

    def archive(self, price="10.01", delivered="2018-01-03", key="A", extra=False):
        with ZipFile(self.path, "w") as z:
            z.writestr("olist_customers_dataset.csv",
                       "customer_id,customer_unique_id,customer_city,customer_state\nc,u,Rio,RJ\n")
            z.writestr("olist_orders_dataset.csv",
                       "order_id,customer_id,order_status,order_purchase_timestamp,"
                       "order_delivered_carrier_date,order_delivered_customer_date,order_estimated_delivery_date\n"
                       f"{key},c,delivered,2018-01-01,2018-01-02,{delivered},2018-01-04\n" +
                       ("B,c,created,2018-01-01,,,2018-01-05\n" if extra else ""))
            z.writestr("olist_order_items_dataset.csv",
                       "order_id,order_item_id,product_id,seller_id,price,freight_value\n"
                       f"{key},1,p,s,{price},1.20\n")

    def load(self):
        with self.db:
            return refresh(self.db, self.path, lambda _: None)

    def test_replay_insert_update_and_correction(self):
        self.assertEqual(self.load()[2], 5)
        self.assertEqual(self.load()[2], 0)
        self.archive(price="10.05", delivered="", extra=True)
        counts, _, changed = self.load()
        self.assertEqual((counts, changed), ((2, 1, 1), 3))
        self.assertEqual(self.db.execute("SELECT price_centavos FROM olist_items").fetchone()[0], 1005)

    def test_partial_export_rolls_back(self):
        self.load()
        self.archive(key="Z")
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            self.load()
        self.archive()
        self.assertEqual(self.db.execute("SELECT order_id FROM olist_orders").fetchone()[0], "A")

    def test_failed_run_keeps_last_success(self):
        self.assertIsNone(web.run(self.db, {"source":"olist"}))
        self.archive(price="-1")
        self.assertTrue(web.run(self.db, {"source":"olist"}))
        state = web.state(self.db)
        self.assertEqual(state["current"]["id"], 1)
        self.assertIn("Invalid BRL", state["jobs"][0]["logs"])
        self.assertIsNotNone(state["jobs"][0]["duration_ms"])

    def test_schedule_claim_and_disable(self):
        web.configure(self.db, 15)
        self.db.execute("UPDATE schedule SET due=1")
        self.db.commit()
        web.tick(self.db)
        web.tick(self.db)
        jobs = web.state(self.db)["jobs"]
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["triggered"], "Scheduled")
        self.assertIsNone(jobs[0]["error"])
        web.configure(self.db, 0)
        self.assertEqual(web.state(self.db)["schedule"]["due"], 0)
        with self.assertRaises(ValueError):
            web.configure(self.db, -1)
