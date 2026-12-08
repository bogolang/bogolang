# The frozen statements.py: the front as it was just before the parser, that is 0.1.0 with the
# corrections of DESIGN.md 74. Kept as the judge of the new parser (DESIGN.md 76.18, 76.20).
# Only its import lines and these comment lines were changed. It is not installed.
"""Stage 1, second half: the statements Bogolang adds (DESIGN.md 3.3).

Each new statement has its header on one line, and that line is rewritten into one line
of Python that calls a helper of bogolang.flow:

    for d in xs where c parallel 4:       for d in __bogo_parallel__(((d) for d in xs if c), 4):
    wait until ok() timeout 2min          __bogo_wait__(lambda: (ok()), Duration(2, "min"))
    retry 3 every 5s:                     for __bogo_try__ in __bogo_retry__(3, Duration(5, "s")):
    only between a and b UTC:             if __bogo_window__(a, b, "UTC"):
    every 5min:                           for __bogo_tick__ in __bogo_every__(Duration(5, "min")):
    watch x every 1s for 5min             __bogo_watch__(lambda: (x), Duration(1, "s"), Duration(5, "min"), "x")
    alert when c for 3min per d as a:     if (a := __bogo_alert__(__name__, LINE, (c), Duration(3, "min"), d)) is not None:

The new words are special only in these places. A word counts as a keyword only where
plain Python could not have a name: right after the end of a value.

Known limits: the header must be on one line; `where` and `parallel` are recognised only
in a `for` header, outside brackets and strings.
"""
from __future__ import annotations

import io
import json
import keyword
import tokenize
from pathlib import Path

from bogolang.diag import Diag

_FIRST_WORDS = ("for", "wait", "retry", "only", "every", "watch", "alert", "on")
_EVENTS = {"syslog": "SyslogEvent", "trap": "Trap", "netflow": "Flow"}  # what the block of `on` is given
_SKIP = (tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER)
_OPEN, _CLOSE = "([{", ")]}"


def _tokens(line: str) -> list[tokenize.TokenInfo] | None:
    try:
        return [t for t in tokenize.generate_tokens(io.StringIO(line + "\n").readline) if t.type not in _SKIP]
    except (tokenize.TokenError, SyntaxError):
        return None  # not a complete line on its own: leave it to Python


def _ends_value(t: tokenize.TokenInfo) -> bool:
    if t.type == tokenize.NAME:
        return not keyword.iskeyword(t.string)
    return t.type in (tokenize.NUMBER, tokenize.STRING) or (t.type == tokenize.OP and t.string in _CLOSE)


def _starts_value(t: tokenize.TokenInfo) -> bool:
    if t.type == tokenize.OP:
        return t.string in _OPEN or t.string in "-+~"
    return t.type in (tokenize.NAME, tokenize.NUMBER, tokenize.STRING)


class _Line:
    """One header line, cut into tokens, with helpers to find the new words."""

    def __init__(self, text: str, toks: list[tokenize.TokenInfo]) -> None:
        self.text = text
        self.comment = "  " + toks[-1].string if toks and toks[-1].type == tokenize.COMMENT else ""
        self.code = toks[:-1] if self.comment else toks
        self.depth: list[int] = []
        d = 0
        for t in self.code:
            if t.type == tokenize.OP and t.string in _CLOSE:
                d -= 1
            self.depth.append(d)
            if t.type == tokenize.OP and t.string in _OPEN:
                d += 1

    def word(self, i: int, *names: str) -> bool:
        return i < len(self.code) and self.code[i].type == tokenize.NAME and self.code[i].string in names

    def block(self) -> bool:
        """Does the line end with the colon that opens a block?"""
        return len(self.code) > 1 and self.code[-1].string == ":" and self.depth[-1] == 0

    def find(self, name: str, start: int, stop: int | None = None, plain: bool = False) -> int | None:
        """The first place at or after start where name stands as a keyword, outside brackets."""
        for i in range(start, len(self.code) if stop is None else stop):
            if self.depth[i] == 0 and self.code[i].type == tokenize.NAME and self.code[i].string == name:
                if plain or (i > 0 and _ends_value(self.code[i - 1])
                             and i + 1 < len(self.code) and _starts_value(self.code[i + 1])):
                    return i
        return None

    def cut(self, first: int, last: int) -> str:
        """The text from token first to token last, both included."""
        return self.text[self.code[first].start[1]:self.code[last].end[1]]


