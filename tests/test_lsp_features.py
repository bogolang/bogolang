"""Hover, completion and go to the definition in bogo lsp (DESIGN.md 89.5 to 89.8, the contract of
0.2.0 part 3). One shared server checks two files; every answer comes from memory. The rows that
need no check are also tried in this process, on the functions of the server, with no server.
The server is ended in a finally and killed with its children if it stays (test_lsp.Client)."""
from __future__ import annotations

import json
import os
import re
import sysconfig
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import url2pathname

import pytest

from bogolang import docs, lsp
from test_lsp import Client, open_text, uri_of

HELPER = '''edition 2027


class Link:
    name: str = "wan"

    def label(self, prefix: str) -> str:
        return prefix + self.name
'''

MAIN = '''edition 2027
import json
from helper import Link


class Main:
    @staticmethod
    def main(args: list[str]) -> None:
        count: int = 3
        link: Link = Link()
        print("😀", count, link.label("x"))  # a comment
        r: PingResult = ping(192.0.2.1, count=count)
        retry count:
            print(r.loss)
        wait until r.ok timeout 5s
        every: int = 2
        text: str = json.dumps(every)
        print(text)
'''

BROKEN = '''edition 2027
loose: int = 1


class Broken:
    @staticmethod
    def main(args: list[str]) -> None:
        ping(192.0.2.1)
        every 5s:
            print(loose)
'''
SIZED = '''edition 2027


class Sized:
    size: Rate = 10Mbps

    def grow(self, other: Sized) -> Rate:
        return other.size

    @staticmethod
    def main(args: list[str]) -> None:
        print(Sized().grow(Sized()))
'''
SEEN: list[Any] = []  # every answer, to look for a helper name in them


def at(text: str, line: int, needle: str, nth: int = 1, shift: int = 0) -> dict[str, int]:
    """The protocol's place of the nth needle on a line (zero-based), in UTF-16 units."""
    s = text.split("\n")[line]
    col = -1
    for _ in range(nth):
        col = s.index(needle, col + 1)
    col += shift
    return {"line": line, "character": len(s[:col].encode("utf-16-le")) // 2}


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Client, Path]]:
    folder = tmp_path_factory.mktemp("feat")
    (folder / "helper.bogo").write_text(HELPER, encoding="utf-8", newline="\n")
    c = Client(folder, "-X", "importtime")
    try:
        got = c.request("initialize", {"processId": None, "rootUri": None, "initializationOptions": {"checkDelay": 50},
                                       "capabilities": {"textDocument": {"hover": {"contentFormat": ["markdown"]}}}})
        assert got["result"]["capabilities"] == {
            "positionEncoding": "utf-16", "textDocumentSync": {"openClose": True, "change": 1, "save": True},
            "hoverProvider": True, "completionProvider": {"triggerCharacters": ["."]}, "definitionProvider": True}
        c.notify("initialized")
        for name, text in (("main.bogo", MAIN), ("broken.bogo", BROKEN), ("sized.bogo", SIZED)):
            n = len(c.notes)
            open_text(c, folder / name, text)
            c.diags(uri_of(folder / name), n)
        yield c, folder
    finally:
        c.close()


def ask(c: Client, method: str, path: Path, pos: dict[str, int]) -> Any:
    got = c.request(f"textDocument/{method}", {"textDocument": {"uri": uri_of(path)}, "position": pos})
    assert "error" not in got, got
    SEEN.append(got["result"])
    return got["result"]


def shown(c: Client, path: Path, pos: dict[str, int]) -> str | None:
    got = ask(c, "hover", path, pos)
    if got is None:
        return None
    assert got["contents"]["kind"] == "markdown"
    return str(got["contents"]["value"])


def code(text: str) -> str:
    return f"```bogo\n{text}\n```"


# ---------------------------------------------------------------- hover


