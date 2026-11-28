# import-radar

**Zero-dependency Python AST architecture analyzer, circular import detector, coupling metrics engine, and Conda/pip dependency drift auditor.**

**零依赖 Python AST 架构分析器：模块依赖图构建、循环导入检测、耦合度指标评估、架构分层边界检查，以及 `pyproject.toml` / `requirements.txt` / Conda `environment.yml` 依赖漂移审计工具。**

---

## Why `import-radar`? / 项目动机

As Python codebases grow, architectural entropy creeps in silently:
- **Circular imports (`ImportError` / tangled coupling)** appear across modules and packages.
- **Layering violations** occur when core domain logic starts importing CLI/web/infrastructure modules.
- **Manifest drift** breaks deployments: code imports a third-party package that was never added to `pyproject.toml` or `environment.yml` (**phantom dependency**), test-only packages leak into runtime code (**dev leak**), or obsolete packages stay pinned forever (**unused dependency**).

`import-radar` solves all three in a **single, pure-Python 3.11+ standard-library package** with zero external runtime dependencies.

随着 Python 项目规模增长，架构腐化往往悄无声息地发生：模块循环依赖、底层领域代码反向依赖上层接口、代码里 `import` 了未在 `pyproject.toml` / `environment.yml` 中声明的幽灵依赖，或是测试依赖泄漏到生产代码中。`import-radar` 完全基于 Python 3.11+ 标准库构建，无需任何第三方运行时依赖即可完成静态架构体检与 CI 门禁校验。

---

## Key Features / 核心功能

1. **Accurate AST Import Scanner / 精准 AST 导入解析**
   - Supports both `src/` and flat package layouts, `__init__.py` packages, and multi-level relative imports (`from . import x`, `from ..utils import y`).
   - Distinguishes `internal`, `stdlib` (`sys.stdlib_module_names`), and `third_party` imports.
   - Detects `if TYPE_CHECKING:` blocks, `try / except ImportError:` optional imports, and literal dynamic imports (`importlib.import_module("...")`, `__import__("...")`).

2. **Cycle Detection & Coupling Metrics / 循环依赖检测与耦合指标**
   - Uses **Tarjan's Strongly Connected Components (SCC)** algorithm and bounded elementary cycle enumeration to pinpoint exact cycles (`A -> B -> C -> A`) with file line numbers.
   - Computes Robert C. Martin's coupling metrics per module:
     - **Afferent Coupling ($C_a$)**: Incoming internal dependents
     - **Efferent Coupling ($C_e$)**: Outgoing internal dependencies
     - **Instability ($I = C_e / (C_a + C_e)$)**
     - **Topological Layer**: Bottom-up depth on the condensed SCC DAG

3. **Conda & PyPI Manifest Drift Audit / Conda 与 PyPI 依赖漂移审计**
   - Parses `pyproject.toml` (PEP 621, PEP 735 `dependency-groups`, Poetry), `requirements*.txt` (including `-r` includes), and Conda `environment.yml` (both Conda specs and nested `pip:` lists).
   - Built-in distribution-to-import mapping (e.g., `pyyaml → yaml`, `pillow → PIL`, `scikit-learn → sklearn`, `beautifulsoup4 → bs4`, `opencv-python → cv2`, `python-dotenv → dotenv`, etc.) plus custom `[package_map]` overrides.
   - Reports **Phantom Dependencies**, **Dev Leaks in Runtime**, and **Unused Runtime Dependencies**.

4. **Declarative Architecture Policy Engine / 架构分层与边界规则引擎**
   - Configure rules in `.import-radar.toml` or `[tool.import-radar]` inside `pyproject.toml`:
     - `layers`: Strict top-down layer ordering (lower layers cannot import higher layers)
     - `[[forbid]]`: Explicit forbidden dependency edges
     - `[[allow_only]]`: Boundary allow-lists for strict module isolation
     - CI thresholds (`max_cycles`, `fail_on_phantom`)

5. **Multi-Format Visualization & Reports / 多格式报告与零依赖交互式 HTML 依赖图**
   - **Terminal** (clean ANSI summary & coupling table)
   - **JSON** (`--format json` for CI/automation)
   - **Mermaid** (`--format mermaid` with cycle edges highlighted)
   - **Graphviz DOT** (`--format dot`)
   - **Interactive HTML Explorer** (`--format html -o report.html`): Single-file offline SVG dependency explorer with node focus tracing, search filtering, cycle isolation, and sortable metrics table.

---

## Architecture & Directory Structure / 目录结构

