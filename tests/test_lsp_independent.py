"""Independent tests of the language server `bogo lsp` (0.2.0, part 2: the server core).

Written from the contract of part 2 alone (it refines DESIGN.md 89.3, 89.4 and 89.21), before
reading the server's code or its own tests. The expected marks are computed here from
`bogo check --json`, by the rule of editors/vscode/lib.js (diagText, toRange, utf16).

Every wait has a timeout, so a broken server makes a test fail, never hang. Every server is ended
in a `finally`, with its children. Nothing here contacts anything but this machine.
"""
from __future__ import annotations

import functools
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
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import url2pathname

import pytest

import bogolang
from conftest import in_main

LSP = [sys.executable, "-m", "bogolang", "lsp"]
BOGO = [sys.executable, "-m", "bogolang"]
WIN = sys.platform == "win32"
CHECK_WAIT = 120.0  # the first check starts a worker and fills mypy's cache
WAIT = 20.0
END_WAIT = 15.0  # time given to the server to end when the contract says it ends
FAST = {"checkDelay": 100}
OUT_HEADER = re.compile(rb"Content-Length: (\d+)\r\n\r\n")  # the server's own header, exactly

Msg = dict[str, Any]


# =============================================================================================
# Processes
# =============================================================================================


def norm(p: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(p)))


def path_of(uri: str) -> str:
    """The normalised path of a file: address, or "" for any other kind."""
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
    try:  # a zombie is not running
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return True


def gone(pid: int, within: float = 5.0) -> bool:
    end = time.monotonic() + within
    while alive(pid):
        if time.monotonic() > end:
            return False
        time.sleep(0.2)
    return True


def kill_pid(pid: int) -> None:
    if WIN:
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, timeout=30)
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
        kw["start_new_session"] = True  # so the whole group can be killed
    return subprocess.Popen(cmd, cwd=cwd, **kw)


# =============================================================================================
# The client
# =============================================================================================


class Client:
    """A small LSP client on `bogo lsp`. It keeps every raw byte of the standard output and
    notes in `faults` anything there that is not an exact frame of the server."""

    def __init__(self, cwd: Path) -> None:
        self.proc = start(LSP, cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.raw = bytearray()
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

    # -- reading ------------------------------------------------------------------------------
    def _drain(self) -> None:
        assert self.proc.stderr is not None
        while chunk := self.proc.stderr.read1(4096):
            self.err += chunk

    def _read(self) -> None:
        assert self.proc.stdout is not None
        buf = b""
        broken = False
        while chunk := self.proc.stdout.read1(65536):
            with self.cond:
                self.raw += chunk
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
                if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
                    self.faults.append(f"not a JSON-RPC 2.0 message: {body[:200]!r}")
                with self.cond:
                    self.msgs.append(msg)
                    self.cond.notify_all()
        if buf and not broken:
            self.faults.append(f"bytes left on the output that are no whole frame: {buf[:200]!r}")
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

    # -- writing ------------------------------------------------------------------------------
    def write(self, data: bytes) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    @staticmethod
    def frame(obj: Msg, extra: bytes = b"") -> bytes:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")  # letters outside ASCII as bytes
        return b"Content-Length: %d\r\n%s\r\n" % (len(body), extra) + body

    def send(self, obj: Msg, extra: bytes = b"") -> None:
        self.write(self.frame(obj, extra))

    def ask(self, method: str, params: Any = None) -> int:
        self.next_id += 1
        msg: Msg = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)
        return self.next_id

    def reply(self, rid: int | str, timeout: float = WAIT, start: int = 0) -> Msg:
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

    # -- the protocol -------------------------------------------------------------------------
    def initialize(self, opts: Any = None, pid: int | None = None) -> Msg:
        params: Msg = {"processId": os.getpid() if pid is None else pid, "rootUri": None, "capabilities": {}}
        if opts is not None:
            params["initializationOptions"] = opts
        r = self.request("initialize", params)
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

    def worker_after_check(self) -> int:
        w = self.status()["worker"]
        assert isinstance(w, int) and not isinstance(w, bool), f"no worker alive after a check: {w!r}"
        return w

    def open(self, path: Path, text: str, version: int = 1) -> None:
        self.notify("textDocument/didOpen", open_params(path, text, version))

    def change(self, path: Path, text: str, version: int) -> None:
        self.notify("textDocument/didChange", change_params(path, text, version))

    def save(self, path: Path) -> None:
        self.notify("textDocument/didSave", {"textDocument": {"uri": path.as_uri()}})

    def close(self, path: Path) -> None:
        self.notify("textDocument/didClose", {"textDocument": {"uri": path.as_uri()}})

    def published(self, path: Path, version: int | None = None, start: int = 0,
                  timeout: float = CHECK_WAIT) -> list[Msg]:
        p = norm(path)

        def ok(m: Msg) -> bool:
            if m.get("method") != "textDocument/publishDiagnostics":
                return False
            prm = m.get("params") or {}
            return path_of(prm.get("uri", "")) == p and (version is None or prm.get("version") == version)

        got = self.wait_for(ok, timeout, start, f"publishDiagnostics for {path.name} version {version}")
        return got["params"]["diagnostics"]

    def publishes(self, path: Path, start: int = 0) -> list[Msg]:
        p = norm(path)
        return [m["params"] for m in self.since(start) if m.get("method") == "textDocument/publishDiagnostics"
                and path_of((m.get("params") or {}).get("uri", "")) == p]

    # -- the end ------------------------------------------------------------------------------
    def wait_exit(self, timeout: float = END_WAIT) -> int:
        try:
            return self.proc.wait(timeout)
        except subprocess.TimeoutExpired:
            pytest.fail(f"the server did not end within {timeout} s" + self.tail())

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