def test_hover_rows_1_to_4(server: tuple[Client, Path]) -> None:
    c, folder = server
    main = folder / "main.bogo"
    # row 1: a statement word at its place, from docs.words()
    form, said, _ = docs.words()["retry"]
    assert shown(c, main, at(MAIN, 12, "retry")) == f"{code(form)}\n\n{said}\n\nReference: section 8.3"
    for word in ("until", "timeout", "wait"):
        assert (shown(c, main, at(MAIN, 14, word)) or "").endswith("Reference: section 8.2"), word
    # row 2: a literal
    got = shown(c, main, at(MAIN, 11, "192.0.2.1", shift=3)) or ""
    assert got.startswith("`192.0.2.1` is an IP\n\n") and "\n\n" not in got[22:]
    assert (shown(c, main, at(MAIN, 14, "5s")) or "").startswith("`5s` is a Duration\n\n")
    # row 3: a built-in name, its signature and its first paragraph
    sig, first = docs.entry("ping").rstrip().split("\n\n")[:2]
    assert shown(c, main, at(MAIN, 11, "ping")) == f"{code(sig)}\n\n{first}"
    # row 4: names known to the check; `every` used as a plain name is a name
    assert shown(c, main, at(MAIN, 10, "count")) == code("count: int")  # after a sign outside the BMP
    assert shown(c, main, at(MAIN, 10, "label")) == code("def label(prefix: str) -> str")
    assert shown(c, main, at(MAIN, 9, "Link", 2)) == code("class Link")
    assert shown(c, main, at(MAIN, 13, "loss")) == code("loss: Percent")
    assert shown(c, main, at(MAIN, 15, "every")) == code("every: int")
    assert shown(c, main, at(MAIN, 17, "text")) == code("text: str")
    # the range is the word under the mouse
    got = ask(c, "hover", main, at(MAIN, 10, "count", shift=2))
    assert got["range"] == {"start": at(MAIN, 10, "count"), "end": at(MAIN, 10, "count", shift=5)}


def test_hover_gives_nothing_for_the_rest(server: tuple[Client, Path]) -> None:
    c, folder = server
    main = folder / "main.bogo"
    for pos in (at(MAIN, 10, "comment"), at(MAIN, 10, '"x"'), at(MAIN, 12, ":"), at(MAIN, 8, "  ", shift=1),
                at(MAIN, 5, "class"), {"line": 3, "character": 0}, {"line": 99, "character": 0},
                {"line": 10, "character": 400}, {"line": 10, "character": -1}, {"line": "x", "character": 0}):
        assert ask(c, "hover", main, pos) is None, pos
    assert ask(c, "hover", folder / "not-open.bogo", {"line": 0, "character": 0}) is None


def test_a_file_with_a_mistake_answers_rows_1_to_3_only(server: tuple[Client, Path]) -> None:
    c, folder = server
    broken = folder / "broken.bogo"
    assert (shown(c, broken, at(BROKEN, 7, "ping")) or "").startswith("```bogo\nping(")
    assert (shown(c, broken, at(BROKEN, 7, "192")) or "").startswith("`192.0.2.1` is an IP")
    assert (shown(c, broken, at(BROKEN, 8, "every")) or "").endswith("Reference: section 8.4")
    assert shown(c, broken, at(BROKEN, 9, "loose")) is None  # no check of this file reached the type checker
    assert ask(c, "definition", broken, at(BROKEN, 9, "loose")) is None


# ---------------------------------------------------------------- definition


def test_definition_in_this_file_and_in_another(server: tuple[Client, Path]) -> None:
    c, folder = server
    main, helper = folder / "main.bogo", folder / "helper.bogo"

    def place(line: int, start: int, end: int) -> dict[str, Any]:
        return {"start": {"line": line, "character": start}, "end": {"line": line, "character": end}}

    assert ask(c, "definition", main, at(MAIN, 10, "count")) == {"uri": uri_of(main), "range": place(8, 8, 13)}
    assert ask(c, "definition", main, at(MAIN, 12, "count")) == {"uri": uri_of(main), "range": place(8, 8, 13)}
    assert ask(c, "definition", main, at(MAIN, 13, "r.loss")) =={"uri": uri_of(main), "range": place(11, 8, 9)}
    assert ask(c, "definition", main, at(MAIN, 10, "label")) == {"uri": uri_of(helper), "range": place(6, 8, 13)}
    assert ask(c, "definition", main, at(MAIN, 9, "Link", 2)) == {"uri": uri_of(helper), "range": place(3, 6, 10)}
    # a name of Python's standard library: None in 0.2.0, its source file since DESIGN.md 90.59 (step 6b).
    # It depends on the engine: the one line of the engine's json/__init__.py that starts with def dumps(
    lib = Path(sysconfig.get_path("stdlib")) / "json" / "__init__.py"
    lines = lib.read_bytes().decode("utf-8").replace("\r\n", "\n").split("\n")
    [n] = [k for k, s in enumerate(lines) if s.startswith("def dumps(")]
    got = ask(c, "definition", main, at(MAIN, 16, "dumps"))
    assert got is not None and got["range"] == place(n, 4, 9)
    assert os.path.normcase(url2pathname(urlparse(got["uri"]).path)) == os.path.normcase(str(lib))
    # a built-in name, a module name, a statement word, a literal, a comment, a keyword: nowhere
    for pos in (at(MAIN, 11, "ping"), at(MAIN, 13, "loss"), at(MAIN, 16, "json"),
                at(MAIN, 10, "print"), at(MAIN, 12, "retry"), at(MAIN, 11, "192"), at(MAIN, 10, "comment"),
                at(MAIN, 12, ":"), at(MAIN, 7, "def")):
        assert ask(c, "definition", main, pos) is None, pos


