"""Semantic analyzer for HomeRules.

Pass 1  symbols   : devices exist / installed, no duplicates, known types           (E001 E002 E009)
Pass 2  types     : states vs numbers, units, ranges, read-only sensors, clock times (E003-E008, W101)
Pass 3  Z3        : dead rules, pairwise conflicts, invariant safety                 (W102 E010 E012)
Pass 4  graph     : trigger dependency graph + cycle detection (networkx, Z3 edges)  (E011)

Only programs with zero errors are allowed to reach the simulator / code generator.
"""
from __future__ import annotations

import difflib
import itertools
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import networkx as nx
import z3

from . import ast as A
from .devices import TYPES, UNIT_DIMENSION, DevType, to_canonical
from .diagnostics import Diagnostic, errors
from .printer import fmt_cond, fmt_value


@dataclass
class Report:
    program: A.Program                      # normalized copy (units converted to canonical)
    diagnostics: List[Diagnostic]
    graph: nx.DiGraph = field(default_factory=nx.DiGraph)
    symbols: Dict[str, DevType] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not errors(self.diagnostics)


def _hhmm_to_min(s: str) -> Optional[int]:
    try:
        h, m = s.split(":")
        h, m = int(h), int(m)
    except ValueError:
        return None
    if 0 <= h <= 23 and 0 <= m <= 59:
        return h * 60 + m
    return None