def open_params(path: Path, text: str, version: int) -> Msg:
    return {"textDocument": {"uri": path.as_uri(), "languageId": "bogolang", "version": version, "text": text}}


def change_params(path: Path, text: str, version: int) -> Msg:
    return {"textDocument": {"uri": path.as_uri(), "version": version}, "contentChanges": [{"text": text}]}


def notification(method: str, params: Msg) -> Msg:
    return {"jsonrpc": "2.0", "method": method, "params": params}


@contextmanager
def server(cwd: Path, opts: Any = FAST, pid: int | None = None, init: bool = True) -> Iterator[Client]:
    c = Client(cwd)
    try:
        if init:
            c.initialize(opts, pid)
        yield c
        c.kill()
        assert not c.faults, f"the standard output held something else than exact frames: {c.faults}"
    finally:
        c.kill()


@pytest.fixture(scope="module")
def shared(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Client]:
    """One server for the tests that leave it running."""
    with server(tmp_path_factory.mktemp("shared")) as c:
        yield c


def error_code(r: Msg) -> Any:
    assert "error" in r, f"an error was expected: {r}"
    return r["error"].get("code")


# =============================================================================================
# Programs and the expected marks
# =============================================================================================


def clean(name: str) -> str:
    return in_main("n: int = 1\nprint(n)\n", name=name)


def wrong(name: str) -> str:
    """A wrong type at line 5, after an emoji on the same line."""
    return in_main('s: str = "\U0001F600"; x: int = "a"\nprint(s, x)\n', name=name)


def rule(name: str) -> str:
    """A Bogolang rule: code outside a class."""
    return f"edition 2027\nx: int = 1\nclass {name}:\n    @staticmethod\n    def main(args: list[str]) -> None:\n        print(x)\n"


def warn(name: str) -> str:
    """The warning of rule 7.3.1: a Rate compared with a Duration."""
    return in_main("b: bool = 20Mbps == 5s\nprint(b)\n", name=name)


def utf16(text: str, col: int) -> int:
    """lib.js utf16: a column counted in characters, as UTF-16 units."""
    units = chars = 0
    for ch in text:
        if chars >= col:
            break
        units += 2 if ord(ch) > 0xFFFF else 1
        chars += 1
    return units + max(0, col - chars)


def mark(d: Msg, text: str) -> Msg:
    """One line of `bogo check --json` as the extension turns it (lib.js diagText and toRange)."""
    lines = re.split(r"\r\n|\r|\n", text)
    last = max(0, len(lines) - 1)
    sl = min(max(0, d["line"] - 1), last)
    el = min(max(sl, d.get("end_line", d["line"]) - 1), last)
    sc = utf16(lines[sl], max(0, d["col"] - 1))
    ec = utf16(lines[el], max(0, d["end_col"]))
    if el == sl and ec <= sc:
        ec = sc + 1
    return {
        "range": {"start": {"line": sl, "character": sc}, "end": {"line": el, "character": ec}},
        "severity": 1 if d["level"] == "error" else 2,
        "source": "bogolang",
        "message": d["message"] + ("\n" + d["hint"] if d.get("hint") else ""),
    }


