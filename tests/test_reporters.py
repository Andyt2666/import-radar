"""Tests for JSON, Mermaid, DOT, terminal, and interactive HTML reporters."""

from __future__ import annotations

import json

from import_radar.cli import run_analysis
from import_radar.reporters import (
    render_dot,
    render_html,
    render_json,
    render_mermaid,
    render_terminal,
)


def test_all_reporters_produce_valid_outputs(make_project):
    root = make_project(
        {
            "pyproject.toml": '[project]\nname = "rep"\ndependencies = ["requests"]\n',
            "rep/__init__.py": "",
            "rep/a.py": "import rep.b\nimport requests\n",
            "rep/b.py": "import rep.a\n",
        }
    )

    result, _, _ = run_analysis(root)

    txt = render_terminal(result, use_color=False)
    assert "Circular Dependencies (1)" in txt
    assert "rep.a -> rep.b -> rep.a" in txt

    parsed = json.loads(render_json(result))
    assert parsed["summary"]["cycle_count"] == 1
    assert parsed["summary"]["module_count"] == 3

    mmd = render_mermaid(result)
    assert mmd.startswith("flowchart LR")
    assert "classDef cyclic" in mmd
    assert "linkStyle 0 stroke:#dc2626" in mmd

    dot = render_dot(result)
    assert "digraph import_radar {" in dot
    assert '"rep.a" -> "rep.b"' in dot

    html_out = render_html(result)
    assert "<!DOCTYPE html>" in html_out
    assert "<svg id=\"depSvg\"" in html_out
    assert "rep.a -> rep.b -> rep.a" in html_out
