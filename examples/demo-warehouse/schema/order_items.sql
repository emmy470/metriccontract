-- Synthetic schema for the demo warehouse.
CREATE TABLE IF NOT EXISTS demo_order_items (
    order_id      STRING,
    sku_id        STRING,
    item_amount   DECIMAL(18, 2),
    item_status   STRING,
    dt            STRING
);
