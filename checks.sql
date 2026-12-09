-- PostgreSQL: SET search_path TO delivery_lens;
-- SQLite: run against output/console.db when using the SQLite warehouse.
SELECT COUNT(*) AS orders, MIN(purchased_at) AS earliest, MAX(purchased_at) AS latest
FROM olist_orders;

SELECT COUNT(*) AS orphan_items FROM olist_items i
LEFT JOIN olist_orders o ON o.order_id=i.order_id WHERE o.order_id IS NULL;

SELECT reason, COUNT(*) AS issues FROM olist_rejected GROUP BY reason ORDER BY issues DESC;

SELECT digest, orders, events, issues, cutoff FROM olist_checkpoint;
