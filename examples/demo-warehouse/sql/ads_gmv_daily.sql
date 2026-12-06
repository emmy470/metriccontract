-- GMV: paid order amount, excluding refunds, by day.
SELECT
    pay_date AS stat_date,
    SUM(paid_amount) AS gmv_daily
FROM demo_orders
WHERE pay_status = 'PAID'
  AND dt >= '2020-01-01'
GROUP BY pay_date;
