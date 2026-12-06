version: 1
defaults:
  dialect: hive
  timezone: Asia/Shanghai
  currency: CNY

sql_paths:
  - "dwd/**/*.sql"
  - "ads/**/*.sql"

metrics:
  - name: gmv_daily
    description: "已支付订单金额（不含退款）"
    source: "ads/ads_gmv_daily.sql"
    owner: "@data-team"
    baseline:
      fingerprint:
        aggregate: sum
        expression: "SUM(paid_amount)"
        filters:
          - "pay_status = 'PAID'"
          - "dt >= '2020-01-01'"
        time_grain: day
        time_column: pay_date
        distinct_keys: []
        joins: []
        currency: CNY
        timezone: Asia/Shanghai
      recorded_at: "2026-12-01"
      reason: "首次登记基线"
