"""Tests for manifest parsing and phantom/unused/dev-leak dependency auditing."""

from __future__ import annotations

from import_radar.manifests import audit_dependencies, parse_manifests
from import_radar.models import ScanConfig
from import_radar.scanner import scan_project


def test_pyproject_and_conda_environment_audit(make_project):
    root = make_project(
        {
            "pyproject.toml": (
                '[project]\n'
                'name = "my-tool"\n'
                'dependencies = ["pyyaml>=6.0", "unused-lib>=1.0"]\n'
                '[project.optional-dependencies]\n'
                'dev = ["pytest>=8.0"]\n'
            ),
            "environment.yml": (
                "name: my-tool\n"
                "dependencies:\n"
                "  - python>=3.11\n"
                "  - conda-forge::pillow>=10.0\n"
                "  - pip:\n"
                "      - requests>=2.31\n"
            ),
            "src/my_tool/__init__.py": "",
            "src/my_tool/runner.py": (
                "import yaml\n"
                "import requests\n"
                "from PIL import Image\n"
                "import bs4\n"      # phantom dependency!
                "import pytest\n"   # dev leak in runtime!
                "import my_tool\n"  # self import should not be flagged
            ),
            "tests/test_runner.py": "import pytest\n",
        }
    )

    modules, _ = scan_project(root, ScanConfig(include_tests=True))
    manifest = parse_manifests(root)

    assert "pyyaml" in manifest.runtime_packages
    assert "pillow" in manifest.runtime_packages
    assert "requests" in manifest.runtime_packages
    assert "pytest" in manifest.dev_packages

    audit = audit_dependencies(modules, manifest)
    assert "bs4" in audit.phantom_dependencies
    assert "pytest" in audit.dev_leaks_in_runtime
    assert "unused-lib" in audit.unused_runtime_dependencies
    assert "pyyaml" not in audit.unused_runtime_dependencies
    assert "pillow" not in audit.unused_runtime_dependencies
    assert "requests" not in audit.unused_runtime_dependencies
    assert "my_tool" not in audit.phantom_dependencies


def test_requirements_include_parsing(make_project):
    root = make_project(
        {
            "requirements.txt": "-r base.txt\nscikit-learn==1.5.0\n",
            "base.txt": "# comment\npython-dotenv>=1.0\n",
            "app.py": "import sklearn\nimport dotenv\n",
        }
    )

    modules, _ = scan_project(root)
    manifest = parse_manifests(root)
    audit = audit_dependencies(modules, manifest)

    assert "scikit-learn" in manifest.runtime_packages
    assert "python-dotenv" in manifest.runtime_packages
    assert audit.phantom_dependencies == {}
    assert audit.unused_runtime_dependencies == {}
