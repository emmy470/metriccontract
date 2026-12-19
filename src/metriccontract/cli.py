"""Command line interface for metriccontract."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict
from io import TextIOWrapper
from pathlib import Path
from typing import Literal

from . import __version__
from .checker import accept_baselines, check_contract, init_from_path
from .config import (
    load_fingerprint_document,
    write_contract_file,
)
from .diff.engine import compare_documents
from .errors import MetricContractError
from .extract.normalizer import normalize_fingerprint
from .extract.sqlglot_adapter import SUPPORTED_DIALECTS, validate_dialect
from .integrations.exit_codes import EXIT_CONFIG_ERROR, EXIT_DRIFT, EXIT_OK
from .models import CheckItem, CheckReport, MetricDiff
from .report import render_html, render_json, render_markdown, render_text


def _add_changed_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--changed",
        action="store_true",
        help="只处理 Git 变更文件；默认比较工作区与 HEAD",
    )
    parser.add_argument(
        "--base-ref",
        default=None,
        help="与指定 Git 引用比较，例如 origin/main",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="metriccontract",
        description="给数据指标口径写单元测试：抽取 SQL 口径指纹，检测语义漂移。",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init", help="扫描 SQL 并生成候选契约")
    init_parser.add_argument("--path", default=".", help="SQL 文件或目录（默认当前目录）")
    dialect_help = "SQL 方言（默认 hive）：" + ", ".join(SUPPORTED_DIALECTS)
    init_parser.add_argument("--dialect", default="hive", help=dialect_help)
    init_parser.add_argument("--out", default="metriccontract.yaml", help="输出契约文件")
    init_parser.add_argument("--timezone", default=None, help="默认时区")
    init_parser.add_argument("--currency", default=None, help="默认币种")
    init_parser.add_argument("--force", action="store_true", help="覆盖已存在的输出文件")
    init_parser.add_argument("--dry-run", action="store_true", help="只打印，不写文件")

    check_parser = subparsers.add_parser("check", help="按契约检查当前 SQL 口径")
    check_parser.add_argument("--config", default="metriccontract.yaml", help="契约文件")
    check_parser.add_argument("--path", default=None, help="覆盖扫描路径")
    check_parser.add_argument("--ci", action="store_true", help="适合 CI 的无色输出")
    check_parser.add_argument(
        "--format",
        choices=("text", "json", "markdown"),
        default="text",
        help="输出格式",
    )
    check_parser.add_argument(
        "--fail-on",
        choices=("breaking", "warn", "never"),
        default=None,
        help="退出码触发等级；默认读取契约 fail_on",
    )
    _add_changed_options(check_parser)

    accept_parser = subparsers.add_parser("accept", help="将当前 SQL 指纹写回基线")
    accept_parser.add_argument("--config", default="metriccontract.yaml", help="契约文件")
    accept_parser.add_argument("--path", default=None, help="覆盖扫描路径")
    accept_parser.add_argument(
        "--metric",
        action="append",
        default=[],
        help="只接受匹配的指标名或 glob；可重复",
    )
    accept_parser.add_argument(
        "--reason",
        default="accept 命令确认口径变更",
        help="写入 baseline.reason 的变更原因",
    )
    accept_parser.add_argument("--dry-run", action="store_true", help="只显示，不写文件")
    accept_parser.add_argument(
        "--format", choices=("text", "json"), default="text", help="JSON 字段预览仅用于 --dry-run"
    )
    _add_changed_options(accept_parser)

    gui_parser = subparsers.add_parser("gui", help="启动单窗口可视化检查与基线确认")
    gui_parser.add_argument("--config", default="metriccontract.yaml", help="契约文件")
    gui_parser.add_argument(
        "--path",
        action="append",
        default=[],
        help="预导入 SQL 文件或目录；可重复",
    )
    gui_parser.add_argument(
        "--check-runtime",
        action="store_true",
        help="只检查 Tkinter 图形运行环境后退出",
    )

    diff_parser = subparsers.add_parser("diff", help="比较两份指纹文件")
    diff_parser.add_argument("--base", required=True, help="基线指纹 YAML/JSON")
    diff_parser.add_argument("--head", required=True, help="新指纹 YAML/JSON")
    diff_parser.add_argument(
        "--format",
        choices=("text", "json", "markdown"),
        default="text",
        help="输出格式",
    )
    diff_parser.add_argument(
        "--fail-on",
        choices=("breaking", "warn", "never"),
        default="warn",
        help="退出码触发等级",
    )
    diff_parser.add_argument("--dialect", default="hive", help=dialect_help)

    report_parser = subparsers.add_parser("report", help="生成 Markdown/HTML 报告")
    report_parser.add_argument("--config", default="metriccontract.yaml", help="契约文件")
    report_parser.add_argument("--path", default=None, help="覆盖扫描路径")
    report_parser.add_argument("--out", default="metriccontract-reports", help="输出目录")
    report_parser.add_argument("--format", choices=("md", "html"), default="md")
    report_parser.add_argument(
        "--fail-on",
        choices=("breaking", "warn", "never"),
        default=None,
        help="退出码触发等级",
    )
    _add_changed_options(report_parser)
    return parser


def _report_exit_code(report: CheckReport, fail_on: str | None) -> int:
    if report.has_error:
        return EXIT_CONFIG_ERROR
    mode = fail_on or report.fail_on
    if mode == "never":
        return EXIT_OK
    if mode == "breaking":
        return EXIT_DRIFT if report.has_breaking else EXIT_OK
    return EXIT_DRIFT if report.has_warn_or_breaking else EXIT_OK


def _render_report(report: CheckReport, fmt: str, *, ci: bool = False) -> str:
    if fmt == "json":
        return render_json(report)
    if fmt == "markdown":
        return render_markdown(report)
    return render_text(report, ci=ci)


def _print_report(output: str) -> None:
    stream = sys.stdout
    if isinstance(stream, TextIOWrapper) and not stream.isatty():
        stream.reconfigure(encoding="utf-8")
    print(output, end="" if output.endswith("\n") else "\n")


def _diff_status(diff: MetricDiff) -> Literal["pass", "drift", "new", "missing"]:
    if diff.new_metric:
        return "new"
    if diff.removed_metric:
        return "missing"
    return "drift" if diff.has_warn_or_breaking else "pass"


def _diff_report(
    base_path: str,
    head_path: str,
    *,
    dialect: str,
    fail_on: str,
) -> CheckReport:
    base = [
        normalize_fingerprint(item, dialect=dialect)
        for item in load_fingerprint_document(base_path)
    ]
    head = [
        normalize_fingerprint(item, dialect=dialect)
        for item in load_fingerprint_document(head_path)
    ]
    if len(base) == 1 and not base[0].metric:
        base[0] = base[0].model_copy(update={"metric": Path(base_path).stem})
    if len(head) == 1 and not head[0].metric:
        head[0] = head[0].model_copy(update={"metric": Path(head_path).stem})
    diffs = compare_documents(base, head)
    report = CheckReport(
        config_path=None,
        items=[
            CheckItem(
                metric=item.metric,
                status=_diff_status(item),
                diff=item,
            )
            for item in diffs
        ],
        scanned_files=2,
        fail_on=fail_on,  # type: ignore[arg-type]
    )
    return report


def _cmd_init(args: argparse.Namespace) -> int:
    try:
        dialect = validate_dialect(args.dialect)
    except ValueError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    output = Path(args.out)
    if output.exists() and not args.force and not args.dry_run:
        print(
            f"错误: 输出文件已存在: {output}（使用 --force 覆盖）",
            file=sys.stderr,
        )
        return EXIT_CONFIG_ERROR
    try:
        contract, scan = init_from_path(
            args.path,
            dialect=dialect,
            output_path=output,
            timezone=args.timezone,
            currency=args.currency,
        )
    except MetricContractError as exc:
        # Empty repositories are a normal first-run state; make the guidance
        # explicit rather than dumping a traceback.
        if "没有找到 .sql 文件" in str(exc):
            print("未找到 .sql 文件；请把 SQL 放到目录中，或用 --path 指定路径。", file=sys.stderr)
            return EXIT_OK
        print(f"错误: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    if args.dry_run:
        from .config import dump_contract

        print(dump_contract(contract))
    else:
        try:
            write_contract_file(output, contract)
        except OSError as exc:
            print(f"错误: 无法写入契约文件 {output}: {exc}", file=sys.stderr)
            return EXIT_CONFIG_ERROR
    print(
        f"已发现 {len(contract.metrics)} 个候选指标"
        + (f"，写入 {output}" if not args.dry_run else "（dry-run，未写文件）")
    )
    for issue in scan.issues:
        print(f"警告: {issue.source}:{issue.line} {issue.message}", file=sys.stderr)
    return EXIT_OK


def _cmd_check(args: argparse.Namespace) -> int:
    if args.base_ref and not args.changed:
        print("错误: --base-ref 需要与 --changed 一起使用", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    try:
        report = check_contract(
            args.config,
            path_override=args.path,
            changed_only=args.changed,
            base_ref=args.base_ref,
        )
    except (MetricContractError, ValueError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    _print_report(_render_report(report, args.format, ci=args.ci))
    return _report_exit_code(report, args.fail_on)


def _cmd_diff(args: argparse.Namespace) -> int:
    try:
        dialect = validate_dialect(args.dialect)
        report = _diff_report(
            args.base,
            args.head,
            dialect=dialect,
            fail_on=args.fail_on,
        )
    except (MetricContractError, ValueError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    _print_report(_render_report(report, args.format))
    return _report_exit_code(report, args.fail_on)


def _cmd_report(args: argparse.Namespace) -> int:
    if args.base_ref and not args.changed:
        print("错误: --base-ref 需要与 --changed 一起使用", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    try:
        report = check_contract(
            args.config,
            path_override=args.path,
            changed_only=args.changed,
            base_ref=args.base_ref,
        )
    except (MetricContractError, ValueError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    out_dir = Path(args.out)
    suffix = "html" if args.format == "html" else "md"
    target = out_dir / f"metriccontract-report.{suffix}"
    content = render_html(report) if args.format == "html" else render_markdown(report)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    except OSError as exc:
        print(f"错误: 无法写入报告 {target}: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    print(f"报告已写入 {target}")
    return _report_exit_code(report, args.fail_on)


def _cmd_accept(args: argparse.Namespace) -> int:
    if args.format == "json" and not args.dry_run:
        print("错误: accept --format json 需要与 --dry-run 一起使用", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    if args.base_ref and not args.changed:
        print("错误: --base-ref 需要与 --changed 一起使用", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    try:
        result = accept_baselines(
            args.config,
            path_override=args.path,
            changed_only=args.changed,
            base_ref=args.base_ref,
            metric_patterns=args.metric,
            reason=args.reason,
            dry_run=args.dry_run,
        )
    except (MetricContractError, ValueError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    if args.format == "json":
        payload = {
            "version": 1,
            "config_path": result.config_path,
            "written": result.written,
            "changes": [asdict(item) for item in result.preview],
            "skipped_missing": result.skipped_missing,
            "skipped_out_of_scope": result.skipped_out_of_scope,
            "excluded": result.excluded,
        }
        _print_report(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        return EXIT_OK

    changed = result.updated + result.added
    if changed:
        for name in result.updated:
            print(f"更新基线: {name}")
        for name in result.added:
            print(f"新增基线: {name}")
    else:
        print("没有需要接受的基线变更。")
    if result.skipped_missing:
        print("跳过缺失指标: " + ", ".join(result.skipped_missing), file=sys.stderr)
    if result.skipped_out_of_scope:
        print(f"跳过检查范围外指标: {result.skipped_out_of_scope}", file=sys.stderr)
    if result.excluded:
        print("排除指标: " + ", ".join(result.excluded), file=sys.stderr)
    if result.written:
        print(f"基线已写回 {result.config_path}")
    elif changed:
        print("dry-run，未写文件")
    return EXIT_OK


def _cmd_gui(args: argparse.Namespace) -> int:
    try:
        from .gui import gui_runtime_check, run_gui
    except ImportError as exc:
        print(f"错误: 当前 Python 未安装 Tkinter: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    if args.check_runtime:
        try:
            version = gui_runtime_check()
        except Exception as exc:
            print(f"错误: 图形界面不可用: {exc}", file=sys.stderr)
            return EXIT_CONFIG_ERROR
        print(f"Tkinter {version} 可用")
        return EXIT_OK
    try:
        return run_gui(args.config, args.path)
    except Exception as exc:
        print(f"错误: 启动图形界面失败: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args_list = list(argv) if argv is not None else sys.argv[1:]
    if not args_list:
        return _cmd_gui(
            argparse.Namespace(
                config="metriccontract.yaml",
                path=[],
                check_runtime=False,
            )
        )
    args = parser.parse_args(args_list)
    if args.command == "init":
        return _cmd_init(args)
    if args.command == "check":
        return _cmd_check(args)
    if args.command == "accept":
        return _cmd_accept(args)
    if args.command == "gui":
        return _cmd_gui(args)
    if args.command == "diff":
        return _cmd_diff(args)
    if args.command == "report":
        return _cmd_report(args)
    parser.error("未知命令")
    return EXIT_CONFIG_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
