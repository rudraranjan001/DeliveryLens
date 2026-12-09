CREATE TABLE IF NOT EXISTS dim_city (
    city_id INTEGER PRIMARY KEY, city TEXT UNIQUE NOT NULL
);
CREATE TABLE IF NOT EXISTS dim_carrier (
    carrier_id INTEGER PRIMARY KEY, carrier TEXT UNIQUE NOT NULL
);
CREATE TABLE IF NOT EXISTS fact_order (
    order_id TEXT PRIMARY KEY,
    city_id INTEGER NOT NULL REFERENCES dim_city,
    carrier_id INTEGER NOT NULL REFERENCES dim_carrier,
    ordered DATE NOT NULL, promised DATE NOT NULL,
    amount_inr INTEGER NOT NULL CHECK(amount_inr > 0),
    CHECK(promised >= ordered)
);
CREATE TABLE IF NOT EXISTS fact_event (
    order_id TEXT REFERENCES fact_order,
    status TEXT CHECK(status IN ('shipped','delivered')),
    event_day DATE NOT NULL,
    PRIMARY KEY(order_id, status)
);
CREATE TABLE IF NOT EXISTS rejected (
    source TEXT, line_no INTEGER, reason TEXT, raw_record TEXT
);
CREATE TABLE IF NOT EXISTS run_history (
    loaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    snapshot_day DATE, orders INTEGER, events INTEGER, rejects INTEGER
);
CREATE TABLE IF NOT EXISTS current_snapshot (snapshot_day DATE NOT NULL);
DROP VIEW IF EXISTS lane_performance;
DROP VIEW IF EXISTS delivery_status;
CREATE VIEW delivery_status AS
SELECT o.*, city, carrier, e.event_day AS delivered,
    CASE WHEN e.event_day > promised THEN 'late'
         WHEN e.event_day IS NOT NULL THEN 'on time'
         WHEN promised < (SELECT MAX(snapshot_day) FROM current_snapshot) THEN 'overdue'
         ELSE 'open' END AS outcome
FROM fact_order o
JOIN dim_city USING(city_id)
JOIN dim_carrier USING(carrier_id)
LEFT JOIN fact_event e ON o.order_id=e.order_id AND e.status='delivered';

CREATE VIEW lane_performance AS
WITH totals AS (
    SELECT city, carrier, COUNT(*) AS orders,
        COUNT(delivered) AS completed,
        SUM(CASE WHEN outcome='late' THEN 1 ELSE 0 END) AS late,
        SUM(CASE WHEN outcome='overdue' THEN 1 ELSE 0 END) AS overdue,
        SUM(CASE WHEN outcome='late' THEN amount_inr ELSE 0 END) AS late_value_inr
    FROM delivery_status GROUP BY city, carrier
)
SELECT *, ROUND(100.0 * late / NULLIF(completed,0), 2) AS late_pct
FROM totals;