def marks(stdout: bytes, texts: dict[str, str], rename: Callable[[str], str] = norm) -> dict[str, list[Msg]]:
    out: dict[str, list[Msg]] = {}
    for line in stdout.decode("utf-8").splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        f = rename(d["file"])
        text = texts[f] if f in texts else Path(d["file"]).read_text(encoding="utf-8")
        out.setdefault(f, []).append(mark(d, text))
    return out


@functools.cache
def expected(path: Path, text: str) -> list[Msg]:
    """The marks of `bogo check --json --stdin PATH` for this text, for PATH itself."""
    r = subprocess.run([*BOGO, "check", "--json", "--stdin", str(path)], input=text.encode("utf-8"),
                       cwd=path.parent, capture_output=True, timeout=300)
    assert r.returncode in (0, 1), r.stderr.decode("utf-8", "replace")
    return marks(r.stdout, {norm(path): text}).get(norm(path), [])


def key(ds: list[Msg]) -> list[str]:
    """The four fields the contract names, in a fixed order. Other fields are not compared."""
    # contract unclear: it names message, severity, source and range; other fields (a code) are
    # not forbidden, so they are not compared.
    return sorted(json.dumps({k: d.get(k) for k in ("range", "severity", "source", "message")}, sort_keys=True)
                  for d in ds)


def same(got: list[Msg], want: list[Msg]) -> None:
    assert key(got) == key(want)


# =============================================================================================
# 0. The expected marks themselves (no server needed)
# =============================================================================================


def test_expected_marks_follow_the_rule_of_the_extension(tmp_path: Path) -> None:
    """The rule of lib.js computed here, checked by hand on the emoji line."""
    p = tmp_path / "Emoji.bogo"
    want = expected(p, wrong("Emoji"))
    assert len(want) == 1
    # line 5: 8 spaces, then `s: str = "<emoji>"; x: int = ` (23 characters), then "a" at column 32.
    # One emoji is two UTF-16 units, so the zero-based start is 32 and the end 35.
    assert want[0]["range"] == {"start": {"line": 4, "character": 32}, "end": {"line": 4, "character": 35}}
    assert want[0]["severity"] == 1
    assert expected(tmp_path / "Clean.bogo", clean("Clean")) == []


# =============================================================================================
# 1. The frame
# =============================================================================================


def test_answer_header_is_exact_bytes(shared: Client) -> None:
    """The first bytes are an exact header with \\r\\n\\r\\n; no line end turned into two signs."""
    shared.status()
    raw = bytes(shared.raw)
    m = OUT_HEADER.match(raw)
    assert m, raw[:80]
    assert b"\r\r\n" not in raw
    assert not shared.faults


def test_content_length_counts_bytes(shared: Client) -> None:
    """A body with letters outside ASCII and an emoji: the length is in bytes. Two frames sent in one
    write: if the server counted characters it would lose the second one."""
    first = {"jsonrpc": "2.0", "id": "bytes-1", "method": "bogolang/noSuchThing",
             "params": {"text": "café à la gare \U0001F600 中"}}
    second = {"jsonrpc": "2.0", "id": "bytes-2", "method": "bogolang/status"}
    start = shared.count()
    shared.write(shared.frame(first) + shared.frame(second))
    assert error_code(shared.reply("bytes-1", start=start)) == -32601
    assert "result" in shared.reply("bytes-2", start=start)


def test_content_type_line_is_accepted(shared: Client) -> None:
    start = shared.count()
    shared.send({"jsonrpc": "2.0", "id": "typed", "method": "bogolang/status"},
                extra=b"Content-Type: application/vscode-jsonrpc; charset=utf-8\r\n")
    assert "result" in shared.reply("typed", start=start)


# =============================================================================================
# 2. The life of the server
# =============================================================================================


def test_capabilities_and_server_info_are_exact(shared: Client) -> None:
    r = shared.init_result
    assert r is not None
    # Since part 3 (DESIGN.md 89.24) the server also offers hover, completion and definition.
    assert r["capabilities"] == {"positionEncoding": "utf-16",
                                 "textDocumentSync": {"openClose": True, "change": 1, "save": True},
                                 "hoverProvider": True,
                                 "completionProvider": {"triggerCharacters": ["."]},
                                 "definitionProvider": True}
    assert r["serverInfo"] == {"name": "bogolang", "version": bogolang.__version__}


