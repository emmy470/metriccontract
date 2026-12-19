"""Contract file loading and validation."""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .errors import ConfigError, DiffError
from .extract.sqlglot_adapter import validate_dialect
from .models import MetricFingerprint, SeverityRules


class _NoDatesSafeLoader(yaml.SafeLoader):  # type: ignore[misc]
    """Safe loader that keeps YAML dates as strings.

    Contract fields such as ``recorded_at`` are metadata, not values that
    should become Python dates halfway through validation.
    """


def _load_string_scalar(loader: yaml.SafeLoader, node: yaml.Node) -> str:
    return str(loader.construct_scalar(node))  # type: ignore[arg-type]


_NoDatesSafeLoader.add_constructor("tag:yaml.org,2002:timestamp", _load_string_scalar)
_NoDatesSafeLoader.add_constructor("tag:yaml.org,2002:date", _load_string_scalar)


class DefaultsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dialect: str = "hive"
    timezone: str | None = None
    currency: str | None = None

    @field_validator("dialect")
    @classmethod
    def _canonical_dialect(cls, value: str) -> str:
        return validate_dialect(value)


class ExclusionsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paths: list[str] = Field(default_factory=list)
    metrics: list[str] = Field(default_factory=list)

    @field_validator("paths", "metrics")
    @classmethod
    def _patterns_not_blank(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip() for value in values]
        if any(not value for value in cleaned):
            raise ValueError("排除规则不能为空")
        return cleaned


class BaselineConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fingerprint: MetricFingerprint
    recorded_at: str | None = None
    reason: str | None = None


class MetricConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str | None = None
    source: str | None = None
    sql_alias: str | None = None
    owner: str | None = None
    tags: list[str] = Field(default_factory=list)
    baseline: BaselineConfig | None = None
    severity: SeverityRules = Field(default_factory=SeverityRules)

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("指标名不能为空")
        return value


class ContractConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    defaults: DefaultsConfig = Field(default_factory=DefaultsConfig)
    sql_paths: list[str] = Field(default_factory=list)
    metrics: list[MetricConfig] = Field(default_factory=list)
    fail_on: Literal["breaking", "warn", "never"] = "warn"
    exclude: ExclusionsConfig | None = None

    def metric(self, name: str) -> MetricConfig | None:
        for item in self.metrics:
            if item.name == name:
                return item
        return None

    def validate_unique_metrics(self) -> None:
        seen: set[str] = set()
        duplicates: list[str] = []
        for item in self.metrics:
            if item.name in seen:
                duplicates.append(item.name)
            seen.add(item.name)
        if duplicates:
            raise ConfigError("指标名重复: " + ", ".join(sorted(set(duplicates))))


def _format_validation_error(exc: ValidationError) -> str:
    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(item) for item in error.get("loc", ())) or "<root>"
        message = error.get("msg", "无效值")
        parts.append(f"{location}: {message}")
    return "; ".join(parts)


def _read_file(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError as exc:
        raise ConfigError(f"文件不存在: {path}") from exc
    except OSError as exc:
        raise ConfigError(f"无法读取文件 {path}: {exc}") from exc


def _parse_file(path: Path, content: bytes) -> Any:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ConfigError(f"文件不是 UTF-8 编码: {path}") from exc
    try:
        if path.suffix.lower() == ".json":
            return json.loads(text)
        return yaml.load(text, Loader=_NoDatesSafeLoader)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        raise ConfigError(f"文件格式错误 {path}: {exc}") from exc


def load_data_file(path: str | Path) -> Any:
    """Load YAML or JSON data with user-facing errors."""

    file_path = Path(path)
    return _parse_file(file_path, _read_file(file_path))


def load_contract_document(path: str | Path) -> tuple[ContractConfig, dict[str, Any], bytes]:
    file_path = Path(path)
    content = _read_file(file_path)
    data = _parse_file(file_path, content)
    if not isinstance(data, dict):
        raise ConfigError(f"契约文件顶层必须是对象: {file_path}")
    try:
        contract = ContractConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(f"契约校验失败: {_format_validation_error(exc)}") from exc
    contract.validate_unique_metrics()
    return contract, data, content


def load_contract(path: str | Path) -> ContractConfig:
    """Load and validate ``metriccontract.yaml``."""

    return load_contract_document(path)[0]


def dump_contract(contract: ContractConfig) -> str:
    return str(
        yaml.safe_dump(
            contract.model_dump(mode="json", exclude_none=True),
            allow_unicode=True,
            sort_keys=False,
            default_flow_style=False,
        )
    )


def _fingerprint_from_mapping(
    data: dict[str, Any],
    *,
    name: str | None = None,
) -> MetricFingerprint:
    value = dict(data)
    if "fingerprint" in value and isinstance(value["fingerprint"], dict):
        nested_name = value.get("name") or value.get("metric") or name
        value = dict(value["fingerprint"])
        if nested_name and not value.get("metric"):
            value["metric"] = nested_name
    if name and not value.get("metric"):
        value["metric"] = name
    try:
        return MetricFingerprint.model_validate(value)
    except ValidationError as exc:
        raise DiffError(f"指纹校验失败: {_format_validation_error(exc)}") from exc


def load_fingerprint_document(path: str | Path) -> list[MetricFingerprint]:
    """Load one or more fingerprints from a YAML/JSON document.

    Accepted shapes:

    * a single fingerprint object;
    * ``{"fingerprints": [...]}``;
    * a contract file with ``metrics[].baseline.fingerprint``;
    * a list of fingerprint objects.
    """

    data = load_data_file(path)
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        if isinstance(data.get("fingerprints"), list):
            items = data["fingerprints"]
        elif isinstance(data.get("metrics"), list):
            items = []
            for metric in data["metrics"]:
                if not isinstance(metric, dict):
                    continue
                name = metric.get("name")
                baseline = metric.get("baseline")
                if isinstance(baseline, dict) and isinstance(baseline.get("fingerprint"), dict):
                    items.append(baseline["fingerprint"] | {"metric": name or ""})
                elif isinstance(metric.get("fingerprint"), dict):
                    items.append(metric["fingerprint"] | {"metric": name or ""})
            if not items:
                raise DiffError(f"文件中没有 baseline 指纹: {path}")
        else:
            items = [data]
    else:
        raise DiffError(f"无法识别的指纹文件格式: {path}")

    result: list[MetricFingerprint] = []
    for item in items:
        if not isinstance(item, dict):
            raise DiffError(f"指纹条目必须是对象: {path}")
        result.append(_fingerprint_from_mapping(item))
    return result


def write_contract_file(path: str | Path, contract: ContractConfig) -> None:
    target = Path(path)
    if target.suffix.lower() == ".json":
        text = (
            json.dumps(
                contract.model_dump(mode="json", exclude_none=True),
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )
    else:
        text = dump_contract(contract)
    write_contract_text(target, text)


def write_contract_text(
    path: str | Path, text: str, *, before_replace: Callable[[], None] | None = None
) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            if before_replace is not None:
                handle.flush()
                os.fsync(handle.fileno())
        if before_replace is not None:
            before_replace()
        os.replace(temporary, target)
    except Exception:
        Path(temporary).unlink(missing_ok=True)
        raise


def resolve_path(base_dir: Path, value: str | Path) -> Path:
    """Resolve a contract-relative path without requiring it to exist."""

    candidate = Path(value)
    if candidate.is_absolute():
        return candidate
    return (base_dir / candidate).resolve()
