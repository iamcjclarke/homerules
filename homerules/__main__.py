"""HomeRules CLI.

  python -m homerules parse examples/01_night_lights.hr --tree --ast
  python -m homerules check examples/06_conflict.hr --graph
  python -m homerules sim   examples/02_climate.hr --events examples/events_day.json
  python -m homerules gen   examples/01_night_lights.hr -o out/automations.yaml
  python -m homerules ask   "dim the hallway lights at night when someone walks by" --condition a --repair
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import printer
from .analyzer import analyze
from .codegen_ha import generate
from .diagnostics import CompileError
from .parser import parse, parse_file, parse_tree
from .simulator import load_events, simulate

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out"
DEFAULT_HOME = ROOT / "examples" / "home.hr"

B, R, G, Y, D, X = "\033[1m", "\033[31m", "\033[32m", "\033[33m", "\033[2m", "\033[0m"


def _home(args):
    return None if args.no_home else parse_file(args.home)


def _print_diags(diags):
    for d in diags:
        color = R if d.severity == "error" else Y
        print(color + str(d) + X)


def _load(path):
    try:
        return parse_file(path)
    except CompileError as e:
        print(f"{R}{B}✗ syntax error{X}")
        _print_diags(e.diagnostics)
        sys.exit(1)


def _verify(args):
    prog = _load(args.file)
    rep = analyze(prog, _home(args))
    _print_diags(rep.diagnostics)
    if rep.ok:
        print(f"{G}{B}✓ verified{X} {D}({len(rep.program.rules)} rules, {len(rep.program.invariants)} invariants){X}")
    else:
        n = sum(d.severity == 'error' for d in rep.diagnostics)
        print(f"{R}{B}✗ rejected{X} — {n} error(s); nothing will be executed or generated")
    return rep


def cmd_parse(args):
    src = Path(args.file).read_text()
    prog = _load(args.file)
    OUT.mkdir(exist_ok=True)
    stem = Path(args.file).stem
    print(f"{G}{B}✓ parsed{X} {len(prog.devices)} devices, {len(prog.rules)} rules, {len(prog.invariants)} invariants\n")
    if args.json:
        print(prog.model_dump_json(indent=2, exclude_none=True))
    else:
        print(printer.fmt_program(prog))
    if args.tree:
        p = printer.render(printer.parse_tree_dot(parse_tree(src)), str(OUT / f"{stem}_parsetree"))
        print(f"{D}parse tree -> {p}{X}")
    if args.ast:
        p = printer.render(printer.ast_dot(prog, only_rules=False), str(OUT / f"{stem}_ast"))
        print(f"{D}AST -> {p}{X}")


def cmd_check(args):
    rep = _verify(args)
    if args.graph:
        OUT.mkdir(exist_ok=True)
        p = printer.render(printer.rule_graph_dot(rep.graph), str(OUT / f"{Path(args.file).stem}_rulegraph"))
        print(f"{D}rule dependency graph -> {p}{X}")
    sys.exit(0 if rep.ok else 1)


def cmd_sim(args):
    rep = _verify(args)
    if not rep.ok and not args.force:
        sys.exit(1)
    if args.force:
        print(f"{Y}--force: running an UNVERIFIED program to show what the checker prevents{X}")
    trace = simulate(rep, load_events(args.events), force=args.force)
    print(f"\n{B}24-hour simulation{X}")
    for t in trace:
        c = {"fire": G, "violation": R, "loop": R}.get(t.kind, D)
        print(c + str(t) + X)


def cmd_gen(args):
    rep = _verify(args)
    if not rep.ok:
        sys.exit(1)
    y = generate(rep)
    if args.o:
        Path(args.o).parent.mkdir(parents=True, exist_ok=True)
        Path(args.o).write_text(y)
        print(f"{D}Home Assistant automations -> {args.o}{X}")
    print(y)


def cmd_ask(args):
    from .llm import run
    home = parse_file(args.home)
    try:
        res = run(args.request, home, condition=args.condition, repair=args.repair)
    except Exception as e:  # auth / network / offline cache miss
        print(f"{R}Gemini call failed: {type(e).__name__}: {e}{X}")
        print(f"{D}check GOOGLE_CLOUD_PROJECT, `gcloud auth application-default login`, HOMERULES_MODEL, or unset HOMERULES_OFFLINE{X}")
        sys.exit(2)
    for a in res.attempts:
        tag = "cache" if a.cached else "live"
        print(f"\n{B}— attempt {a.attempt} ({tag}, {a.prompt_tokens}+{a.completion_tokens} tokens){X}")
        print(D + a.raw.strip() + X)
        _print_diags(a.diagnostics)
        print(f"{G}{B}✓ verified{X}" if a.ok else f"{R}{B}✗ rejected{X}")
    if res.ok and res.report is not None:
        print(f"\n{B}verified program{X}\n" + printer.fmt_program(res.report.program.model_copy(update={"invariants": []})))
        if args.events:
            for t in simulate(res.report, load_events(args.events)):
                print(str(t))
        if args.gen:
            print(generate(res.report))
    sys.exit(0 if res.ok else 1)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="homerules")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("file")
        p.add_argument("--home", default=str(DEFAULT_HOME))
        p.add_argument("--no-home", action="store_true", help="use the file's own device declarations")

    p = sub.add_parser("parse"); p.add_argument("file"); p.add_argument("--tree", action="store_true")
    p.add_argument("--ast", action="store_true"); p.add_argument("--json", action="store_true"); p.set_defaults(f=cmd_parse)
    p = sub.add_parser("check"); common(p); p.add_argument("--graph", action="store_true"); p.set_defaults(f=cmd_check)
    p = sub.add_parser("sim"); common(p); p.add_argument("--events", required=True)
    p.add_argument("--force", action="store_true"); p.set_defaults(f=cmd_sim)
    p = sub.add_parser("gen"); common(p); p.add_argument("-o"); p.set_defaults(f=cmd_gen)
    p = sub.add_parser("ask"); p.add_argument("request"); p.add_argument("--home", default=str(DEFAULT_HOME))
    p.add_argument("--condition", choices=["a", "b"], default="a"); p.add_argument("--repair", action="store_true")
    p.add_argument("--events"); p.add_argument("--gen", action="store_true"); p.set_defaults(f=cmd_ask)
    args = ap.parse_args(argv)
    args.f(args)


if __name__ == "__main__":
    main()
