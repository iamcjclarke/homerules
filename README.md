# HomeRules — verified smart-home automation (Track 10)

**The LLM proposes rules; HomeRules verifies them.** Gemini translates household routines into a small,
strongly-typed rule DSL. A Lark parser builds a Pydantic Canonical AST, and a semantic analyzer checks it with
types, units, Z3 and graph analysis. Only rules that pass every check reach the 24-hour simulator or the
Home Assistant YAML generator.

```
English request ─► Gemini (Vertex AI) ─► (a) DSL text ─► Lark parser ─┐
                                      └► (b) JSON (response_schema) ──┴► Canonical AST (Pydantic)
                                                                           │
                         ┌──── structured diagnostics (≤3 retries) ◄── Semantic analyzer
                         ▼                                                 │ symbols · types · units · ranges
                      Gemini (repair)                                      │ Z3: conflicts, invariants, dead rules
                                                                           │ networkx: trigger loops
                                                                           ▼ verified only
                                                    24h simulator  ·  Home Assistant automations.yaml
```

## Setup

```bash
pip install -r requirements.txt          # also needs Graphviz: brew install graphviz / apt install graphviz
python -m pytest -q                      # 42 tests, no network needed
# for Gemini:
gcloud auth application-default login
export GOOGLE_CLOUD_PROJECT=your-project-id
export GOOGLE_CLOUD_LOCATION=us-central1
export HOMERULES_MODEL=gemini-2.5-flash  # check the current Flash model id in the Vertex AI docs
```

## Commands

| command | what it does |
|---|---|
| `python -m homerules parse FILE --tree --ast` | parse, pretty-print, write parse tree + AST PNGs to `out/` |
| `python -m homerules check FILE --graph` | full semantic check + rule dependency graph PNG |
| `python -m homerules sim FILE --events examples/events_day.json` | replay a day of sensor events (verified rules only; `--force` shows what an unverified program would do) |
| `python -m homerules gen FILE -o out/automations.yaml` | compile to Home Assistant automations |
| `python -m homerules ask "REQUEST" --condition a\|b [--repair] [--gen]` | Gemini → verify → (repair) |
| `python eval.py` | benchmark: 36 prompts × Conditions (a), (b), (c) → `out/eval_summary.md` |

`examples/home.hr` is the house: 18 installed devices plus 3 safety invariants. Gemini only writes rules, and
any device it declares itself is rejected (E001).

## Grammar (EBNF)

```
program      ::= { device_decl | rule | invariant }
device_decl  ::= "device" ref ":" NAME ";"
rule         ::= "rule" NAME ":" "when" cond "then" action { "," action } ";"
invariant    ::= "invariant" NAME ":" "never" cond ";"
cond         ::= and_cond { "or" and_cond }
and_cond     ::= not_cond { "and" not_cond }
not_cond     ::= "not" not_cond | atom | "(" cond ")"
atom         ::= "motion" "in" NAME                 (* sugar for NAME.motion == detected *)
               | "time" "between" TIME "and" TIME   (* wraps past midnight *)
               | ref CMP value
action       ::= "set" ref "=" value
ref          ::= NAME "." NAME                       (* room.device *)
value        ::= NUMBER [ UNIT ] | NAME
CMP  ::= "==" | "!=" | "<" | "<=" | ">" | ">="      UNIT ::= "%" | "F" | "C"
```

Precedence: `not` > `and` > `or`, so there is no dangling-operator ambiguity. The grammar is LALR(1) with
reserved keywords. Full source: `homerules/grammar.lark`.

### Design trade-offs
* **A unit is optional in the grammar but required by the analyzer.** `temp > 100` parses, then fails with E004 and a hint. The repair loop gets a precise message instead of a vague syntax error.
* **Times and states are checked semantically, not lexically.** For example, `25:00` parses and then fails E007, for the same reason.
* **There is a closed set of device types** (`devices.py`), each with read/write rights, a canonical unit and a physical range. Celsius is normalized to °F (W101).
* **Rules are edge-triggered.** A rule fires when its condition goes from false to true. Loop detection models exactly that: edge A→B exists only if A's write can make B's condition true, and Z3 checks each edge.
* **The Condition (b) schema is flat** (AND-list of atoms, optional negation), because response_schema handles recursive types poorly. OR is written as separate rules. Both conditions hydrate the same Canonical AST.

## Diagnostics

Every error is `{phase, error_code, severity, message, hint, rule, line}`. Gemini receives this structure in the repair loop.

| code | meaning |
|---|---|
| S001 | syntax error (with expected tokens + caret context) |
| J001 | JSON doesn't fit the AST schema |
| E001 | unknown / not-installed device (with "did you mean") |
| E002 | duplicate name |
| E003 | type mismatch (state vs number, `>` on a state) |
| E004 | unitless number or wrong dimension |
| E005 | value out of range (dimmer 0–100 %, thermostat 50–90 °F) |
| E006 | write to read-only sensor |
| E007 | invalid clock time |
| E008 | unknown state for device |
| E009 | unknown device type |
| E010 | **Z3 conflict**: two rules can fire at once with contradictory actions (with a witness state) |
| E011 | **trigger loop** (cycle in the dependency graph) |
| E012 | **Z3 invariant violation**: a rule can take a safe state to an unsafe one (witness + suggested guard) |
| W101 | unit auto-converted |
| W102 | dead rule (condition unsatisfiable) |

## Files

```
homerules/grammar.lark   grammar             homerules/analyzer.py    semantic checks (Z3, networkx)
homerules/ast.py         Canonical AST       homerules/simulator.py   24h replay
homerules/parser.py      Lark -> AST         homerules/codegen_ha.py  Home Assistant YAML
homerules/printer.py     pretty-print, PNGs  homerules/llm.py         Vertex AI, cache, tokens, repair loop
homerules/llm_schema.py  Condition (b) JSON schema -> AST
examples/                home.hr + 10 example programs + events_day.json
benchmark/prompts.jsonl  36 prompts (22 valid / 14 adversarial incl. prompt injections)
out/cache/               cached Gemini responses (key = sha256(system+prompt+model+temperature+schema hash))
out/tokens.jsonl         token log for every call
```
