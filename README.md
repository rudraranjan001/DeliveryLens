# DeliveryLens

A local data engineering console for repeatable batch ingestion of Olist orders, customers and line items. It derives shipment events, isolates timestamp problems and records execution history.

## Start the configured Windows project

```powershell
Set-Location deliveryLens
.\.venv\Scripts\python.exe local_pg.py
```

Open [DeliveryLens](http://127.0.0.1:8765). Select **Run Olist** and inspect **View log**, **Quality issues** and **Warehouse**. Legacy runs predate timing and stage logs. **Upload files** runs a separate SQLite test pipeline. Select Run Olist again to return to the real dataset.

## Architecture

```mermaid
flowchart LR
    A[Manual run or interval timer] --> B[Hash local Olist ZIP]
    B -->|Same digest| L[Record unchanged run]
    B -->|Changed| C[Parse three CSV files]
    C --> D[Validate in isolated SQLite staging]
    D --> E[PostgreSQL COPY into temporary tables]
    E --> F[Merge changed rows and reconcile events]
    F --> G[Commit warehouse, exceptions and checkpoint]
    G --> H[SQLite run history]
    L --> H
    D -->|Failure| H
    H --> I[Web console]
    G --> I
```

## Fresh checkout

Use Python 3.12+ on Windows x64 for the bundled setup script. The virtual environment, credentials, raw archive and databases stay out of Git. From the project directory run

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-postgres.txt
.\.venv\Scripts\python.exe setup_pg.py
New-Item -ItemType Directory -Force output
curl.exe -fL https://www.kaggle.com/api/v1/datasets/download/olistbr/brazilian-ecommerce -o output/olist.zip
.\.venv\Scripts\python.exe local_pg.py
```

The setup script verifies the pinned npm archive before extraction. The launcher initializes PostgreSQL on 127.0.0.1 port 55439 with SCRAM authentication. The local role is lens, database postgres, schema delivery_lens. Keep output/pg-password private. Stop the console with Ctrl+C. To stop its development database separately run

```powershell
.\output\pg-verified\package\native\bin\pg_ctl.exe -D .\output\pgdata -m fast -w stop
```

For an existing development PostgreSQL database, set DELIVERY_DATABASE_URL privately and run web.py with the virtual environment. Without this variable, running web.py directly selects SQLite. Both modes store job metadata and schedule settings in output/console.db. Use one server process. The console is loopback-only and intended for a trusted local user.

## Incremental loading and recovery

- The input is a **complete export** at output/olist.zip. Replace it with a finished ZIP between runs. Auto-run checks that file locally and does not fetch new Kaggle data.
- The scheduler is off initially. Select 15 minutes, hourly, six hours or daily in the console. The interval persists across restarts. The Python server must be running. A missed interval triggers one catch-up check when the server returns.
- SHA-256 identifies identical input. A changed archive is fully parsed. The loader compares primary keys and values, so it can process corrections even when purchase dates are old. Only inserted, updated and removed business rows count toward Changed rows. The issues table is refreshed separately.
- Missing historical customer, order or item keys abort the batch. Corrected timestamps can remove obsolete derived events. Constraint violations and invalid monetary values fail the transaction. Check the run log, correct the export and retry.
- The checkpoint and warehouse share a transaction. The local job journal is a separate commit. A crash after database commit could leave a missing log entry. A replay checks the saved digest. This project assumes the target tables are owned by the loader.
- Run `python -m unittest -v` for fixture tests and [checks.sql](checks.sql) for warehouse checks.

## Dataset and validation

Source: [Brazilian E-Commerce Public Dataset by Olist](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce), anonymized historical data, 2016–2018. Follow the license on the dataset page. The archive is excluded from Git. For a fresh checkout, download the archive from Kaggle and save it as output/olist.zip, or use PowerShell:

The tested ZIP has SHA-256 `967e41e04fc306fe604e2a693f488995a8b41e5047418f8a5c8e4abd6deca784`.

| Source | Warehouse grain | Verified rows |
| --- | --- | ---: |
| Customers | One customer_id, retaining customer_unique_id for repeat buyers | 99,441 |
| Orders | One order_id with original status and purchase time | 99,441 |
| Order items | One order_id and order_item_id, prices and freight in BRL centavos | 112,650 |
| Derived events | One order and event type, extracted from order timestamps | 193,945 |

The dataset has carrier handoff times but no carrier names. No fictional carriers are assigned. The last purchase date is not a cutoff for later deliveries. The event checks flag 166 handoffs before purchase, 23 deliveries before the recorded handoff and 8 delivered statuses missing delivery times. Each flagged event is excluded from olist_events and logged in olist_rejected with the original order record. The order stays in olist_orders. For the SQLite fallback use these checks in output/console.db.

~~~sql
PRAGMA foreign_key_check;
SELECT reason, COUNT(*) FROM olist_rejected GROUP BY reason;
SELECT COUNT(*), MIN(purchased_at), MAX(purchased_at) FROM olist_orders;
~~~

## Separate synthetic test pipeline

The remaining instructions describe the synthetic CLI and custom test inputs. They do not load Olist. The test CLI uses DATABASE_URL separately from the Olist console.

Which city and carrier combinations miss the most delivery promises? This batch ETL project turns two fictional retail feeds into a delivery performance report. A lane means one city and carrier pair.

## Run locally

Use Python 3.11+ from this directory. The default SQLite demo needs no additional packages.

~~~powershell
python demo.py
python pipeline.py
python -m unittest -v
~~~

On Linux, run `bash run.sh` to regenerate and load the demo. The generator overwrites the two files under demo/. Keep your own inputs in a separate folder.

Open output/lane_performance.csv for the ranked results and output/rejected.csv for source lines and reasons. Open output/delivery.db in a SQLite client to run analysis.sql. With Python 3.12+ you can also run `python -m sqlite3 output/delivery.db "SELECT * FROM lane_performance ORDER BY late_pct DESC;"`.

## Walk through the demo

1. The seeded generator creates 5,000 June 2026 orders across five cities and three fictional carriers. It intentionally increases delays for ParcelBee in Pune and shuffles shipment events.
2. Python checks required fields, positive whole rupees, dates, duplicates and unknown orders. Dictionaries index orders and events so file order can differ from event chronology. The first valid occurrence wins for each key. Delivery before a recorded shipment is rejected. A delivery without a shipping scan is allowed.
3. A transaction replaces the snapshot. Two dimension tables hold cities and carriers. fact_order stores one row per order and fact_event stores one row per order and status. Each successful load appends one run_history entry. Failed database writes roll back. CSV exports follow the commit.
4. SQL joins only the delivery scan to each order to avoid counting one order twice. A delivery on the promised day counts as on time. Late percentage divides late deliveries by completed deliveries. It is blank when none are complete. An undelivered order becomes overdue the day after its promise. Late value is the full value of late deliveries, not a loss estimate.

The demo should flag five rows and show 132 late deliveries out of 310 completed for Pune / ParcelBee. Investigate its 11 overdue orders separately. The simulated pattern demonstrates detection and does not establish a cause.

## Supply a full snapshot

~~~powershell
python pipeline.py --input ./my_snapshot --as-of 2026-07-01
~~~

Use UTF-8, ISO calendar dates and a common business timezone. The default cutoff is July 1, 2026 inclusive. Supply both files every run.

- orders.csv needs this exact header and a positive integer amount in INR.
  ~~~
  order_id,city,carrier,ordered,promised,amount_inr
  A1,Pune,SwiftBox,2026-06-24,2026-06-27,1200
  ~~~
- events.jsonl contains one JSON object per line. Supported statuses are shipped and delivered.
  ~~~
  {"order_id":"A1","status":"delivered","day":"2026-06-28"}
  ~~~

The loader holds the batch in memory. It rejects empty order snapshots but accepts an empty events file, which makes every order appear undelivered. Check feed completeness before loading. Use trusted inputs and protect reject logs because they contain raw records.

## Optional PostgreSQL backend

Use an empty development database with schema creation rights. Set DATABASE_URL in your environment using your own connection string. Never commit credentials.

~~~powershell
python -m pip install -r requirements-postgres.txt
python pipeline.py --postgres
~~~

The loader owns the delivery_lens schema and replaces its snapshot on each run. Run `SET search_path TO delivery_lens;` before analysis.sql in a separate PostgreSQL session. Both backends write the same local CSV paths.

## Skills demonstrated

Python handles file parsing, dictionaries and validation. SQL covers relational constraints, dimensional modelling, joins, aggregation and window functions. Bash automates the demo. The tests cover replay, transaction recovery, event chronology and metric boundaries. To contribute a new rule, add an input case and expected result to test_pipeline.py and run the suite before sharing a change.
