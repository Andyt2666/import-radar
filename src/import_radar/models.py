"""Core data models for import-radar."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class ImportRef:
    """Represents a single import statement discovered in a Python source file."""

    source_module: str
    raw_target: str
    resolved_target: str
    top_level: str
    lineno: int
    kind: str  # "absolute", "relative", "dynamic"
    category: str  # "internal", "stdlib", "third_party"
    is_type_checking: bool = False
    is_optional: bool = False
    names: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ModuleNode:
    """Represents a discovered Python module within the scanned project."""

    name: str
    file_path: str
    rel_path: str
    is_package: bool
    is_test: bool
    loc: int
    imports: list[ImportRef] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        return data


@dataclass(frozen=True)
class ModuleMetrics:
    """Coupling and architectural metrics for an internal module."""

    module: str
    afferent: int
    efferent: int
    instability: float
    layer: int
    external_deps: int
    in_cycle: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CycleInfo:
    """Represents an elementary circular import cycle among internal modules."""

    nodes: tuple[str, ...]
    edges: tuple[tuple[str, str, int], ...]  # (src, dst, lineno)

    @property
    def length(self) -> int:
        return len(self.nodes)

    def format_path(self) -> str:
        return " -> ".join([*self.nodes, self.nodes[0]])

    def to_dict(self) -> dict[str, Any]:
        return {
            "nodes": list(self.nodes),
            "edges": [{"from": s, "to": d, "lineno": ln} for s, d, ln in self.edges],
            "path": self.format_path(),
        }


@dataclass
class ManifestSpec:
    """Dependencies parsed from project manifest files."""

    project_names: set[str] = field(default_factory=set)
    runtime_packages: dict[str, list[str]] = field(default_factory=dict)
    dev_packages: dict[str, list[str]] = field(default_factory=dict)
    sources: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_names": sorted(self.project_names),
            "runtime_packages": {k: v for k, v in sorted(self.runtime_packages.items())},
            "dev_packages": {k: v for k, v in sorted(self.dev_packages.items())},
            "sources": list(self.sources),
        }


@dataclass
class DependencyAudit:
    """Cross-reference result between AST-discovered imports and declared manifests."""

    manifests_found: list[str] = field(default_factory=list)
    used_runtime_packages: set[str] = field(default_factory=set)
    used_test_packages: set[str] = field(default_factory=set)
    phantom_dependencies: dict[str, list[str]] = field(default_factory=dict)
    unused_runtime_dependencies: dict[str, list[str]] = field(default_factory=dict)
    dev_leaks_in_runtime: dict[str, list[str]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifests_found": list(self.manifests_found),
            "used_runtime_packages": sorted(self.used_runtime_packages),
            "used_test_packages": sorted(self.used_test_packages),
            "phantom_dependencies": {k: sorted(v) for k, v in sorted(self.phantom_dependencies.items())},
            "unused_runtime_dependencies": {
                k: sorted(v) for k, v in sorted(self.unused_runtime_dependencies.items())
            },
            "dev_leaks_in_runtime": {k: sorted(v) for k, v in sorted(self.dev_leaks_in_runtime.items())},
        }


@dataclass(frozen=True)
class RuleViolation:
    """Represents a violation of an architectural boundary or layering rule."""

    rule_type: str  # "layer_order", "forbid", "allow_only"
    source_module: str
    target_module: str
    lineno: int
    message: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ScanConfig:
    """Configuration options controlling AST scanning and filtering."""

    ignore_type_checking: bool = False
    ignore_optional: bool = False
    include_tests: bool = False
    exclude_dirs: tuple[str, ...] = (
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "env",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        "build",
        "dist",
        "node_modules",
        "site-packages",
    )


@dataclass
class ScanResult:
    """Complete analysis output for a scanned Python codebase."""

    root_dir: str
    modules: dict[str, ModuleNode]
    sccs: list[list[str]]
    cycles: list[CycleInfo]
    metrics: dict[str, ModuleMetrics]
    audit: DependencyAudit
    violations: list[RuleViolation] = field(default_factory=list)
    parse_errors: list[dict[str, str]] = field(default_factory=list)

    @property
    def internal_edge_count(self) -> int:
        seen: set[tuple[str, str]] = set()
        for mod in self.modules.values():
            for imp in mod.imports:
                if imp.category == "internal" and imp.resolved_target in self.modules:
                    seen.add((mod.name, imp.resolved_target))
        return len(seen)

    def to_dict(self) -> dict[str, Any]:
        return {
            "root_dir": self.root_dir,
            "summary": {
                "module_count": len(self.modules),
                "internal_edge_count": self.internal_edge_count,
                "cycle_count": len(self.cycles),
                "phantom_dependency_count": len(self.audit.phantom_dependencies),
                "unused_dependency_count": len(self.audit.unused_runtime_dependencies),
                "dev_leak_count": len(self.audit.dev_leaks_in_runtime),
                "violation_count": len(self.violations),
                "parse_error_count": len(self.parse_errors),
            },
            "modules": {name: mod.to_dict() for name, mod in sorted(self.modules.items())},
            "sccs": [list(scc) for scc in self.sccs],
            "cycles": [c.to_dict() for c in self.cycles],
            "metrics": {name: m.to_dict() for name, m in sorted(self.metrics.items())},
            "audit": self.audit.to_dict(),
            "violations": [v.to_dict() for v in self.violations],
            "parse_errors": list(self.parse_errors),
        }
