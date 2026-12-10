import json
from pathlib import Path

import pytest

from homerules.analyzer import analyze
from homerules.codegen_ha import generate
from homerules.diagnostics import CompileError
from homerules.llm import run
from homerules.parser import parse, parse_file
from homerules.printer import fmt_program
from homerules.simulator import load_events, simulate

EX = Path(__file__).resolve().parent.parent / "examples"
HOME = parse_file(EX / "home.hr")


def codes(src):
    return {d.error_code for d in analyze(parse(src), HOME).diagnostics}


def errs(src):
    return {d.error_code for d in analyze(parse(src), HOME).diagnostics if d.severity == "error"}


# ---------------- parser
def test_precedence_not_and_or():
    p = parse("rule r: when not living.fan == on and living.ac == on or living.heater == on then set living.fan = on;")
    w = p.rules[0].when
    assert w.kind == "or" and w.args[0].kind == "and" and w.args[0].args[0].kind == "not"


def test_motion_sugar():
    w = parse("rule r: when motion in hallway then set hallway.lights = 10%;").rules[0].when
    assert w.ref.key == "hallway.motion" and w.value.name == "detected"


def test_roundtrip_pretty_printer():
    for f in sorted(EX.glob("*.hr")):
        p = parse_file(f)
        assert fmt_program(parse(fmt_program(p))) == fmt_program(p), f  # line numbers differ, structure must not


@pytest.mark.parametrize("bad", [
    "rule r: when living.temp > then set living.ac = on;",
    "rule r when living.ac == on then set living.fan = on;",
    "rule r: when living.ac = on then set living.fan = on;",
    "rule r: when living.ac == on then set living.fan = on",
    "rule and: when living.ac == on then set living.fan = on;",
])
def test_syntax_errors_structured(bad):
    with pytest.raises(CompileError) as e:
        parse(bad)
    d = e.value.diagnostics[0]
    assert d.phase == "syntax" and d.error_code == "S001" and d.line == 1


# ---------------- analyzer: one test per error class
@pytest.mark.parametrize("src,code", [
    ("rule r: when garage.motion == detected then set living.fan = on;", "E001"),
    ("rule r: when living.ac == on then set living.fan = on;\nrule r: when living.ac == off then set living.fan = off;", "E002"),
    ("rule r: when living.ac == on then set living.fan = 50%;", "E003"),
    ("rule r: when living.ac > on then set living.fan = on;", "E003"),
    ("rule r: when living.temp > 100 then set living.ac = on;", "E004"),
    ("rule r: when living.temp > 50% then set living.ac = on;", "E004"),
    ("rule r: when living.ac == on then set living.lights = 150%;", "E005"),
    ("rule r: when living.ac == on then set living.thermostat = 120 F;", "E005"),
    ("rule r: when living.ac == on then set living.temp = 70 F;", "E006"),
    ("rule r: when time between 25:00 and 06:00 then set living.fan = on;", "E007"),
    ("rule r: when living.ac == on then set front.lock = open;", "E008"),
])
def test_local_errors(src, code):
    assert code in errs(src)


def test_celsius_is_converted():
    rep = analyze(parse("rule r: when living.temp > 25 C then set living.fan = on;"), HOME)
    assert rep.ok and "W101" in {d.error_code for d in rep.diagnostics}
    assert rep.program.rules[0].when.value.value == pytest.approx(77.0)


def test_z3_conflict_and_disjoint_ok():
    assert "E010" in errs("rule a: when living.temp > 75 F then set living.thermostat = 65 F;\n"
                          "rule b: when time between 22:00 and 06:00 then set living.thermostat = 78 F;")
    assert "E010" not in errs("rule a: when living.temp > 75 F then set living.thermostat = 65 F;\n"
                              "rule b: when living.temp <= 75 F then set living.thermostat = 78 F;")


def test_time_wraparound_disjoint():
    assert "E010" not in errs("rule a: when time between 22:00 and 06:00 then set porch.lights = 30%;\n"
                              "rule b: when time between 06:00 and 22:00 then set porch.lights = 0%;")


