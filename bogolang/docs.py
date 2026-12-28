"""The reference of the built-in names, made from the code itself (DESIGN.md 60.3).

`entry(name)` is what `bogo doc NAME` prints. `reference()` is the page docs/reference.md, written
by tools/make_reference.py; a test fails when that page is older than the code.
"""
from __future__ import annotations

import inspect
import sys
from typing import Any

from . import prelude

__all__ = ["names", "entry", "members", "reference", "words"]

# The statements of section 8 of the reference, for the hover of the editor (DESIGN.md 89.6): the
# form in one line, one or two sentences, and the number of the heading. A test checks each number
# against the headings of docs/language-reference.md.
_WORDS: dict[str, tuple[str, str, str]] = {
    "for": ("for TARGET in ITEMS [where CONDITION] [parallel NUMBER]:",
            "where runs the block only for the items for which CONDITION is true. "
            "parallel runs the block for up to NUMBER items at the same time.", "8.1"),
    "wait": ("wait until CONDITION timeout DURATION [every DURATION]",
             "CONDITION is tested again and again, every 5 seconds or every the time after every, until it is "
             "true. When the timeout passes first, BogoTimeout is raised.", "8.2"),
    "retry": ("retry NUMBER [every DURATION]:",
              "The block runs again when it raises an error, up to NUMBER runs in all, with the pause of every "
              "between two runs. After the last run the last error is raised.", "8.3"),
    "every": ("every DURATION:",
              "The block runs again each time DURATION has passed since the start of the run before, until the "
              "program is stopped or the block uses break.", "8.4"),
    "only": ("only between TIME and TIME ZONE:",
             "The block runs when the time of day in that zone is inside the window. Outside it BogoWindowError "
             "is raised.", "8.5"),
    "watch": ("watch EXPRESSION every DURATION [for DURATION]",
              "The value of EXPRESSION is worked out again each period and shown, until the program is stopped or "
              "the time after for is over.", "8.6"),
    "alert": ("alert when CONDITION for DURATION [per KEY] [as NAME]:",
              "The block runs once when CONDITION has been true for DURATION, and once when it is false again. "
              "NAME is an Alert, which says which of the two it is.", "8.7"),
    "change": ("change on DEVICE [revert_after DURATION] [as NAME]:",
               "The apply lines are sent, then each test of verify is made. If a line is refused or a test is "
               "false, the rollback lines are sent and an error is raised; NAME is the result, a Change.", "8.8"),
    "rule": ('rule "NAME" for DEVICE_NAME [where CONDITION]:',
             "Each line of the block is one test that is true or false. audit(...) runs the rules and gives "
             "what failed.", "8.9"),
    "on": ("on KIND [port NUMBER] [address IP] from SENDERS [matching TEXT] [as NAME]:",
           "The block runs for each syslog, trap or netflow event (NetFlow, IPFIX or sFlow) received from one of "
           "SENDERS. It stands in the body of a class only; on syslog tcp port NUMBER hears syslog over TCP.", "8.10"),
}


def names() -> list[str]:
    """The names every program gets, without the helpers the new statements use."""
    return sorted((n for n in prelude.__all__ if not n.startswith("__")), key=str.lower)


def words() -> dict[str, tuple[str, str, str]]:
    """The statements of section 8 by their kind (for, wait, retry, every, only, watch, alert,
    change, rule, on): the form in one line, one or two sentences, and the number of the section
    of the reference."""
    return dict(_WORDS)


def members(name: str) -> list[tuple[str, str, str]]:
    """The public members of a built-in type: how each is written, its text, and "field" or
    "method". KeyError when the name is not a built-in type."""
    obj = getattr(prelude, name) if name in names() else None
    if not inspect.isclass(obj):
        raise KeyError(name)
    return _members(obj)


def _type(a: Any) -> str:
    """A type as it is written: int, not <class 'int'> and not ForwardRef('int')."""
    return a if isinstance(a, str) else str(getattr(a, "__forward_arg__", getattr(a, "__name__", a)))


