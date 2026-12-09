"""Independent tests of hover, completion and go to the definition in `bogo lsp` (0.2.0, part 3).

Written from the contract of part 3 alone (DESIGN.md 89.24, which refines DESIGN.md 89.5 to
89.8 and 89.21), on top of the server core of DESIGN.md 89.22 and 89.23, before
reading the code of the features or their own tests. The texts of hover are compared with the
public functions `bogolang.docs.names()`, `docs.entry()` and, once it exists, `docs.words()`.

Every wait has a timeout, so a broken server makes a test fail, never hang. Every server is ended
in a `finally`, with its children. The servers get a `checkDelay` of one hour, so that only
didOpen and didSave start a check: every answer asked after a change is answered from memory.
Nothing here contacts anything but this machine.
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import url2pathname

import pytest

from bogolang import docs

LSP = [sys.executable, "-m", "bogolang", "lsp"]
WIN = sys.platform == "win32"
CHECK_WAIT = 180.0  # the first check starts a worker and fills mypy's cache
WAIT = 20.0
SLOW = {"checkDelay": 3_600_000}  # a change is never checked during the tests
MARKDOWN = {"textDocument": {"hover": {"contentFormat": ["markdown", "plaintext"]}}}
OUT_HEADER = re.compile(rb"Content-Length: (\d+)\r\n\r\n")
REFERENCE = (Path(__file__).resolve().parent.parent / "docs" / "language-reference.md").read_text(encoding="utf-8")

Msg = dict[str, Any]


# =============================================================================================
# Processes (copied from tests/test_lsp_independent.py)
# =============================================================================================


def norm(p: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(p)))


def path_of(uri: str) -> str:
    u = urlparse(uri)
    if u.scheme != "file":
        return ""
    return norm(url2pathname(u.path))


def alive(pid: int) -> bool:
    if WIN:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"],
                             capture_output=True, text=True, timeout=30).stdout
        return f'"{pid}"' in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return True


def kill_pid(pid: int) -> None:
    if WIN:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, timeout=30)
    else:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def kill_tree(p: subprocess.Popen[bytes]) -> None:
    """End a process and its children: a plain kill ends only the launcher on Windows."""
    if p.poll() is None:
        if WIN:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, timeout=30)
        else:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
    try:
        p.wait(10)
    except subprocess.TimeoutExpired:
        p.kill()


def start(cmd: list[str], cwd: Path | None = None, **kw: Any) -> subprocess.Popen[bytes]:
    if not WIN:
        kw["start_new_session"] = True
    return subprocess.Popen(cmd, cwd=cwd, **kw)


# =============================================================================================
# The client (copied from tests/test_lsp_independent.py, with the capabilities of initialize)
# =============================================================================================


class Client:
    def __init__(self, cwd: Path) -> None:
        self.proc = start(LSP, cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.err = bytearray()
        self.msgs: list[Msg] = []
        self.faults: list[str] = []
        self.workers: set[int] = set()
        self.done = False
        self.cond = threading.Condition()
        self.next_id = 0
        self.init_result: Msg | None = None
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        threading.Thread(target=self._drain, daemon=True).start()

    def _drain(self) -> None:
        assert self.proc.stderr is not None
        while chunk := self.proc.stderr.read1(4096):
            self.err += chunk

    def _read(self) -> None:
        assert self.proc.stdout is not None
        buf = b""
        broken = False
        while chunk := self.proc.stdout.read1(65536):
            if broken:
                continue
            buf += chunk
            while True:
                i = buf.find(b"\r\n\r\n")
                if i < 0:
                    break
                m = OUT_HEADER.fullmatch(buf[: i + 4])
                if not m:
                    self.faults.append(f"not an exact header: {buf[: i + 4]!r}")
                    broken = True
                    break
                n = int(m.group(1))
                if len(buf) < i + 4 + n:
                    break
                body, buf = buf[i + 4 : i + 4 + n], buf[i + 4 + n :]
                try:
                    msg = json.loads(body.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    self.faults.append(f"a body that is not JSON in UTF-8: {body[:200]!r}")
                    broken = True
                    break
                with self.cond:
                    self.msgs.append(msg)
                    self.cond.notify_all()
        with self.cond:
            self.done = True
            self.cond.notify_all()

    def tail(self) -> str:
        return "\nstandard error of the server:\n" + bytes(self.err[-3000:]).decode("utf-8", "replace")

    def count(self) -> int:
        with self.cond:
            return len(self.msgs)

    def wait_for(self, pred: Callable[[Msg], bool], timeout: float = WAIT, start: int = 0,
                 what: str = "message") -> Msg:
        end = time.monotonic() + timeout
        with self.cond:
            i = start
            while True:
                while i < len(self.msgs):
                    if pred(self.msgs[i]):
                        return self.msgs[i]
                    i += 1
                left = end - time.monotonic()
                if left <= 0 or self.done:
                    pytest.fail(f"no {what} within {timeout} s (output ended: {self.done})" + self.tail())
                self.cond.wait(min(left, 0.5))

    def since(self, start: int) -> list[Msg]:
        with self.cond:
            return list(self.msgs[start:])

    def index_of(self, pred: Callable[[Msg], bool]) -> int:
        with self.cond:
            return next((i for i, m in enumerate(self.msgs) if pred(m)), -1)

    def write(self, data: bytes) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def send(self, obj: Msg) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)

    def ask(self, method: str, params: Any = None) -> int:
        self.next_id += 1
        msg: Msg = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)
        return self.next_id

    def reply(self, rid: int, timeout: float = WAIT, start: int = 0) -> Msg:
        return self.wait_for(lambda m: m.get("id") == rid and "method" not in m, timeout, start,
                             f"answer to request {rid!r}")

    def request(self, method: str, params: Any = None, timeout: float = WAIT) -> Msg:
        start = self.count()
        return self.reply(self.ask(method, params), timeout, start)

    def notify(self, method: str, params: Any = None) -> None:
        msg: Msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)

    def initialize(self, opts: Any, caps: Msg) -> Msg:
        r = self.request("initialize", {"processId": os.getpid(), "rootUri": None, "capabilities": caps,
                                        "initializationOptions": opts})
        assert "result" in r, r
        self.init_result = r["result"]
        self.notify("initialized", {})
        return r

    def status(self) -> Msg:
        r = self.request("bogolang/status")
        assert "result" in r, r
        res = r["result"]
        if isinstance(res, dict) and isinstance(res.get("worker"), int):
            self.workers.add(res["worker"])
        return res

    def open(self, path: Path, text: str, version: int = 1) -> None:
        self.notify("textDocument/didOpen", {"textDocument": {"uri": path.as_uri(), "languageId": "bogolang",
                                                              "version": version, "text": text}})

    def change(self, path: Path, text: str, version: int) -> None:
        self.notify("textDocument/didChange", {"textDocument": {"uri": path.as_uri(), "version": version},
                                               "contentChanges": [{"text": text}]})

    def save(self, path: Path) -> None:
        self.notify("textDocument/didSave", {"textDocument": {"uri": path.as_uri()}})

    def published(self, path: Path, version: int | None = None, start: int = 0,
                  timeout: float = CHECK_WAIT) -> list[Msg]:
        p = norm(path)

        def ok(m: Msg) -> bool:
            if m.get("method") != "textDocument/publishDiagnostics":
                return False
            prm = m.get("params") or {}
            return path_of(prm.get("uri", "")) == p and (version is None or prm.get("version") == version)

        return self.wait_for(ok, timeout, start, f"publishDiagnostics for {path.name}")["params"]["diagnostics"]

    def kill(self) -> None:
        kill_tree(self.proc)
        for pid in self.workers:
            if alive(pid):
                kill_pid(pid)
        self.reader.join(10)
        for f in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            try:
                if f:
                    f.close()
            except OSError:
                pass


@contextmanager
def server(cwd: Path, caps: Msg, opts: Any = SLOW) -> Iterator[Client]:
    c = Client(cwd)
    try:
        c.initialize(opts, caps)
        yield c
    finally:
        c.kill()


def is_publish(path: Path) -> Callable[[Msg], bool]:
    return lambda m: (m.get("method") == "textDocument/publishDiagnostics"
                      and path_of((m.get("params") or {}).get("uri", "")) == norm(path))


# =============================================================================================
# Places in a text
# =============================================================================================


def u16(s: str) -> int:
    return sum(2 if ord(ch) > 0xFFFF else 1 for ch in s)


def place(text: str, needle: str, word: str | None = None, plus: int = 0) -> tuple[int, int]:
    """The zero-based line and UTF-16 column of `word` inside the one place of `needle` (or of the
    needle itself), moved `plus` characters right."""
    assert text.count(needle) == 1, f"the needle {needle!r} is not unique"
    i = text.index(needle)
    if word is not None:
        j = text.index(word, i)
        assert j + len(word) <= i + len(needle), (needle, word)
        i = j
    i += plus
    line_start = text.rfind("\n", 0, i) + 1
    return text.count("\n", 0, i), u16(text[line_start:i])


def word_range(text: str, needle: str, word: str) -> Msg:
    line, col = place(text, needle, word)
    return {"start": {"line": line, "character": col}, "end": {"line": line, "character": col + u16(word)}}


def flat(s: str) -> str:
    return " ".join(s.split())


# =============================================================================================
# The three requests
# =============================================================================================


def doc_request(c: Client, method: str, uri: str, pos: tuple[int, int], extra: Msg | None = None) -> Any:
    """One request; never an error, never a name that opens with __bogo_, never a wait for a check."""
    params: Msg = {"textDocument": {"uri": uri}, "position": {"line": pos[0], "character": pos[1]}}
    if extra:
        params.update(extra)
    r = c.request(method, params)
    assert "error" not in r, f"{method} gave an error: {r}"
    assert "result" in r, r
    assert "__bogo_" not in json.dumps(r, ensure_ascii=False), f"a helper name in the answer: {r}"
    return r["result"]


def hover(c: Client, path: Path, pos: tuple[int, int]) -> Any:
    return doc_request(c, "textDocument/hover", path.as_uri(), pos)


def define(c: Client, path: Path, pos: tuple[int, int]) -> Any:
    return doc_request(c, "textDocument/definition", path.as_uri(), pos)


def complete(c: Client, path: Path, pos: tuple[int, int], dot: bool = False) -> list[Msg]:
    ctx = {"context": {"triggerKind": 2, "triggerCharacter": "."} if dot else {"triggerKind": 1}}
    res = doc_request(c, "textDocument/completion", path.as_uri(), pos, ctx)
    assert isinstance(res, list), f"completion must be a list, never null: {res!r}"
    labels = [it["label"] for it in res]
    assert len(labels) == len(set(labels)), f"a label given twice: {sorted(labels)}"
    for it in res:
        assert isinstance(it.get("kind"), int), it
    return res


def by_label(items: list[Msg]) -> dict[str, Msg]:
    return {it["label"]: it for it in items}


# =============================================================================================
# Expected texts of hover
# =============================================================================================


def code(s: str, md: bool) -> str:
    return f"```bogo\n{s}\n```" if md else s


def value_of(h: Any, md: bool) -> str:
    assert isinstance(h, dict), f"a hover was expected, got {h!r}"
    assert h["contents"]["kind"] == ("markdown" if md else "plaintext"), h
    assert isinstance(h.get("range"), dict), h
    return str(h["contents"]["value"])


def parts(value: str, md: bool) -> tuple[str, str]:
    """The first part (a line of code, or the literal line) and the rest, split at a blank line."""
    v = value.strip()
    if md:
        m = re.match(r"(```bogo\n[^\n]*\n```)\n\n(.*)", v, re.S)
        if m:
            return m.group(1), m.group(2)
    first, _, rest = v.partition("\n\n")
    return first, rest


def check_statement_word(value: str, md: bool, section: str) -> None:
    assert re.search(rf"^### {re.escape(section)} ", REFERENCE, re.M), f"no heading {section} in the reference"
    v = value.strip()
    assert v.split("\n")[-1] == f"Reference: section {section}", v
    if md:
        m = re.fullmatch(r"```bogo\n([^\n]+)\n```\n\n(.+)\n\nReference: section [0-9.]+", v, re.S)
    else:
        assert "```" not in v, v
        m = re.fullmatch(r"([^\n]+)\n\n(.+)\n\nReference: section [0-9.]+", v, re.S)
    assert m, f"not the form CODE, sentences, Reference line: {v!r}"
    form, text = m.groups()
    assert form.strip() and text.strip()
    words = getattr(docs, "words", None)
    if words is not None:
        same_section = [e for e in words().values() if str(e[2]).split()[-1] == section]
        assert same_section, f"docs.words() has no entry for section {section}"
        assert any(flat(form) == flat(e[0]) and flat(text) == flat(e[1]) for e in same_section), (form, text)


def first_paragraph(name: str) -> tuple[str, str]:
    """The signature line and the first paragraph of docs.entry(name)."""
    blocks = docs.entry(name).split("\n\n")
    return blocks[0].strip(), blocks[1].strip()


def check_literal(value: str, md: bool, lit: str, typ: str) -> None:
    first, rest = parts(value, md)
    q = f"`{lit}`" if md else lit
    # contract unclear: it writes "is a TYPE"; "an" before a vowel (an IP) is accepted too.
    assert first in (f"{q} is a {typ}", f"{q} is an {typ}"), first
    assert flat(rest) == flat(first_paragraph(typ)[1]), rest


def check_builtin(value: str, md: bool, name: str) -> None:
    sig, para = first_paragraph(name)
    first, rest = parts(value, md)
    assert first == code(sig, md), first
    # contract unclear: whether the lines of the paragraph keep their breaks; compared without them.
    assert flat(rest) == flat(para), rest


def check_type(h: Any, md: bool, text: str) -> None:
    v = value_of(h, md).strip()
    assert v == code(text, md), v


# =============================================================================================
# The programs (each passes `bogo check`, but Broken, which never does)
# =============================================================================================


PROBE = '''edition 2027
"""Probe hosts, for the tests of hover, completion and definition."""
import json

from netlib import Tools


class Probe:
    limit: Rate = 20Mbps
    devices: list[Device] = [Device(name="core-sw1", ip=192.0.2.1, platform="iosxe")]

    rule "no telnet" for dv where dv.role != "server":
        not config.has("transport input telnet")

    on syslog port 5514 from devices matching "UPDOWN" as ev:
        print(ev.message)

    def check(self, host: IP, hosts: list[IP], cap: int | None) -> bool:
        rtt: Duration = 5s
        gap: float = rtt.value
        print(host, hosts, cap, gap, self.limit)
        # a comment about the probe
        print("probe done", 42)

        return host in 198.51.100.0/24

    def watcher(self, combine: int) -> int:
        every: int = 3
        where: str = "here"
        print(every, where)
        return combine + every

    @staticmethod
    def main(args: list[str]) -> None:
        pr: Probe = Probe()
        ok: bool = pr.check(192.0.2.1, [192.0.2.10], None)
        n: int = Tools.double(2)
        data: dict[str, int] = json.loads("{}")
        for d in Probe.devices where d.platform == "iosxe" parallel 4:
            print(d.name)
        wait until tcping(192.0.2.1, 22) timeout 2min every 10s
        retry 3 every 5s:
            print(ping(192.0.2.1, count=2))
        only between time"22:00" and time"04:00" UTC:
            change on Probe.devices[0] revert_after 5min:
                apply:
                    vlan 30
                rollback:
                    no vlan 30
                verify:
                    "30" in show("vlan brief").text
        every 1min:
            for x in Probe.devices:
                r: PingResult = ping(x.ip, count=4)
                alert when r.loss > 5pct for 3min per x.name as al:
                    print(x.name, al.raised)
        watch ping(192.0.2.1).loss every 10s for 1min
        s: str = "\U0001F600"; t: Duration = 5s
        print(ok, n, data, s, t)
'''

NETLIB = '''edition 2027


class Tools:
    @staticmethod
    def double(n: int) -> int:
        return n * 2
'''

MOVED = '''edition 2027


class Moved:
    size: Rate = 10Mbps

    def look(self, host: IP) -> Duration:
        rtt: Duration = 5s
        print(rtt, host, self.size)
        return rtt

    @staticmethod
    def main(args: list[str]) -> None:
        m: Moved = Moved()
        print(m.look(192.0.2.1))
'''

BROKEN = '''edition 2027


class Broken:
    @staticmethod
    def main(args: list[str]) -> None:
        x: int = "a"
        retry 2 every 1s:
            print(ping(192.0.2.1), 5s, x)
'''

LOOSE = '''edition 2027
x: int = 1


class Loose:
    @staticmethod
    def main(args: list[str]) -> None:
        y: int = 3
        retry 2 every 1s:
            print(ping(192.0.2.1), 5s, y.real)
'''
"""A rule of Bogolang (5.1.2, code outside a class) fails, so no check reaches the type checker."""

PRINT_LINE = "        print(rtt, host, self.size)\n"
RTT_LINE = "        rtt: Duration = 5s\n"
SIZE_LINE = "    size: Rate = 10Mbps\n"


def moved_with(old: str, new: str) -> str:
    assert MOVED.count(old) == 1
    return MOVED.replace(old, new)


@dataclass
class Setup:
    c: Client
    folder: Path
    probe: Path
    netlib: Path
    moved: Path
    broken: Path
    loose: Path
    version: int = 1

    def change_moved(self, text: str) -> None:
        self.version += 1
        self.c.change(self.moved, text, self.version)


@pytest.fixture(scope="module")
def srv(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Setup]:
    """One markdown server with four open files, each checked once at its didOpen."""
    folder = tmp_path_factory.mktemp("features")
    files = {"netlib.bogo": NETLIB, "Probe.bogo": PROBE, "Moved.bogo": MOVED, "Broken.bogo": BROKEN,
             "Loose.bogo": LOOSE}
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
    with server(folder, MARKDOWN) as c:
        for name, text in files.items():
            c.open(folder / name, text, 1)
        for name in ("netlib.bogo", "Probe.bogo", "Moved.bogo"):
            assert c.published(folder / name, 1) == [], f"{name} should be clean"
        assert c.published(folder / "Broken.bogo", 1) != []
        loose = c.published(folder / "Loose.bogo", 1)
        assert [d["message"] for d in loose] == ["code must be inside a class\nOnly imports and classes stand at "
                                                 "the top of a file. Put this line in a method of a class."], loose
        c.status()
        yield Setup(c, folder, folder / "Probe.bogo", folder / "netlib.bogo", folder / "Moved.bogo",
                    folder / "Broken.bogo", folder / "Loose.bogo")


@pytest.fixture()
def moved(srv: Setup) -> Iterator[Setup]:
    """Moved.bogo given back its checked text after the test."""
    try:
        yield srv
    finally:
        srv.change_moved(MOVED)


# =============================================================================================
# 1. What the server offers
# =============================================================================================


def test_capabilities_are_exact(srv: Setup) -> None:
    r = srv.c.init_result
    assert r is not None
    assert r["capabilities"] == {
        "positionEncoding": "utf-16",
        "textDocumentSync": {"openClose": True, "change": 1, "save": True},
        "hoverProvider": True,
        "completionProvider": {"triggerCharacters": ["."]},
        "definitionProvider": True,
    }


# =============================================================================================
# 2. Hover
# =============================================================================================

STATEMENT_WORDS = [
    ("for d in Probe.devices where", "where", "8.1"),
    ("parallel 4", "parallel", "8.1"),
    ("wait until tcping", "wait", "8.2"),
    ("wait until tcping", "until", "8.2"),
    ("timeout 2min every 10s", "timeout", "8.2"),
    ("timeout 2min every 10s", "every", "8.2"),
    ("retry 3 every 5s", "retry", "8.3"),
    ("retry 3 every 5s", "every", "8.3"),
    ("every 1min:", "every", "8.4"),
    ("only between", "only", "8.5"),
    ("only between", "between", "8.5"),
    ("watch ping(", "watch", "8.6"),
    ("loss every 10s for 1min", "every", "8.6"),
    ("alert when", "alert", "8.7"),
    ("alert when", "when", "8.7"),
    ("per x.name", "per", "8.7"),
    ("as al:", "as", "8.7"),
    ("change on Probe", "change", "8.8"),
    ("change on Probe", "on", "8.8"),
    ("revert_after 5min", "revert_after", "8.8"),
    ('rule "no telnet"', "rule", "8.9"),
    ("on syslog port", "on", "8.10"),
    ("from devices matching", "from", "8.10"),
    ('matching "UPDOWN"', "matching", "8.10"),
    ("as ev:", "as", "8.10"),
]


@pytest.mark.parametrize(("needle", "word", "section"), STATEMENT_WORDS,
                         ids=[f"{w}-{s}" for _, w, s in STATEMENT_WORDS])
def test_hover_statement_word(srv: Setup, needle: str, word: str, section: str) -> None:
    # contract unclear: a part word of a header (every, timeout, per, as, from, matching,
    # revert_after) is read as naming the section of the statement it belongs to.
    h = hover(srv.c, srv.probe, place(PROBE, needle, word, plus=1))
    check_statement_word(value_of(h, True), True, section)
    assert h["range"] == word_range(PROBE, needle, word)


def test_hover_section_word_of_a_change_block(srv: Setup) -> None:
    # contract unclear: "if the reference gives them a place" is read as: 8.8 shows apply,
    # rollback and verify in the form of the change block, so they are answered with 8.8.
    for needle in ("apply:", "rollback:", "verify:"):
        word = needle[:-1]
        h = hover(srv.c, srv.probe, place(PROBE, needle, word))
        check_statement_word(value_of(h, True), True, "8.8")
        assert h["range"] == word_range(PROBE, needle, word)


def test_hover_where_in_the_header_of_a_rule(srv: Setup) -> None:
    # contract unclear: `where` of a rule header is read as a part word of the rule (8.9).
    h = hover(srv.c, srv.probe, place(PROBE, "dv where dv.role", "where"))
    check_statement_word(value_of(h, True), True, "8.9")


@pytest.mark.parametrize(("needle", "word"), [("every: int = 3", "every"), ("print(every, where)", "every"),
                                              ("where: str =", "where"), ("print(every, where)", "where")])
def test_every_and_where_as_plain_names_are_names(srv: Setup, needle: str, word: str) -> None:
    h = hover(srv.c, srv.probe, place(PROBE, needle, word))
    check_type(h, True, f"{word}: {'int' if word == 'every' else 'str'}")
    assert h["range"] == word_range(PROBE, needle, word)


LITERALS = [
    ("rtt: Duration = 5s", "5s", "Duration"),
    ("limit: Rate = 20Mbps", "20Mbps", "Rate"),
    ("ok: bool = pr.check(192.0.2.1", "192.0.2.1", "IP"),
    ("host in 198.51.100.0/24", "198.51.100.0/24", "Net"),
]


@pytest.mark.parametrize(("needle", "lit", "typ"), LITERALS, ids=[t for _, _, t in LITERALS])
def test_hover_literal(srv: Setup, needle: str, lit: str, typ: str) -> None:
    h = hover(srv.c, srv.probe, place(PROBE, needle, lit, plus=1))
    check_literal(value_of(h, True), True, lit, typ)
    assert h["range"] == word_range(PROBE, needle, lit)


@pytest.mark.parametrize(("needle", "name"), [("print(ping(192.0.2.1, count=2))", "ping"),
                                              ("wait until tcping", "tcping"),
                                              ("devices: list[Device]", "Device")])
def test_hover_builtin_name(srv: Setup, needle: str, name: str) -> None:
    h = hover(srv.c, srv.probe, place(PROBE, needle, name))
    check_builtin(value_of(h, True), True, name)
    assert h["range"] == word_range(PROBE, needle, name)


def test_builtin_name_given_another_meaning_is_a_name(srv: Setup) -> None:
    assert "combine" in docs.names()
    h = hover(srv.c, srv.probe, place(PROBE, "return combine + every", "combine"))
    check_type(h, True, "combine: int")


NAMES = [
    ("gap: float = rtt.value", "rtt", "rtt: Duration"),  # a local, where it is used
    ("rtt: Duration = 5s", "rtt", "rtt: Duration"),  # a local, where it is given its type
    ("print(host, hosts, cap", "host", "host: IP"),  # parameters
    ("print(host, hosts, cap", "hosts", "hosts: list[IP]"),
    ("print(host, hosts, cap", "cap", "cap: int | None"),
    ("print(ok, n, data", "ok", "ok: bool"),
]


@pytest.mark.parametrize(("needle", "word", "want"), NAMES, ids=[w for _, _, w in NAMES])
def test_hover_name_with_its_type(srv: Setup, needle: str, word: str, want: str) -> None:
    h = hover(srv.c, srv.probe, place(PROBE, needle, word))
    check_type(h, True, want)
    assert "bogolang." not in json.dumps(h)
    assert h["range"] == word_range(PROBE, needle, word)


def test_hover_field(srv: Setup) -> None:
    h = hover(srv.c, srv.probe, place(PROBE, "gap, self.limit)", "limit"))
    check_type(h, True, "limit: Rate")
    want = word_range(PROBE, "gap, self.limit)", "limit")
    # contract unclear: the range of an attribute may be the attribute or the whole `self.limit`.
    assert h["range"]["end"] == want["end"]
    assert h["range"]["start"] in (want["start"], word_range(PROBE, "gap, self.limit)", "self")["start"])


def test_hover_method(srv: Setup) -> None:
    h = hover(srv.c, srv.probe, place(PROBE, "ok: bool = pr.check(", "check"))
    first, rest = parts(value_of(h, True), True)
    assert rest == "", rest
    m = re.fullmatch(r"```bogo\n(.*)\n```", first)
    assert m, first
    sig = m.group(1)
    # contract unclear: whether `self` is written among PARAMS; both are accepted.
    assert re.fullmatch(r"def check\((self(: Probe)?, )?host: IP, hosts: list\[IP\], cap: int \| None\) -> bool", sig), sig


def test_hover_class_name(srv: Setup) -> None:
    h = hover(srv.c, srv.probe, place(PROBE, "class Probe:", "Probe"))
    check_type(h, True, "class Probe")
    assert h["range"] == word_range(PROBE, "class Probe:", "Probe")


def test_hover_range_is_in_utf16_after_an_emoji(srv: Setup) -> None:
    needle = "; t: Duration = 5s"
    h = hover(srv.c, srv.probe, place(PROBE, needle, "5s"))
    check_literal(value_of(h, True), True, "5s", "Duration")
    r = word_range(PROBE, needle, "5s")
    line_text = PROBE.split("\n")[r["start"]["line"]]
    assert r["start"]["character"] == len(line_text[: line_text.index("; t:")]) + 1 + len("; t: Duration = ")
    assert h["range"] == r
    h = hover(srv.c, srv.probe, place(PROBE, needle, "t"))
    check_type(h, True, "t: Duration")
    assert h["range"] == word_range(PROBE, needle, "t")


@pytest.mark.parametrize(("needle", "word", "plus"), [
    ("# a comment about the probe", "comment", 0),
    ('"probe done"', "done", 0),
    ("return host in", "return", 1),
    ("import json", "import", 1),
    ('        print("probe done"', None, 3),  # the blank before a statement
    ("\n\n        return host in", None, 1),  # an empty line
])
def test_hover_null(srv: Setup, needle: str, word: str | None, plus: int) -> None:
    assert hover(srv.c, srv.probe, place(PROBE, needle, word, plus)) is None


def test_hover_in_a_file_with_a_wrong_type(srv: Setup) -> None:
    """Rows 1 to 3 are answered in a file with a mistake. A wrong type is found by the type checker,
    so that check reached it and is a good check: a name has its type."""
    h = hover(srv.c, srv.broken, place(BROKEN, "retry 2", "retry"))
    check_statement_word(value_of(h, True), True, "8.3")
    h = hover(srv.c, srv.broken, place(BROKEN, "5s, x)", "5s"))
    check_literal(value_of(h, True), True, "5s", "Duration")
    h = hover(srv.c, srv.broken, place(BROKEN, "print(ping(", "ping"))
    check_builtin(value_of(h, True), True, "ping")
    check_type(hover(srv.c, srv.broken, place(BROKEN, "5s, x)", "x")), True, "x: int")


def test_file_with_no_good_check(srv: Setup) -> None:
    """A rule of Bogolang failed from the first open: names get nothing, rows 1 to 3 are answered."""
    t, p = LOOSE, srv.loose
    check_statement_word(value_of(hover(srv.c, p, place(t, "retry 2", "retry")), True), True, "8.3")
    check_literal(value_of(hover(srv.c, p, place(t, "5s, y", "5s")), True), True, "5s", "Duration")
    check_builtin(value_of(hover(srv.c, p, place(t, "print(ping(", "ping")), True), True, "ping")
    assert hover(srv.c, p, place(t, "5s, y.real", "y")) is None
    assert hover(srv.c, p, place(t, "y: int = 3", "y")) is None
    assert define(srv.c, p, place(t, "5s, y.real", "y")) is None
    assert complete(srv.c, p, place(t, "y.real", "real"), dot=True) == []


def test_hover_on_a_changed_line_and_below_it(moved: Setup) -> None:
    c = moved.c
    text = moved_with(PRINT_LINE, "        print(rtt, host, self.size, 7s, ping)\n")
    before = c.status()["checks"]
    start = c.count()
    moved.change_moved(text)
    needle = "print(rtt, host, self.size, 7s, ping)"
    # rows 2 and 3 on the changed line, asked at once after the change
    check_literal(value_of(hover(c, moved.moved, place(text, needle, "7s")), True), True, "7s", "Duration")
    check_builtin(value_of(hover(c, moved.moved, place(text, needle, "ping")), True), True, "ping")
    # a name on the changed line
    assert hover(c, moved.moved, place(text, needle, "rtt")) is None
    assert hover(c, moved.moved, place(text, needle, "host")) is None
    # a name on an unchanged line below the changed one
    check_type(hover(c, moved.moved, place(text, "return rtt", "rtt")), True, "rtt: Duration")
    # no check was started or waited for
    assert c.status()["checks"] == before
    assert not [m for m in c.since(start) if is_publish(moved.moved)(m)]


def test_hover_below_inserted_lines_and_statement_word_on_a_new_line(moved: Setup) -> None:
    c = moved.c
    text = moved_with(RTT_LINE + PRINT_LINE,
                      "        # a new note\n" + RTT_LINE + "        retry 2 every 7s:\n"
                      "            print(rtt, host, self.size)\n")
    moved.change_moved(text)
    h = hover(c, moved.moved, place(text, "return rtt", "rtt"))
    check_type(h, True, "rtt: Duration")
    assert h["range"] == word_range(text, "return rtt", "rtt")
    check_type(hover(c, moved.moved, place(text, RTT_LINE, "rtt")), True, "rtt: Duration")
    h = hover(c, moved.moved, place(text, "retry 2 every 7s", "retry"))
    check_statement_word(value_of(h, True), True, "8.3")
    h = hover(c, moved.moved, place(text, "retry 2 every 7s", "7s"))
    check_literal(value_of(h, True), True, "7s", "Duration")


# =============================================================================================
# 3. Completion
# =============================================================================================


def assert_members(items: list[Msg], want: dict[str, int]) -> None:
    got = by_label(items)
    for label, kind in want.items():
        assert label in got, f"{label} not offered: {sorted(got)}"
        assert got[label]["kind"] == kind, got[label]
        assert isinstance(got[label].get("detail"), str) and got[label]["detail"], got[label]
    assert not [x for x in got if x.startswith("_")], sorted(got)
    assert set(it["kind"] for it in items) <= {2, 5}, items


DURATION_MEMBERS = {"value": 5, "to": 2}


@pytest.mark.parametrize("plus", [0, 2])
def test_completion_after_a_dot_on_an_unchanged_line(srv: Setup, plus: int) -> None:
    items = complete(srv.c, srv.probe, place(PROBE, "gap: float = rtt.value", "value", plus), dot=True)
    assert_members(items, DURATION_MEMBERS)


def test_completion_members_of_a_class_of_the_file(srv: Setup) -> None:
    for needle, word in (("gap, self.limit)", "limit"), ("ok: bool = pr.check(", "check")):
        items = complete(srv.c, srv.probe, place(PROBE, needle, word), dot=True)
        assert_members(items, {"limit": 5, "devices": 5, "check": 2, "watcher": 2})
        got = by_label(items)
        assert got["limit"]["detail"] == "Rate"
        assert got["devices"]["detail"] == "list[Device]"
        assert "IP" in got["check"]["detail"] and "bool" in got["check"]["detail"], got["check"]


@pytest.mark.parametrize(("typed", "want"), [
    ("rtt.", DURATION_MEMBERS),
    ("rtt.va", DURATION_MEMBERS),
    ("self.size.", {"value": 5, "to": 2}),
    ("5s.", DURATION_MEMBERS),
    ("nosuch.", None),
])
def test_completion_after_a_dot_on_a_line_being_typed(moved: Setup, typed: str, want: dict[str, int] | None) -> None:
    text = moved_with(RTT_LINE, RTT_LINE + f"        {typed}\n")
    moved.change_moved(text)
    items = complete(moved.c, moved.moved, place(text, f"        {typed}\n", plus=8 + len(typed)), dot=True)
    if want is None:
        assert items == []
    else:
        assert_members(items, want)


def test_completion_elsewhere_in_a_method(srv: Setup) -> None:
    items = complete(srv.c, srv.probe, place(PROBE, '        print("probe done"', plus=8))
    got = by_label(items)
    for label, kind in {"Probe": 7, "ping": 3, "tcping": 3, "Duration": 7, "IP": 7,
                        "return": 14, "if": 14, "for": 14, "import": 14,
                        "wait": 14, "retry": 14, "only": 14, "watch": 14, "alert": 14,
                        "change": 14}.items():
        assert label in got, f"{label} not offered"
        assert got[label]["kind"] == kind, got[label]
    # contract unclear: `every` is here both a statement word and a local of another method (which
    # the limit allows to be offered); one label only, so its kind is not checked.
    assert "every" in got
    # the names the file gives: methods, fields, parameters, locals, imports
    for label in ("check", "watcher", "limit", "devices", "host", "hosts", "cap", "rtt", "gap", "json", "Tools"):
        assert label in got, f"{label} not offered"
    assert "rule" not in got and "on" not in got


def test_completion_elsewhere_on_a_new_blank_line_of_a_method(moved: Setup) -> None:
    text = moved_with(RTT_LINE, RTT_LINE + "        \n")
    moved.change_moved(text)
    got = by_label(complete(moved.c, moved.moved, place(text, RTT_LINE + "        \n", plus=len(RTT_LINE) + 8)))
    for label in ("Moved", "look", "size", "rtt", "host", "ping", "retry", "every", "return"):
        assert label in got, f"{label} not offered"
    assert got["Moved"]["kind"] == 7 and got["ping"]["kind"] == 3 and got["retry"]["kind"] == 14
    assert "rule" not in got and "on" not in got


def test_completion_in_the_body_of_a_class(moved: Setup) -> None:
    text = moved_with(SIZE_LINE, SIZE_LINE + "    \n")
    moved.change_moved(text)
    got = by_label(complete(moved.c, moved.moved, place(text, SIZE_LINE + "    \n", plus=len(SIZE_LINE) + 4)))
    assert got.get("rule", {}).get("kind") == 14, "rule not offered in the body of a class"
    assert got.get("on", {}).get("kind") == 14, "on not offered in the body of a class"
    for w in ("wait", "retry", "every", "only", "watch", "alert", "change"):
        assert w not in got, f"{w} offered in the body of a class"
    assert "Moved" in got and "ping" in got


@pytest.mark.parametrize(("needle", "word", "plus"), [
    ('"probe done"', "done", 0),
    ("# a comment about the probe", "about", 0),
    ("print(\"probe done\", 42)", "42", 1),
])
def test_completion_inside_text_comment_number_is_empty(srv: Setup, needle: str, word: str, plus: int) -> None:
    assert complete(srv.c, srv.probe, place(PROBE, needle, word, plus)) == []


def test_completion_in_a_file_with_a_mistake_is_a_list(srv: Setup) -> None:
    items = complete(srv.c, srv.broken, place(BROKEN, "print(ping(", "print"))
    assert "ping" in by_label(items) and "retry" in by_label(items)


# =============================================================================================
# 4. Go to the definition
# =============================================================================================


def assert_at(result: Any, path: Path, text: str, needle: str, word: str) -> None:
    assert isinstance(result, dict), f"one location was expected, got {result!r}"
    assert path_of(result["uri"]) == norm(path), result
    assert result["range"] == word_range(text, needle, word), result


DEFINITIONS = [
    ("gap: float = rtt.value", "rtt", "rtt: Duration = 5s", "rtt"),  # a local
    ("print(host, hosts", "host", "def check(self, host", "host"),  # a parameter
    ("gap, self.limit)", "limit", "limit: Rate = 20Mbps", "limit"),  # a field
    ("ok: bool = pr.check(", "check", "def check(self", "check"),  # a method
    ("pr: Probe = Probe()", "= Probe", "class Probe:", "Probe"),  # a class
    ("print(every, where)", "every", "every: int = 3", "every"),  # a local named as a statement word
]


@pytest.mark.parametrize(("needle", "word", "dneedle", "dword"), DEFINITIONS, ids=[d[1] for d in DEFINITIONS])
def test_definition_in_the_same_file(srv: Setup, needle: str, word: str, dneedle: str, dword: str) -> None:
    pos = place(PROBE, needle, word, plus=2 if word.startswith("= ") else 0)
    assert_at(define(srv.c, srv.probe, pos), srv.probe, PROBE, dneedle, dword)


def test_definition_in_another_file_of_the_folder(srv: Setup) -> None:
    r = define(srv.c, srv.probe, place(PROBE, "n: int = Tools.double(2)", "double"))
    assert_at(r, srv.netlib, NETLIB, "def double(", "double")
    r = define(srv.c, srv.probe, place(PROBE, "n: int = Tools.double(2)", "Tools"))
    assert_at(r, srv.netlib, NETLIB, "class Tools:", "Tools")


@pytest.mark.parametrize(("needle", "word"), [
    ("print(ping(192.0.2.1, count=2))", "ping"),  # a built-in name
    ('json.loads("{}")', "json"),  # a Python package
    # ('json.loads("{}")', "loads") moved out: it answers since DESIGN.md 90.59 (L-D13), see below
    ("retry 3 every 5s", "retry"),  # a statement word
    ("rtt: Duration = 5s", "5s"),  # a literal
    ("return host in", "return"),  # a keyword
    ("# a comment about the probe", "comment"),
    ('"probe done"', "done"),
])
def test_definition_null(srv: Setup, needle: str, word: str) -> None:
    assert define(srv.c, srv.probe, place(PROBE, needle, word)) is None


@pytest.mark.skipif(sys.version_info[:2] != (3, 15), reason="[E] depends on the 3.15 standard library")
def test_definition_into_the_standard_library(srv: Setup) -> None:
    """DESIGN.md 90.59, L-D13: null in 0.2.0, the source file of the engine in part 6 [E]."""
    import sysconfig
    path = Path(sysconfig.get_path("stdlib")) / "json" / "__init__.py"
    lines = path.read_bytes().decode("utf-8").replace("\r\n", "\n").split("\n")
    found = [i for i, s in enumerate(lines) if s.startswith("def loads(")]
    assert len(found) == 1, found
    col = lines[found[0]].index("loads")
    r = define(srv.c, srv.probe, place(PROBE, 'json.loads("{}")', "loads"))
    assert isinstance(r, dict), f"one location was expected, got {r!r}"
    assert path_of(r["uri"]) == norm(path), r
    assert r["range"] == {"start": {"line": found[0], "character": col}, "end": {"line": found[0], "character": col + 5}}, r


def test_definition_in_a_file_with_a_wrong_type(srv: Setup) -> None:
    """The check of a wrong type reached the type checker, so the definition is known."""
    assert_at(define(srv.c, srv.broken, place(BROKEN, "5s, x)", "x")), srv.broken, BROKEN, 'x: int = "a"', "x")


def test_definition_follows_inserted_lines(moved: Setup) -> None:
    text = moved_with(RTT_LINE, "        # one\n        # two\n" + RTT_LINE)
    moved.change_moved(text)
    assert_at(define(moved.c, moved.moved, place(text, "return rtt", "rtt")), moved.moved, text, RTT_LINE, "rtt")
    assert_at(define(moved.c, moved.moved, place(text, "print(m.look", "look")), moved.moved, text, "def look", "look")
    assert_at(define(moved.c, moved.moved, place(text, "= Moved()", "Moved")), moved.moved, text, "class Moved:", "Moved")


def test_definition_on_a_changed_line_and_of_a_changed_definition(moved: Setup) -> None:
    text = moved_with(PRINT_LINE, "        print(rtt, host, self.size, 1)\n")
    moved.change_moved(text)
    assert define(moved.c, moved.moved, place(text, "print(rtt, host", "rtt")) is None
    assert define(moved.c, moved.moved, place(text, "print(rtt, host", "host")) is None
    text = moved_with(RTT_LINE, "        rtt: Duration = 6s\n")
    moved.change_moved(text)
    # the defining line changed: no place; the hover of the unchanged use still has its type
    assert define(moved.c, moved.moved, place(text, "return rtt", "rtt")) is None
    check_type(hover(moved.c, moved.moved, place(text, "return rtt", "rtt")), True, "rtt: Duration")


# =============================================================================================
# Everywhere
# =============================================================================================


def test_file_not_open_and_place_outside_the_text(srv: Setup) -> None:
    other = srv.folder / "NotOpen.bogo"
    other.write_text(MOVED.replace("Moved", "NotOpen"), encoding="utf-8")
    pos = place(MOVED, "return rtt", "rtt")
    assert hover(srv.c, other, pos) is None
    assert complete(srv.c, other, pos) == []
    assert complete(srv.c, other, pos, dot=True) == []
    assert define(srv.c, other, pos) is None
    n = len(MOVED.split("\n"))
    for far in ((n + 50, 0), (0, 500), (pos[0], 500)):
        assert hover(srv.c, srv.moved, far) is None
        assert complete(srv.c, srv.moved, far) == []
        assert define(srv.c, srv.moved, far) is None


def test_answers_do_not_wait_for_a_running_check(srv: Setup) -> None:
    """A save starts a check at once; a hover asked right after it is answered before the check ends."""
    c = srv.c
    srv.change_moved(MOVED)
    start = c.count()
    c.save(srv.moved)
    rid = c.ask("textDocument/hover", {"textDocument": {"uri": srv.moved.as_uri()},
                                       "position": dict(zip(("line", "character"), place(MOVED, "return rtt", "rtt")))})
    answer = c.reply(rid, WAIT, start)
    assert "__bogo_" not in json.dumps(answer)
    assert c.published(srv.moved, None, start) == []
    i_answer = c.index_of(lambda m: m.get("id") == rid and "method" not in m)
    i_publish = start + next(i for i, m in enumerate(c.since(start)) if is_publish(srv.moved)(m))
    # contract unclear: it does not give a time; the answer is read as due before the end of a
    # check that started before it was asked.
    assert i_answer < i_publish, "the hover waited for the check"
    check_type(answer["result"], True, "rtt: Duration")


# =============================================================================================
# Plain text: an editor that does not say it takes markdown
# =============================================================================================


PLAIN = moved_with(RTT_LINE + PRINT_LINE,
                   RTT_LINE + "        retry 2 every 7s:\n            print(rtt, host, self.size, ping)\n"
                   ).replace("Moved", "Plain")


@pytest.fixture(scope="module")
def plain(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Client, Path]]:
    folder = tmp_path_factory.mktemp("plain")
    p = folder / "Plain.bogo"
    p.write_text(PLAIN, encoding="utf-8")
    with server(folder, {}) as c:
        c.open(p, PLAIN, 1)
        assert c.published(p, 1) == []
        c.status()
        yield c, p


def test_plain_text_hover_has_no_markdown(plain: tuple[Client, Path]) -> None:
    c, p = plain
    h = hover(c, p, place(PLAIN, "retry 2 every 7s", "retry"))
    check_statement_word(value_of(h, False), False, "8.3")
    h = hover(c, p, place(PLAIN, "retry 2 every 7s", "7s"))
    check_literal(value_of(h, False), False, "7s", "Duration")
    h = hover(c, p, place(PLAIN, "self.size, ping)", "ping"))
    check_builtin(value_of(h, False), False, "ping")
    h = hover(c, p, place(PLAIN, "return rtt", "rtt"))
    check_type(h, False, "rtt: Duration")
    for v in (value_of(h, False),):
        assert "`" not in v
