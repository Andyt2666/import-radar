"""Python source discovery, AST import extraction, and import target resolution."""

from __future__ import annotations

import ast
import os
import sys
from pathlib import Path

from .models import ImportRef, ModuleNode, ScanConfig

# Fallback stdlib set in case sys.stdlib_module_names is incomplete in exotic builds
_STDLIB_NAMES: frozenset[str] = getattr(sys, "stdlib_module_names", frozenset()) | frozenset(
    sys.builtin_module_names
)


def _is_test_path(rel_path: Path) -> bool:
    """Return True when a relative path looks like a test module or lives under tests/."""
    parts = {p.lower() for p in rel_path.parts}
    if "tests" in parts or "test" in parts:
        return True
    stem = rel_path.stem.lower()
    return stem.startswith("test_") or stem.endswith("_test") or stem == "conftest"


def _discover_source_roots(root: Path, exclude_dirs: set[str]) -> list[Path]:
    """Identify Python source roots (supporting both src/ layout and flat package layout)."""
    roots: list[Path] = []
    src_dir = root / "src"
    if src_dir.is_dir():
        has_py = any(
            p.suffix == ".py"
            for p in src_dir.rglob("*.py")
            if not any(part in exclude_dirs for part in p.relative_to(root).parts)
        )
        if has_py:
            roots.append(src_dir)
    if root not in roots:
        roots.append(root)
    return roots


def _module_name_from_path(py_file: Path, source_roots: list[Path], project_root: Path) -> tuple[str, bool]:
    """Derive a dotted module name and package flag from a Python file path."""
    is_pkg = py_file.name == "__init__.py"
    chosen_root = project_root
    for sr in source_roots:
        try:
            py_file.relative_to(sr)
            chosen_root = sr
            break
        except ValueError:
            continue

    rel = py_file.relative_to(chosen_root)
    parts = list(rel.parts)
    if is_pkg:
        parts = parts[:-1]
    else:
        parts[-1] = parts[-1][:-3]  # strip .py

    if not parts:
        return "__init__", True
    return ".".join(parts), is_pkg


def discover_modules(root: Path, config: ScanConfig) -> dict[str, tuple[Path, Path, bool, bool]]:
    """Discover Python modules in `root`.

    Returns a mapping: module_name -> (abs_path, rel_path, is_package, is_test).
    """
    exclude = set(config.exclude_dirs)
    source_roots = _discover_source_roots(root, exclude)
    discovered: dict[str, tuple[Path, Path, bool, bool]] = {}

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in exclude and not d.startswith(".egg-info"))
        for fname in sorted(filenames):
            if not fname.endswith(".py"):
                continue
            fpath = Path(dirpath) / fname
            rel_path = fpath.relative_to(root)
            is_test = _is_test_path(rel_path)
            if is_test and not config.include_tests:
                continue

            mod_name, is_pkg = _module_name_from_path(fpath, source_roots, root)
            # If a file lives under src/ AND we already walked root, avoid duplicate registration
            # when chosen_root is src_dir.
            if mod_name not in discovered:
                discovered[mod_name] = (fpath, rel_path, is_pkg, is_test)

    return discovered


def _resolve_relative_target(
    source_module: str,
    is_package: bool,
    level: int,
    module_part: str | None,
    imported_names: tuple[str, ...],
    internal_modules: set[str],
) -> list[tuple[str, tuple[str, ...]]]:
    """Resolve a relative import to one or more candidate dotted module names."""
    parts = source_module.split(".")
    base_parts = parts if is_package else parts[:-1]
    up = level - 1
    if up > len(base_parts):
        anchor_parts: list[str] = []
    elif up == 0:
        anchor_parts = list(base_parts)
    else:
        anchor_parts = list(base_parts[:-up])

    if module_part:
        target_parts = [*anchor_parts, *module_part.split(".")]
        base_target = ".".join(p for p in target_parts if p)
        # Check if `from .pkg import submod` points to an internal submodule
        resolved: list[tuple[str, tuple[str, ...]]] = []
        sub_hits: list[str] = []
        other_names: list[str] = []
        for alias_name in imported_names:
            candidate = f"{base_target}.{alias_name}" if base_target else alias_name
            if candidate in internal_modules:
                sub_hits.append(candidate)
            else:
                other_names.append(alias_name)
        for hit in sub_hits:
            resolved.append((hit, ()))
        if other_names or not sub_hits:
            if base_target:
                resolved.append((base_target, tuple(other_names)))
        return resolved

    # `from . import a, b`
    resolved = []
    for alias_name in imported_names:
        candidate = ".".join([*anchor_parts, alias_name]) if anchor_parts else alias_name
        if candidate in internal_modules:
            resolved.append((candidate, ()))
        elif anchor_parts:
            resolved.append((".".join(anchor_parts), (alias_name,)))
        else:
            resolved.append((alias_name, ()))
    return resolved or [(".".join(anchor_parts), ())]