def _one(line: str, lineno: int = 0) -> str | tuple[str, str] | None:
    """The Python line for a header line; None to leave it alone; (message, hint) for a mistake."""
    indent = line[:len(line) - len(line.lstrip())]
    toks = _tokens(line.strip())
    if not toks:
        return None
    ln = _Line(line.strip(), toks)
    c, last = ln.code, len(ln.code) - 1
    if not c or c[0].type != tokenize.NAME:
        return None

    if c[0].string == "for" and ln.block():
        at = ln.find("in", 2, plain=True)
        if at is None:
            return None
        where = ln.find("where", at + 2)
        parallel = ln.find("parallel", (where or at) + 2)
        if where is None and parallel is None:
            return None
        target = ln.cut(1, at - 1)
        items = ln.cut(at + 1, (where or parallel or last) - 1)
        if where is not None:
            items = f"(({target}) for {target} in {items} if {ln.cut(where + 1, (parallel or last) - 1)})"
        if parallel is not None:
            if parallel + 1 > last - 1:
                return "parallel needs a number", "Write it as: for d in devices parallel 10:"
            items = f"__bogo_parallel__({items}, {ln.cut(parallel + 1, last - 1)})"
        return f"{indent}for {target} in {items}:{ln.comment}"

    if c[0].string == "wait" and ln.word(1, "until"):
        timeout = ln.find("timeout", 3)
        if timeout is None or ln.block():
            return "wait until needs a timeout", "Write it as: wait until ready() timeout 2min"
        every = ln.find("every", timeout + 2)
        out = f"__bogo_wait__(lambda: ({ln.cut(2, timeout - 1)}), {ln.cut(timeout + 1, (every or last + 1) - 1)}"
        if every is not None:
            out += f", {ln.cut(every + 1, last)}"
        return f"{indent}{out}){ln.comment}"

    # `retry 3:` and `every 5min:` start with a name followed at once by a value, which Python never allows
    if c[0].string in ("retry", "every") and ln.block() and last >= 2 and c[1].type != tokenize.OP \
            and not (c[1].type == tokenize.NAME and keyword.iskeyword(c[1].string)):
        if c[0].string == "every":
            return f"{indent}for __bogo_tick__ in __bogo_every__({ln.cut(1, last - 1)}):{ln.comment}"
        every = ln.find("every", 2)
        args = ln.cut(1, (every or last) - 1)
        if every is not None:
            args += f", {ln.cut(every + 1, last - 1)}"
        return f"{indent}for __bogo_try__ in __bogo_retry__({args}):{ln.comment}"

    if c[0].string == "only" and ln.word(1, "between"):
        mistake = ("only between needs two times and a zone",
                   'Write it as: only between time"02:00" and time"04:00" UTC:')
        both = ln.find("and", 3, plain=True)
        if not ln.block() or both is None or last - both < 3 or c[last - 1].type not in (tokenize.NAME, tokenize.STRING):
            return mistake
        zone = c[last - 1].string if c[last - 1].type == tokenize.STRING else f'"{c[last - 1].string}"'
        return f"{indent}if __bogo_window__({ln.cut(2, both - 1)}, {ln.cut(both + 1, last - 2)}, {zone}):{ln.comment}"

    # on syslog|trap|netflow [port NUMBER] [address IP] from EXPR [matching STRING] [as NAME]:   (DESIGN.md 29.5, 62)
    # The block becomes one function, on the same lines. Its header also opens the listener, in a
    # default value, because a decorator would need a line of its own and every line keeps its number.
    # Two names in a row are never Python, so `on = True` and `on(x)` are left alone.
    # locals() is the body of the class the block stands in (DESIGN.md 53.4): the function is found there.
    if c[0].string == "on" and last >= 1 and c[1].type == tokenize.NAME and not keyword.iskeyword(c[1].string):
        mistake = ("on needs what to listen to, from whom, and a block",
                   'Write it as: on syslog from devices matching "UPDOWN" as e:')
        kind = c[1].string
        if kind not in _EVENTS:
            return f"on {kind} is not known", "Bogolang listens to: on syslog, on trap, on netflow."
        source = ln.find("from", 2, plain=True)
        if not ln.block() or source is None:
            return mistake
        addr = ln.find("address", 2, stop=source, plain=True)
        head = source if addr is None else addr  # where the port part ends
        if (head > 2 and not (ln.word(2, "port") and head > 3)) or (addr is not None and source - addr < 2):
            return mistake
        named = ln.find("as", source + 2, plain=True)
        matching = ln.find("matching", source + 2, stop=named)
        stop = matching or named or last
        if stop - 1 < source + 1 or (matching is not None and (named or last) - 1 < matching + 1):
            return mistake
        if matching is not None and kind == "netflow":
            return "on netflow takes no matching", "Test the flow with an if in the block."
        name = "__bogo_e__"
        if named is not None:
            if named + 2 != last or c[named + 1].type != tokenize.NAME or keyword.iskeyword(c[named + 1].string):
                return "as needs one plain name", "Write it as: on syslog from devices as e:"
            name = c[named + 1].string
        port = ln.cut(3, head - 1) if head > 2 else "None"
        address = ln.cut(addr + 1, source - 1) if addr is not None else "None"
        text = ln.cut(matching + 1, (named or last) - 1) if matching is not None else "None"
        fn = f"__bogo_on_{lineno}__"
        return (f'{indent}def {fn}({name}: {_EVENTS[kind]}, __bogo_r__: bool = __bogo_on_{kind}__(locals(), "{fn}", '
                f"{port}, {ln.cut(source + 1, stop - 1)}, {text}, {address})) -> None:  # type: ignore[misc]{ln.comment}")

    # watch EXPR every DURATION [for DURATION]   (DESIGN.md 29.2)
    # `watch` stays an ordinary name when no `every` follows a value: watch = 3, watch(x), watch.on
    if c[0].string == "watch" and last >= 1:
        every = ln.find("every", 2)
        if every is None:
            if c[1].type == tokenize.OP and not ln.block():
                return None
            return "watch needs every and a time", "Write it as: watch ping(host) every 1s"
        lasting = ln.find("for", every + 2, plain=True)
        if ln.block() or lasting == last:
            return "watch is one line, with no block", "Write it as: watch ping(host) every 1s for 5min"
        expr = ln.cut(1, every - 1)
        period = ln.cut(every + 1, (lasting or last + 1) - 1)
        how_long = ln.cut(lasting + 1, last) if lasting is not None else "None"
        return f"{indent}__bogo_watch__(lambda: ({expr}), {period}, {how_long}, {json.dumps(expr)}){ln.comment}"

    # alert when EXPR for DURATION [per EXPR] [as NAME]:   (DESIGN.md 29.3)
    # It becomes an `if`, so break and continue in the block act on the engineer's own loops.
    if c[0].string == "alert" and ln.word(1, "when"):
        mistake = ("alert when needs a condition, a time and a block",
                   "Write it as: alert when r.loss > 5pct for 3min per d as a:")
        lasting = ln.find("for", 3, plain=True)
        if not ln.block() or lasting is None:
            return mistake
        named = ln.find("as", lasting + 2, plain=True)
        per = ln.find("per", lasting + 2, stop=named)
        stop = per or named or last
        if stop - 1 < lasting + 1 or (per is not None and (named or last) - 1 < per + 1):
            return mistake
        call = (f"__bogo_alert__(__name__, {lineno}, ({ln.cut(2, lasting - 1)}), {ln.cut(lasting + 1, stop - 1)}, "
                f"{ln.cut(per + 1, (named or last) - 1) if per is not None else 'None'})")
        if named is None:
            return f"{indent}if {call} is not None:{ln.comment}"
        if named + 2 != last or c[named + 1].type != tokenize.NAME or keyword.iskeyword(c[named + 1].string):
            return "as needs one plain name", "Write it as: alert when r.loss > 5pct for 3min as a:"
        return f"{indent}if ({c[named + 1].string} := {call}) is not None:{ln.comment}"

    return None


