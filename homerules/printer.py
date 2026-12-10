"""Pretty-printer (AST -> canonical DSL text) and Graphviz visualizers (parse tree, AST, rule graph)."""
from __future__ import annotations

from typing import Optional

import graphviz
from lark import Token, Tree

from . import ast as A


def fmt_value(v) -> str:
    if isinstance(v, A.Quantity):
        n = int(v.value) if float(v.value).is_integer() else v.value
        if v.unit is None:
            return f"{n}"
        return f"{n}%" if v.unit == "%" else f"{n} {v.unit}"
    return v.name


_PREC = {"or": 1, "and": 2, "not": 3}


def fmt_cond(c, parent: int = 0) -> str:
    if isinstance(c, A.Compare):
        if c.ref.device == "motion" and c.op == "==" and isinstance(c.value, A.StateVal) and c.value.name == "detected":
            return f"motion in {c.ref.room}"
        return f"{c.ref.key} {c.op} {fmt_value(c.value)}"
    if isinstance(c, A.TimeBetween):
        return f"time between {c.start} and {c.end}"
    if isinstance(c, A.Not):
        s = f"not {fmt_cond(c.arg, _PREC['not'])}"
        return s
    me = _PREC[c.kind]
    s = f" {c.kind} ".join(fmt_cond(a, me) for a in c.args)
    return f"({s})" if me < parent else s


def fmt_program(p: A.Program) -> str:
    out = []
    for d in p.devices:
        out.append(f"device {d.ref.key} : {d.type};")
    if p.devices:
        out.append("")
    for r in p.rules:
        acts = ", ".join(f"set {a.ref.key} = {fmt_value(a.value)}" for a in r.actions)
        out.append(f"rule {r.name}:\n  when {fmt_cond(r.when)}\n  then {acts};")
    for i in p.invariants:
        out.append(f"invariant {i.name}:\n  never {fmt_cond(i.never)};")
    return "\n".join(out) + "\n"


# ---------------- Graphviz ----------------
def parse_tree_dot(tree: Tree, title: str = "parse tree") -> graphviz.Digraph:
    g = graphviz.Digraph(comment=title, graph_attr={"rankdir": "TB", "fontname": "Helvetica"},
                         node_attr={"fontname": "Helvetica", "fontsize": "11"})
    counter = [0]

    def nid():
        counter[0] += 1
        return f"n{counter[0]}"

    def walk(t) -> str:
        me = nid()
        if isinstance(t, Tree):
            g.node(me, t.data, shape="ellipse", style="filled", fillcolor="#dbeafe")
            for ch in t.children:
                g.edge(me, walk(ch))
        else:
            g.node(me, f"{t.type}\n{t.value}", shape="box", style="filled", fillcolor="#fef3c7")
        return me

    walk(tree)
    return g


def ast_dot(p: A.Program, only_rules: bool = True) -> graphviz.Digraph:
    g = graphviz.Digraph(graph_attr={"rankdir": "TB", "fontname": "Helvetica"},
                         node_attr={"fontname": "Helvetica", "fontsize": "11", "shape": "box", "style": "rounded,filled"})
    counter = [0]

    def nid():
        counter[0] += 1
        return f"a{counter[0]}"

    def cond(c) -> str:
        me = nid()
        if isinstance(c, A.Compare):
            g.node(me, f"Compare\n{c.ref.key} {c.op} {fmt_value(c.value)}", fillcolor="#dcfce7")
        elif isinstance(c, A.TimeBetween):
            g.node(me, f"TimeBetween\n{c.start} – {c.end}", fillcolor="#dcfce7")
        elif isinstance(c, A.Not):
            g.node(me, "Not", fillcolor="#e0e7ff")
            g.edge(me, cond(c.arg))
        else:
            g.node(me, c.kind.capitalize(), fillcolor="#e0e7ff")
            for a in c.args:
                g.edge(me, cond(a))
        return me

    root = nid()
    g.node(root, "Program", fillcolor="#f3f4f6")
    if not only_rules:
        for d in p.devices:
            n = nid(); g.node(n, f"DeviceDecl\n{d.ref.key} : {d.type}", fillcolor="#f3f4f6"); g.edge(root, n)
    for r in p.rules:
        rn = nid(); g.node(rn, f"Rule\n{r.name}", fillcolor="#fde68a"); g.edge(root, rn)
        w = nid(); g.node(w, "when", shape="plaintext", style=""); g.edge(rn, w); g.edge(w, cond(r.when))
        t = nid(); g.node(t, "then", shape="plaintext", style=""); g.edge(rn, t)
        for a in r.actions:
            an = nid(); g.node(an, f"Action\nset {a.ref.key} = {fmt_value(a.value)}", fillcolor="#fecaca"); g.edge(t, an)
    for i in p.invariants:
        n = nid(); g.node(n, f"Invariant\n{i.name}", fillcolor="#c7d2fe"); g.edge(root, n)
        nv = nid(); g.node(nv, "never", shape="plaintext", style=""); g.edge(n, nv); g.edge(nv, cond(i.never))
    return g


def render(g: graphviz.Digraph, path_no_ext: str, fmt: str = "png") -> str:
    return g.render(path_no_ext, format=fmt, cleanup=True)


def rule_graph_dot(graph, cycles_red: bool = True) -> graphviz.Digraph:
    """Trigger dependency graph from the analyzer (edge A->B: A's write can make B's condition true)."""
    import networkx as nx
    g = graphviz.Digraph(graph_attr={"rankdir": "LR", "fontname": "Helvetica"}, edge_attr={"fontname": "Helvetica", "fontsize": "10"},
                         node_attr={"fontname": "Helvetica", "shape": "box", "style": "rounded,filled", "fillcolor": "#fde68a"})
    in_cycle = set()
    for cyc in nx.simple_cycles(graph):
        if len(cyc) > 1:
            for i, n in enumerate(cyc):
                in_cycle.add((n, cyc[(i + 1) % len(cyc)]))
    for n in graph.nodes:
        g.node(n)
    for a, b, d in graph.edges(data=True):
        red = cycles_red and (a, b) in in_cycle
        g.edge(a, b, label=f"{d['device']}={d['value']}", color="#dc2626" if red else "#374151",
               fontcolor="#dc2626" if red else "#374151", penwidth="2" if red else "1")
    return g
