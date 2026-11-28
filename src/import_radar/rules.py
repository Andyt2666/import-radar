"""Architectural boundary & layering policy loader and evaluator."""

from __future__ import annotations

import fnmatch
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .models import ModuleNode, RuleViolation


@dataclass
class ForbidRule:
    """Forbids imports from matching source modules to matching target modules."""

    from_pattern: str
    to_pattern: str
    reason: str = ""


@dataclass
class AllowOnlyRule:
    """Restricts matching source modules to import only specified internal prefixes/patterns."""

    from_pattern: str
    allow_patterns: list[str]
    reason: str = ""


@dataclass
class PolicyConfig:
    """Architectural rules and audit thresholds loaded from config."""

    layers: list[str] = field(default_factory=list)  # Ordered highest -> lowest
    forbid: list[ForbidRule] = field(default_factory=list)
    allow_only: list[AllowOnlyRule] = field(default_factory=list)
    package_map: dict[str, list[str]] = field(default_factory=dict)
    ignore_unused: set[str] = field(default_factory=set)
    max_cycles: int | None = None
    fail_on_phantom: bool = False
    config_source: str | None = None


def _matches(module_name: str, pattern: str) -> bool:
    """Match a module name against either a package prefix or a glob pattern."""
    if any(ch in pattern for ch in ("*", "?", "[")):
        return fnmatch.fnmatch(module_name, pattern)
    return module_name == pattern or module_name.startswith(f"{pattern}.")


def load_policy(root_dir: str | Path, config_path: str | Path | None = None) -> PolicyConfig:
    """Load policy from explicit config path, `.import-radar.toml`, or `pyproject.toml`."""
    root = Path(root_dir).resolve()
    raw_cfg: dict[str, object] = {}
    source: str | None = None

    if config_path is not None:
        cfg_file = Path(config_path)
        if not cfg_file.is_absolute():
            cfg_file = root / cfg_file
        if cfg_file.is_file():
            raw_cfg = tomllib.loads(cfg_file.read_text(encoding="utf-8", errors="replace"))
            source = str(cfg_file.name)
    else:
        dot_cfg = root / ".import-radar.toml"
        pyproject = root / "pyproject.toml"
        if dot_cfg.is_file():
            raw_cfg = tomllib.loads(dot_cfg.read_text(encoding="utf-8", errors="replace"))
            source = ".import-radar.toml"
        elif pyproject.is_file():
            pdata = tomllib.loads(pyproject.read_text(encoding="utf-8", errors="replace"))
            tool_sec = pdata.get("tool", {})
            if isinstance(tool_sec, dict) and isinstance(tool_sec.get("import-radar"), dict):
                raw_cfg = tool_sec["import-radar"]
                source = "pyproject.toml [tool.import-radar]"

    policy = PolicyConfig(config_source=source)
    if not raw_cfg:
        return policy

    layers = raw_cfg.get("layers", [])
    if isinstance(layers, list):
        policy.layers = [str(item) for item in layers]

    for rule in raw_cfg.get("forbid", []) or []:
        if isinstance(rule, dict) and "from" in rule and "to" in rule:
            policy.forbid.append(
                ForbidRule(
                    from_pattern=str(rule["from"]),
                    to_pattern=str(rule["to"]),
                    reason=str(rule.get("reason", "")),
                )
            )

    for rule in raw_cfg.get("allow_only", []) or []:
        if isinstance(rule, dict) and "from" in rule and "allow" in rule:
            allow_list = rule["allow"]
            if isinstance(allow_list, list):
                policy.allow_only.append(
                    AllowOnlyRule(
                        from_pattern=str(rule["from"]),
                        allow_patterns=[str(a) for a in allow_list],
                        reason=str(rule.get("reason", "")),
                    )
                )

    pkg_map = raw_cfg.get("package_map", {})
    if isinstance(pkg_map, dict):
        for k, v in pkg_map.items():
            if isinstance(v, list):
                policy.package_map[str(k)] = [str(x) for x in v]
            elif isinstance(v, str):
                policy.package_map[str(k)] = [v]

    ign = raw_cfg.get("ignore_unused", [])
    if isinstance(ign, list):
        policy.ignore_unused = {str(x) for x in ign}

    if isinstance(raw_cfg.get("max_cycles"), int):
        policy.max_cycles = int(raw_cfg["max_cycles"])  # type: ignore[arg-type]
    if isinstance(raw_cfg.get("fail_on_phantom"), bool):
        policy.fail_on_phantom = bool(raw_cfg["fail_on_phantom"])

    return policy