# ---------------------------------------------------------------- completion


def labels(items: list[dict[str, Any]]) -> dict[str, int]:
    found = [i["label"] for i in items]
    assert len(found) == len(set(found)), "a label twice"
    return {i["label"]: i["kind"] for i in items}


def test_completion_elsewhere(server: tuple[Client, Path]) -> None:
    c, folder = server
    main = folder / "main.bogo"
    inside = labels(ask(c, "completion", main, at(MAIN, 15, "every")))
    assert inside["Main"] == 7 and inside["main"] == 2 and inside["count"] == 6 and inside["args"] == 6
    assert inside["Link"] == 9 and inside["json"] == 9  # the names it imports
    assert inside["ping"] == 3 and inside["PingResult"] == 7 and inside["if"] == 14 and inside["None"] == 14
    assert {w: 14 for w in ("wait", "retry", "only", "watch", "alert", "change")}.items() <= inside.items()
    assert "rule" not in inside and "on" not in inside
    body = labels(ask(c, "completion", main, {"line": 6, "character": 4}))  # the body of the class
    assert body["rule"] == 14 and body["on"] == 14 and "wait" not in body and "retry" not in body
    for pos in (at(MAIN, 10, "comment", shift=2), at(MAIN, 10, '"x"', shift=1), at(MAIN, 8, "3", shift=1)):
        assert ask(c, "completion", main, pos) == [], pos
    assert ask(c, "completion", folder / "not-open.bogo", {"line": 0, "character": 0}) == []
    assert ask(c, "completion", main, {"line": 99, "character": 0}) == []


def test_after_a_dot_and_on_changed_lines(server: tuple[Client, Path]) -> None:
    c, folder = server
    main = folder / "main.bogo"
    lines = MAIN.split("\n")
    # a line put in (the lines below move), a changed line, and lines being typed: no new good check
    lines.insert(9, "        extra: int = 1")
    lines[11] = lines[11].replace("# a comment", "# changed")
    lines[19:19] = ["        r.", "        link.lab", "        r.host.", "        x = 5s.", "        zz.", "        count. "]
    now = "\n".join(lines)
    c.notify("textDocument/didChange", {"textDocument": {"uri": uri_of(main), "version": 2},
                                        "contentChanges": [{"text": now}]})
    ping_result = labels(ask(c, "completion", main, at(now, 19, ".", shift=1)))
    assert ping_result == {n: 5 for n in ("avg", "host", "jitter", "loss", "max", "min", "ok", "reason", "received",
                                          "sent", "times")}
    got = ask(c, "completion", main, at(now, 20, "lab", shift=3))
    assert {(i["label"], i["kind"], i.get("detail")) for i in got} == {
        ("name", 5, "str"), ("label", 2, "def label(prefix: str) -> str")}
    assert labels(ask(c, "completion", main, at(now, 21, "host.", shift=5)))  # IP | None: the members of IP
    duration = labels(ask(c, "completion", main, at(now, 22, ".", shift=1)))
    assert duration and duration.keys() == {how.split("(")[0] for how, _, _ in docs.members("Duration")}
    assert ask(c, "completion", main, at(now, 23, ".", shift=1)) == []  # not known: no guess
    assert ask(c, "completion", main, at(now, 24, ". ", shift=2)) != []  # spaces aside, `count. ` is after a dot
    # hover and definition: an unchanged line moved down keeps its answers, a changed line has none
    assert shown(c, main, at(now, 12, "count", 2)) == code("count: int")
    assert ask(c, "definition", main, at(now, 12, "count", 2))["range"]["start"] == {"line": 8, "character": 8}
    assert ask(c, "definition", main, at(now, 10, "link"))["range"]["start"] == {"line": 10, "character": 8}
    assert shown(c, main, at(now, 11, "count")) is None
    assert ask(c, "definition", main, at(now, 11, "count")) is None
    assert shown(c, main, at(now, 9, "extra")) is None