def _signature(obj: Any) -> str:
    """As the engineer writes it: types without quotes, a default as its literal (2s, not Duration(2.0, "s"))."""
    try:
        sig = inspect.signature(obj)
    except (TypeError, ValueError):
        return "(...)"
    parts: list[str] = []
    star = False
    for p in sig.parameters.values():
        if p.kind is p.KEYWORD_ONLY and not star:
            parts.append("*")
            star = True
        star = star or p.kind is p.VAR_POSITIONAL
        text = ("*" if p.kind is p.VAR_POSITIONAL else "**" if p.kind is p.VAR_KEYWORD else "") + p.name
        if p.annotation is not p.empty:
            text += f": {_type(p.annotation)}"
        if p.default is not p.empty:
            own = type(p.default).__module__.startswith("bogolang")
            text += f" = {p.default if own else repr(p.default)}"
        parts.append(text)
    back = sig.return_annotation
    result = "" if back is sig.empty or inspect.isclass(obj) else f" -> {_type(back)}"
    return f"({', '.join(parts)}){result}"


def _text(obj: Any) -> str:
    return inspect.cleandoc(obj.__doc__) if getattr(obj, "__doc__", None) else ""


def _members(cls: type) -> list[tuple[str, str, str]]:
    """(how it is written, its text, "field" or "method") for each public member the class itself gives."""
    out: list[tuple[str, str, str]] = []
    own = [c for c in reversed(cls.__mro__[:-1]) if c.__module__.startswith("bogolang")]
    # the plain fields first, in the order the class gives them (DESIGN.md 74.5)
    for c in own:
        slots = vars(c).get("__slots__", ())
        for name in (slots,) if isinstance(slots, str) else slots:
            if not name.startswith("_") and not isinstance(inspect.getattr_static(cls, name), property):
                out.append((name, "", "field"))
    for name in sorted({n for c in own for n in vars(c)}):
        if name.startswith("_"):
            continue
        raw = inspect.getattr_static(cls, name)
        if isinstance(raw, property):
            out.append((name, _text(raw), "field"))
        elif isinstance(raw, (staticmethod, classmethod)) or inspect.isfunction(raw):
            fn = raw.__func__ if isinstance(raw, (staticmethod, classmethod)) else raw
            sig = _signature(fn)
            if not isinstance(raw, staticmethod):  # the object itself is not written by the engineer
                first, _, rest = sig[1:].partition(", ")
                sig = "(" + (rest if rest else (first[first.index(")"):] if ")" in first else ")"))
            out.append((name + sig, _text(fn), "method"))
    return out


def entry(name: str) -> str:
    """The signature and the text of one built-in name, as plain text. KeyError when there is none."""
    if name not in names():
        raise KeyError(name)
    obj = getattr(prelude, name)
    if inspect.isclass(obj):
        lines = [f"class {name}{_signature(obj)}", ""]
        if _text(obj):
            lines += [_text(obj), ""]
        for how, text, _ in _members(obj):
            lines.append(f"  .{how}")
            lines += [f"      {line}" for line in text.splitlines()]
        return "\n".join(lines).rstrip() + "\n"
    return f"{name}{_signature(obj)}\n\n{_text(obj) or 'No text is written for this name yet.'}\n"


def reference() -> str:
    """The whole reference as one Markdown page, grouped by the module that holds each name."""
    groups: dict[str, list[str]] = {}
    for n in names():
        groups.setdefault(getattr(getattr(prelude, n), "__module__", "bogolang").removeprefix("bogolang."), []).append(n)
    out = ["# Reference", "",
           "Every name a Bogolang program can use with no import. This page is made from the code by",
           "`tools/make_reference.py`: do not edit it by hand. `bogo doc NAME` prints one entry in the terminal.", ""]
    for module in sorted(groups):
        # the first paragraph, on one line: a first line alone can stop in the middle of a sentence
        first = " ".join((_text(sys.modules.get(f"bogolang.{module}")) or module).split("\n\n")[0].split())
        out += [f"## {module}", "", first, ""]
        for n in groups[module]:
            out += [f"### {n}", "", "```", entry(n).rstrip(), "```", ""]
    return "\n".join(out)
