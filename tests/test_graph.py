"""Tests for Tarjan SCC, cycle detection, topological layers, and coupling metrics."""

from __future__ import annotations

from import_radar.graph import DependencyGraph
from import_radar.scanner import scan_project


def test_detects_multi_node_cycle_and_self_loop(make_project):
    root = make_project(
        {
            "app/__init__.py": "",
            "app/a.py": "import app.b\n",
            "app/b.py": "import app.c\n",
            "app/c.py": "import app.a\n",
            "app/self_ref.py": "import app.self_ref\n",
            "app/leaf.py": "import os\n",
        }
    )

    modules, _ = scan_project(root)
    graph = DependencyGraph(modules)
    cycles = graph.find_cycles()

    paths = {c.format_path() for c in cycles}
    assert "app.self_ref -> app.self_ref" in paths
    assert "app.a -> app.b -> app.c -> app.a" in paths

    metrics = graph.compute_metrics()
    assert metrics["app.a"].in_cycle is True
    assert metrics["app.self_ref"].in_cycle is True
    assert metrics["app.leaf"].in_cycle is False
    assert metrics["app.leaf"].layer == 0


def test_topological_layers_and_instability_metrics(make_project):
    root = make_project(
        {
            "svc/__init__.py": "",
            "svc/models.py": "import dataclasses\n",
            "svc/repo.py": "import svc.models\nimport sqlite3\n",
            "svc/api.py": "import svc.repo\nimport svc.models\n",
        }
    )

    modules, _ = scan_project(root)
    graph = DependencyGraph(modules)
    assert graph.find_cycles() == []

    metrics = graph.compute_metrics()
    assert metrics["svc.models"].layer == 0
    assert metrics["svc.repo"].layer == 1
    assert metrics["svc.api"].layer == 2

    # svc.models has 2 incoming (repo, api) and 0 outgoing -> Instability = 0.0
    assert metrics["svc.models"].afferent == 2
    assert metrics["svc.models"].efferent == 0
    assert metrics["svc.models"].instability == 0.0

    # svc.api has 0 incoming and 2 outgoing -> Instability = 1.0
    assert metrics["svc.api"].afferent == 0
    assert metrics["svc.api"].efferent == 2
    assert metrics["svc.api"].instability == 1.0
