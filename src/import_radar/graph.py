"""Directed dependency graph, Tarjan SCC cycle detection, and coupling metrics."""

from __future__ import annotations

from collections import defaultdict, deque

from .models import CycleInfo, ModuleMetrics, ModuleNode


class DependencyGraph:
    """Directed graph of internal module dependencies with cycle & metric analysis."""

    def __init__(self, modules: dict[str, ModuleNode]) -> None:
        self.modules = modules
        self.nodes: list[str] = sorted(modules.keys())
        self.edges: dict[str, set[str]] = {n: set() for n in self.nodes}
        self.rev_edges: dict[str, set[str]] = {n: set() for n in self.nodes}
        self.edge_lines: dict[tuple[str, str], int] = {}
        self.external_deps: dict[str, set[str]] = {n: set() for n in self.nodes}

        for mod_name, node in modules.items():
            for imp in node.imports:
                if imp.category == "internal" and imp.resolved_target in modules:
                    target = imp.resolved_target
                    self.edges[mod_name].add(target)
                    self.rev_edges[target].add(mod_name)
                    key = (mod_name, target)
                    if key not in self.edge_lines or imp.lineno < self.edge_lines[key]:
                        self.edge_lines[key] = imp.lineno
                elif imp.category == "third_party" and imp.top_level:
                    self.external_deps[mod_name].add(imp.top_level)

    def _tarjan_all_sccs(self) -> list[list[str]]:
        """Run iterative-safe Tarjan's algorithm returning all SCCs in reverse topological order."""
        index_counter = 0
        indices: dict[str, int] = {}
        lowlink: dict[str, int] = {}
        stack: list[str] = []
        on_stack: set[str] = set()
        sccs: list[list[str]] = []

        # Iterative Tarjan to avoid Python recursion limit on deep codebases
        for start in self.nodes:
            if start in indices:
                continue
            call_stack: list[tuple[str, list[str], int]] = [
                (start, sorted(self.edges[start]), 0)
            ]
            indices[start] = lowlink[start] = index_counter
            index_counter += 1
            stack.append(start)
            on_stack.add(start)

            while call_stack:
                v, neighbors, idx = call_stack[-1]
                if idx < len(neighbors):
                    w = neighbors[idx]
                    call_stack[-1] = (v, neighbors, idx + 1)
                    if w not in indices:
                        indices[w] = lowlink[w] = index_counter
                        index_counter += 1
                        stack.append(w)
                        on_stack.add(w)
                        call_stack.append((w, sorted(self.edges[w]), 0))
                    elif w in on_stack:
                        if indices[w] < lowlink[v]:
                            lowlink[v] = indices[w]
                else:
                    call_stack.pop()
                    if call_stack:
                        parent = call_stack[-1][0]
                        if lowlink[v] < lowlink[parent]:
                            lowlink[parent] = lowlink[v]
                    if lowlink[v] == indices[v]:
                        comp: list[str] = []
                        while True:
                            w = stack.pop()
                            on_stack.remove(w)
                            comp.append(w)
                            if w == v:
                                break
                        sccs.append(sorted(comp))
        return sccs

    def cyclic_sccs(self) -> list[list[str]]:
        """Return only strongly connected components that contain at least one cycle."""
        result: list[list[str]] = []
        for scc in self._tarjan_all_sccs():
            if len(scc) > 1:
                result.append(scc)
            elif len(scc) == 1:
                n = scc[0]
                if n in self.edges[n]:
                    result.append(scc)
        return sorted(result, key=lambda c: (-len(c), c[0]))

    def find_cycles(self, max_cycles: int = 100) -> list[CycleInfo]:
        """Extract canonical elementary cycles within each cyclic SCC (bounded by max_cycles)."""
        found: list[CycleInfo] = []
        seen_signatures: set[tuple[str, ...]] = set()

        for scc in self.cyclic_sccs():
            if len(found) >= max_cycles:
                break
            scc_set = set(scc)

            # Self-loops first
            for node in scc:
                if node in self.edges[node]:
                    sig = (node,)
                    if sig not in seen_signatures:
                        seen_signatures.add(sig)
                        found.append(
                            CycleInfo(
                                nodes=(node,),
                                edges=((node, node, self.edge_lines.get((node, node), 0)),),
                            )
                        )
                        if len(found) >= max_cycles:
                            return found

            if len(scc) <= 1:
                continue

            # Johnson-style ordered DFS anchored at each start node in the SCC
            for idx, start in enumerate(scc):
                if len(found) >= max_cycles:
                    break
                allowed = set(scc[idx:])
                path = [start]
                in_path = {start}

                def dfs(current: str) -> None:
                    if len(found) >= max_cycles:
                        return
                    for nxt in sorted(self.edges[current]):
                        if nxt not in allowed:
                            continue
                        if nxt == start and len(path) > 1:
                            sig = tuple(path)
                            if sig not in seen_signatures:
                                seen_signatures.add(sig)
                                cycle_edges = tuple(
                                    (
                                        path[i],
                                        path[(i + 1) % len(path)],
                                        self.edge_lines.get((path[i], path[(i + 1) % len(path)]), 0),
                                    )
                                    for i in range(len(path))
                                )
                                found.append(CycleInfo(nodes=sig, edges=cycle_edges))
                                if len(found) >= max_cycles:
                                    return
                        elif nxt not in in_path and len(path) < 12:
                            path.append(nxt)
                            in_path.add(nxt)
                            dfs(nxt)
                            in_path.remove(nxt)
                            path.pop()

                dfs(start)

        found.sort(key=lambda c: (c.length, c.nodes))
        return found

    def compute_layers(self) -> dict[str, int]:
        """Compute bottom-up topological layer depth on the SCC condensation DAG.

        Modules with no internal dependencies have layer 0; modules depending on layer-k
        modules have layer >= k + 1.
        """
        all_sccs = self._tarjan_all_sccs()
        node_to_scc: dict[str, int] = {}
        for scc_id, comp in enumerate(all_sccs):
            for node in comp:
                node_to_scc[node] = scc_id

        scc_deps: dict[int, set[int]] = defaultdict(set)
        for u in self.nodes:
            su = node_to_scc[u]
            for v in self.edges[u]:
                sv = node_to_scc[v]
                if su != sv:
                    scc_deps[su].add(sv)

        # Memoized longest path on condensation DAG (guaranteed acyclic)
        scc_layer: dict[int, int] = {}

        def get_layer(sid: int) -> int:
            if sid in scc_layer:
                return scc_layer[sid]
            deps = scc_deps.get(sid)
            if not deps:
                scc_layer[sid] = 0
                return 0
            depth = 1 + max(get_layer(dep) for dep in deps)
            scc_layer[sid] = depth
            return depth

        for sid in range(len(all_sccs)):
            get_layer(sid)

        return {node: scc_layer[node_to_scc[node]] for node in self.nodes}

    def compute_metrics(self) -> dict[str, ModuleMetrics]:
        """Compute Ca, Ce, Instability, topological layer, and cycle membership per module."""
        cyclic_nodes = {n for comp in self.cyclic_sccs() for n in comp}
        layers = self.compute_layers()
        metrics: dict[str, ModuleMetrics] = {}

        for node in self.nodes:
            # Exclude self-edges from Ca/Ce coupling counts
            ce = len(self.edges[node] - {node})
            ca = len(self.rev_edges[node] - {node})
            instability = round(ce / (ca + ce), 3) if (ca + ce) > 0 else 0.0
            metrics[node] = ModuleMetrics(
                module=node,
                afferent=ca,
                efferent=ce,
                instability=instability,
                layer=layers.get(node, 0),
                external_deps=len(self.external_deps[node]),
                in_cycle=node in cyclic_nodes,
            )
        return metrics

    def downstream_closure(self, start: str) -> set[str]:
        """Return all internal modules transitively imported by `start`."""
        visited: set[str] = set()
        q: deque[str] = deque(self.edges.get(start, ()))
        while q:
            cur = q.popleft()
            if cur in visited or cur == start:
                continue
            visited.add(cur)
            for nxt in self.edges.get(cur, ()):
                if nxt not in visited:
                    q.append(nxt)
        return visited


def build_dependency_graph(modules: dict[str, ModuleNode]) -> DependencyGraph:
    """Convenience builder for DependencyGraph."""
    return DependencyGraph(modules)
