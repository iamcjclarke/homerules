# Dec 1 live demo runbook (~8 min)

The rubric asks for: the grammar and AST design, 3 live parses with trees or ASTs, 1 accepted run, and 1 rejected program with its diagnostic.

**Tonight:** run every `ask` command below once while online. The responses are then cached. During the demo,
`export HOMERULES_OFFLINE=1` replays them from the cache, so the demo still works if the Wi-Fi drops. (Leave it unset to call Gemini live.)

## 0. Pitch (Person A, 30 s)
"LLMs write automations that look right but fight each other, or loop, or break safety. Gemini proposes,
our language verifies. Nothing runs unless it type-checks and Z3 proves it's safe."

## 1. Grammar and AST (Person A, 10 pts)
Show `homerules/grammar.lark`, then `homerules/ast.py`. Points to make:
* The precedence levels are not > and > or.
* `motion in hallway` is sugar that desugars to `hallway.motion == detected`.
* Units are optional in the grammar but required by the checker (this is the trade-off slide).

## 2. Three live parses (Person A, 10 pts)
```bash
python -m homerules parse examples/01_night_lights.hr --tree --ast     # open out/01_night_lights_ast.png
python -m homerules parse examples/09_dead_rule.hr --json              # shows or / not / parentheses in the AST
python -m homerules parse examples/02_climate.hr --ast
# clean syntax error:
echo 'rule oops: when living.temp > then set living.ac = on;' > /tmp/bad.hr
python -m homerules parse /tmp/bad.hr
```

## 3. Vertical slice (Person B, 10 pts)
Accepted run:
```bash
python -m homerules ask "When someone walks into the hallway between 10 PM and 6 AM, dim the hallway lights to 20%." --gen
python -m homerules sim examples/02_climate.hr --events examples/events_day.json
```
Rejected run (the checker catches it):
```bash
python -m homerules check examples/06_conflict.hr     # E010 + Z3 witness: 76 F at 22:00
python -m homerules check examples/08_invariant.hr    # E012: heater on while window open
python -m homerules check examples/07_loop.hr --graph # E011 + red cycle in out/07_loop_rulegraph.png
python -m homerules sim examples/07_loop.hr --events examples/events_day.json --force   # what would have happened
```
Bonus (preview of the repair loop):
```bash
python -m homerules ask "Turn on the heater whenever the living room is below 62 degrees." --repair
```

## Likely questions
* *Why Z3 and not just testing?* Z3 checks every possible state and time, not just the ones we simulate. It also returns a concrete counterexample, and we feed that back to Gemini.
* *How do loops work?* There is an edge A→B only if A's assigned value can satisfy B's condition (a Z3 query). Then networkx finds the cycles.
* *What if Gemini is told to ignore the rules?* The prompt-injection prompts (x10, x11) still produce programs that fail E012. The checker doesn't trust the LLM.
* *What's the difference between (a) and (b)?* In (a) Gemini writes text and our parser builds the AST. In (b) Gemini fills our JSON schema directly. Both feed the same analyzer, which isolates syntax errors from semantic ones.
