from __future__ import annotations

import json
import shutil
import unittest
from pathlib import Path

from metriccontract.checker import check_contract
from metriccontract.config import load_contract
from metriccontract.errors import MetricContractError
from metriccontract.gui_model import GuiController

from .helpers import remove_scratch, run_cli, scratch_dir, write

FIXTURES = Path(__file__).resolve().parent / "fixtures"


class LegacyContractCompatibilityTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = scratch_dir("legacy")
        self.addCleanup(remove_scratch, self.root)

    def _copy_fixture(self, name: str) -> Path:
        target = self.root / name
        shutil.copytree(FIXTURES / name, target)
        return target

    def test_v071_contract_preview_and_backup_rollback(self) -> None:
        root = self._copy_fixture("legacy_v071")
        config = root / "metriccontract.yaml"
        original = config.read_bytes()
        contract = load_contract(config)
        self.assertEqual(contract.version, 1)
        self.assertEqual(len(contract.metrics), 3)

        report = check_contract(config)
        self.assertEqual(
            report.counts(), {"pass": 0, "drift": 3, "new": 0, "missing": 0, "error": 0}
        )
        for item in report.items:
            assert item.diff is not None
            self.assertTrue(all(change.severity.value == "warn" for change in item.diff.changes))
            self.assertTrue(all(change.field.startswith("extras.") for change in item.diff.changes))
        self.assertEqual(config.read_bytes(), original)

        preview = run_cli(
            [
                "accept",
                "--config",
                str(config),
                "--dry-run",
                "--format",
                "json",
                "--reason",
                "对照原始 SQL 复核旧契约",
            ],
            cwd=root,
        )
        self.assertEqual(preview.returncode, 0, preview.stderr + preview.stdout)
        payload = json.loads(preview.stdout)
        self.assertEqual(payload["version"], 1)
        self.assertFalse(payload["written"])
        self.assertEqual(
            {item["metric"] for item in payload["changes"]},
            {
                "revenue",
                "joined_revenue",
                "running",
            },
        )
        for item in payload["changes"]:
            self.assertEqual(item["action"], "update")
            field_names = {change["field"] for change in item["fields"]}
            self.assertIn("baseline.fingerprint.extras.query.group_by", field_names)
        self.assertEqual(config.read_bytes(), original)

        controller = GuiController(config, paths=(root / "sql",))
        report = controller.check()
        self.assertEqual(report.counts()["drift"], 3)
        gui_preview = controller.prepare_accept(
            ["revenue", "joined_revenue", "running"],
            "对照原始 SQL 复核旧契约",
        )
        result = controller.write_preview(gui_preview)
        self.assertTrue(result.written)
        assert result.backup_path is not None
        self.assertEqual(result.backup_path.read_bytes(), original)
        self.assertEqual(check_contract(config).counts()["pass"], 3)

        config.write_bytes(result.backup_path.read_bytes())
        self.assertEqual(check_contract(config).counts()["drift"], 3)

    def test_v080_contract_readable_and_preview_rollback(self) -> None:
        root = self._copy_fixture("legacy_v080")
        config = root / "metriccontract.yaml"
        original = config.read_bytes()
        self.assertEqual(load_contract(config).version, 1)
        self.assertEqual(check_contract(config).counts()["pass"], 3)

        grouped = root / "sql" / "grouped.sql"
        write(
            grouped,
            "SELECT region_id, SUM(amount) AS revenue FROM orders "
            "WHERE region_id IS NOT NULL GROUP BY region_id;",
        )
        report = check_contract(config)
        self.assertEqual(report.counts()["drift"], 1)
        self.assertEqual(report.items[0].metric, "revenue")

        preview = run_cli(
            [
                "accept",
                "--config",
                str(config),
                "--dry-run",
                "--format",
                "json",
                "--metric",
                "revenue",
                "--reason",
                "复核过滤条件变更",
            ],
            cwd=root,
        )
        self.assertEqual(preview.returncode, 0, preview.stderr + preview.stdout)
        payload = json.loads(preview.stdout)
        self.assertFalse(payload["written"])
        (change,) = payload["changes"]
        self.assertEqual((change["metric"], change["action"]), ("revenue", "update"))
        self.assertIn(
            "baseline.fingerprint.filters",
            {field["field"] for field in change["fields"]},
        )
        self.assertEqual(config.read_bytes(), original)

        controller = GuiController(config, paths=(root / "sql",))
        controller.check()
        gui_preview = controller.prepare_accept(["revenue"], "复核过滤条件变更")
        result = controller.write_preview(gui_preview)
        assert result.backup_path is not None
        self.assertEqual(result.backup_path.read_bytes(), original)
        self.assertEqual(check_contract(config).counts()["pass"], 3)
        config.write_bytes(result.backup_path.read_bytes())
        self.assertEqual(check_contract(config).counts()["drift"], 1)

    def test_v090_contract_readable_preview_backup_restore_and_reorder(self) -> None:
        root = self._copy_fixture("legacy_v090")
        config = root / "metriccontract.yaml"
        original = config.read_bytes()
        contract = load_contract(config)
        self.assertEqual(contract.version, 1)
        self.assertEqual(len(contract.metrics), 5)
        self.assertEqual(check_contract(config).counts()["pass"], 5)
        self.assertEqual(config.read_bytes(), original)

        duplicate = root / "sql" / "duplicate.sql"
        paid = "SELECT SUM(paid_amount) AS duplicate_revenue FROM orders;\n"
        net = "SELECT SUM(net_amount) AS duplicate_revenue FROM orders;\n"
        write(duplicate, net + paid)
        self.assertEqual(check_contract(config).counts()["pass"], 5)

        write(duplicate, paid + "SELECT SUM(gross_amount) AS duplicate_revenue FROM orders;\n")
        report = check_contract(config)
        items = {item.metric: item for item in report.items}
        self.assertEqual(
            {name: item.status for name, item in items.items()},
            {
                "duplicate_revenue": "pass",
                "duplicate_revenue_2": "drift",
                "revenue": "pass",
                "joined_revenue": "pass",
                "running": "pass",
            },
        )
        duplicate_diff = items["duplicate_revenue_2"].diff
        assert duplicate_diff is not None
        self.assertEqual(
            [(change.field, change.severity.value) for change in duplicate_diff.changes],
            [("expression", "warn")],
        )
        self.assertEqual(config.read_bytes(), original)

        preview = run_cli(
            [
                "accept",
                "--config",
                str(config),
                "--dry-run",
                "--format",
                "json",
                "--metric",
                "duplicate_revenue_2",
                "--reason",
                "对照原始 SQL 复核旧契约",
            ],
            cwd=root,
        )
        self.assertEqual(preview.returncode, 0, preview.stderr + preview.stdout)
        payload = json.loads(preview.stdout)
        self.assertEqual(payload["version"], 1)
        self.assertFalse(payload["written"])
        (change,) = payload["changes"]
        self.assertEqual((change["metric"], change["action"]), ("duplicate_revenue_2", "update"))
        fields = {field["field"]: field for field in change["fields"]}
        self.assertEqual(
            fields["baseline.fingerprint.expression"],
            {
                "field": "baseline.fingerprint.expression",
                "before": "SUM(net_amount)",
                "after": "SUM(gross_amount)",
            },
        )
        self.assertEqual(config.read_bytes(), original)

        controller = GuiController(config, paths=(root / "sql",))
        controller.check()
        gui_preview = controller.prepare_accept(
            ["duplicate_revenue_2"],
            "对照原始 SQL 复核旧契约",
        )
        result = controller.write_preview(gui_preview)
        self.assertTrue(result.written)
        assert result.backup_path is not None
        self.assertEqual(result.backup_path.read_bytes(), original)
        self.assertEqual(check_contract(config).counts()["pass"], 5)
        config.write_bytes(result.backup_path.read_bytes())
        self.assertEqual(check_contract(config).counts()["drift"], 1)

    def test_v090_ambiguous_match_is_not_written(self) -> None:
        root = self._copy_fixture("legacy_v090")
        config = root / "metriccontract.yaml"
        original = config.read_bytes()
        write(
            root / "sql" / "duplicate.sql",
            "SELECT SUM(total_fee) AS duplicate_revenue FROM orders;\n"
            "SELECT SUM(total_fee) AS duplicate_revenue FROM orders;\n",
        )
        report = check_contract(config)
        self.assertEqual(report.counts()["error"], 2)
        self.assertTrue(report.has_error)
        preview = run_cli(
            ["accept", "--config", str(config), "--dry-run", "--format", "json"],
            cwd=root,
        )
        self.assertEqual(preview.returncode, 2, preview.stdout + preview.stderr)
        self.assertEqual(preview.stdout, "")
        self.assertEqual(config.read_bytes(), original)
        controller = GuiController(config, paths=(root / "sql",))
        controller.check()
        with self.assertRaises(MetricContractError):
            controller.prepare_accept(["duplicate_revenue_2"], "复核歧义")
        self.assertEqual(config.read_bytes(), original)
        self.assertFalse(list(root.glob("*.bak")))

    def test_legacy_ambiguous_match_is_not_written(self) -> None:
        root = self._copy_fixture("legacy_v071")
        config = root / "metriccontract.yaml"
        original = config.read_bytes()
        write(
            root / "sql" / "grouped.sql",
            "SELECT region_id, SUM(gross_amount) AS revenue FROM orders GROUP BY region_id;\n"
            "SELECT region_id, SUM(net_amount) AS revenue FROM orders GROUP BY region_id;\n",
        )
        report = check_contract(config)
        self.assertGreaterEqual(report.counts()["error"], 1)
        self.assertTrue(report.has_error)

        preview = run_cli(
            ["accept", "--config", str(config), "--dry-run", "--format", "json"],
            cwd=root,
        )
        self.assertEqual(preview.returncode, 2, preview.stderr + preview.stdout)
        self.assertEqual(preview.stdout, "")
        self.assertEqual(config.read_bytes(), original)

        controller = GuiController(config, paths=(root / "sql",))
        controller.check()
        with self.assertRaises(MetricContractError):
            controller.prepare_accept(["revenue"], "复核歧义")
        self.assertEqual(config.read_bytes(), original)
        self.assertFalse(list(root.glob("*.bak")))


if __name__ == "__main__":
    unittest.main()