def _layer_index(module_name: str, layers: list[str]) -> int | None:
    """Return the index in `layers` (0 = highest layer) or None if unmatched."""
    best_idx: int | None = None
    best_len = -1
    for idx, pattern in enumerate(layers):
        if _matches(module_name, pattern) and len(pattern) > best_len:
            best_idx = idx
            best_len = len(pattern)
    return best_idx


def evaluate_rules(modules: dict[str, ModuleNode], policy: PolicyConfig) -> list[RuleViolation]:
    """Evaluate layer ordering, forbid, and allow_only rules against internal imports."""
    violations: list[RuleViolation] = []
    seen: set[tuple[str, str, str, int]] = set()

    for mod_name, node in sorted(modules.items()):
        src_layer = _layer_index(mod_name, policy.layers) if policy.layers else None

        for imp in node.imports:
            if imp.category != "internal":
                continue
            target = imp.resolved_target
            if target == mod_name or target not in modules:
                continue

            # 1. Layer ordering: lower layer (larger index) must NOT import higher layer (smaller index)
            if src_layer is not None:
                dst_layer = _layer_index(target, policy.layers)
                if dst_layer is not None and src_layer > dst_layer:
                    key = ("layer_order", mod_name, target, imp.lineno)
                    if key not in seen:
                        seen.add(key)
                        violations.append(
                            RuleViolation(
                                rule_type="layer_order",
                                source_module=mod_name,
                                target_module=target,
                                lineno=imp.lineno,
                                message=(
                                    f"Lower layer '{policy.layers[src_layer]}' ({mod_name}) "
                                    f"must not import higher layer '{policy.layers[dst_layer]}' ({target})"
                                ),
                            )
                        )

            # 2. Explicit forbid rules
            for frule in policy.forbid:
                if _matches(mod_name, frule.from_pattern) and _matches(target, frule.to_pattern):
                    key = ("forbid", mod_name, target, imp.lineno)
                    if key not in seen:
                        seen.add(key)
                        suffix = f" ({frule.reason})" if frule.reason else ""
                        violations.append(
                            RuleViolation(
                                rule_type="forbid",
                                source_module=mod_name,
                                target_module=target,
                                lineno=imp.lineno,
                                message=f"Forbidden import {mod_name} -> {target}{suffix}",
                            )
                        )

            # 3. Allow-only boundary rules
            for arule in policy.allow_only:
                if _matches(mod_name, arule.from_pattern):
                    # Always permit imports within the same matched boundary unless explicitly outside
                    allowed = _matches(target, arule.from_pattern) or any(
                        _matches(target, pat) for pat in arule.allow_patterns
                    )
                    if not allowed:
                        key = ("allow_only", mod_name, target, imp.lineno)
                        if key not in seen:
                            seen.add(key)
                            suffix = f" ({arule.reason})" if arule.reason else ""
                            violations.append(
                                RuleViolation(
                                    rule_type="allow_only",
                                    source_module=mod_name,
                                    target_module=target,
                                    lineno=imp.lineno,
                                    message=(
                                        f"Boundary violation: {mod_name} imported {target}, "
                                        f"allowed only {arule.allow_patterns}{suffix}"
                                    ),
                                )
                            )

    return violations