def rewrite(path: Path, text: str, inside_text: set[int]) -> tuple[str, set[int], list[Diag]]:
    """Rewrite the new statements. Returns (text, rewritten line numbers, errors).

    inside_text holds the lines that lie inside a text of several lines: never touched.
    """
    lines = text.split("\n")
    changed: set[int] = set()
    errors: list[Diag] = []
    for i, line in enumerate(lines):
        stripped = line.lstrip()
        if i + 1 in inside_text or not stripped.startswith(_FIRST_WORDS):
            continue
        result = _one(line, i + 1)
        if isinstance(result, tuple):
            col = len(line) - len(stripped) + 1
            errors.append(Diag(path, i + 1, col, len(line), "error", result[0], result[1]))
        elif result is not None:
            lines[i] = result
            changed.add(i + 1)
    return "\n".join(lines), changed, errors


# ------------------------------------------------------------------ the change block
#
#     change on d revert_after 5min:        with __bogo_change__(d, 5min) as __bogo_c__:
#         apply:                                __bogo_c__.section("apply")
#             interface {port}                  __bogo_c__.line("interface ", (port))
#         rollback:                             __bogo_c__.section("rollback")
#             default interface {port}          __bogo_c__.line("default interface ", (port))
#         verify:                               __bogo_c__.section("verify")
#             "up" in show("ip int brief")      __bogo_c__.check(lambda show: ("up" in show("ip int brief")), "...")
#
# This runs BEFORE the literals are rewritten: the lines under apply and rollback are device
# text, and an address in them must stay text. What stands in {..} is Bogolang, and is left
# outside the quotes so that the literal step and the type checker see it.