def _classify_target(
    resolved_target: str,
    internal_modules: set[str],
    internal_top_levels: set[str],
) -> str:
    """Classify an import target as internal, stdlib, or third_party."""
    if not resolved_target:
        return "internal"
    top = resolved_target.split(".", 1)[0]
    if resolved_target in internal_modules or top in internal_top_levels:
        return "internal"
    if top in _STDLIB_NAMES:
        return "stdlib"
    return "third_party"


def _is_type_checking_test(test: ast.AST) -> bool:
    """Detect `if TYPE_CHECKING:` or `if typing.TYPE_CHECKING:` guards."""
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    if isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING":
        return True
    if isinstance(test, ast.BoolOp):
        return any(_is_type_checking_test(v) for v in test.values)
    return False


def _is_import_error_handler(handlers: list[ast.ExceptHandler]) -> bool:
    """Detect `except ImportError:` or `except ModuleNotFoundError:` blocks."""
    target_names = {"ImportError", "ModuleNotFoundError"}
    for handler in handlers:
        if handler.type is None:
            return True
        if isinstance(handler.type, ast.Name) and handler.type.id in target_names:
            return True
        if isinstance(handler.type, ast.Tuple):
            for elt in handler.type.elts:
                if isinstance(elt, ast.Name) and elt.id in target_names:
                    return True
    return False


class _ImportVisitor(ast.NodeVisitor):
    """AST visitor collecting import statements with TYPE_CHECKING and optional context."""

    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []
        self._type_checking_depth = 0
        self._optional_depth = 0

    def visit_If(self, node: ast.If) -> None:
        is_tc = _is_type_checking_test(node.test)
        if is_tc:
            self._type_checking_depth += 1
        for stmt in node.body:
            self.visit(stmt)
        if is_tc:
            self._type_checking_depth -= 1
        for stmt in node.orelse:
            self.visit(stmt)

    def visit_Try(self, node: ast.Try) -> None:
        is_opt = _is_import_error_handler(node.handlers)
        if is_opt:
            self._optional_depth += 1
        for stmt in node.body:
            self.visit(stmt)
        if is_opt:
            self._optional_depth -= 1
        for handler in node.handlers:
            for stmt in handler.body:
                self.visit(stmt)
        for stmt in node.orelse:
            self.visit(stmt)
        for stmt in node.finalbody:
            self.visit(stmt)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.events.append(
                {
                    "kind": "absolute",
                    "module": alias.name,
                    "level": 0,
                    "names": (),
                    "lineno": node.lineno,
                    "is_type_checking": self._type_checking_depth > 0,
                    "is_optional": self._optional_depth > 0,
                }
            )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        names = tuple(a.name for a in node.names)
        kind = "relative" if node.level > 0 else "absolute"
        self.events.append(
            {
                "kind": kind,
                "module": node.module,
                "level": node.level,
                "names": names,
                "lineno": node.lineno,
                "is_type_checking": self._type_checking_depth > 0,
                "is_optional": self._optional_depth > 0,
            }
        )

    def visit_Call(self, node: ast.Call) -> None:
        # Detect importlib.import_module("pkg.mod") or __import__("pkg")
        target_name: str | None = None
        if isinstance(node.func, ast.Name) and node.func.id == "__import__":
            if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                target_name = node.args[0].value
        elif isinstance(node.func, ast.Attribute) and node.func.attr == "import_module":
            if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                target_name = node.args[0].value

        if target_name:
            self.events.append(
                {
                    "kind": "dynamic",
                    "module": target_name,
                    "level": 0,
                    "names": (),
                    "lineno": node.lineno,
                    "is_type_checking": self._type_checking_depth > 0,
                    "is_optional": self._optional_depth > 0,
                }
            )
        self.generic_visit(node)


def _match_deepest_internal_module(target: str, internal_modules: set[str]) -> str:
    """Find the most specific known internal module matching `target` or its parent packages."""
    if target in internal_modules:
        return target
    parts = target.split(".")
    for idx in range(len(parts) - 1, 0, -1):
        prefix = ".".join(parts[:idx])
        if prefix in internal_modules:
            return prefix
    return target


