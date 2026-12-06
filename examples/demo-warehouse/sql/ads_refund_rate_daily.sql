-- Refund amount divided by gross paid amount.
SELECT
    pay_date AS stat_date,
    SUM(CASE WHEN pay_status = 'REFUNDED' THEN paid_amount ELSE 0 END)
        / SUM(paid_amount) AS refund_rate_daily
FROM demo_orders
WHERE dt >= '2020-01-01'
GROUP BY pay_date;