def test_second_initialize_is_refused(shared: Client) -> None:
    r = shared.request("initialize", {"processId": os.getpid(), "rootUri": None, "capabilities": {}})
    assert error_code(r) == -32600
    assert "result" in shared.request("bogolang/status")


def test_unknown_request_gets_method_not_found_with_its_id(shared: Client) -> None:
    r = shared.request("textDocument/noSuchRequest", {})
    assert error_code(r) == -32601
    start = shared.count()
    shared.send({"jsonrpc": "2.0", "id": "text-id", "method": "noSuch/thing"})
    assert error_code(shared.reply("text-id", start=start)) == -32601


def test_unknown_notifications_and_cancel_are_ignored(shared: Client) -> None:
    start = shared.count()
    shared.notify("noSuch/notification", {"a": 1})
    shared.notify("$/cancelRequest", {"id": 12345})
    shared.notify("$/noSuchThing", {})
    shared.notify("$/setTrace", {"value": "off"})
    rid = shared.ask("bogolang/status")
    shared.reply(rid, start=start)
    answers = [m for m in shared.since(start) if "method" not in m]
    assert [m.get("id") for m in answers] == [rid], answers


def test_bytes_that_are_not_json_give_parse_error_and_the_server_goes_on(shared: Client) -> None:
    body = b"{this is not json"
    start = shared.count()
    shared.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
    m = shared.wait_for(lambda m: "method" not in m and (m.get("error") or {}).get("code") == -32700,
                        WAIT, start, "error -32700")
    assert "id" in m and m["id"] is None, m
    assert "result" in shared.request("bogolang/status")


def test_any_request_before_initialize_is_refused(tmp_path: Path) -> None:
    with server(tmp_path, init=False) as c:
        assert error_code(c.request("bogolang/status")) == -32002
        assert error_code(c.request("textDocument/noSuchRequest", {})) == -32002
        assert "result" in c.initialize(FAST)
        assert "result" in c.request("bogolang/status")


def _open_clean_and_get_worker(c: Client, folder: Path, name: str = "Alive") -> int:
    p = folder / f"{name}.bogo"
    p.write_text(clean(name), encoding="utf-8")
    c.open(p, clean(name))
    assert c.published(p, 1) == []
    return c.worker_after_check()


def test_shutdown_then_exit_ends_with_code_0_and_no_worker_left(tmp_path: Path) -> None:
    with server(tmp_path) as c:
        w = _open_clean_and_get_worker(c, tmp_path)
        r = c.request("shutdown")
        assert "result" in r and r["result"] is None, r
        assert error_code(c.request("bogolang/status")) == -32600
        assert error_code(c.request("textDocument/noSuchRequest", {})) == -32600
        assert error_code(c.request("shutdown")) == -32600
        c.notify("exit")
        assert c.wait_exit() == 0
        assert gone(w), f"the worker {w} is still running"


def test_exit_without_shutdown_ends_with_code_1_and_no_worker_left(tmp_path: Path) -> None:
    with server(tmp_path) as c:
        w = _open_clean_and_get_worker(c, tmp_path)
        c.notify("exit")
        assert c.wait_exit() == 1
        assert gone(w), f"the worker {w} is still running"


def test_end_of_input_ends_with_code_1_and_no_worker_left(tmp_path: Path) -> None:
    with server(tmp_path) as c:
        w = _open_clean_and_get_worker(c, tmp_path)
        assert c.proc.stdin is not None
        c.proc.stdin.close()
        assert c.wait_exit() == 1
        assert gone(w), f"the worker {w} is still running"


def test_end_of_input_after_shutdown_ends_with_code_0(tmp_path: Path) -> None:
    with server(tmp_path) as c:
        r = c.request("shutdown")
        assert "result" in r and r["result"] is None
        assert c.proc.stdin is not None
        c.proc.stdin.close()
        assert c.wait_exit() == 0


