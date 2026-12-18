SELECT region_id, SUM(amount) AS revenue FROM orders GROUP BY region_id;
