-- Average order value; joins the region dimension to exercise join extraction.
SELECT
    o.pay_date AS stat_date,
    SUM(o.paid_amount) / COUNT(DISTINCT o.order_id) AS aov_daily
FROM demo_orders AS o
LEFT JOIN demo_regions AS r
    ON o.region_id = r.region_id
WHERE o.pay_status = 'PAID'
  AND o.dt >= '2020-01-01'
GROUP BY o.pay_date;
