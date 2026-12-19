from __future__ import annotations

import json
import unittest

from metriccontract.config import (
    dump_contract,
    load_contract,
    load_fingerprint_document,
    resolve_path,
    write_contract_file,
)
from metriccontract.errors import ConfigError, DiffError

from .helpers import remove_scratch, scratch_dir, write

VALID = """
version: 1
defaults:
  dialect: hive
  timezone: Asia/Shanghai
  currency: CNY
sql_paths:
  - "sql/**/*.sql"
metrics:
  - name: gmv_daily
    description: "已支付订单金额"
    source: "sql/gmv.sql"
    baseline:
      fingerprint:
        aggregate: sum
        expression: "sum(paid_amount)"
        filters: ["pay_status = 'PAID'"]
        time_grain: day
        time_column: pay_date
        distinct_keys: []
        joins: []
        currency: CNY
      recorded_at: "2026-12-01"
      reason: "首次登记"
"""


class ConfigTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = scratch_dir("config")
        self.addCleanup(remove_scratch, self.root)

    def test_load_valid_contract(self) -> None:
        path = write(self.root / "metriccontract.yaml", VALID)
        contract = load_contract(path)
        self.assertEqual(contract.defaults.dialect, "hive")
        self.assertEqual(len(contract.metrics), 1)
        self.assertEqual(contract.metrics[0].baseline.fingerprint.aggregate, "sum")

    def test_yaml_date_stays_string(self) -> None:
        path = write(
            self.root / "metriccontract.yaml",
            VALID.replace('"2026-12-01"', "2026-12-01"),
        )
        contract = load_contract(path)
        self.assertEqual(contract.metrics[0].baseline.recorded_at, "2026-12-01")

    def test_invalid_version_reports_field_path(self) -> None:
        path = write(self.root / "bad.yaml", VALID.replace("version: 1", "version: 2"))
        with self.assertRaises(ConfigError) as caught:
            load_contract(path)
        self.assertIn("version", str(caught.exception))

    def test_duplicate_metric_name(self) -> None:
        text = (
            VALID
            + """
  - name: gmv_daily
    baseline:
      fingerprint:
        aggregate: sum
        expression: sum(amount)
"""
        )
        path = write(self.root / "duplicate.yaml", text)
        with self.assertRaises(ConfigError) as caught:
            load_contract(path)
        self.assertIn("重复", str(caught.exception))

    def test_blank_metric_name_is_rejected(self) -> None:
        path = write(self.root / "blank.yaml", VALID.replace("name: gmv_daily", 'name: "  "'))
        with self.assertRaises(ConfigError) as caught:
            load_contract(path)
        self.assertIn("不能为空", str(caught.exception))

    def test_invalid_severity_reports_field_path(self) -> None:
        text = VALID.replace(
            "    baseline:",
            "    severity:\n      filters: fatal\n    baseline:",
        )
        path = write(self.root / "bad-severity.yaml", text)
        with self.assertRaises(ConfigError) as caught:
            load_contract(path)
        message = str(caught.exception)
        self.assertIn("metrics", message)
        self.assertIn("severity", message)

    def test_unknown_field_is_rejected(self) -> None:
        path = write(self.root / "unknown.yaml", VALID + "\nunknown_field: 1\n")
        with self.assertRaises(ConfigError) as caught:
            load_contract(path)
        self.assertIn("unknown_field", str(caught.exception))

    def test_exclusion_patterns_are_loaded_and_trimmed(self) -> None:
        path = write(
            self.root / "exclude.yaml",
            VALID
            + """
exclude:
  paths:
    - " legacy/** "
  metrics:
    - " debug_* "
""",
        )
        contract = load_contract(path)
        assert contract.exclude is not None
        self.assertEqual(contract.exclude.paths, ["legacy/**"])
        self.assertEqual(contract.exclude.metrics, ["debug_*"])

    def test_blank_exclusion_pattern_is_rejected(self) -> None:
        path = write(
            self.root / "blank-exclude.yaml",
            VALID + '\nexclude:\n  metrics:\n    - "  "\n',
        )
        with self.assertRaises(ConfigError) as caught:
            load_contract(path)
        self.assertIn("排除规则", str(caught.exception))

    def test_missing_file_is_config_error(self) -> None:
        with self.assertRaises(ConfigError):
            load_contract(self.root / "missing.yaml")

    def test_malformed_yaml_is_config_error(self) -> None:
        path = write(self.root / "broken.yaml", "version: [")
        with self.assertRaises(ConfigError) as caught:
            load_contract(path)
        self.assertIn("格式错误", str(caught.exception))

    def test_non_utf8_file_is_config_error(self) -> None:
        path = write(self.root / "gbk.yaml", "version: 1\n# 中文注释\n", encoding="gbk")
        with self.assertRaises(ConfigError) as caught:
            load_contract(path)
        self.assertIn("UTF-8", str(caught.exception))

    def test_top_level_scalar_is_rejected(self) -> None:
        path = write(self.root / "scalar.yaml", "hello\n")
        with self.assertRaises(ConfigError) as caught:
            load_contract(path)
        self.assertIn("顶层", str(caught.exception))

    def test_contract_without_baseline_is_valid(self) -> None:
        text = """
version: 1
metrics:
  - name: pending_metric
    source: sql/pending.sql
"""
        path = write(self.root / "pending.yaml", text)
        contract = load_contract(path)
        self.assertIsNone(contract.metrics[0].baseline)

    def test_fail_on_defaults_to_warn(self) -> None:
        path = write(self.root / "metriccontract.yaml", VALID)
        self.assertEqual(load_contract(path).fail_on, "warn")

    def test_metric_lookup(self) -> None:
        path = write(self.root / "metriccontract.yaml", VALID)
        contract = load_contract(path)
        self.assertEqual(contract.metric("gmv_daily").name, "gmv_daily")  # type: ignore[union-attr]
        self.assertIsNone(contract.metric("missing"))

    def test_fingerprint_document_single(self) -> None:
        path = write(
            self.root / "one.yaml",
            "metric: gmv\naggregate: sum\nexpression: sum(x)\n",
        )
        values = load_fingerprint_document(path)
        self.assertEqual(len(values), 1)
        self.assertEqual(values[0].metric, "gmv")

    def test_fingerprint_document_list(self) -> None:
        path = write(
            self.root / "list.json",
            json.dumps(
                [
                    {"metric": "a", "aggregate": "sum", "expression": "sum(x)"},
                    {"metric": "b", "aggregate": "count", "expression": "count(1)"},
                ]
            ),
        )
        values = load_fingerprint_document(path)
        self.assertEqual([item.metric for item in values], ["a", "b"])

    def test_fingerprint_document_contract_baselines(self) -> None:
        path = write(self.root / "metriccontract.yaml", VALID)
        values = load_fingerprint_document(path)
        self.assertEqual(len(values), 1)
        self.assertEqual(values[0].metric, "gmv_daily")

    def test_fingerprint_document_collection_shape(self) -> None:
        path = write(
            self.root / "collection.yaml",
            "fingerprints:\n  - metric: a\n    expression: sum(x)\n",
        )
        values = load_fingerprint_document(path)
        self.assertEqual([item.metric for item in values], ["a"])

    def test_fingerprint_document_direct_metric_fingerprint(self) -> None:
        path = write(
            self.root / "direct.yaml",
            "metrics:\n  - name: direct_metric\n    fingerprint:\n      expression: sum(x)\n",
        )
        values = load_fingerprint_document(path)
        self.assertEqual(values[0].metric, "direct_metric")

    def test_fingerprint_document_nested_name(self) -> None:
        path = write(
            self.root / "nested.yaml",
            "name: outer\nfingerprint:\n  expression: sum(x)\n",
        )
        values = load_fingerprint_document(path)
        self.assertEqual(values[0].metric, "outer")

    def test_fingerprint_document_without_baseline_is_error(self) -> None:
        path = write(
            self.root / "empty-metrics.yaml",
            "metrics:\n  - name: no_baseline\n",
        )
        with self.assertRaises(DiffError) as caught:
            load_fingerprint_document(path)
        self.assertIn("baseline", str(caught.exception))

    def test_fingerprint_document_non_object_entry_is_error(self) -> None:
        path = write(self.root / "bad-entry.yaml", "- not-an-object\n")
        with self.assertRaises(DiffError):
            load_fingerprint_document(path)

    def test_fingerprint_document_invalid_shape(self) -> None:
        path = write(self.root / "scalar.yaml", "hello\n")
        with self.assertRaises(DiffError):
            load_fingerprint_document(path)

    def test_dump_and_reload_contract(self) -> None:
        path = write(self.root / "metriccontract.yaml", VALID)
        contract = load_contract(path)
        dumped = dump_contract(contract)
        second = write(self.root / "second.yaml", dumped)
        reloaded = load_contract(second)
        self.assertEqual(contract.model_dump(), reloaded.model_dump())

    def test_write_contract_file_creates_parent(self) -> None:
        source = write(self.root / "metriccontract.yaml", VALID)
        contract = load_contract(source)
        target = self.root / "nested" / "out" / "metriccontract.yaml"
        write_contract_file(target, contract)
        self.assertTrue(target.exists())
        self.assertEqual(load_contract(target).metrics[0].name, "gmv_daily")

    def test_write_contract_file_preserves_json_format(self) -> None:
        source = write(
            self.root / "metriccontract.json",
            json.dumps({"version": 1, "metrics": [{"name": "gmv_daily"}]}),
        )
        contract = load_contract(source)
        write_contract_file(source, contract)
        payload = json.loads(source.read_text(encoding="utf-8"))
        self.assertEqual(payload["version"], 1)
        self.assertEqual(payload["metrics"][0]["name"], "gmv_daily")
        self.assertEqual(load_contract(source).metrics[0].name, "gmv_daily")

    def test_resolve_path(self) -> None:
        base = self.root / "contracts"
        self.assertEqual(resolve_path(base, "sql/a.sql"), (base / "sql/a.sql").resolve())
        absolute = (self.root / "elsewhere.sql").resolve()
        self.assertEqual(resolve_path(base, absolute), absolute)


if __name__ == "__main__":
    unittest.main()
