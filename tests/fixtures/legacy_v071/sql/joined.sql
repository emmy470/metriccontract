SELECT SUM(o.amount) AS joined_revenue FROM orders o JOIN refunds r ON o.id = r.order_id;
