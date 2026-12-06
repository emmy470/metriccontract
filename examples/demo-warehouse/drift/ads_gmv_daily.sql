-- Deliberate regression used by run-demo.ps1:
-- paid + shipped orders, grouped by ISO week instead of day.
SELECT
    date_trunc('week', pay_date) AS stat_week,
    SUM(paid_amount) AS gmv_daily
FROM demo_orders
WHERE pay_status IN ('PAID', 'SHIPPED')
  AND dt >= '2020-01-01'
GROUP BY date_trunc('week', pay_date);
