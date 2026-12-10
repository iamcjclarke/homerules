"""Structured diagnostics: phase · error_code · message · hint (fed back to Gemini in the repair loop)."""
from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel

Phase = Literal["syntax", "schema", "semantic"]
Severity = Literal["error", "warning"]

# Catalog of every code the compiler can emit (used in README + report).
CODES = {
    "S001": "syntax error (unexpected token / character)",
    "J001": "JSON does not match the AST schema",
    "E001": "unknown device (not declared / not installed in this home)",
    "E002": "duplicate name (device, rule or invariant)",
    "E003": "type mismatch (state vs number, or bad operator for type)",
    "E004": "unit error (unitless number, or wrong dimension)",
    "E005": "value out of physical / device range",
    "E006": "write to a read-only sensor",
    "E007": "invalid clock time",
    "E008": "unknown state for this device type",
    "E009": "unknown device type",
    "E010": "conflict: two rules can fire at the same moment with contradictory actions (Z3)",
    "E011": "trigger loop: rules can re-trigger each other (dependency-graph cycle)",
    "E012": "safety invariant can be violated by a rule (Z3)",
    "W101": "unit auto-converted (e.g. C -> F)",
    "W102": "rule condition can never be true (dead rule, Z3)",
}


class Diagnostic(BaseModel):
    phase: Phase
    error_code: str
    severity: Severity = "error"
    message: str
    hint: Optional[str] = None
    rule: Optional[str] = None
    line: Optional[int] = None
    column: Optional[int] = None

    def __str__(self) -> str:
        loc = f" line {self.line}" if self.line else ""
        if self.column:
            loc += f":{self.column}"
        who = f" [{self.rule}]" if self.rule else ""
        s = f"{self.severity.upper()} {self.error_code} ({self.phase}){loc}{who}: {self.message}"
        if self.hint:
            s += f"\n    hint: {self.hint}"
        return s


def errors(diags: List[Diagnostic]) -> List[Diagnostic]:
    return [d for d in diags if d.severity == "error"]


class CompileError(Exception):
    def __init__(self, diagnostics: List[Diagnostic]):
        self.diagnostics = diagnostics
        super().__init__("\n".join(str(d) for d in diagnostics))