_SECTIONS = ("apply", "rollback", "verify")
_WRITE_IT = ("Write it as:\n  change on d:\n      apply:\n          (device lines)\n"
             "      rollback:\n          (device lines)\n      verify:\n          (tests, one per line)")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _no_comment(body: str) -> str:
    """A test line without the comment at its end, if it has one."""
    toks = _tokens(body)
    if toks and toks[-1].type == tokenize.COMMENT:
        return body[:toks[-1].start[1]].rstrip()
    return body


def _change_header(line: str) -> str | None:
    """The Python line for `change on X [revert_after D]:`, or None when the line is something else."""
    toks = _tokens(line.strip())
    if not toks:
        return None
    ln = _Line(line.strip(), toks)
    last = len(ln.code) - 1
    if not (ln.word(0, "change") and ln.word(1, "on") and ln.block() and last >= 3):
        return None
    timer = ln.find("revert_after", 3)
    if timer is not None and timer + 1 > last - 1:
        return None
    args = ln.cut(2, (timer or last) - 1) + (f", {ln.cut(timer + 1, last - 1)}" if timer is not None else "")
    return f"{line[:_indent(line)]}with __bogo_change__({args}) as __bogo_c__:{ln.comment}"


def _parts(body: str) -> tuple[list[str], str]:
    """Cut one line of device text into Python values: quoted text and the (..) of each {..}.
    Returns (values, mistake)."""
    out: list[str] = []
    lit, k = "", 0
    while k < len(body):
        ch = body[k]
        if body.startswith(("{{", "}}"), k):
            lit, k = lit + ch, k + 2
        elif ch == "}":
            return [], "a single } stands alone in this line"
        elif ch == "{":
            # ponytail: brackets are counted and quotes skipped; a text of three quotes inside {..} is not handled
            depth, j, quote = 1, k + 1, ""
            while j < len(body) and depth:
                c = body[j]
                if quote:
                    if c == "\\":
                        j += 1
                    elif c == quote:
                        quote = ""
                elif c in "\"'":
                    quote = c
                elif c in "{[(":
                    depth += 1
                elif c in "}])":
                    depth -= 1
                j += 1
            expr = body[k + 1:j - 1].strip()
            if depth or not expr:
                return [], "a { in this line is not closed" if depth else "there is nothing between { and }"
            if lit:
                out.append(json.dumps(lit, ensure_ascii=False))
            out.append(f"({expr})")
            lit, k = "", j
        else:
            lit, k = lit + ch, k + 1
    if lit or not out:
        out.append(json.dumps(lit, ensure_ascii=False))
    return out, ""


