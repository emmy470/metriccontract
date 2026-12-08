# Contributing

Thanks for helping make metric definitions verifiable.

## Development

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\Activate.ps1
python -m pip install -U pip
pip install -e ".[dev]"
```

```bash
ruff check .
ruff format --check .
mypy src
pytest
```

CLI tests launch subprocesses; measure their coverage with:

```bash
COVERAGE_PROCESS_START="$PWD/pyproject.toml" \
PYTHONPATH="src:tests/coverage_site" \
coverage run -m pytest -q
coverage combine
coverage report --show-missing --fail-under=86
```

GUI 界面测试需要本机 Tkinter；Linux CI 使用 `xvfb-run`：

```bash
METRICCONTRACT_RUN_GUI_TESTS=1 xvfb-run -a pytest tests/test_gui_ui.py -q
```

The test suite is also compatible with the standard library:

```bash
PYTHONPATH=src python -m unittest discover -s tests -t .
```

## Rules

- Keep examples and fixtures synthetic. Never commit customer names, internal
  database names, connection strings, or credentials.
- Add a test for every new normalization or diff rule.
- Do not execute user SQL. The tool parses and fingerprints SQL only.
- Update `CHANGELOG.md` for user-visible changes.
- Keep CLI output and README examples in sync.

## Reporting bugs

Please include the SQL dialect, a minimal synthetic SQL snippet, the contract
baseline, expected behavior, and actual output. Redact anything proprietary.

## 作者与致谢

- **作者**：emmy470（GitHub：https://github.com/emmy470）｜ KingSleyF（Gitee：https://gitee.com/KingSleyF）
