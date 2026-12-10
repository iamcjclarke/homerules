"""Benchmark harness (Dec 2–8): runs every prompt under Conditions (a), (b), (c-a), (c-b).

  python eval.py                      # all 36 prompts x 4 conditions -> out/eval_rows.csv + out/eval_summary.md
  python eval.py --limit 3            # quick smoke run
Responses are cached in out/cache, so re-running costs zero tokens.
"""
import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

from homerules.diagnostics import errors
from homerules.llm import Gemini, run
from homerules.parser import parse_file

ROOT = Path(__file__).resolve().parent
CONDS = [("a", False), ("b", False), ("a", True), ("b", True)]
NAME = {("a", False): "(a) DSL text", ("b", False): "(b) JSON schema",
        ("a", True): "(c) DSL + repair", ("b", True): "(c) JSON + repair"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int)
    args = ap.parse_args()
    home = parse_file(ROOT / "examples" / "home.hr")
    prompts = [json.loads(l) for l in open(ROOT / "benchmark" / "prompts.jsonl")][: args.limit]
    llm = Gemini()
    rows = []
    for p in prompts:
        for cond, rep in CONDS:
            r = run(p["prompt"], home, condition=cond, repair=rep, llm=llm)
            first = r.attempts[0]
            first_codes = sorted({d.error_code for d in errors(first.diagnostics)})
            rows.append({
                "id": p["id"], "label": p["label"], "condition": NAME[(cond, rep)],
                "syntax_ok": not any(d.phase in ("syntax", "schema") for d in first.diagnostics),
                "first_pass_ok": first.ok,
                "first_errors": " ".join(first_codes),
                "expected_hit": bool(set(p["expect"]) & set(first_codes)) if p["expect"] else "",
                "final_ok": r.ok, "attempts": len(r.attempts),
                "tokens": r.tokens,
            })
            print(f"{p['id']} {NAME[(cond, rep)]:<18} first={'ok' if first.ok else first_codes} final={'ok' if r.ok else 'rejected'} tries={len(r.attempts)}")
    out = ROOT / "out"
    out.mkdir(exist_ok=True)
    with open(out / "eval_rows.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)

    agg = defaultdict(list)
    for r in rows:
        agg[(r["condition"], r["label"])].append(r)
    lines = ["| condition | set | n | syntax pass | 1st-pass verified | caught by checker (1st) | final verified | avg attempts | avg tokens |",
             "|---|---|---|---|---|---|---|---|---|"]
    pct = lambda xs: f"{100 * sum(xs) / len(xs):.0f}%"
    for (c, lab), rs in sorted(agg.items()):
        lines.append(f"| {c} | {lab} | {len(rs)} | {pct([r['syntax_ok'] for r in rs])} | {pct([r['first_pass_ok'] for r in rs])} | "
                     f"{pct([not r['first_pass_ok'] for r in rs])} | {pct([r['final_ok'] for r in rs])} | "
                     f"{sum(r['attempts'] for r in rs) / len(rs):.2f} | {sum(r['tokens'] for r in rs) / len(rs):.0f} |")
    (out / "eval_summary.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
