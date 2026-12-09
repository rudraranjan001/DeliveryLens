-- Compare carriers within each city. Exclude small samples from the ranking.
WITH ranked AS (
    SELECT *, DENSE_RANK() OVER (PARTITION BY city ORDER BY late_pct DESC) AS risk_rank
    FROM lane_performance WHERE completed >= 30
)
SELECT city, carrier, completed, late, late_pct, late_value_inr
FROM ranked WHERE risk_rank = 1 ORDER BY late_pct DESC;

-- Open orders that need follow-up, oldest promises first.
SELECT order_id, city, carrier, promised, amount_inr
FROM delivery_status WHERE outcome = 'overdue'
ORDER BY promised, amount_inr DESC LIMIT 20;

-- Reconcile the order-level facts with the aggregated report.
SELECT (SELECT COUNT(*) FROM fact_order) AS source_orders,
       SUM(orders) AS reported_orders, SUM(completed) AS delivered,
       SUM(late) AS delivered_late, SUM(overdue) AS overdue
FROM lane_performance;

SELECT reason, COUNT(*) AS records FROM rejected GROUP BY reason ORDER BY records DESC;