def test_header_without_content_length_ends_with_code_1_and_no_worker_left(tmp_path: Path) -> None:
    with server(tmp_path) as c:
        w = _open_clean_and_get_worker(c, tmp_path)
        body = b'{"jsonrpc": "2.0", "id": 99, "method": "bogolang/status"}'
        c.write(b"Content-Type: application/vscode-jsonrpc; charset=utf-8\r\n\r\n" + body)
        # contract unclear: it does not say how soon the server ends; END_WAIT seconds are given.
        assert c.wait_exit() == 1
        assert gone(w), f"the worker {w} is still running"


def test_server_ends_when_the_process_of_the_client_is_gone(tmp_path: Path) -> None:
    helper = start([sys.executable, "-c", "import time; time.sleep(600)"])
    try:
        with server(tmp_path, pid=helper.pid) as c:
            w = _open_clean_and_get_worker(c, tmp_path)
            assert c.proc.poll() is None, "the server ended while the client process was alive"
            kill_tree(helper)  # ended and reaped, so it is not a zombie
            t0 = time.monotonic()
            # The contract gives 10 s; 2 s more are given for a slow test machine.
            code = c.wait_exit(12.0)
            assert code == 1
            assert time.monotonic() - t0 <= 12.0
            assert gone(w), f"the worker {w} is still running"
    finally:
        kill_tree(helper)


def test_initialization_options_that_are_not_an_object_are_ignored(tmp_path: Path) -> None:
    # contract unclear: it speaks of a wrong kind of VALUE; options that are not an object at all are
    # read here as ignored too, the server answering as usual.
    with server(tmp_path, opts=[1, 2]) as c:
        assert c.init_result is not None and "capabilities" in c.init_result
        assert "result" in c.request("bogolang/status")


# =============================================================================================
# 3 and 4. The texts and the mistakes
# =============================================================================================


def test_clean_open_text_publishes_empty_list_though_the_disk_holds_a_mistake(shared: Client, tmp_path: Path) -> None:
    p = tmp_path / "CleanOne.bogo"
    p.write_text(wrong("CleanOne"), encoding="utf-8")
    shared.open(p, clean("CleanOne"), 3)
    assert shared.published(p, 3) == []
    shared.close(p)


def test_wrong_type_of_the_unsaved_text_with_utf16_columns(shared: Client, tmp_path: Path) -> None:
    """The disk holds a clean text; the open text holds a wrong type after an emoji."""
    p = tmp_path / "Wrong.bogo"
    p.write_text(clean("Wrong"), encoding="utf-8")
    text = wrong("Wrong")
    shared.open(p, text, 1)
    got = shared.published(p, 1)
    want = expected(p, text)
    assert want and want[0]["range"]["start"]["character"] == 32
    same(got, want)
    shared.close(p)


def test_mistake_of_a_bogolang_rule(shared: Client, tmp_path: Path) -> None:
    p = tmp_path / "Rule.bogo"
    p.write_text(rule("Rule"), encoding="utf-8")
    shared.open(p, rule("Rule"), 1)
    want = expected(p, rule("Rule"))
    assert want and want[0]["severity"] == 1
    same(shared.published(p, 1), want)
    shared.close(p)


def test_warning_has_severity_2_and_the_hint_on_a_new_line(shared: Client, tmp_path: Path) -> None:
    p = tmp_path / "Warn.bogo"
    p.write_text(warn("Warn"), encoding="utf-8")
    shared.open(p, warn("Warn"), 1)
    want = expected(p, warn("Warn"))
    assert [d["severity"] for d in want] == [2]
    assert "\n" in want[0]["message"]
    same(shared.published(p, 1), want)
    shared.close(p)


def test_a_change_that_cures_the_mistake_publishes_an_empty_list_after_the_delay(shared: Client, tmp_path: Path) -> None:
    p = tmp_path / "Cure.bogo"
    p.write_text(wrong("Cure"), encoding="utf-8")
    shared.open(p, wrong("Cure"), 1)
    assert shared.published(p, 1) != []
    start = shared.count()
    t0 = time.monotonic()
    shared.change(p, clean("Cure"), 2)
    assert shared.published(p, 2, start) == []
    assert time.monotonic() - t0 >= 0.1, "published before checkDelay (100 ms) had passed"
    shared.close(p)


