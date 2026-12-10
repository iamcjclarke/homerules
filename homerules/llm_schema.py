"""Condition (b): the JSON schema Gemini fills via response_schema, and its conversion to the Canonical AST.

Gemini's response_schema does not handle recursive types well, so the LLM-facing schema is flat:
each rule's condition is a list of atoms that are AND-ed together (each atom may be negated).
Disjunctions are expressed by writing several rules. The converter hydrates the same Canonical AST
the parser produces, so the semantic analyzer is shared by both conditions.
"""
from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field, ValidationError

from . import ast as A
from .diagnostics import CompileError, Diagnostic


class LLMValue(BaseModel):
    number: Optional[float] = Field(None, description="numeric value, e.g. 20 for 20%, 75 for 75 F")
    unit: Optional[Literal["%", "F", "C"]] = Field(None, description="unit for numbers")
    state: Optional[str] = Field(None, description="state word, e.g. on, off, open, closed, detected, clear, locked, unlocked")


class LLMAtom(BaseModel):
    kind: Literal["compare", "time_between"]
    device: Optional[str] = Field(None, description="room.device, for compare atoms")
    op: Optional[Literal["==", "!=", "<", "<=", ">", ">="]] = None
    value: Optional[LLMValue] = None
    start: Optional[str] = Field(None, description="HH:MM, for time_between")
    end: Optional[str] = Field(None, description="HH:MM, for time_between")
    negated: bool = False


class LLMAction(BaseModel):
    device: str = Field(description="room.device to set")
    value: LLMValue


class LLMRule(BaseModel):
    name: str = Field(description="snake_case rule name")
    when_all: List[LLMAtom] = Field(description="atoms that must ALL be true")
    actions: List[LLMAction]


class LLMProgram(BaseModel):
    rules: List[LLMRule]


def _diag(msg, hint=None, rule=None):
    return Diagnostic(phase="schema", error_code="J001", message=msg, hint=hint, rule=rule)


def _ref(s: Optional[str], rule: str, diags) -> Optional[A.Ref]:
    if not s or s.count(".") != 1:
        diags.append(_diag(f"device '{s}' is not of the form room.device", rule=rule))
        return None
    room, dev = s.split(".")
    return A.Ref(room=room, device=dev)


def _val(v: Optional[LLMValue], rule: str, diags):
    if v is None:
        diags.append(_diag("missing value", rule=rule))
        return None
    if v.number is not None and v.state is None:
        return A.Quantity(value=v.number, unit=v.unit)
    if v.state is not None and v.number is None:
        return A.StateVal(name=v.state)
    diags.append(_diag("value must have exactly one of number or state", hint="e.g. {number: 20, unit: '%'} or {state: 'on'}", rule=rule))
    return None


def to_canonical(lp: LLMProgram) -> A.Program:
    diags: List[Diagnostic] = []
    prog = A.Program()
    for r in lp.rules:
        atoms = []
        for at in r.when_all:
            if at.kind == "time_between":
                if not at.start or not at.end:
                    diags.append(_diag("time_between needs start and end", rule=r.name)); continue
                node = A.TimeBetween(start=at.start, end=at.end)
            else:
                ref, val = _ref(at.device, r.name, diags), _val(at.value, r.name, diags)
                if ref is None or val is None or at.op is None:
                    if at.op is None:
                        diags.append(_diag("compare atom needs op", rule=r.name))
                    continue
                node = A.Compare(ref=ref, op=at.op, value=val)
            atoms.append(A.Not(arg=node) if at.negated else node)
        if not r.when_all:
            diags.append(_diag("rule has an empty condition", hint="add at least one atom to when_all", rule=r.name))
            continue
        acts = []
        for a in r.actions:
            ref, val = _ref(a.device, r.name, diags), _val(a.value, r.name, diags)
            if ref and val:
                acts.append(A.Action(ref=ref, value=val))
        if not acts:
            diags.append(_diag("rule has no actions", rule=r.name))
            continue
        if not atoms:
            continue
        when = atoms[0] if len(atoms) == 1 else A.And(args=atoms)
        prog.rules.append(A.Rule(name=r.name, when=when, actions=acts))
    if diags:
        raise CompileError(diags)
    return prog


def parse_json(text: str) -> A.Program:
    try:
        lp = LLMProgram.model_validate_json(text)
    except ValidationError as e:
        errs = "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:5])
        raise CompileError([_diag(f"JSON does not match schema: {errs}")]) from None
    return to_canonical(lp)
