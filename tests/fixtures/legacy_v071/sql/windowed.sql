SELECT SUM(amount) OVER region_window AS running FROM orders
WINDOW region_window AS (PARTITION BY region_id);