def test_two_open_files_the_imported_one_holds_the_mistake(shared: Client, tmp_path: Path) -> None:
    folder = tmp_path / "two"
    mirror = tmp_path / "mirror"
    folder.mkdir()
    mirror.mkdir()
    main = in_main("n: int = Helper.value()\nprint(n)\n", top="from helper import Helper\n", name="Main")
    good = "edition 2027\nclass Helper:\n    @staticmethod\n    def value() -> int:\n        return 1\n"
    bad = "edition 2027\nclass Helper:\n    @staticmethod\n    def value() -> int:\n        return \"x\"\n"
    (folder / "Main.bogo").write_text(main, encoding="utf-8")
    (folder / "helper.bogo").write_text(good, encoding="utf-8")
    # The expected marks: the same texts on a disk of their own, checked from Main.
    (mirror / "Main.bogo").write_text(main, encoding="utf-8")
    (mirror / "helper.bogo").write_text(bad, encoding="utf-8")
    r = subprocess.run([*BOGO, "check", "--json", "Main.bogo"], cwd=mirror, capture_output=True, timeout=300)
    want = marks(r.stdout, {}, lambda f: norm(folder / Path(f).name))
    want_helper = want.get(norm(folder / "helper.bogo"), [])
    assert want_helper and norm(folder / "Main.bogo") not in want

    hp, mp = folder / "helper.bogo", folder / "Main.bogo"
    shared.open(hp, bad, 1)
    same(shared.published(hp, 1), want_helper)
    start = shared.count()
    shared.open(mp, main, 1)
    assert shared.published(mp, 1, start) == []
    # contract unclear: the version carried for the OTHER file is not checked here.
    same(shared.published(hp, None, start), want_helper)
    shared.close(mp)
    shared.close(hp)


def test_did_close_publishes_an_empty_list_and_drops_the_text(shared: Client, tmp_path: Path) -> None:
    p = tmp_path / "Closed.bogo"
    p.write_text(rule("Closed"), encoding="utf-8")
    before = shared.status()["open"]
    shared.open(p, rule("Closed"), 1)
    assert shared.published(p, 1) != []
    assert shared.status()["open"] == before + 1
    start = shared.count()
    shared.close(p)
    assert shared.published(p, None, start, WAIT) == []
    assert shared.status()["open"] == before


def test_a_file_that_is_not_bogo_and_an_address_that_is_not_file_are_ignored(shared: Client, tmp_path: Path) -> None:
    txt = tmp_path / "notes.txt"
    txt.write_text(rule("notes"), encoding="utf-8")
    before = shared.status()["open"]
    start = shared.count()
    shared.open(txt, rule("notes"), 1)
    shared.notify("textDocument/didOpen", {"textDocument": {"uri": "untitled:Untitled-1.bogo", "languageId": "bogolang",
                                                            "version": 1, "text": rule("Untitled")}})
    assert shared.status()["open"] == before
    sentinel = tmp_path / "After.bogo"
    sentinel.write_text(clean("After"), encoding="utf-8")
    shared.open(sentinel, clean("After"), 1)
    assert shared.published(sentinel, 1, start) == []
    pubs = [m["params"]["uri"] for m in shared.since(start) if m.get("method") == "textDocument/publishDiagnostics"]
    assert txt.as_uri() not in pubs and "untitled:Untitled-1.bogo" not in pubs
    assert not any(path_of(u) == norm(txt) or u.startswith("untitled:") for u in pubs), pubs
    shared.close(sentinel)


def test_fast_changes_publish_the_newest_text_only(shared: Client, tmp_path: Path) -> None:
    """didOpen and two changes in one write: the check of version 1 starts at once, but its text
    has changed, so only version 3 is published."""
    p = tmp_path / "Quick.bogo"
    p.write_text(clean("Quick"), encoding="utf-8")
    start = shared.count()
    # contract unclear: this reads 4 as saying the server keeps reading while a check runs, so it
    # knows of versions 2 and 3 before the check of version 1 ends.
    shared.write(Client.frame(notification("textDocument/didOpen", open_params(p, wrong("Quick"), 1)))
                 + Client.frame(notification("textDocument/didChange", change_params(p, rule("Quick"), 2)))
                 + Client.frame(notification("textDocument/didChange", change_params(p, warn("Quick"), 3))))
    same(shared.published(p, 3, start), expected(p, warn("Quick")))
    time.sleep(1.0)
    assert [x.get("version") for x in shared.publishes(p, start)] == [3]
    shared.close(p)


