"""Report renderers: terminal, JSON, Mermaid, Graphviz DOT, and interactive HTML."""

from __future__ import annotations

import html
import json
import re
from collections import defaultdict

from .graph import DependencyGraph
from .models import ScanResult


def _ansi(text: str, code: str, enabled: bool) -> str:
    if not enabled:
        return text
    return f"\033[{code}m{text}\033[0m"


def render_terminal(result: ScanResult, use_color: bool = True) -> str:
    """Format a human-readable summary report for terminal display."""
    lines: list[str] = []
    title = _ansi("import-radar", "1;36", use_color)
    lines.append(f"{title} — {result.root_dir}")
    lines.append("-" * 64)

    summary_parts = [
        f"Modules: {len(result.modules)}",
        f"Internal edges: {result.internal_edge_count}",
        f"Cycles: {len(result.cycles)}",
        f"Phantom deps: {len(result.audit.phantom_dependencies)}",
        f"Unused deps: {len(result.audit.unused_runtime_dependencies)}",
        f"Violations: {len(result.violations)}",
    ]
    lines.append(" | ".join(summary_parts))
    lines.append("")

    # Cycles
    if result.cycles:
        lines.append(_ansi(f"[!] Circular Dependencies ({len(result.cycles)})", "1;31", use_color))
        for idx, cycle in enumerate(result.cycles[:20], start=1):
            lines.append(f"  {idx}. {cycle.format_path()}")
            edge_desc = ", ".join(f"{s}->{d}:{ln}" for s, d, ln in cycle.edges if ln > 0)
            if edge_desc:
                lines.append(f"     at {edge_desc}")
        if len(result.cycles) > 20:
            lines.append(f"  ... and {len(result.cycles) - 20} more cycles")
        lines.append("")
    else:
        lines.append(_ansi("[OK] No circular dependencies detected.", "32", use_color))
        lines.append("")

    # Dependency audit
    if result.audit.manifests_found:
        lines.append(_ansi("Dependency Audit", "1;33", use_color) + f" (manifests: {', '.join(result.audit.manifests_found)})")
        if result.audit.phantom_dependencies:
            lines.append(_ansi("  Phantom (imported in runtime, missing from manifest):", "31", use_color))
            for pkg, locs in sorted(result.audit.phantom_dependencies.items()):
                sample = ", ".join(locs[:3])
                more = f" (+{len(locs) - 3} more)" if len(locs) > 3 else ""
                lines.append(f"    - {pkg}  [{sample}{more}]")
        if result.audit.dev_leaks_in_runtime:
            lines.append(_ansi("  Dev-only packages imported by runtime code:", "33", use_color))
            for pkg, locs in sorted(result.audit.dev_leaks_in_runtime.items()):
                lines.append(f"    - {pkg}  [{', '.join(locs[:3])}]")
        if result.audit.unused_runtime_dependencies:
            lines.append(_ansi("  Unused declared runtime dependencies:", "33", use_color))
            for pkg, sources in sorted(result.audit.unused_runtime_dependencies.items()):
                lines.append(f"    - {pkg}  (in {', '.join(sources)})")
        if (
            not result.audit.phantom_dependencies
            and not result.audit.dev_leaks_in_runtime
            and not result.audit.unused_runtime_dependencies
        ):
            lines.append(_ansi("  [OK] Declared dependencies match AST imports.", "32", use_color))
        lines.append("")

    # Rule violations
    if result.violations:
        lines.append(_ansi(f"[!] Architecture Policy Violations ({len(result.violations)})", "1;31", use_color))
        for v in result.violations:
            lines.append(f"  - [{v.rule_type}] {v.message} (line {v.lineno})")
        lines.append("")

    # Top coupled modules
    if result.metrics:
        lines.append(_ansi("Module Coupling Metrics (Top 15 by Coupling)", "1;34", use_color))
        header = f"  {'Module':<34} {'Layer':>5} {'Ca':>4} {'Ce':>4} {'Instab':>7} {'Ext':>4} {'Cycle':>5}"
        lines.append(header)
        lines.append("  " + "-" * (len(header) - 2))
        ranked = sorted(
            result.metrics.values(),
            key=lambda m: (-(m.afferent + m.efferent), -m.instability, m.module),
        )[:15]
        for m in ranked:
            cyc_flag = "YES" if m.in_cycle else "-"
            name = m.module if len(m.module) <= 34 else "..." + m.module[-31:]
            lines.append(
                f"  {name:<34} {m.layer:>5} {m.afferent:>4} {m.efferent:>4} "
                f"{m.instability:>7.3f} {m.external_deps:>4} {cyc_flag:>5}"
            )
        lines.append("")

    if result.parse_errors:
        lines.append(_ansi(f"[!] Syntax/Parse Errors ({len(result.parse_errors)})", "33", use_color))
        for err in result.parse_errors:
            lines.append(f"  - {err['file']}: {err['error']}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def render_json(result: ScanResult) -> str:
    """Serialize ScanResult to formatted JSON."""
    return json.dumps(result.to_dict(), indent=2, ensure_ascii=False) + "\n"


def _safe_id(name: str, used: dict[str, str]) -> str:
    if name in used:
        return used[name]
    base = "n_" + re.sub(r"[^A-Za-z0-9_]", "_", name)
    cand = base
    suffix = 1
    existing = set(used.values())
    while cand in existing:
        cand = f"{base}_{suffix}"
        suffix += 1
    used[name] = cand
    return cand


def _cycle_edge_set(result: ScanResult) -> set[tuple[str, str]]:
    edges: set[tuple[str, str]] = set()
    for cyc in result.cycles:
        for s, d, _ in cyc.edges:
            edges.add((s, d))
    return edges


def render_mermaid(result: ScanResult) -> str:
    """Render internal dependency graph as a Mermaid flowchart with cycle highlights."""
    graph = DependencyGraph(result.modules)
    cycle_edges = _cycle_edge_set(result)
    cyclic_nodes = {n for m, met in result.metrics.items() if met.in_cycle for n in (m,)}

    id_map: dict[str, str] = {}
    lines = ["flowchart LR"]
    for mod in graph.nodes:
        nid = _safe_id(mod, id_map)
        lines.append(f'  {nid}["{mod}"]')

    edge_index = 0
    cycle_link_indices: list[int] = []
    for src in graph.nodes:
        for dst in sorted(graph.edges[src]):
            sid = id_map[src]
            did = id_map[dst]
            if (src, dst) in cycle_edges:
                lines.append(f"  {sid} -.->|cycle| {did}")
                cycle_link_indices.append(edge_index)
            else:
                lines.append(f"  {sid} --> {did}")
            edge_index += 1

    if cyclic_nodes:
        lines.append("  classDef cyclic fill:#fee2e2,stroke:#dc2626,stroke-width:2px,color:#7f1d1d;")
        for cn in sorted(cyclic_nodes):
            lines.append(f"  class {id_map[cn]} cyclic;")
    for idx in cycle_link_indices:
        lines.append(f"  linkStyle {idx} stroke:#dc2626,stroke-width:2.5px;")

    return "\n".join(lines) + "\n"


def render_dot(result: ScanResult) -> str:
    """Render internal dependency graph in Graphviz DOT format."""
    graph = DependencyGraph(result.modules)
    cycle_edges = _cycle_edge_set(result)
    lines = [
        "digraph import_radar {",
        '  rankdir=LR;',
        '  node [shape=box, style="rounded,filled", fillcolor="#f8fafc", color="#94a3b8", fontname="Helvetica"];',
    ]
    for mod in graph.nodes:
        met = result.metrics.get(mod)
        if met and met.in_cycle:
            lines.append(f'  "{mod}" [fillcolor="#fee2e2", color="#dc2626"];')
        else:
            lines.append(f'  "{mod}";')

    for src in graph.nodes:
        for dst in sorted(graph.edges[src]):
            if (src, dst) in cycle_edges:
                lines.append(f'  "{src}" -> "{dst}" [color="#dc2626", penwidth=2.0];')
            else:
                lines.append(f'  "{src}" -> "{dst}" [color="#475569"];')

    lines.append("}")
    return "\n".join(lines) + "\n"


def render_html(result: ScanResult) -> str:
    """Generate a self-contained interactive HTML + SVG architecture explorer."""
    graph = DependencyGraph(result.modules)
    cycle_edges = _cycle_edge_set(result)

    # Group nodes by topological layer for clean left-to-right layout
    layer_groups: dict[int, list[str]] = defaultdict(list)
    for mod in graph.nodes:
        layer = result.metrics[mod].layer if mod in result.metrics else 0
        layer_groups[layer].append(mod)

    max_layer = max(layer_groups.keys(), default=0)
    col_width = 240
    row_height = 56
    pad_x = 40
    pad_y = 40
    node_w = 176
    node_h = 34

    positions: dict[str, tuple[int, int]] = {}
    max_rows = max((len(v) for v in layer_groups.values()), default=1)
    svg_w = max(720, (max_layer + 1) * col_width + pad_x * 2)
    svg_h = max(360, max_rows * row_height + pad_y * 2)

    for layer_idx in range(max_layer + 1):
        mods = sorted(layer_groups.get(layer_idx, []))
        # Place layer 0 (leaves/foundations) on the right, higher orchestrators on the left
        x = pad_x + (max_layer - layer_idx) * col_width
        for r_idx, mod in enumerate(mods):
            y = pad_y + r_idx * row_height
            positions[mod] = (x, y)

    graph_payload = {
        "nodes": [
            {
                "id": mod,
                "x": positions[mod][0],
                "y": positions[mod][1],
                "w": node_w,
                "h": node_h,
                "layer": result.metrics[mod].layer,
                "ca": result.metrics[mod].afferent,
                "ce": result.metrics[mod].efferent,
                "instability": result.metrics[mod].instability,
                "ext": result.metrics[mod].external_deps,
                "inCycle": result.metrics[mod].in_cycle,
            }
            for mod in graph.nodes
        ],
        "edges": [
            {
                "from": src,
                "to": dst,
                "cycle": (src, dst) in cycle_edges,
                "lineno": graph.edge_lines.get((src, dst), 0),
            }
            for src in graph.nodes
            for dst in sorted(graph.edges[src])
        ],
    }

    data_json = json.dumps(result.to_dict(), ensure_ascii=False)
    graph_json = json.dumps(graph_payload, ensure_ascii=False)
    escaped_root = html.escape(result.root_dir)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>import-radar — Architecture Report</title>
<style>
  :root {{
    --bg: #0b1120; --panel: #111827; --border: #1f2937; --text: #e5e7eb;
    --muted: #9ca3af; --accent: #38bdf8; --danger: #f87171; --warn: #fbbf24; --ok: #34d399;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
         background: var(--bg); color: var(--text); line-height: 1.5; }}
  header {{ padding: 20px 28px; border-bottom: 1px solid var(--border); display: flex; flex-wrap: wrap;
            justify-content: space-between; align-items: center; gap: 12px; background: #0f172a; }}
  header h1 {{ margin: 0; font-size: 20px; letter-spacing: .3px; color: var(--accent); }}
  header .sub {{ color: var(--muted); font-size: 13px; }}
  main {{ max-width: 1360px; margin: 0 auto; padding: 20px 24px 48px; }}
  .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 12px; margin-bottom: 20px; }}
  .kpi {{ background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; }}
  .kpi .label {{ font-size: 12px; color: var(--muted); text-transform: uppercase; letter-spacing: .05em; }}
  .kpi .val {{ font-size: 26px; font-weight: 700; margin-top: 4px; }}
  .val.bad {{ color: var(--danger); }} .val.warn {{ color: var(--warn); }} .val.ok {{ color: var(--ok); }}
  .panel {{ background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 20px; }}
  .panel-head {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px; margin-bottom: 12px; }}
  .panel h2 {{ margin: 0; font-size: 16px; }}
  .controls {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }}
  input[type="search"] {{ background: #0f172a; border: 1px solid var(--border); color: var(--text);
                          padding: 6px 10px; border-radius: 6px; font-size: 13px; min-width: 220px; }}
  button {{ background: #1e293b; color: var(--text); border: 1px solid #334155; border-radius: 6px;
            padding: 6px 10px; font-size: 12px; cursor: pointer; }}
  button.active {{ background: #0284c7; border-color: #38bdf8; }}
  .svg-wrap {{ overflow: auto; border: 1px solid var(--border); border-radius: 8px; background: #090e1a; max-height: 540px; }}
  svg text {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11px; fill: #e2e8f0; pointer-events: none; }}
  .node-box {{ cursor: pointer; transition: opacity .15s; }}
  .dim {{ opacity: .16; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); }}
  th {{ color: var(--muted); cursor: pointer; user-select: none; }}
  th:hover {{ color: var(--text); }}
  .pill {{ display: inline-block; padding: 2px 7px; border-radius: 999px; font-size: 11px; font-weight: 600; }}
  .pill.bad {{ background: rgba(248,113,113,.15); color: var(--danger); }}
  .pill.ok {{ background: rgba(52,211,153,.15); color: var(--ok); }}
  .grid2 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(360px, 1fr)); gap: 16px; }}
  ul.list {{ margin: 8px 0 0; padding-left: 18px; font-size: 13px; }}
  code {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; background: #0f172a; padding: 1px 5px; border-radius: 4px; }}
</style>
</head>
<body>
<header>
  <div>
    <h1>import-radar</h1>
    <div class="sub">Root: <code>{escaped_root}</code></div>
  </div>
  <div class="sub" id="selectionInfo">Click any module node in the graph to trace upstream &amp; downstream dependencies.</div>
</header>
<main>
  <section class="kpis" id="kpis"></section>

  <section class="panel">
    <div class="panel-head">
      <h2>Interactive Dependency Graph (Left: High-Level Orchestrators &rarr; Right: Foundations)</h2>
      <div class="controls">
        <input id="searchInput" type="search" placeholder="Filter module name..." />
        <button id="cyclesOnlyBtn" type="button">Cycles Only</button>
        <button id="resetBtn" type="button">Reset Focus</button>
      </div>
    </div>
    <div class="svg-wrap">
      <svg id="depSvg" width="{svg_w}" height="{svg_h}" viewBox="0 0 {svg_w} {svg_h}"></svg>
    </div>
  </section>

  <section class="grid2">
    <div class="panel">
      <h2>Circular Dependencies</h2>
      <div id="cyclesBox"></div>
    </div>
    <div class="panel">
      <h2>Dependency Audit &amp; Policy Violations</h2>
      <div id="auditBox"></div>
    </div>
  </section>

  <section class="panel">
    <div class="panel-head">
      <h2>Module Coupling Metrics</h2>
    </div>
    <div style="overflow-x:auto">
      <table id="metricsTable">
        <thead>
          <tr>
            <th data-col="module">Module</th>
            <th data-col="layer">Layer</th>
            <th data-col="afferent">Ca (In)</th>
            <th data-col="efferent">Ce (Out)</th>
            <th data-col="instability">Instability</th>
            <th data-col="external_deps">External</th>
            <th data-col="in_cycle">Cycle</th>
          </tr>
        </thead>
        <tbody></tbody>
      </table>
    </div>
  </section>
</main>
<script>
const REPORT = {data_json};
const GRAPH = {graph_json};

function renderKpis() {{
  const s = REPORT.summary;
  const items = [
    ["Modules", s.module_count, ""],
    ["Internal Edges", s.internal_edge_count, ""],
    ["Circular Deps", s.cycle_count, s.cycle_count > 0 ? "bad" : "ok"],
    ["Phantom Deps", s.phantom_dependency_count, s.phantom_dependency_count > 0 ? "bad" : "ok"],
    ["Unused Deps", s.unused_dependency_count, s.unused_dependency_count > 0 ? "warn" : "ok"],
    ["Rule Violations", s.violation_count, s.violation_count > 0 ? "bad" : "ok"],
  ];
  document.getElementById("kpis").innerHTML = items.map(([l, v, cls]) =>
    `<div class="kpi"><div class="label">${{l}}</div><div class="val ${{cls}}">${{v}}</div></div>`
  ).join("");
}}

let selectedNode = null;
let cyclesOnly = false;
let searchTerm = "";

function renderSvg() {{
  const svg = document.getElementById("depSvg");
  const ns = "http://www.w3.org/2000/svg";
  svg.innerHTML = "";

  const defs = document.createElementNS(ns, "defs");
  for (const [id, color] of [["arrow", "#64748b"], ["arrow-cycle", "#ef4444"], ["arrow-hi", "#38bdf8"]]) {{
    const m = document.createElementNS(ns, "marker");
    m.setAttribute("id", id);
    m.setAttribute("viewBox", "0 0 10 10");
    m.setAttribute("refX", "9");
    m.setAttribute("refY", "5");
    m.setAttribute("markerWidth", "6");
    m.setAttribute("markerHeight", "6");
    m.setAttribute("orient", "auto-start-reverse");
    const p = document.createElementNS(ns, "path");
    p.setAttribute("d", "M 0 1 L 10 5 L 0 9 z");
    p.setAttribute("fill", color);
    m.appendChild(p);
    defs.appendChild(m);
  }}
  svg.appendChild(defs);

  const nodeMap = new Map(GRAPH.nodes.map(n => [n.id, n]));
  const neighbors = new Set();
  if (selectedNode) {{
    neighbors.add(selectedNode);
    for (const e of GRAPH.edges) {{
      if (e.from === selectedNode) neighbors.add(e.to);
      if (e.to === selectedNode) neighbors.add(e.from);
    }}
  }}

  const matchesFilter = (n) => {{
    if (cyclesOnly && !n.inCycle) return false;
    if (searchTerm && !n.id.toLowerCase().includes(searchTerm)) return false;
    if (selectedNode && !neighbors.has(n.id)) return false;
    return true;
  }};

  for (const e of GRAPH.edges) {{
    const s = nodeMap.get(e.from);
    const t = nodeMap.get(e.to);
    if (!s || !t) continue;
    const active = matchesFilter(s) && matchesFilter(t) && (!selectedNode || e.from === selectedNode || e.to === selectedNode);
    const path = document.createElementNS(ns, "path");
    const sx = s.x + s.w;
    const sy = s.y + s.h / 2;
    const tx = t.x;
    const ty = t.y + t.h / 2;
    const dx = Math.max(40, Math.abs(tx - sx) * 0.45);
    const d = s.id === t.id
      ? `M ${{s.x + s.w/2}} ${{s.y}} C ${{s.x + s.w/2 - 30}} ${{s.y - 36}}, ${{s.x + s.w/2 + 30}} ${{s.y - 36}}, ${{s.x + s.w/2}} ${{s.y}}`
      : `M ${{sx}} ${{sy}} C ${{sx + dx}} ${{sy}}, ${{tx - dx}} ${{ty}}, ${{tx}} ${{ty}}`;
    path.setAttribute("d", d);
    path.setAttribute("fill", "none");
    const stroke = e.cycle ? "#ef4444" : (selectedNode && active ? "#38bdf8" : "#475569");
    path.setAttribute("stroke", stroke);
    path.setAttribute("stroke-width", e.cycle || (selectedNode && active) ? "2" : "1.2");
    path.setAttribute("marker-end", e.cycle ? "url(#arrow-cycle)" : (selectedNode && active ? "url(#arrow-hi)" : "url(#arrow)"));
    if (!active) path.setAttribute("class", "dim");
    svg.appendChild(path);
  }}

  for (const n of GRAPH.nodes) {{
    const g = document.createElementNS(ns, "g");
    const active = matchesFilter(n);
    g.setAttribute("class", active ? "node-box" : "node-box dim");
    const rect = document.createElementNS(ns, "rect");
    rect.setAttribute("x", n.x);
    rect.setAttribute("y", n.y);
    rect.setAttribute("width", n.w);
    rect.setAttribute("height", n.h);
    rect.setAttribute("rx", "6");
    rect.setAttribute("fill", n.id === selectedNode ? "#0369a1" : (n.inCycle ? "#450a0a" : "#1e293b"));
    rect.setAttribute("stroke", n.id === selectedNode ? "#38bdf8" : (n.inCycle ? "#ef4444" : "#334155"));
    rect.setAttribute("stroke-width", n.id === selectedNode || n.inCycle ? "2" : "1");
    g.appendChild(rect);

    const txt = document.createElementNS(ns, "text");
    txt.setAttribute("x", n.x + 8);
    txt.setAttribute("y", n.y + 21);
    const label = n.id.length > 23 ? "..." + n.id.slice(-20) : n.id;
    txt.textContent = label;
    g.appendChild(txt);

    g.addEventListener("click", () => {{
      selectedNode = selectedNode === n.id ? null : n.id;
      document.getElementById("selectionInfo").textContent = selectedNode
        ? `Focused: ${{n.id}} (Layer ${{n.layer}}, Ca=${{n.ca}}, Ce=${{n.ce}}, Instability=${{n.instability}})`
        : "Click any module node in the graph to trace upstream & downstream dependencies.";
      renderSvg();
    }});
    svg.appendChild(g);
  }}
}}

function renderLists() {{
  const cycBox = document.getElementById("cyclesBox");
  if (!REPORT.cycles.length) {{
    cycBox.innerHTML = `<p><span class="pill ok">Clean</span> No circular imports found.</p>`;
  }} else {{
    cycBox.innerHTML = `<ul class="list">` + REPORT.cycles.map(c =>
      `<li><code>${{c.path}}</code></li>`
    ).join("") + `</ul>`;
  }}

  const auditBox = document.getElementById("auditBox");
  const a = REPORT.audit;
  let htmlOut = "";
  if (a.manifests_found.length) {{
    htmlOut += `<p style="font-size:12px;color:var(--muted)">Manifests: ${{a.manifests_found.join(", ")}}</p>`;
  }} else {{
    htmlOut += `<p style="font-size:12px;color:var(--muted)">No manifest files detected.</p>`;
  }}
  const phantoms = Object.entries(a.phantom_dependencies);
  const unused = Object.entries(a.unused_runtime_dependencies);
  const leaks = Object.entries(a.dev_leaks_in_runtime);
  if (phantoms.length) {{
    htmlOut += `<strong>Phantom Dependencies</strong><ul class="list">` +
      phantoms.map(([k, v]) => `<li><code>${{k}}</code> (${{v.slice(0,3).join(", ")}})</li>`).join("") + `</ul>`;
  }}
  if (leaks.length) {{
    htmlOut += `<strong>Dev Leaks in Runtime</strong><ul class="list">` +
      leaks.map(([k, v]) => `<li><code>${{k}}</code> (${{v.slice(0,3).join(", ")}})</li>`).join("") + `</ul>`;
  }}
  if (unused.length) {{
    htmlOut += `<strong>Unused Runtime Dependencies</strong><ul class="list">` +
      unused.map(([k, v]) => `<li><code>${{k}}</code> (${{v.join(", ")}})</li>`).join("") + `</ul>`;
  }}
  if (REPORT.violations.length) {{
    htmlOut += `<strong>Policy Violations</strong><ul class="list">` +
      REPORT.violations.map(v => `<li>[${{v.rule_type}}] ${{v.message}} (line ${{v.lineno}})</li>`).join("") + `</ul>`;
  }}
  if (!phantoms.length && !leaks.length && !unused.length && !REPORT.violations.length) {{
    htmlOut += `<p><span class="pill ok">Healthy</span> No manifest drift or rule violations.</p>`;
  }}
  auditBox.innerHTML = htmlOut;
}}

let sortCol = "afferent";
let sortAsc = false;
function renderTable() {{
  const rows = Object.values(REPORT.metrics).sort((a, b) => {{
    const va = a[sortCol], vb = b[sortCol];
    if (va < vb) return sortAsc ? -1 : 1;
    if (va > vb) return sortAsc ? 1 : -1;
    return a.module.localeCompare(b.module);
  }});
  document.querySelector("#metricsTable tbody").innerHTML = rows.map(r => `
    <tr>
      <td><code>${{r.module}}</code></td>
      <td>${{r.layer}}</td>
      <td>${{r.afferent}}</td>
      <td>${{r.efferent}}</td>
      <td>${{r.instability.toFixed(3)}}</td>
      <td>${{r.external_deps}}</td>
      <td>${{r.in_cycle ? '<span class="pill bad">YES</span>' : '<span class="pill ok">NO</span>'}}</td>
    </tr>
  `).join("");
}}

document.querySelectorAll("#metricsTable th").forEach(th => {{
  th.addEventListener("click", () => {{
    const col = th.dataset.col;
    if (sortCol === col) sortAsc = !sortAsc;
    else {{ sortCol = col; sortAsc = col === "module"; }}
    renderTable();
  }});
}});

document.getElementById("searchInput").addEventListener("input", (e) => {{
  searchTerm = e.target.value.trim().toLowerCase();
  renderSvg();
}});
document.getElementById("cyclesOnlyBtn").addEventListener("click", (e) => {{
  cyclesOnly = !cyclesOnly;
  e.target.classList.toggle("active", cyclesOnly);
  renderSvg();
}});
document.getElementById("resetBtn").addEventListener("click", () => {{
  selectedNode = null; cyclesOnly = false; searchTerm = "";
  document.getElementById("searchInput").value = "";
  document.getElementById("cyclesOnlyBtn").classList.remove("active");
  renderSvg();
}});

renderKpis();
renderSvg();
renderLists();
renderTable();
</script>
</body>
</html>
"""
