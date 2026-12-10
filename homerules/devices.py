"""Device type catalog: what each device type can read/write, its unit, and its physical range."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import FrozenSet, Optional, Tuple


@dataclass(frozen=True)
class DevType:
    name: str
    kind: str                      # "enum" | "numeric"
    writable: bool
    states: FrozenSet[str] = frozenset()
    unit: Optional[str] = None     # canonical unit for numeric types
    dimension: Optional[str] = None  # "temperature" | "percent"
    range: Optional[Tuple[float, float]] = None
    ha_domain: str = "sensor"      # Home Assistant entity domain (codegen)

    def describe(self) -> str:
        rw = "actuator" if self.writable else "read-only sensor"
        if self.kind == "enum":
            return f"{self.name}: {rw}, states {{{', '.join(sorted(self.states))}}}"
        lo, hi = self.range
        return f"{self.name}: {rw}, number in {self.unit}, range {lo:g}..{hi:g}"


TYPES = {
    "switch":      DevType("switch", "enum", True, frozenset({"on", "off"}), ha_domain="switch"),
    "dimmer":      DevType("dimmer", "numeric", True, unit="%", dimension="percent", range=(0, 100), ha_domain="light"),
    "thermostat":  DevType("thermostat", "numeric", True, unit="F", dimension="temperature", range=(50, 90), ha_domain="climate"),
    "window":      DevType("window", "enum", True, frozenset({"open", "closed"}), ha_domain="cover"),
    "lock":        DevType("lock", "enum", True, frozenset({"locked", "unlocked"}), ha_domain="lock"),
    "motion":      DevType("motion", "enum", False, frozenset({"detected", "clear"}), ha_domain="binary_sensor"),
    "contact":     DevType("contact", "enum", False, frozenset({"open", "closed"}), ha_domain="binary_sensor"),
    "temperature": DevType("temperature", "numeric", False, unit="F", dimension="temperature", range=(-40, 140), ha_domain="sensor"),
    "humidity":    DevType("humidity", "numeric", False, unit="%", dimension="percent", range=(0, 100), ha_domain="sensor"),
}

UNIT_DIMENSION = {"%": "percent", "F": "temperature", "C": "temperature"}


def to_canonical(value: float, unit: str, dimension: str) -> float:
    """Convert a quantity to the dimension's canonical unit (F for temperature, % for percent)."""
    if dimension == "temperature" and unit == "C":
        return value * 9 / 5 + 32
    return value