def test_wrong_kinds_of_options_are_ignored_and_the_default_delay_holds(tmp_path: Path) -> None:
    """checkDelay given as a text: the default of 1000 ms holds. Changes 200 ms apart are checked
    once, about 1 s after the last."""
    opts = {"checkDelay": "50", "workerChecks": True, "workerMemoryMB": "1"}
    with server(tmp_path, opts=opts) as c:
        p = tmp_path / "Slow.bogo"
        p.write_text(clean("Slow"), encoding="utf-8")
        c.open(p, clean("Slow"), 1)
        assert c.published(p, 1) == []
        start = c.count()
        c.change(p, rule("Slow"), 2)
        time.sleep(0.2)
        c.change(p, warn("Slow"), 3)
        time.sleep(0.2)
        t_last = time.monotonic()
        c.change(p, wrong("Slow"), 4)
        same(c.published(p, 4, start), expected(p, wrong("Slow")))
        assert time.monotonic() - t_last >= 0.9, "checked before the default delay of 1000 ms"
        assert [x.get("version") for x in c.publishes(p, start)] == [4]
        # A wrong kind of workerChecks or workerMemoryMB cannot be seen from here: a worker may be
        # replaced for its memory under the default too. The server must only go on.
        assert "result" in c.request("bogolang/status")


# =============================================================================================
# 5 and 6. The worker and bogolang/status
# =============================================================================================


def test_status_has_the_shape_of_the_contract(shared: Client, tmp_path: Path) -> None:
    s0 = shared.status()
    assert set(s0) == {"worker", "workerStarts", "checks", "open"}
    for k in ("workerStarts", "checks", "open"):
        assert type(s0[k]) is int and s0[k] >= 0, s0
    assert s0["worker"] is None or (type(s0["worker"]) is int and s0["worker"] > 0), s0
    p = tmp_path / "Count.bogo"
    p.write_text(clean("Count"), encoding="utf-8")
    shared.open(p, clean("Count"), 1)
    assert shared.published(p, 1) == []
    s1 = shared.status()
    # contract unclear: it does not say when `checks` grows. A check whose marks were published is
    # read here as answered, so a status asked after the publish counts it.
    assert s1["checks"] >= s0["checks"] + 1
    assert s1["open"] == s0["open"] + 1
    assert s1["workerStarts"] >= 1
    assert type(s1["worker"]) is int and s1["worker"] > 0
    shared.close(p)


def test_worker_is_replaced_after_worker_checks_and_when_killed(tmp_path: Path) -> None:
    """workerChecks 2 and a long checkDelay, so only didOpen and didSave start checks (at once)."""
    with server(tmp_path, opts={"checkDelay": 60000, "workerChecks": 2}) as c:
        p = tmp_path / "Swap.bogo"
        p.write_text(clean("Swap"), encoding="utf-8")
        t0 = time.monotonic()
        c.open(p, wrong("Swap"), 1)
        same(c.published(p, 1), expected(p, wrong("Swap")))
        assert time.monotonic() - t0 < 50, "the check of didOpen did not start at once"
        s1 = c.status()
        p1 = c.worker_after_check()
        start = c.count()
        c.save(p)
        same(c.published(p, 1, start), expected(p, wrong("Swap")))
        # check 3: a change waits 60 s, but the save right after starts the check at once.
        start = c.count()
        c.change(p, rule("Swap"), 2)
        c.save(p)
        same(c.published(p, 2, start, 50), expected(p, rule("Swap")))
        s2 = c.status()
        assert s2["workerStarts"] >= s1["workerStarts"] + 1, (s1, s2)
        w = c.worker_after_check()
        assert w != p1, "the worker was not replaced after 2 checks"
        assert gone(p1, 10), f"the replaced worker {p1} is still running"

        kill_pid(w)
        assert gone(w, 10)
        # contract unclear: "at once when it ends by itself" is read as: without waiting for the
        # next check. A worker killed from outside counts as one that ended by itself.
        end = time.monotonic() + 30
        while c.status()["workerStarts"] <= s2["workerStarts"]:
            assert time.monotonic() < end, "the killed worker was not replaced at once"
            time.sleep(0.5)
        start = c.count()
        c.save(p)
        same(c.published(p, 2, start), expected(p, rule("Swap")))
        w3 = c.worker_after_check()
        assert w3 not in (p1, w)

        assert c.request("shutdown").get("result", "missing") is None
        c.notify("exit")
        assert c.wait_exit() == 0
        for pid in sorted(c.workers):
            assert gone(pid), f"the worker {pid} is still running"
