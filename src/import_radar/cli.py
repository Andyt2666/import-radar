"""Command-line interface for import-radar."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .graph import DependencyGraph
from .manifests import audit_dependencies, parse_manifests
from .models import ScanConfig, ScanResult
from .reporters import render_dot, render_html, render_json, render_mermaid, render_terminal
from .rules import evaluate_rules, load_policy
from .scanner import scan_project

_DEFAULT_POLICY_TEMPLATE = """# import-radar architectural policy configuration
# Layers are ordered from highest (outermost) to lowest (core/foundation).
# Lower layers must never import higher layers.
layers = [
  # "mypkg.cli",
  # "mypkg.services",
  # "mypkg.domain",
]

# Enforce strict CI thresholds (optional)
max_cycles = 0
fail_on_phantom = true

# Explicit forbidden import rules
# [[forbid]]
# from = "mypkg.domain"
# to = "mypkg.infra"
# reason = "Keep domain pure and persistence-agnostic"

# Boundary allow-list rules
# [[allow_only]]
# from = "mypkg.cli"
# allow = ["mypkg.services", "mypkg.models"]

# Custom PyPI/Conda package -> import module mappings
# [package_map]
# my-custom-pkg = ["custom_mod"]
"""


def run_analysis(
    target_dir: str | Path,
    *,
    ignore_type_checking: bool = False,
    ignore_optional: bool = False,
    include_tests: bool = False,
    config_path: str | Path | None = None,
) -> tuple[ScanResult, int | None, bool]:
    """Execute full AST scan, graph analysis, manifest audit, and policy evaluation."""
    root = Path(target_dir).resolve()
    policy = load_policy(root, config_path=config_path)
    cfg = ScanConfig(
        ignore_type_checking=ignore_type_checking,
        ignore_optional=ignore_optional,
        include_tests=True,
    )
    all_modules, parse_errors = scan_project(root, cfg)
    graph_modules = (
        all_modules
        if include_tests
        else {name: node for name, node in all_modules.items() if not node.is_test}
    )
    graph = DependencyGraph(graph_modules)
    cycles = graph.find_cycles()
    sccs = graph.cyclic_sccs()
    metrics = graph.compute_metrics()

    manifest = parse_manifests(root)
    audit = audit_dependencies(
        all_modules,
        manifest,
        custom_package_map=policy.package_map,
        ignore_unused=policy.ignore_unused,
    )
    violations = evaluate_rules(graph_modules, policy)

    result = ScanResult(
        root_dir=str(root),
        modules=graph_modules,
        sccs=sccs,
        cycles=cycles,
        metrics=metrics,
        audit=audit,
        violations=violations,
        parse_errors=parse_errors,
    )
    return result, policy.max_cycles, policy.fail_on_phantom


def _add_common_scan_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("path", nargs="?", default=".", help="Target Python project directory (default: .)")
    parser.add_argument("--config", default=None, help="Path to .import-radar.toml policy file")
    parser.add_argument("--ignore-type-checking", action="store_true", help="Ignore imports inside `if TYPE_CHECKING:`")
    parser.add_argument("--ignore-optional", action="store_true", help="Ignore imports inside `try/except ImportError:`")
    parser.add_argument("--include-tests", action="store_true", help="Include test files in internal graph analysis")
    parser.add_argument("--no-color", action="store_true", help="Disable ANSI colors in terminal output")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="import-radar",
        description="Zero-dependency Python AST architecture, circular import, and dependency drift auditor.",
    )
    parser.add_argument("--version", action="version", version=f"import-radar {__version__}")

    sub = parser.add_subparsers(dest="command", required=True)

    # scan
    p_scan = sub.add_parser("scan", help="Run full analysis (graph, cycles, dependency audit, policy rules)")
    _add_common_scan_flags(p_scan)
    p_scan.add_argument("--format", choices=["text", "json", "mermaid", "dot", "html"], default="text")
    p_scan.add_argument("-o", "--output", default=None, help="Write report output to file instead of stdout")

    # cycles
    p_cyc = sub.add_parser("cycles", help="Detect circular imports and exit non-zero if any exist")
    _add_common_scan_flags(p_cyc)
    p_cyc.add_argument("--format", choices=["text", "json"], default="text")

    # deps
    p_deps = sub.add_parser("deps", help="Audit AST third-party imports against pyproject.toml/requirements/environment.yml")
    _add_common_scan_flags(p_deps)
    p_deps.add_argument("--format", choices=["text", "json"], default="text")
    p_deps.add_argument("--strict-unused", action="store_true", help="Also fail if unused declared runtime dependencies exist")

    # check
    p_chk = sub.add_parser("check", help="Evaluate architecture rules & CI gates, exiting 1 on failure")
    _add_common_scan_flags(p_chk)
    p_chk.add_argument("--max-cycles", type=int, default=None, help="Maximum allowed circular dependency count")
    p_chk.add_argument("--fail-on-phantom", action="store_true", help="Fail if undeclared runtime imports are found")
    p_chk.add_argument("--format", choices=["text", "json"], default="text")

    # graph
    p_graph = sub.add_parser("graph", help="Export dependency graph as Mermaid, DOT, or interactive HTML")
    _add_common_scan_flags(p_graph)
    p_graph.add_argument("--format", choices=["mermaid", "dot", "html"], default="mermaid")
    p_graph.add_argument("-o", "--output", default=None, help="Output file path")

    # init
    p_init = sub.add_parser("init", help="Create a starter .import-radar.toml policy file")
    p_init.add_argument("path", nargs="?", default=".", help="Project root directory")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing .import-radar.toml")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "init":
        root = Path(args.path).resolve()
        target = root / ".import-radar.toml"
        if target.exists() and not args.force:
            print(f"Already exists: {target} (use --force to overwrite)", file=sys.stderr)
            return 1
        target.write_text(_DEFAULT_POLICY_TEMPLATE, encoding="utf-8")
        print(f"Created {target}")
        return 0

    target_path = Path(args.path).resolve()
    if not target_path.exists():
        print(f"Error: path does not exist: {target_path}", file=sys.stderr)
        return 2

    include_tests = bool(args.include_tests)

    result, cfg_max_cycles, cfg_fail_phantom = run_analysis(
        target_path,
        ignore_type_checking=bool(args.ignore_type_checking),
        ignore_optional=bool(args.ignore_optional),
        include_tests=include_tests,
        config_path=args.config,
    )

    use_color = sys.stdout.isatty() and not bool(args.no_color)

    if args.command == "scan":
        fmt = args.format
        if fmt == "json":
            out = render_json(result)
        elif fmt == "mermaid":
            out = render_mermaid(result)
        elif fmt == "dot":
            out = render_dot(result)
        elif fmt == "html":
            out = render_html(result)
        else:
            out = render_terminal(result, use_color=use_color)

        if args.output:
            Path(args.output).write_text(out, encoding="utf-8")
            print(f"Wrote {fmt} report to {args.output}")
        else:
            sys.stdout.write(out)
        return 0

    if args.command == "graph":
        fmt = args.format
        if fmt == "mermaid":
            out = render_mermaid(result)
        elif fmt == "dot":
            out = render_dot(result)
        else:
            out = render_html(result)
        if args.output:
            Path(args.output).write_text(out, encoding="utf-8")
            print(f"Wrote {fmt} graph to {args.output}")
        else:
            sys.stdout.write(out)
        return 0

    if args.command == "cycles":
        out = render_json(result) if args.format == "json" else render_terminal(result, use_color=use_color)
        sys.stdout.write(out)
        return 1 if result.cycles else 0

    if args.command == "deps":
        out = render_json(result) if args.format == "json" else render_terminal(result, use_color=use_color)
        sys.stdout.write(out)
        failed = bool(result.audit.phantom_dependencies or result.audit.dev_leaks_in_runtime)
        if args.strict_unused and result.audit.unused_runtime_dependencies:
            failed = True
        return 1 if failed else 0

    if args.command == "check":
        out = render_json(result) if args.format == "json" else render_terminal(result, use_color=use_color)
        sys.stdout.write(out)
        max_cyc = args.max_cycles if args.max_cycles is not None else cfg_max_cycles
        fail_phantom = bool(args.fail_on_phantom) or cfg_fail_phantom
        failed = bool(result.violations)
        if max_cyc is not None and len(result.cycles) > max_cyc:
            failed = True
        if fail_phantom and (result.audit.phantom_dependencies or result.audit.dev_leaks_in_runtime):
            failed = True
        return 1 if failed else 0

    return 0
