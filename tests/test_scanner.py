"""Tests for AST scanning, layout discovery, and import resolution."""

from __future__ import annotations

from import_radar.models import ScanConfig
from import_radar.scanner import scan_project


def test_src_layout_and_relative_imports(make_project):
    root = make_project(
        {
            "src/demo/__init__.py": "from .core import run\n",
            "src/demo/core/__init__.py": "from .engine import run\n",
            "src/demo/core/engine.py": "from ..utils import helper\nimport json\nimport requests\n",
            "src/demo/utils.py": "def helper():\n    return 42\n",
        }
    )

    modules, errors = scan_project(root)
    assert not errors
    assert set(modules.keys()) == {"demo", "demo.core", "demo.core.engine", "demo.utils"}

    engine = modules["demo.core.engine"]
    targets = {(imp.resolved_target, imp.category, imp.kind) for imp in engine.imports}
    assert ("demo.utils", "internal", "relative") in targets
    assert ("json", "stdlib", "absolute") in targets
    assert ("requests", "third_party", "absolute") in targets


def test_type_checking_and_optional_import_flags(make_project):
    root = make_project(
        {
            "pkg/__init__.py": "",
            "pkg/app.py": (
                "from typing import TYPE_CHECKING\n"
                "if TYPE_CHECKING:\n"
                "    import pandas\n"
                "try:\n"
                "    import orjson\n"
                "except ImportError:\n"
                "    import json as orjson\n"
                "import importlib\n"
                "mod = importlib.import_module('yaml')\n"
            ),
        }
    )

    all_mods, _ = scan_project(root, ScanConfig())
    imps = {imp.top_level: imp for imp in all_mods["pkg.app"].imports}
    assert imps["pandas"].is_type_checking is True
    assert imps["orjson"].is_optional is True
    assert imps["yaml"].kind == "dynamic"
    assert imps["json"].category == "stdlib"

    filtered, _ = scan_project(
        root, ScanConfig(ignore_type_checking=True, ignore_optional=True)
    )
    filtered_tops = {imp.top_level for imp in filtered["pkg.app"].imports}
    assert "pandas" not in filtered_tops
    assert "orjson" not in filtered_tops
    assert "yaml" in filtered_tops


def test_syntax_error_recorded_gracefully(make_project):
    root = make_project(
        {
            "broken/ok.py": "import os\n",
            "broken/bad.py": "def oops(:\n    pass\n",
        }
    )

    modules, errors = scan_project(root)
    assert "broken.ok" in modules
    assert "broken.bad" in modules
    assert len(errors) == 1
    assert errors[0]["module"] == "broken.bad"
