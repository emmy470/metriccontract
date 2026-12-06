-- Paid order count, deduplicated by order_id.
SELECT
    pay_date AS stat_date,
    COUNT(DISTINCT order_id) AS paid_order_cnt_daily
FROM demo_orders
WHERE pay_status = 'PAID'
  AND dt >= '2020-01-01'
GROUP BY pay_date;