def scan_project(root_dir: str | Path, config: ScanConfig | None = None) -> tuple[dict[str, ModuleNode], list[dict[str, str]]]:
    """Scan a Python codebase and extract resolved import relationships for each module."""
    cfg = config or ScanConfig()
    root = Path(root_dir).resolve()
    raw_modules = discover_modules(root, cfg)
    internal_modules = set(raw_modules.keys())
    internal_top_levels = {name.split(".", 1)[0] for name in internal_modules}

    modules: dict[str, ModuleNode] = {}
    parse_errors: list[dict[str, str]] = []

    for mod_name, (abs_path, rel_path, is_pkg, is_test) in sorted(raw_modules.items()):
        try:
            source_text = abs_path.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(source_text, filename=str(abs_path))
        except SyntaxError as exc:
            parse_errors.append(
                {
                    "module": mod_name,
                    "file": str(rel_path).replace("\\", "/"),
                    "error": f"SyntaxError: {exc.msg} (line {exc.lineno})",
                }
            )
            modules[mod_name] = ModuleNode(
                name=mod_name,
                file_path=str(abs_path),
                rel_path=str(rel_path).replace("\\", "/"),
                is_package=is_pkg,
                is_test=is_test,
                loc=0,
                imports=[],
            )
            continue

        loc = len(source_text.splitlines())
        visitor = _ImportVisitor()
        visitor.visit(tree)

        import_refs: list[ImportRef] = []
        for ev in visitor.events:
            is_tc = bool(ev["is_type_checking"])
            is_opt = bool(ev["is_optional"])
            if cfg.ignore_type_checking and is_tc:
                continue
            if cfg.ignore_optional and is_opt:
                continue

            kind = str(ev["kind"])
            raw_mod = ev["module"]
            level = int(ev["level"])  # type: ignore[arg-type]
            names = tuple(ev["names"])  # type: ignore[arg-type]
            lineno = int(ev["lineno"])  # type: ignore[arg-type]

            if kind == "relative":
                raw_target = "." * level + (str(raw_mod) if raw_mod else "")
                resolved_pairs = _resolve_relative_target(
                    source_module=mod_name,
                    is_package=is_pkg,
                    level=level,
                    module_part=str(raw_mod) if raw_mod else None,
                    imported_names=names,
                    internal_modules=internal_modules,
                )
                for target_mod, rem_names in resolved_pairs:
                    final_target = _match_deepest_internal_module(target_mod, internal_modules)
                    cat = _classify_target(final_target, internal_modules, internal_top_levels)
                    top = final_target.split(".", 1)[0] if final_target else ""
                    import_refs.append(
                        ImportRef(
                            source_module=mod_name,
                            raw_target=raw_target,
                            resolved_target=final_target,
                            top_level=top,
                            lineno=lineno,
                            kind=kind,
                            category=cat,
                            is_type_checking=is_tc,
                            is_optional=is_opt,
                            names=rem_names,
                        )
                    )
            else:
                mod_str = str(raw_mod or "")
                # If `from pkg import submod` matches an internal submodule, link directly to pkg.submod
                if names:
                    sub_hits: list[str] = []
                    other_names: list[str] = []
                    for alias_name in names:
                        candidate = f"{mod_str}.{alias_name}" if mod_str else alias_name
                        if candidate in internal_modules:
                            sub_hits.append(candidate)
                        else:
                            other_names.append(alias_name)
                    for hit in sub_hits:
                        import_refs.append(
                            ImportRef(
                                source_module=mod_name,
                                raw_target=hit,
                                resolved_target=hit,
                                top_level=hit.split(".", 1)[0],
                                lineno=lineno,
                                kind=kind,
                                category="internal",
                                is_type_checking=is_tc,
                                is_optional=is_opt,
                                names=(),
                            )
                        )
                    if other_names or not sub_hits:
                        final_target = _match_deepest_internal_module(mod_str, internal_modules)
                        cat = _classify_target(final_target, internal_modules, internal_top_levels)
                        import_refs.append(
                            ImportRef(
                                source_module=mod_name,
                                raw_target=mod_str,
                                resolved_target=final_target,
                                top_level=final_target.split(".", 1)[0],
                                lineno=lineno,
                                kind=kind,
                                category=cat,
                                is_type_checking=is_tc,
                                is_optional=is_opt,
                                names=tuple(other_names),
                            )
                        )
                else:
                    final_target = _match_deepest_internal_module(mod_str, internal_modules)
                    cat = _classify_target(final_target, internal_modules, internal_top_levels)
                    import_refs.append(
                        ImportRef(
                            source_module=mod_name,
                            raw_target=mod_str,
                            resolved_target=final_target,
                            top_level=final_target.split(".", 1)[0],
                            lineno=lineno,
                            kind=kind,
                            category=cat,
                            is_type_checking=is_tc,
                            is_optional=is_opt,
                            names=(),
                        )
                    )

        modules[mod_name] = ModuleNode(
            name=mod_name,
            file_path=str(abs_path),
            rel_path=str(rel_path).replace("\\", "/"),
            is_package=is_pkg,
            is_test=is_test,
            loc=loc,
            imports=import_refs,
        )

    return modules, parse_errors