def _min_to_hhmm(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"


def _walk_atoms(c):
    if isinstance(c, (A.Compare, A.TimeBetween)):
        yield c
    elif isinstance(c, A.Not):
        yield from _walk_atoms(c.arg)
    else:
        for a in c.args:
            yield from _walk_atoms(a)


def reads(c) -> set:
    return {a.ref.key for a in _walk_atoms(c) if isinstance(a, A.Compare)}


class Analyzer:
    def __init__(self, program: A.Program, home: Optional[A.Program] = None):
        self.prog = program.model_copy(deep=True)
        self.home = home
        self.diags: List[Diagnostic] = []
        self.sym: Dict[str, DevType] = {}
        self.bad_rules: set = set()

    # ------------------------------------------------------------ helpers
    def err(self, code, msg, hint=None, rule=None, line=None, severity="error"):
        self.diags.append(Diagnostic(phase="semantic", error_code=code, severity=severity,
                                     message=msg, hint=hint, rule=rule, line=line))

    def _installed_hint(self, key: str) -> str:
        close = difflib.get_close_matches(key, self.sym.keys(), n=3, cutoff=0.5)
        s = f"did you mean {', '.join(close)}? " if close else ""
        return s + "installed devices: " + ", ".join(sorted(self.sym))

    # ------------------------------------------------------------ pass 1
    def symbols(self):
        decls = self.home.devices if self.home is not None else self.prog.devices
        for d in decls:
            if d.ref.key in self.sym:
                self.err("E002", f"device '{d.ref.key}' declared twice", line=d.line)
                continue
            t = TYPES.get(d.type)
            if t is None:
                self.err("E009", f"unknown device type '{d.type}' for {d.ref.key}",
                         hint="known types: " + ", ".join(TYPES), line=d.line)
                continue
            self.sym[d.ref.key] = t
        if self.home is not None:
            for d in self.prog.devices:
                if d.ref.key not in self.sym:
                    self.err("E001", f"program declares device '{d.ref.key}' which is not installed in this home",
                             hint="do not declare devices; use only installed ones. " + self._installed_hint(d.ref.key),
                             line=d.line)
            # invariants always come from the homeowner's policy file
            self.prog.invariants = list(self.home.invariants) + list(self.prog.invariants)
        seen = set()
        for r in self.prog.rules:
            if r.name in seen:
                self.err("E002", f"rule name '{r.name}' used twice", hint="give every rule a unique name",
                         rule=r.name, line=r.line)
            seen.add(r.name)

    # ------------------------------------------------------------ pass 2
    def _check_value(self, key: str, t: DevType, v, where: str, rule: str, line) -> Optional[object]:
        """Type/unit/range-check a value against device type. Returns normalized value or None on error."""
        if t.kind == "enum":
            if not isinstance(v, A.StateVal):
                self.err("E003", f"{where}: {key} is a {t.name} with states {{{', '.join(sorted(t.states))}}}, got number {fmt_value(v)}",
                         hint=f"use one of: {', '.join(sorted(t.states))}", rule=rule, line=line)
                return None
            if v.name not in t.states:
                self.err("E008", f"{where}: '{v.name}' is not a state of {t.name} {key}",
                         hint=f"use one of: {', '.join(sorted(t.states))}", rule=rule, line=line)
                return None
            return v
        # numeric
        if not isinstance(v, A.Quantity):
            self.err("E003", f"{where}: {key} is numeric ({t.unit}), got state '{v.name}'",
                     hint=f"write a number with a unit, e.g. {t.range[0]:g}{'%' if t.unit == '%' else ' ' + t.unit}",
                     rule=rule, line=line)
            return None
        if v.unit is None:
            ex = f"{v.value:g}%" if t.unit == "%" else f"{v.value:g} F or {v.value:g} C"
            self.err("E004", f"{where}: unitless number {v.value:g} for {key} ({t.dimension})",
                     hint=f"every number needs a unit; write {ex}", rule=rule, line=line)
            return None
        if UNIT_DIMENSION.get(v.unit) != t.dimension:
            self.err("E004", f"{where}: unit '{v.unit}' is a {UNIT_DIMENSION.get(v.unit)} unit but {key} measures {t.dimension}",
                     hint=f"use {t.unit}" + (" or C" if t.dimension == "temperature" else ""), rule=rule, line=line)
            return None
        val = to_canonical(v.value, v.unit, t.dimension)
        if v.unit != t.unit:
            self.err("W101", f"{where}: converted {v.value:g} {v.unit} -> {val:.1f} {t.unit} for {key}",
                     rule=rule, line=line, severity="warning")
        lo, hi = t.range
        if not (lo <= val <= hi):
            self.err("E005", f"{where}: {val:g} {t.unit} is outside the range of {key} ({lo:g}..{hi:g} {t.unit})",
                     hint=f"choose a value between {lo:g} and {hi:g} {t.unit}", rule=rule, line=line)
            return None
        return A.Quantity(value=round(val, 4), unit=t.unit)

    def _check_cond(self, c, rule: str, line, where: str) -> bool:
        ok = True
        if isinstance(c, A.Compare):
            key = c.ref.key
            t = self.sym.get(key)
            if t is None:
                self.err("E001", f"{where}: unknown device '{key}'", hint=self._installed_hint(key), rule=rule, line=line)
                return False
            if t.kind == "enum" and c.op not in ("==", "!="):
                self.err("E003", f"{where}: operator '{c.op}' is not defined for {t.name} {key}",
                         hint="states can only be compared with == or !=", rule=rule, line=line)
                ok = False
            nv = self._check_value(key, t, c.value, where, rule, line)
            if nv is None:
                return False
            c.value = nv
            return ok
        if isinstance(c, A.TimeBetween):
            for s in (c.start, c.end):
                if _hhmm_to_min(s) is None:
                    self.err("E007", f"{where}: '{s}' is not a valid time", hint="use 24-hour HH:MM between 00:00 and 23:59",
                             rule=rule, line=line)
                    ok = False
            if ok and c.start == c.end:
                self.err("E007", f"{where}: empty time window {c.start}-{c.end}", hint="start and end must differ",
                         rule=rule, line=line)
                ok = False
            return ok
        if isinstance(c, A.Not):
            return self._check_cond(c.arg, rule, line, where)
        return all([self._check_cond(a, rule, line, where) for a in c.args])

    def types(self):
        for r in self.prog.rules:
            ok = self._check_cond(r.when, r.name, r.line, "condition")
            written = {}
            for a in r.actions:
                key = a.ref.key
                t = self.sym.get(key)
                if t is None:
                    self.err("E001", f"action: unknown device '{key}'", hint=self._installed_hint(key), rule=r.name, line=r.line)
                    ok = False
                    continue
                if not t.writable:
                    acts = ", ".join(k for k, tt in sorted(self.sym.items()) if tt.writable)
                    self.err("E006", f"action: {key} is a read-only {t.name} sensor and cannot be set",
                             hint=f"sensors may only appear in 'when'. settable devices: {acts}", rule=r.name, line=r.line)
                    ok = False
                    continue
                nv = self._check_value(key, t, a.value, "action", r.name, r.line)
                if nv is None:
                    ok = False
                    continue
                a.value = nv
                if key in written and fmt_value(written[key]) != fmt_value(nv):
                    self.err("E010", f"rule sets {key} to both {fmt_value(written[key])} and {fmt_value(nv)}",
                             hint="a rule may set each device at most once", rule=r.name, line=r.line)
                    ok = False
                written[key] = nv
            if not ok:
                self.bad_rules.add(r.name)
        for inv in self.prog.invariants:
            if not self._check_cond(inv.never, inv.name, inv.line, "invariant"):
                self.bad_rules.add("inv:" + inv.name)

    # ------------------------------------------------------------ Z3 encoding
    def _vars(self):
        self.zt = z3.Int("time")
        self.zv = {}
        self.enum_idx = {}
        dom = [self.zt >= 0, self.zt <= 1439]
        for key, t in self.sym.items():
            if t.kind == "numeric":
                v = z3.Real(key)
                dom += [v >= t.range[0], v <= t.range[1]]
            else:
                v = z3.Int(key)
                states = sorted(t.states)
                self.enum_idx[key] = states
                dom += [v >= 0, v < len(states)]
            self.zv[key] = v
        self.domain = z3.And(dom)

    def _const(self, key, v):
        if isinstance(v, A.Quantity):
            return z3.RealVal(v.value)
        return z3.IntVal(self.enum_idx[key].index(v.name))

    def enc(self, c, env=None):
        env = env or self.zv
        if isinstance(c, A.Compare):
            x, k = env[c.ref.key], self._const(c.ref.key, c.value)
            return {"==": x == k, "!=": x != k, "<": x < k, "<=": x <= k, ">": x > k, ">=": x >= k}[c.op]
        if isinstance(c, A.TimeBetween):
            s, e = _hhmm_to_min(c.start), _hhmm_to_min(c.end)
            t = self.zt
            return z3.And(t >= s, t < e) if s < e else z3.Or(t >= s, t < e)
        if isinstance(c, A.Not):
            return z3.Not(self.enc(c.arg, env))
        f = z3.And if c.kind == "and" else z3.Or
        return f([self.enc(a, env) for a in c.args])

    def _sat(self, *fs):
        s = z3.Solver()
        s.set("timeout", 5000)
        s.add(self.domain, *fs)
        return s.model() if s.check() == z3.sat else None

    def _witness(self, model, keys) -> str:
        parts = []
        for key in sorted(keys):
            if key == "time":
                parts.append(f"time={_min_to_hhmm(model.eval(self.zt, model_completion=True).as_long())}")
                continue
            val = model.eval(self.zv[key], model_completion=True)
            if key in self.enum_idx:
                parts.append(f"{key}={self.enum_idx[key][val.as_long()]}")
            else:
                f = float(val.as_fraction()) if hasattr(val, "as_fraction") else float(str(val))
                u = self.sym[key].unit
                parts.append(f"{key}={f:g}{'%' if u == '%' else ' ' + u}")
        return ", ".join(parts)

    @staticmethod
    def _uses_time(c) -> bool:
        return any(isinstance(a, A.TimeBetween) for a in _walk_atoms(c))

    def _keys(self, *conds):
        ks = set()
        for c in conds:
            ks |= reads(c)
            if self._uses_time(c):
                ks.add("time")
        return ks

    # ------------------------------------------------------------ pass 3 + 4
    def z3_checks(self):
        self._vars()
        rules = [r for r in self.prog.rules if r.name not in self.bad_rules]
        invs = [i for i in self.prog.invariants if "inv:" + i.name not in self.bad_rules]
        live = []
        for r in rules:
            if self._sat(self.enc(r.when)) is None:
                self.err("W102", f"condition can never be true: {fmt_cond(r.when)}",
                         hint="the rule is dead code; check the thresholds", rule=r.name, line=r.line, severity="warning")
            else:
                live.append(r)

        # pairwise conflicts
        for r1, r2 in itertools.combinations(live, 2):
            w1 = {a.ref.key: a.value for a in r1.actions}
            for a in r2.actions:
                k = a.ref.key
                if k in w1 and fmt_value(w1[k]) != fmt_value(a.value):
                    m = self._sat(self.enc(r1.when), self.enc(r2.when))
                    if m is not None:
                        self.err("E010",
                                 f"rules '{r1.name}' and '{r2.name}' can fire together and set {k} to "
                                 f"{fmt_value(w1[k])} vs {fmt_value(a.value)}",
                                 hint=f"Z3 witness: {self._witness(m, self._keys(r1.when, r2.when))}. "
                                      f"make the conditions mutually exclusive (add a guard) or make the actions agree",
                                 rule=r2.name, line=r2.line)

        # invariants: can a rule move a safe state into an unsafe one?
        for r in live:
            written = {a.ref.key: a.value for a in r.actions}
            for inv in invs:
                touched = reads(inv.never) & set(written)
                if not touched:
                    continue
                post = dict(self.zv)
                for k, v in written.items():
                    post[k] = self._const(k, v)
                m = self._sat(self.enc(r.when), z3.Not(self.enc(inv.never)), self.enc(inv.never, post))
                if m is not None:
                    others = [a for a in _walk_atoms(inv.never)
                              if not (isinstance(a, A.Compare) and a.ref.key in written)]
                    if len(others) == 1:
                        guard = f"and not {fmt_cond(others[0], 3)}"
                    elif others:
                        guard = "and not (" + " and ".join(fmt_cond(o, 2) for o in others) + ")"
                    else:
                        guard = "(remove this action)"
                    self.err("E012",
                             f"rule '{r.name}' can violate invariant '{inv.name}' (never {fmt_cond(inv.never)})",
                             hint=f"Z3 witness: {self._witness(m, self._keys(r.when, inv.never))}. "
                                  f"add a guard to the condition, e.g. `{guard}`",
                             rule=r.name, line=r.line)

        # trigger dependency graph: edge A->B if A writes a device B reads AND that write can make B true
        g = nx.DiGraph()
        for r in live:
            g.add_node(r.name)
        for ra in live:
            for rb in live:
                if ra.name == rb.name:
                    continue
                for a in ra.actions:
                    k = a.ref.key
                    if k in reads(rb.when):
                        env = dict(self.zv)
                        env[k] = self._const(k, a.value)
                        if self._sat(self.enc(ra.when), self.enc(rb.when, env)) is not None:
                            g.add_edge(ra.name, rb.name, device=k, value=fmt_value(a.value))
                            break
        self.graph = g
        reported = set()
        line_of = {r.name: r.line for r in live}
        for cyc in nx.simple_cycles(g):
            key = frozenset(cyc)
            if key in reported or len(cyc) < 2:
                continue
            reported.add(key)
            path = cyc + [cyc[0]]
            steps = " -> ".join(
                f"{path[i]} (sets {g.edges[path[i], path[i+1]]['device']}={g.edges[path[i], path[i+1]]['value']})"
                for i in range(len(cyc))) + f" -> {cyc[0]}"
            self.err("E011", f"trigger loop: {steps}",
                     hint="break the cycle: one of these rules must not react to a device another one sets",
                     rule=cyc[0], line=line_of.get(cyc[0]))
            if len(reported) >= 10:
                break

    def run(self) -> Report:
        self.symbols()
        self.types()
        self.graph = nx.DiGraph()
        if self.sym:
            self.z3_checks()
        return Report(program=self.prog, diagnostics=self.diags, graph=self.graph, symbols=self.sym)


def analyze(program: A.Program, home: Optional[A.Program] = None) -> Report:
    return Analyzer(program, home).run()
