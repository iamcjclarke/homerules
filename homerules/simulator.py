"""24-hour smart-home simulator: replays sensor events minute by minute and fires verified rules.

Rules are edge-triggered (fire when their condition goes false -> true). Cascades inside one minute are
followed up to MAX_CASCADE steps; exceeding that is reported as a runtime loop (the static checker
should already have caught it).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from . import ast as A
from .analyzer import Report, _hhmm_to_min, _min_to_hhmm
from .diagnostics import CompileError, Diagnostic
from .printer import fmt_value

MAX_CASCADE = 20

DEFAULTS = {"switch": "off", "window": "closed", "lock": "locked", "motion": "clear", "contact": "closed"}
NUM_DEFAULTS = {"dimmer": 0.0, "thermostat": 70.0, "temperature": 70.0, "humidity": 40.0}


@dataclass
class TraceEvent:
    minute: int
    kind: str           # "sensor" | "fire" | "violation" | "loop"
    text: str

    def __str__(self):
        return f"{_min_to_hhmm(self.minute)}  {self.kind:<9} {self.text}"


def _eval(c, state, minute) -> bool:
    if isinstance(c, A.Compare):
        x = state[c.ref.key]
        v = c.value.value if isinstance(c.value, A.Quantity) else c.value.name
        return {"==": x == v, "!=": x != v, "<": x < v, "<=": x <= v, ">": x > v, ">=": x >= v}[c.op]
    if isinstance(c, A.TimeBetween):
        s, e = _hhmm_to_min(c.start), _hhmm_to_min(c.end)
        return s <= minute < e if s < e else (minute >= s or minute < e)
    if isinstance(c, A.Not):
        return not _eval(c.arg, state, minute)
    vals = [_eval(a, state, minute) for a in c.args]
    return all(vals) if c.kind == "and" else any(vals)


def load_events(path: str) -> List[Tuple[int, str, object]]:
    """events file: JSON list of {"time": "HH:MM", "device": "room.dev", "value": "detected" | 76.0}"""
    out = []
    for e in json.load(open(path)):
        out.append((_hhmm_to_min(e["time"]), e["device"], e["value"]))
    return sorted(out, key=lambda t: t[0])


def simulate(report: Report, events: List[Tuple[int, str, object]], start_state: Optional[Dict] = None,
             force: bool = False) -> List[TraceEvent]:
    """force=True runs an UNVERIFIED program (only for showing what the checker prevented)."""
    if not report.ok and not force:
        raise CompileError([d for d in report.diagnostics if d.severity == "error"])
    prog = report.program
    state = {}
    for k, t in report.symbols.items():
        state[k] = DEFAULTS.get(t.name, NUM_DEFAULTS.get(t.name))
    state.update(start_state or {})
    trace: List[TraceEvent] = []
    prev = {r.name: False for r in prog.rules}
    prev_inv = {i.name: False for i in prog.invariants}
    ev_i = 0
    for minute in range(1440):
        while ev_i < len(events) and events[ev_i][0] == minute:
            _, dev, val = events[ev_i]
            state[dev] = float(val) if isinstance(val, (int, float)) else val
            trace.append(TraceEvent(minute, "sensor", f"{dev} = {val}"))
            ev_i += 1
        for step in range(MAX_CASCADE + 1):
            # synchronous step: evaluate every condition on the same snapshot, then apply actions
            now = {r.name: _eval(r.when, state, minute) for r in prog.rules}
            firing = [r for r in prog.rules if now[r.name] and not prev[r.name]]
            prev = now
            for r in firing:
                changes = []
                for a in r.actions:
                    v = a.value.value if isinstance(a.value, A.Quantity) else a.value.name
                    if state[a.ref.key] != v:
                        changes.append(f"{a.ref.key}={fmt_value(a.value)}")
                    state[a.ref.key] = v
                trace.append(TraceEvent(minute, "fire", f"{r.name}: " + (", ".join(changes) or "(no change)")))
            if not firing:
                break
        else:
            trace.append(TraceEvent(minute, "loop", f"more than {MAX_CASCADE} cascaded firings in one minute — simulation halted"))
            return trace
        for inv in prog.invariants:
            bad = _eval(inv.never, state, minute)
            if bad and not prev_inv[inv.name]:
                trace.append(TraceEvent(minute, "violation", f"invariant {inv.name} broken"))
            prev_inv[inv.name] = bad
    return trace
