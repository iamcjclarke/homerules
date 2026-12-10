"""Lark parser: HomeRules source text -> Canonical AST (Program)."""
from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Tuple

from lark import Lark, Token, Transformer, Tree, v_args
from lark.exceptions import UnexpectedCharacters, UnexpectedEOF, UnexpectedInput, UnexpectedToken

from . import ast as A
from .diagnostics import CompileError, Diagnostic

GRAMMAR = (Path(__file__).parent / "grammar.lark").read_text()

_parser = Lark(GRAMMAR, parser="lalr", lexer="contextual", propagate_positions=True, maybe_placeholders=False)

_TOKEN_NAMES = {
    "SEMICOLON": "';'", "COLON": "':'", "COMMA": "','", "DOT": "'.'", "EQUAL": "'='",
    "LPAR": "'('", "RPAR": "')'", "NAME": "identifier", "NUMBER": "number", "UNIT": "unit (%, F, C)",
    "TIME": "time HH:MM", "CMP": "comparison (==, !=, <, <=, >, >=)",
}


def _pretty_expected(expected) -> str:
    names = []
    for e in sorted(expected):
        if e.startswith("__ANON") or e.startswith("_"):
            continue
        names.append(_TOKEN_NAMES.get(e, f"'{e.lower()}'" if e.isupper() else e))
    return ", ".join(names[:8]) or "?"


@v_args(inline=True)
class _ToAST(Transformer):
    # values / refs
    def ref(self, room, dev):
        return A.Ref(room=str(room), device=str(dev))

    def quantity(self, num, unit=None):
        u = None
        if unit is not None:
            u = str(unit).replace("°", "")
        return A.Quantity(value=float(num), unit=u)

    def state(self, name):
        return A.StateVal(name=str(name))

    # conditions
    def compare(self, ref, op, value):
        return A.Compare(ref=ref, op=str(op), value=value)

    def motion_in(self, room):
        return A.Compare(ref=A.Ref(room=str(room), device="motion"), op="==", value=A.StateVal(name="detected"))

    def time_between(self, start, end):
        return A.TimeBetween(start=str(start), end=str(end))

    def and_(self, *args):
        return A.And(args=list(args))

    def or_(self, *args):
        return A.Or(args=list(args))

    def not_(self, arg):
        return A.Not(arg=arg)

    def action(self, ref, value):
        return A.Action(ref=ref, value=value)


class _Top(Transformer):
    """Top-level items need line numbers, so they are handled with meta."""

    @v_args(meta=True)
    def device_decl(self, meta, children):
        ref, typ = children
        return A.DeviceDecl(ref=ref, type=str(typ), line=meta.line)

    @v_args(meta=True)
    def rule(self, meta, children):
        name, cond, *actions = children
        return A.Rule(name=str(name), when=cond, actions=actions, line=meta.line)

    @v_args(meta=True)
    def invariant(self, meta, children):
        name, cond = children
        return A.Invariant(name=str(name), never=cond, line=meta.line)

    def start(self, items):
        p = A.Program()
        for it in items:
            if isinstance(it, A.DeviceDecl):
                p.devices.append(it)
            elif isinstance(it, A.Rule):
                p.rules.append(it)
            elif isinstance(it, A.Invariant):
                p.invariants.append(it)
        return p


def parse_tree(src: str) -> Tree:
    """Concrete parse tree (for the live demo / Graphviz)."""
    return _parser.parse(src)


def _syntax_diag(e: UnexpectedInput, src: str) -> Diagnostic:
    ctx = e.get_context(src, span=30).rstrip()
    if isinstance(e, UnexpectedCharacters):
        msg = f"unexpected character {src[e.pos_in_stream]!r}"
        expected = _pretty_expected(e.allowed or [])
    elif isinstance(e, UnexpectedEOF):
        msg = "unexpected end of input"
        expected = _pretty_expected(e.expected or [])
    elif isinstance(e, UnexpectedToken):
        msg = "unexpected end of input" if e.token.type == "$END" else f"unexpected token {str(e.token)!r}"
        expected = _pretty_expected(e.expected or [])
    else:  # pragma: no cover
        msg, expected = str(e), "?"
    return Diagnostic(
        phase="syntax",
        error_code="S001",
        message=f"{msg}; expected one of: {expected}",
        hint=f"near:\n{ctx}\nRules look like: rule NAME: when <cond> then set room.device = <value>;",
        line=getattr(e, "line", None) if getattr(e, "line", -1) != -1 else None,
        column=getattr(e, "column", None) if getattr(e, "column", -1) != -1 else None,
    )


def parse(src: str) -> A.Program:
    """Parse source text; raises CompileError with a structured S001 diagnostic on failure."""
    try:
        tree = _parser.parse(src)
    except UnexpectedInput as e:
        raise CompileError([_syntax_diag(e, src)]) from None
    tree = _ToAST().transform(tree)
    return _Top().transform(tree)


def parse_file(path: str | Path) -> A.Program:
    return parse(Path(path).read_text())
