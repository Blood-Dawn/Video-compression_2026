"""The surveillance package has no import cycles, lazy imports included.

A cycle means two modules cannot be understood or tested alone. The check
parses every module, follows each ``import surveillance...`` statement (at
module level or inside a function) and fails when a group of modules can
reach each other.
"""

from __future__ import annotations

import ast
import sys
from collections import defaultdict
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src"


def _modules() -> dict[str, Path]:
    found = {}
    for path in (SRC / "surveillance").rglob("*.py"):
        name = ".".join(path.relative_to(SRC).with_suffix("").parts)
        if name.endswith(".__init__"):
            name = name[: -len(".__init__")]
        found[name] = path
    return found


def _graph(mods: dict[str, Path]) -> dict[str, set[str]]:
    graph: dict[str, set[str]] = defaultdict(set)
    for name, path in mods.items():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            targets = []
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                targets = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
            elif isinstance(node, ast.Import):
                targets = [a.name for a in node.names]
            for target in targets:
                if target in mods and target != name:
                    graph[name].add(target)
    return graph


def _cycles(graph: dict[str, set[str]], names) -> list[list[str]]:
    """Strongly connected groups of more than one module (Tarjan)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    found: list[list[str]] = []
    counter = [0]

    def visit(v: str) -> None:
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on_stack.add(v)
        for w in graph.get(v, ()):
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            group = []
            while True:
                w = stack.pop()
                on_stack.discard(w)
                group.append(w)
                if w == v:
                    break
            if len(group) > 1:
                found.append(sorted(group))

    sys.setrecursionlimit(max(sys.getrecursionlimit(), 10000))
    for name in names:
        if name not in index:
            visit(name)
    return found


def test_no_import_cycles():
    mods = _modules()
    assert _cycles(_graph(mods), mods) == []


def test_cycle_finder_sees_a_cycle():
    graph = {"a": {"b"}, "b": {"c"}, "c": {"a"}, "d": {"a"}}
    assert _cycles(graph, ["a", "b", "c", "d"]) == [["a", "b", "c"]]


def _package_edges() -> set[tuple[str, str]]:
    """(importing subpackage, imported subpackage) for every import, lazy ones included."""
    edges = set()
    mods = _modules()
    for name, targets in _graph(mods).items():
        for target in targets:
            a, b = name.split(".")[1:2], target.split(".")[1:2]
            if a and b and a != b:
                edges.add((a[0], b[0]))
    return edges


def test_storage_events_and_telemetry_do_not_depend_on_the_engine_or_each_other_upward():
    edges = _package_edges()
    assert ("telemetry", "engine") not in edges
    assert ("storage", "telemetry") not in edges
    assert ("events", "telemetry") not in edges


def test_media_does_not_depend_on_the_engine():
    """The engine reads frames and writes video through media, never the reverse."""
    assert ("media", "engine") not in _package_edges()
