"""Tests for architectural boundary and layer policy enforcement."""

from __future__ import annotations

from import_radar.rules import evaluate_rules, load_policy
from import_radar.scanner import scan_project


def test_layer_forbid_and_allow_only_rules(make_project):
    root = make_project(
        {
            ".import-radar.toml": (
                'layers = ["acme.cli", "acme.services", "acme.domain"]\n'
                'max_cycles = 0\n'
                'fail_on_phantom = true\n'
                '\n'
                '[[forbid]]\n'
                'from = "acme.domain"\n'
                'to = "acme.infra"\n'
                'reason = "Domain must stay persistence-free"\n'
                '\n'
                '[[allow_only]]\n'
                'from = "acme.cli"\n'
                'allow = ["acme.services"]\n'
            ),
            "acme/__init__.py": "",
            "acme/cli.py": "import acme.services\nimport acme.infra\n",  # violates allow_only
            "acme/services.py": "import acme.domain\n",
            "acme/domain.py": "import acme.cli\nimport acme.infra\n",  # violates layer_order & forbid
            "acme/infra.py": "import sqlite3\n",
        }
    )

    policy = load_policy(root)
    modules, _ = scan_project(root)
    violations = evaluate_rules(modules, policy)

    kinds = {(v.rule_type, v.source_module, v.target_module) for v in violations}
    assert ("allow_only", "acme.cli", "acme.infra") in kinds
    assert ("layer_order", "acme.domain", "acme.cli") in kinds
    assert ("forbid", "acme.domain", "acme.infra") in kinds
    assert len(violations) == 3
