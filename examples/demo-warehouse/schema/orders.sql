-- Synthetic schema for the demo warehouse.  No customer or company data.
CREATE TABLE IF NOT EXISTS demo_orders (
    order_id      STRING,
    user_id       STRING,
    region_id     STRING,
    paid_amount   DECIMAL(18, 2),
    order_amount  DECIMAL(18, 2),
    pay_status    STRING,
    pay_date      STRING,
    created_at    TIMESTAMP,
    dt            STRING
);
