"""Canonical AST for HomeRules (Pydantic v2).

The same models are hydrated from two places:
  * Condition (a): our Lark parser (parser.py)
  * Condition (b): Gemini JSON output (llm_schema.py converts the flat LLM schema into these)
"""
from __future__ import annotations

from typing import Annotated, List, Literal, Optional, Union

from pydantic import BaseModel, Field


class Ref(BaseModel):
    room: str
    device: str

    @property
    def key(self) -> str:
        return f"{self.room}.{self.device}"

    def __str__(self) -> str:  # pragma: no cover - cosmetic
        return self.key


# ---------- values ----------
class Quantity(BaseModel):
    kind: Literal["quantity"] = "quantity"
    value: float
    unit: Optional[str] = None  # "%", "F", "C" or None (unitless -> rejected by analyzer)


class StateVal(BaseModel):
    kind: Literal["state"] = "state"
    name: str  # on/off/open/closed/detected/clear/locked/unlocked


Value = Annotated[Union[Quantity, StateVal], Field(discriminator="kind")]


# ---------- conditions ----------
CmpOp = Literal["==", "!=", "<", "<=", ">", ">="]


class Compare(BaseModel):
    kind: Literal["compare"] = "compare"
    ref: Ref
    op: CmpOp
    value: Value


class TimeBetween(BaseModel):
    kind: Literal["time_between"] = "time_between"
    start: str  # "HH:MM" (validated semantically, not syntactically)
    end: str


class And(BaseModel):
    kind: Literal["and"] = "and"
    args: List["Cond"]


class Or(BaseModel):
    kind: Literal["or"] = "or"
    args: List["Cond"]


class Not(BaseModel):
    kind: Literal["not"] = "not"
    arg: "Cond"


Cond = Annotated[Union[Compare, TimeBetween, And, Or, Not], Field(discriminator="kind")]


# ---------- top level ----------
class Action(BaseModel):
    ref: Ref
    value: Value


class DeviceDecl(BaseModel):
    ref: Ref
    type: str
    line: Optional[int] = None


class Rule(BaseModel):
    name: str
    when: Cond
    actions: List[Action]
    line: Optional[int] = None


class Invariant(BaseModel):
    name: str
    never: Cond
    line: Optional[int] = None


class Program(BaseModel):
    devices: List[DeviceDecl] = []
    rules: List[Rule] = []
    invariants: List[Invariant] = []


for _m in (And, Or, Not, Rule, Invariant, Program):
    _m.model_rebuild()
