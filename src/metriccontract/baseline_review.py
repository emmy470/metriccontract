"""Desktop baseline preview and writeback tied to the exact checked inputs."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from .checker import (
    AcceptResult,
    _normalized_baseline,
    check_loaded_contract,
    discover_contract_sql,
)
from .config import BaselineConfig, ContractConfig, load_contract_document, write_contract_text
from .errors import ConfigError, StaleCheckError
from .models import Candidate, CheckItem, CheckReport


def item_can_accept(item: CheckItem) -> bool:
    return (
        item.diff is not None
        and item.diff.head_digest is not None
        and (
            item.status == "drift"
            or (item.status == "new" and item.message == "契约中未登记 baseline")
        )
    )


def _field_values(before: Any, after: Any, prefix: str) -> Iterator[tuple[str, Any, Any]]:
    if before == after:
        return
    if (isinstance(before, dict) or before is None) and isinstance(after, dict) and after:
        previous = before or {}
        for key in dict.fromkeys((*previous, *after)):
            yield from _field_values(previous.get(key), after.get(key), f"{prefix}.{key}")
    else:
        yield prefix, before, after


def _write_backup(target: Path, original: bytes) -> Path:
    descriptor, name = tempfile.mkstemp(
        prefix=f".metriccontract-{target.name}.", suffix=".bak", dir=target.parent
    )
    backup = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(original)
            handle.flush()
            os.fsync(handle.fileno())
    except OSError:
        with contextlib.suppress(OSError):
            backup.unlink(missing_ok=True)
        raise
    return backup


@dataclass(frozen=True)
class BaselinePreview:
    review: BaselineReview
    updated: tuple[str, ...]
    added: tuple[str, ...]
    details: str
    replacement: str

    def result(self, backup: Path | None = None) -> AcceptResult:
        return AcceptResult(
            config_path=str(self.review.config_path),
            updated=list(self.updated),
            added=list(self.added),
            skipped_missing=[],
            skipped_out_of_scope=0,
            excluded=[],
            written=backup is not None,
            backup_path=backup,
        )


@dataclass(frozen=True)
class BaselineReview:
    config_path: Path
    paths: tuple[Path, ...]
    contract: ContractConfig
    document: dict[str, Any]
    original: bytes
    file_digests: dict[Path, bytes]
    matches: dict[str, Candidate]
    report: CheckReport

    @classmethod
    def check(cls, config_path: Path, paths: tuple[Path, ...]) -> BaselineReview:
        contract, document, original = load_contract_document(config_path)
        report, scan, matches = check_loaded_contract(
            config_path, contract, path_override=paths or None, capture_digests=True
        )
        return cls(
            config_path, paths, contract, document, original, scan.file_digests, matches, report
        )

    def preview(self, metrics: Sequence[str], reason: str) -> BaselinePreview:
        names = tuple(dict.fromkeys(name for name in metrics if name))
        if not names:
            raise ConfigError("请选择需要接受基线的指标")
        audit_reason = reason.strip()
        if not audit_reason:
            raise ConfigError("接受基线的 reason 不能为空")
        if self.report.has_error:
            raise ConfigError("检查存在无法判定的项目或扫描错误，不能写回基线")
        eligible = {item.metric for item in self.report.items if item_can_accept(item)}
        invalid = [name for name in names if name not in eligible or name not in self.matches]
        if invalid:
            raise ConfigError("以下指标不能写回基线: " + ", ".join(invalid))

        document = self.document.copy()
        entries = list(self.document["metrics"])
        document["metrics"] = entries
        updated: list[str] = []
        added: list[str] = []
        sections = [f"契约：{self.config_path}\n变更原因：{audit_reason}"]
        recorded_at = date.today().isoformat()
        for index, metric in enumerate(self.contract.metrics):
            name = metric.name
            if name not in names:
                continue
            candidate = self.matches[name]
            fingerprint = _normalized_baseline(
                candidate.fingerprint, name=name, dialect=self.contract.defaults.dialect
            )
            baseline = BaselineConfig(
                fingerprint=fingerprint, reason=audit_reason, recorded_at=recorded_at
            )
            before = entries[index]
            after = before.copy()
            after["baseline"] = baseline.model_dump(mode="json", exclude_none=True)
            if metric.sql_alias is None and candidate.fingerprint.metric != name:
                after["sql_alias"] = candidate.fingerprint.metric
            entries[index] = after
            (added if metric.baseline is None else updated).append(name)
            lines = [f"{name}  ·  {candidate.source}:{candidate.line}"]
            for key in ("baseline", "sql_alias"):
                for field, old_value, new_value in _field_values(
                    before.get(key), after.get(key), key
                ):
                    lines.append(
                        f"{field}\n  变更前：{json.dumps(old_value, ensure_ascii=False, default=str)}"
                        f"\n  变更后：{json.dumps(new_value, ensure_ascii=False, default=str)}"
                    )
            sections.append("\n".join(lines))

        replacement = (
            json.dumps(document, ensure_ascii=False, indent=2) + "\n"
            if self.config_path.suffix.lower() == ".json"
            else yaml.safe_dump(document, allow_unicode=True, sort_keys=False)
        )
        return BaselinePreview(
            self, tuple(updated), tuple(added), "\n\n".join(sections), replacement
        )

    def _verify_inputs(self) -> None:
        try:
            files = discover_contract_sql(self.config_path, self.contract, self.paths or None)
            if set(files) != self.file_digests.keys():
                raise StaleCheckError("扫描范围内的 SQL 文件清单已变化，请重新检查。")
            for path in files:
                with path.open("rb") as handle:
                    digest = hashlib.file_digest(handle, "sha256").digest()
                if digest != self.file_digests[path]:
                    raise StaleCheckError(f"SQL 已变化，请重新检查：{path}")
            if self.config_path.read_bytes() != self.original:
                raise StaleCheckError(f"契约已变化，请重新检查：{self.config_path}")
        except (OSError, RuntimeError) as exc:
            raise StaleCheckError(f"无法复核检查输入，请重新检查：{exc}") from exc

    def write(self, preview: BaselinePreview) -> AcceptResult:
        if preview.review is not self:
            raise StaleCheckError("写回预览已过期，请重新检查。")
        self._verify_inputs()
        try:
            backup = _write_backup(self.config_path, self.original)
        except OSError as exc:
            raise ConfigError(f"无法创建本地备份，未写回契约：{exc}") from exc
        try:
            write_contract_text(
                self.config_path, preview.replacement, before_replace=self._verify_inputs
            )
        except (StaleCheckError, OSError) as exc:
            error = StaleCheckError if isinstance(exc, StaleCheckError) else ConfigError
            raise error(f"未写回契约：{exc}\n已保留原始备份：{backup}") from exc
        return preview.result(backup)