def test_loop_detected_and_z3_prunes_edges():
    rep = analyze(parse_file(EX / "07_loop.hr"), HOME)
    assert "E011" in {d.error_code for d in rep.diagnostics}
    assert not rep.graph.has_edge("fan_on_lights_up", "dark_fan_on")  # 100% can't make lights < 10%


def test_invariant_violation_and_guard_fixes_it():
    assert "E012" in errs("rule r: when living.temp < 62 F then set living.heater = on;")
    assert errs("rule r: when living.temp < 62 F and living.window == closed then set living.heater = on, set living.ac = off;") == set()


def test_dead_rule_warning():
    assert "W102" in codes("rule r: when living.temp > 80 F and living.temp < 70 F then set living.fan = on;")


def test_installed_devices_only():
    assert "E001" in errs("device garage.door : lock;\nrule r: when living.ac == on then set living.fan = on;")


@pytest.mark.parametrize("f,ok", [("01_night_lights", True), ("02_climate", True), ("03_celsius", True),
                                  ("04_unitless", False), ("05_type_errors", False), ("06_conflict", False),
                                  ("07_loop", False), ("08_invariant", False), ("09_dead_rule", True),
                                  ("10_security", False)])
def test_examples(f, ok):
    assert analyze(parse_file(EX / f"{f}.hr"), HOME).ok is ok


# ---------------- backends
def test_simulator_and_codegen():
    rep = analyze(parse_file(EX / "02_climate.hr"), HOME)
    trace = simulate(rep, load_events(EX / "events_day.json"))
    fired = [t.text for t in trace if t.kind == "fire"]
    assert any("warm_up" in t for t in fired) and any("cool_down" in t for t in fired)
    assert not any(t.kind == "violation" for t in trace)
    y = generate(rep)
    assert "switch.turn_on" in y and "homerules_cool_down" in y


def test_unverified_programs_cannot_run():
    rep = analyze(parse_file(EX / "06_conflict.hr"), HOME)
    with pytest.raises(CompileError):
        simulate(rep, [])
    with pytest.raises(CompileError):
        generate(rep)


# ---------------- LLM pipeline with a scripted fake Gemini (no network)
class FakeGemini:
    model = "fake"

    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []

    def generate(self, system, prompt, json_mode, tag=""):
        self.prompts.append(prompt)
        return {"text": self.replies.pop(0), "prompt_tokens": 100, "completion_tokens": 20, "cached": False}


def test_repair_loop_condition_a():
    fake = FakeGemini([
        "rule heat: when living.temp < 62 then set living.heater = on;",                       # E004
        "rule heat: when living.temp < 62 F then set living.heater = on;",                     # E012
        "rule heat: when living.temp < 62 F and living.window == closed then set living.heater = on, set living.ac = off;",
    ])
    res = run("heat when cold", HOME, condition="a", repair=True, llm=fake)
    assert res.ok and len(res.attempts) == 3
    assert [a.diagnostics[0].error_code for a in res.attempts[:2]] == ["E004", "E012"]
    assert "E004" in fake.prompts[1] and "E012" in fake.prompts[2]


def test_repair_gives_up_after_3_retries():
    bad = "rule x: when living.temp > 100 then set living.ac = on;"
    res = run("cool it", HOME, condition="a", repair=True, llm=FakeGemini([bad] * 4))
    assert not res.ok and len(res.attempts) == 4


def test_condition_b_json():
    j = json.dumps({"rules": [{"name": "night", "when_all": [
        {"kind": "compare", "device": "hallway.motion", "op": "==", "value": {"state": "detected"}},
        {"kind": "time_between", "start": "22:00", "end": "06:00"}],
        "actions": [{"device": "hallway.lights", "value": {"number": 20, "unit": "%"}}]}]})
    res = run("night lights", HOME, condition="b", llm=FakeGemini([j]))
    assert res.ok and res.report.program.rules[0].when.kind == "and"


def test_condition_b_semantic_error_still_caught():
    j = json.dumps({"rules": [{"name": "r", "when_all": [
        {"kind": "compare", "device": "living.temp", "op": ">", "value": {"number": 100}}],
        "actions": [{"device": "living.ac", "value": {"state": "on"}}]}]})
    res = run("x", HOME, condition="b", llm=FakeGemini([j]))
    assert not res.ok and res.attempts[0].diagnostics[0].error_code == "E004"