```text
import-radar/
├── .gitignore
├── LICENSE
├── README.md
├── environment.yml              # Conda environment definition
├── pyproject.toml               # Package metadata & self-dogfooding policy rules
├── src/
│   └── import_radar/
│       ├── __init__.py          # Public Python API exports
│       ├── __main__.py          # `python -m import_radar` entry point
│       ├── models.py            # Core dataclasses (ImportRef, ModuleNode, CycleInfo, ScanResult)
│       ├── scanner.py           # Layout discovery, AST visitor, relative/dynamic import resolution
│       ├── graph.py             # DependencyGraph, iterative Tarjan SCC, cycle finder, layer & Ca/Ce metrics
│       ├── manifests.py         # Parsers for pyproject.toml, requirements*.txt, environment.yml + drift audit
│       ├── rules.py             # Policy loader & evaluator (layers, forbid, allow_only)
│       ├── reporters.py         # Terminal, JSON, Mermaid, DOT, and interactive HTML/SVG renderers
│       └── cli.py               # Subcommand CLI (scan, cycles, deps, check, graph, init)
└── tests/
    ├── conftest.py
    ├── test_scanner.py
    ├── test_graph.py
    ├── test_manifests.py
    ├── test_rules.py
    ├── test_reporters.py
    └── test_cli.py
```

---

## Installation / 安装方式

### Option 1: Conda Environment (Recommended / 推荐)

```bash
conda env create -f environment.yml
conda activate import-radar
pip install -e . --no-build-isolation
```

### Option 2: Standard pip / editable install

Requires Python **3.11+**.

```bash
pip install -e ".[dev]"
```

Or run directly from source without installing by setting `PYTHONPATH=src`:

```bash
python -m import_radar scan .
```

---

## Quick Start & CLI Usage / 快速上手

### 1. Run a Full Scan / 全量架构扫描

```bash
import-radar scan .
```

Export JSON or an interactive HTML dependency explorer:

```bash
import-radar scan . --format json -o report.json
import-radar graph . --format html -o architecture.html
import-radar graph . --format mermaid -o deps.mmd
```

### 2. Detect Circular Imports (CI Gate) / 循环依赖检查

Exits with status `1` if any circular dependencies are found:

```bash
import-radar cycles . --ignore-type-checking
```

### 3. Audit Dependencies Against Manifests / 依赖漂移审计

Compares AST third-party imports against `pyproject.toml`, `requirements*.txt`, and `environment.yml`:

```bash
import-radar deps .
import-radar deps . --strict-unused
```

### 4. Enforce Architecture Layering & Boundaries / 架构边界规则校验

Initialize a starter `.import-radar.toml` policy file:

```bash
import-radar init .
```

Example `.import-radar.toml` (or `[tool.import-radar]` in `pyproject.toml`):

```toml
# Ordered from highest (outermost) layer to lowest (core/foundation)
layers = [
  "myapp.cli",
  "myapp.services",
  "myapp.domain",
  "myapp.models",
]

max_cycles = 0
fail_on_phantom = true
ignore_unused = ["pytest"]

[[forbid]]
from = "myapp.domain"
to = "myapp.infra"
reason = "Domain layer must remain persistence-agnostic"

[[allow_only]]
from = "myapp.cli"
allow = ["myapp.services", "myapp.models"]

[package_map]
my-custom-dist = ["custom_import_name"]
```

Run the CI gate check:

```bash
import-radar check . --max-cycles 0 --fail-on-phantom
```

---

## Python API Usage / Python API 调用示例

```python
from import_radar import (
    DependencyGraph,
    ScanConfig,
    audit_dependencies,
    evaluate_rules,
    load_policy,
    parse_manifests,
    scan_project,
)

modules, parse_errors = scan_project(".", ScanConfig(ignore_type_checking=True))
graph = DependencyGraph(modules)

cycles = graph.find_cycles()
metrics = graph.compute_metrics()
audit = audit_dependencies(modules, parse_manifests("."))
violations = evaluate_rules(modules, load_policy("."))

print(f"Modules: {len(modules)}, Cycles: {len(cycles)}, Violations: {len(violations)}")
```

---

## Running Tests / 运行测试

```bash
pytest -v
```

You can also run `import-radar` on itself (self-check using `[tool.import-radar]` in `pyproject.toml`):

```bash
python -m import_radar check .
```

---

## License / 开源协议

MIT License © 2026 [Andyt2666](https://github.com/Andyt2666). See [LICENSE](LICENSE) for details.