def test_the_names_where_they_are_defined(server: tuple[Client, Path]) -> None:
    # ruling of part 3: a class, a def, a field and a parameter on their own line; the definition
    # of a defining name is that name. The type annotation itself is a stated limit: no answer.
    c, folder = server
    sized = folder / "sized.bogo"
    for line, word, nth, said in ((3, "Sized", 1, "class Sized"), (4, "size", 1, "size: Rate"),
                                  (6, "grow", 1, "def grow(other: Sized) -> Rate"), (6, "self", 1, "self: Sized"),
                                  (6, "other", 1, "other: Sized"), (10, "args", 1, "args: list[str]")):
        pos = at(SIZED, line, word, nth)
        assert shown(c, sized, pos) == code(said), word
        assert ask(c, "definition", sized, pos) == {"uri": uri_of(sized), "range": {
            "start": pos, "end": at(SIZED, line, word, nth, shift=len(word))}}, word
    # an annotation: None in 0.2.0; a class name after a colon has a row since DESIGN.md 90.59 (step 6a)
    assert shown(c, sized, at(SIZED, 6, "Sized")) == code("class Sized")


def test_after_self_name_and_a_parameter_name_on_new_lines(server: tuple[Client, Path]) -> None:
    # step 3: self is the class of the method, a parameter has the type of its header, even when no
    # line above uses them and the text no longer parses
    c, folder = server
    sized = folder / "sized.bogo"
    lines = SIZED.split("\n")
    lines[7:7] = ["        self.size.", "        other.size."]
    now = "\n".join(lines)
    c.notify("textDocument/didChange", {"textDocument": {"uri": uri_of(sized), "version": 2},
                                        "contentChanges": [{"text": now}]})
    for line in (7, 8):
        got = labels(ask(c, "completion", sized, {"line": line, "character": len(lines[line])}))
        assert got.get("value") == 5 and got.get("to") == 2, (line, got)
    got = ask(c, "completion", sized, {"line": 7, "character": len("        self.")})
    assert {i["label"]: (i["kind"], i.get("detail")) for i in got} == {
        "size": (5, "Rate"), "grow": (2, "def grow(other: Sized) -> Rate"), "main": (2, "def main(args: list[str]) -> None")}


def test_no_helper_name_and_no_type_checker_in_the_server(server: tuple[Client, Path]) -> None:
    c, _ = server
    assert SEEN and "__bogo_" not in json.dumps(SEEN)
    seen = c.err_path.read_text(encoding="utf-8", errors="replace")
    assert re.search(r"\|\s+bogolang\.lsp$", seen, re.M) and re.search(r"\|\s+bogolang\.docs$", seen, re.M)
    assert not re.search(r"\|\s+mypy(\.|$)", seen, re.M)


# ---------------------------------------------------------------- with no server and no check


def test_plain_text_and_the_words_at_their_place(tmp_path: Path) -> None:
    text = BROKEN + "        xs: list[int] = [n for n in [1, 2] where n > 1]\n        where: int = 3\n"
    now = lsp.Now(text, tmp_path / "b.bogo", None)
    got = lsp.hover(now, None, 7, 13, False)
    assert got is not None and got["contents"] == {"kind": "plaintext",
                                                   "value": "192.0.2.1 is an IP\n\n" + lsp._paragraph("IP")[1]}
    assert (lsp.hover(now, None, 10, text.split("\n")[10].index("where"), False) or {})["contents"]["value"] \
        .endswith("Reference: section 8.1")  # where in a comprehension
    assert lsp.hover(now, None, 11, 8, False) is None  # where as a plain name, with no check
    sig, first = lsp._paragraph("ping")
    assert (lsp.hover(now, None, 7, 8, False) or {})["contents"]["value"] == f"{sig}\n\n{first}"
    # a built-in name given another meaning in the file is a name: row 4, not row 3
    mine = lsp.Now(BROKEN.replace("loose: int = 1", "ping: int = 1"), tmp_path / "b.bogo", None)
    assert lsp.hover(mine, None, 7, 8, False) is None
