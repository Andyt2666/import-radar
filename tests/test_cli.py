"""End-to-end CLI tests for import-radar subcommands and exit codes."""

from __future__ import annotations

import json
from pathlib import Path

from import_radar.cli import main


def test_cli_cycles_deps_check_graph_and_init(make_project, capsys):
    root = make_project(
        {
            "pyproject.toml": '[project]\nname = "cliapp"\ndependencies = ["pyyaml"]\n',
            "cliapp/__init__.py": "",
            "cliapp/one.py": "import cliapp.two\nimport yaml\n",
            "cliapp/two.py": "import cliapp.one\nimport httpx\n",  # cycle + phantom dep
        }
    )

    # cycles -> exits 1
    rc_cyc = main(["cycles", str(root), "--no-color"])
    assert rc_cyc == 1
    assert "cliapp.one -> cliapp.two -> cliapp.one" in capsys.readouterr().out

    # deps -> exits 1 due to phantom httpx
    rc_deps = main(["deps", str(root), "--format", "json"])
    assert rc_deps == 1
    deps_json = json.loads(capsys.readouterr().out)
    assert "httpx" in deps_json["audit"]["phantom_dependencies"]

    # check with max-cycles=0 -> exits 1
    rc_chk = main(["check", str(root), "--max-cycles", "0", "--fail-on-phantom", "--no-color"])
    assert rc_chk == 1
    capsys.readouterr()

    # graph html to file
    html_file = root / "out.html"
    rc_graph = main(["graph", str(root), "--format", "html", "-o", str(html_file)])
    assert rc_graph == 0
    assert html_file.is_file()
    assert "import-radar" in html_file.read_text(encoding="utf-8")
    capsys.readouterr()

    # init creates .import-radar.toml
    rc_init = main(["init", str(root)])
    assert rc_init == 0
    assert (root / ".import-radar.toml").is_file()
    # Second init without --force fails
    assert main(["init", str(root)]) == 1