def rewrite_changes(path: Path, text: str) -> tuple[str, set[int], list[Diag]]:
    """Rewrite every change block. Returns (text, rewritten line numbers, errors and warnings)."""
    lines = text.split("\n")
    changed: set[int] = set()
    diags: list[Diag] = []

    def say(n: int, message: str, hint: str = "", level: str = "error") -> None:
        raw = lines_in[n]
        diags.append(Diag(path, n + 1, _indent(raw) + 1, max(len(raw.rstrip()), _indent(raw) + 1), level, message, hint))

    lines_in = list(lines)
    i = 0
    while i < len(lines):
        head = _change_header(lines_in[i])
        end = i + 1
        while end < len(lines) and (not lines_in[end].strip() or _indent(lines_in[end]) > _indent(lines_in[i])):
            end += 1
        inner = [n for n in range(i + 1, end) if lines_in[n].strip()]
        # ponytail: a text of several lines that happens to hold these very lines would be rewritten too
        if head is None or not inner or lines_in[inner[0]].strip().rstrip(":").strip() not in _SECTIONS:
            i += 1
            continue
        lines[i] = head
        changed.add(i + 1)
        level = _indent(lines_in[inner[0]])
        pad = lines_in[inner[0]][:level]
        section, first, seen, count = "", -1, [], dict.fromkeys(_SECTIONS, 0)
        for n in inner:
            raw = lines_in[n]
            changed.add(n + 1)
            if _indent(raw) <= level:
                word = raw.strip()
                section, first = (word[:-1].strip() if word.endswith(":") else ""), -1
                if section not in _SECTIONS:
                    say(n, "a change block holds only apply:, rollback: and verify:", _WRITE_IT)
                    section, lines[n] = "", f"{pad}pass"
                    continue
                if section in seen:
                    say(n, f"{section}: is written twice in this change block")
                seen.append(section)
                lines[n] = f'{pad}__bogo_c__.section("{section}")'
                continue
            if not section:
                lines[n] = ""
                continue
            first = _indent(raw) if first < 0 else first
            if _indent(raw) < first:
                say(n, "this line starts to the left of the first line of its section")
                lines[n] = ""
                continue
            body = raw[first:].rstrip()
            if section == "verify":
                if body.startswith("#"):
                    lines[n] = pad + body
                    continue
                body = _no_comment(body)
                lines[n] = f"{pad}__bogo_c__.check(lambda show: ({body}), {json.dumps(body, ensure_ascii=False)})"
            else:
                parts, mistake = _parts(body)
                if mistake:
                    say(n, mistake, "{name} puts a value in the line. Write {{ and }} for real braces.")
                    parts = ['""']
                lines[n] = f"{pad}__bogo_c__.line({', '.join(parts)})"
            count[section] += 1
        if not count["rollback"]:
            say(i, "this change has no rollback", "A change is refused unless it says how to undo it.\n" + _WRITE_IT)
        elif not count["apply"]:
            say(i, "this change has no apply lines", _WRITE_IT)
        elif seen[:2] != ["apply", "rollback"] or seen[2:] not in ([], ["verify"]):
            if not any(d.line > i + 1 and d.level == "error" for d in diags):
                say(i, "the sections of a change come in this order: apply, rollback, verify", _WRITE_IT)
        elif not count["verify"]:
            say(i, "this change has no verify", "Without a test, a change that went wrong is not noticed "
                "and not rolled back.", "warning")
        i = end
    return "\n".join(lines), changed, diags


# ------------------------------------------------------------------ the rule block (DESIGN.md 21.2)
#
#     rule "no telnet" for d where d.role == "x":     for d, config, show in __bogo_rule__("no telnet", lambda d: (d.role == "x")):
#         config.has("service password-encryption")       __bogo_expect__((config.has("service password-encryption")), "...")
#
# Like the change block, this runs before the literals are rewritten, so that the text kept
# for the report is the line as the engineer wrote it.

def _rule_header(line: str) -> str | None:
    toks = _tokens(line.strip())
    if not toks:
        return None
    ln = _Line(line.strip(), toks)
    c, last = ln.code, len(ln.code) - 1
    if not (ln.word(0, "rule") and last >= 4 and c[1].type == tokenize.STRING and ln.word(2, "for")
            and c[3].type == tokenize.NAME and not keyword.iskeyword(c[3].string) and ln.block()):
        return None
    name = c[3].string
    if last == 4:
        where = ""
    elif ln.word(4, "where") and last >= 6:
        where = f", lambda {name}: ({ln.cut(5, last - 1)})"
    else:
        return None
    return f"{line[:_indent(line)]}for {name}, config, show in __bogo_rule__({c[1].string}{where}):{ln.comment}"


def rewrite_rules(path: Path, text: str) -> tuple[str, set[int], list[Diag]]:
    """Rewrite every rule block. Returns (text, rewritten line numbers, errors)."""
    lines = text.split("\n")
    changed: set[int] = set()
    diags: list[Diag] = []
    i = 0
    while i < len(lines):
        head = _rule_header(lines[i]) if lines[i].lstrip().startswith("rule") else None
        if head is None:
            i += 1
            continue
        end = i + 1
        while end < len(lines) and (not lines[end].strip() or _indent(lines[end]) > _indent(lines[i])):
            end += 1
        inner = [n for n in range(i + 1, end) if lines[n].strip()]
        tests = 0
        for n in inner:
            raw = lines[n]
            level = _indent(lines[inner[0]])
            body = raw.strip()
            if body.startswith("#"):
                continue
            changed.add(n + 1)
            if _indent(raw) != level or body.endswith(":"):
                diags.append(Diag(path, n + 1, _indent(raw) + 1, len(raw.rstrip()), "error",
                                  "each line of a rule is one test, written on one line",
                                  "A rule holds no blocks. Write each test as one line that is true or false."))
                lines[n] = f"{raw[:level]}pass"
                continue
            body = _no_comment(body)
            lines[n] = f"{raw[:level]}__bogo_expect__(({body}), {json.dumps(body, ensure_ascii=False)})"
            tests += 1
        if not tests:
            raw = lines[i]
            diags.append(Diag(path, i + 1, _indent(raw) + 1, len(raw.rstrip()), "error", "this rule has no test",
                              'Write it as:\n  rule "name" for d:\n      config.has("service password-encryption")'))
            if not inner:
                i += 1
                continue
        lines[i] = head
        changed.add(i + 1)
        i = end
    return "\n".join(lines), changed, diags
