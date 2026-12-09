"""The language server, bogo lsp (DESIGN.md 89.3, 89.4): a small client talks to it over pipes.

One server is shared by the tests that check texts, with a short delay and a worker replaced
after two checks. The tests of the life of the server start servers that never check, so they
start no worker. Every server is ended in a finally, and killed with its children if it stays.
"""
from __future__ import annotations

import json
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import IO, Any

import pytest

from bogolang import lsp
from conftest import in_main

REPO = Path(__file__).resolve().parent.parent
GOOD = in_main('gw: IP = 192.0.2.1\nprint(gw)', name="Page")
BAD = in_main('gw: IP = 192.0.2.1\nspeed: Rate = gw\nprint(speed)', name="Page")
TOOLS_BAD = 'edition 2027\n"""Shared."""\n\n\nclass Tools:\n    @staticmethod\n    def double(n: int) -> int:\n        return "x"\n'
TOOLS_GOOD = TOOLS_BAD.replace('return "x"', "return 2 * n")
WAIT = 180.0  # a first check on an empty cache of the type check can take long


def _kill(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, timeout=60)
    else:
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            pass


def _frame(msg: dict[str, Any] | bytes) -> bytes:
    body = msg if isinstance(msg, bytes) else json.dumps(msg).encode("utf-8")
    return b"Content-Length: %d\r\n\r\n" % len(body) + body


class Client:
    """A server process and what it said. notes: every notification, in order."""

    def __init__(self, folder: Path, *flags: str) -> None:
        self.err_path = folder / f"lsp-err-{time.monotonic_ns()}.txt"
        self._err = open(self.err_path, "wb")
        env = {**os.environ, "PYTHONPATH": str(REPO)}
        self.proc = subprocess.Popen([sys.executable, *flags, "-m", "bogolang", "lsp"], cwd=folder, env=env,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._err,
                                     start_new_session=os.name != "nt")
        self.inbox: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self.notes: list[dict[str, Any]] = []
        self.workers: set[int] = set()
        self._id = 0
        threading.Thread(target=self._read, args=(self.proc.stdout,), daemon=True).start()

    def _read(self, out: IO[bytes]) -> None:
        while True:
            head = b""
            while not head.endswith(b"\r\n\r\n"):
                c = out.read(1)
                if not c:
                    self.inbox.put(None)
                    return
                head += c
            m = re.search(rb"Content-Length: (\d+)\r\n", head)
            assert m, head
            self.inbox.put(json.loads(out.read(int(m.group(1)))))

    def write(self, data: bytes) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self.write(_frame({"jsonrpc": "2.0", "method": method, "params": params or {}}))

    def next(self, timeout: float = WAIT) -> dict[str, Any]:
        msg = self.inbox.get(timeout=timeout)
        assert msg is not None, "the server closed its output"
        if "id" not in msg:
            self.notes.append(msg)
        return msg

    def answer(self, id: object, timeout: float = 60) -> dict[str, Any]:
        while True:
            msg = self.next(timeout)
            if msg.get("id") == id and "method" not in msg:
                return msg

    def request(self, method: str, params: Any = None) -> dict[str, Any]:
        self._id += 1
        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            msg["params"] = params
        self.write(_frame(msg))
        return self.answer(self._id)

    def status(self) -> dict[str, Any]:
        got = self.request("bogolang/status")["result"]
        if got["worker"]:
            self.workers.add(got["worker"])
        return got

    def start(self, **options: Any) -> dict[str, Any]:
        return self.request("initialize", {"processId": None, "rootUri": None, "capabilities": {},
                                           "initializationOptions": options})

    def diags(self, uri: str, after: int = 0) -> dict[str, Any]:
        """The params of the first publishDiagnostics for uri among the notes from index `after`."""
        end = time.monotonic() + WAIT
        while True:
            for n in self.notes[after:]:
                if n.get("method") == "textDocument/publishDiagnostics" and n["params"]["uri"] == uri:
                    return dict(n["params"])
            self.next(max(0.1, end - time.monotonic()))

    def close(self) -> None:
        """End the server; kill it and its children if it does not end, and any worker it started."""
        try:
            if self.proc.stdin is not None:
                self.proc.stdin.close()
            self.proc.wait(15)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if self.proc.poll() is None:
            _kill(self.proc.pid)
            self.proc.wait(30)
        for pid in self.workers:
            if lsp._alive(pid):
                _kill(pid)
        self._err.close()


def uri_of(path: Path) -> str:
    return path.resolve().as_uri()


@pytest.fixture(scope="module")
def shared(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Client, Path]]:
    folder = tmp_path_factory.mktemp("lsp")
    c = Client(folder, "-X", "importtime")
    try:
        c.start(checkDelay=50, workerChecks=2)
        c.notify("initialized")
        yield c, folder
    finally:
        c.close()


def open_text(c: Client, path: Path, text: str, version: int = 1) -> None:
    c.notify("textDocument/didOpen", {"textDocument": {"uri": uri_of(path), "languageId": "bogolang",
                                                       "version": version, "text": text}})


def check_json(folder: Path, name: str, text: str) -> list[dict[str, Any]]:
    """What bogo check --json --stdin NAME gives for the text."""
    r = subprocess.run([sys.executable, "-m", "bogolang", "check", "--json", "--stdin", name], cwd=folder,
                       env={**os.environ, "PYTHONPATH": str(REPO)}, input=text.encode("utf-8"),
                       capture_output=True, timeout=WAIT)
    return [json.loads(line) for line in r.stdout.decode("ascii").splitlines()]


# ---------------------------------------------------------------- the pure parts


def test_a_mistake_is_turned_as_the_extension_turns_it() -> None:
    d = {"file": "x", "line": 2, "col": 3, "end_col": 5, "end_line": 2, "level": "error", "message": "m", "hint": ""}
    assert lsp.diagnostic(d, "a\nbcdefg") == {
        "range": {"start": {"line": 1, "character": 2}, "end": {"line": 1, "character": 5}},
        "severity": 1, "source": "bogolang", "message": "m"}
    w = {**d, "level": "warning", "hint": "do this"}
    assert lsp.diagnostic(w, None)["message"] == "m\ndo this" and lsp.diagnostic(w, None)["severity"] == 2


def test_columns_are_counted_in_utf16_and_kept_inside_the_text() -> None:
    d = {"file": "x", "line": 1, "col": 3, "end_col": 3, "end_line": 1, "level": "error", "message": "m", "hint": ""}
    r = lsp.diagnostic(d, "\U0001F600ab")["range"]  # a sign outside the basic plane counts two
    assert (r["start"]["character"], r["end"]["character"]) == (3, 4)
    far = lsp.diagnostic({**d, "line": 9, "end_line": 9}, "one\r\ntwo")["range"]  # past the end: the last line
    assert far["start"]["line"] == far["end"]["line"] == 1
    back = lsp.diagnostic({**d, "col": 5, "end_col": 2}, "abcdef")["range"]  # an end before the start: one sign
    assert (back["start"]["character"], back["end"]["character"]) == (4, 5)


def test_only_file_addresses_of_bogo_files_are_kept(tmp_path: Path) -> None:
    f = tmp_path / "page.bogo"
    assert lsp._path(f.as_uri()) == f
    assert lsp._path(f.with_suffix(".py").as_uri()) is None
    assert lsp._path("untitled:Untitled-1") is None and lsp._path(3) is None
    if os.name == "nt":  # the form VS Code gives: the drive in small letters, its colon escaped
        assert lsp._key(lsp._path("file:///" + f.as_posix()[0].lower() + "%3A" + f.as_posix()[2:]) or "") == lsp._key(f)


def test_an_unfinished_install_is_one_mistake_and_no_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from bogolang import cli, diag, project

    # DESIGN.md 90.47, ruling R1: the editor never makes an unfinished environment again
    p = project.new(tmp_path / "proj", "demo")
    f = p.root / "main.bogo"
    ask = {"file": str(f), "texts": {str(f): GOOD}}
    for name in ("sync", "ensure_env"):
        monkeypatch.setattr(project, name, lambda *a, **k: pytest.fail("the editor started an install"))
    monkeypatch.setattr(cli, "_build", lambda *a, **k: pytest.fail("the editor started a check"))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("the editor started a process"))
    project.unfinished(p).parent.mkdir(exist_ok=True)
    project.unfinished(p).write_text("", encoding="utf-8")
    d = lsp._one(ask)["diags"]
    assert len(d) == 1 and d[0]["file"] == str((p.root / "bogo.toml").resolve())
    assert (d[0]["line"], d[0]["level"]) == (1, "error")
    assert d[0]["message"] == "the environment of this project did not finish its install"
    assert d[0]["hint"] == "Run bogo sync in a terminal: it shows why. Then save the file to check it again."
    # without the marker, and for a file outside any project, the check runs as before
    calls: list[Path] = []

    def build(file: Path, **k: object) -> object:
        calls.append(file)
        raise diag.BogoError([])

    monkeypatch.setattr(cli, "_build", build)
    project.unfinished(p).unlink()
    lone = tmp_path / "lone" / "Page.bogo"
    lone.parent.mkdir()
    lone.write_text(GOOD, encoding="utf-8")
    assert lsp._one(ask) == {"diags": []}
    assert lsp._one({"file": str(lone), "texts": {str(lone): GOOD}}) == {"diags": []}
    assert calls == [f, lone]


def test_wrong_options_are_passed_over() -> None:
    assert lsp._options({"checkDelay": "1", "workerChecks": 0, "workerMemoryMB": True}) == lsp.DEFAULTS
    assert lsp._options({"checkDelay": 0, "workerChecks": 5, "workerMemoryMB": 99.5}) == \
        {"checkDelay": 0, "workerChecks": 5, "workerMemoryMB": 99.5}
    assert lsp._options(None) == lsp.DEFAULTS


def test_the_cache_of_the_type_checker_is_emptied(tmp_path: Path) -> None:
    from mypy.find_sources import SourceFinder
    from mypy.fscache import FileSystemCache
    from mypy.options import Options

    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    SourceFinder(FileSystemCache(), Options()).crawl_up(str(tmp_path / "a.py"))
    assert SourceFinder._crawl_up_helper.cache_info().currsize > 0
    from bogolang import typemap

    typemap.forget()
    assert SourceFinder._crawl_up_helper.cache_info().currsize == 0


# ---------------------------------------------------------------- the life of a server that never checks


def test_the_messages_of_the_life_of_the_server(tmp_path: Path) -> None:
    c = Client(tmp_path)
    try:
        assert c.request("shutdown")["error"]["code"] == -32002
        got = c.start(checkDelay="soon")
        assert got["result"] == {"capabilities": {"positionEncoding": "utf-16", "textDocumentSync": {
            "openClose": True, "change": 1, "save": True}, "hoverProvider": True,
            "completionProvider": {"triggerCharacters": ["."]}, "definitionProvider": True},
            "serverInfo": {"name": "bogolang", "version": lsp.bogolang.__version__}}  # DESIGN.md 89.5, part 3
        assert c.start()["error"]["code"] == -32600
        c.notify("initialized")
        c.notify("$/cancelRequest", {"id": 1})
        c.notify("$/setTrace", {"value": "off"})
        c.notify("workspace/didChangeConfiguration", {"settings": {}})
        c.notify("textDocument/didOpen", {"textDocument": {"uri": "untitled:Untitled-1", "version": 1, "text": "x"}})
        c.write(_frame(b"{not json"))
        bad = c.answer(None)
        assert bad["error"]["code"] == -32700 and bad["id"] is None
        assert c.request("textDocument/rename", {})["error"]["code"] == -32601  # hover is known since part 3
        assert c.status() == {"worker": None, "workerStarts": 0, "checks": 0, "open": 0}
        assert c.request("shutdown")["result"] is None
        assert c.request("bogolang/status")["error"]["code"] == -32600
        c.notify("exit")
        assert c.proc.wait(30) == 0
        assert c.notes == [] and c.inbox.get(timeout=10) is None  # nothing else was said
    finally:
        c.close()


@pytest.mark.parametrize("steps, code", [
    (["exit"], 1),  # exit without shutdown
    ([], 1),  # the end of the input
    (["shutdown"], 0),  # the end of the input after shutdown
    (["noheader"], 1),  # a header with no Content-Length
])
def test_how_the_server_ends(tmp_path: Path, steps: list[str], code: int) -> None:
    c = Client(tmp_path)
    try:
        c.start()
        for s in steps:
            if s == "exit":
                c.notify("exit")
            elif s == "shutdown":
                c.request("shutdown")
            else:
                c.write(b"Content-Type: application/vscode-jsonrpc; charset=utf-8\r\n\r\n{}")
        assert c.proc.stdin is not None
        if not steps or steps == ["shutdown"]:
            c.proc.stdin.close()
        assert c.proc.wait(30) == code
    finally:
        c.close()


def test_the_server_ends_when_the_editor_process_is_gone(tmp_path: Path) -> None:
    editor = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
    c = Client(tmp_path)
    try:
        c.request("initialize", {"processId": editor.pid, "capabilities": {}, "initializationOptions": {"checkDelay": 0}})
        page = tmp_path / "page.bogo"
        open_text(c, page, GOOD)
        assert c.diags(uri_of(page))["diagnostics"] == []
        worker = c.status()["worker"]
        assert worker and lsp._alive(worker)
        assert editor.stdin is not None
        editor.stdin.close()  # the editor ends
        editor.wait(30)
        assert c.proc.wait(30) == 1  # the input stays open: the server ends by itself
        assert not lsp._alive(worker), "the worker was left running"
    finally:
        editor.kill()
        c.close()


# ---------------------------------------------------------------- checks, on the shared server


def test_open_change_save_and_close(shared: tuple[Client, Path]) -> None:
    c, folder = shared
    page = folder / "page.bogo"
    page.write_text(GOOD, encoding="utf-8", newline="\n")
    n = len(c.notes)
    open_text(c, page, GOOD)
    assert c.diags(uri_of(page), n) == {"uri": uri_of(page), "diagnostics": [], "version": 1}
    n = len(c.notes)
    c.notify("textDocument/didChange", {"textDocument": {"uri": uri_of(page), "version": 2},
                                        "contentChanges": [{"text": BAD}]})
    got = c.diags(uri_of(page), n)
    want = [lsp.diagnostic(d, BAD) for d in check_json(folder, "page.bogo", BAD)]
    assert want and got == {"uri": uri_of(page), "diagnostics": want, "version": 2}
    assert page.read_text(encoding="utf-8") == GOOD  # the server writes no source file
    n = len(c.notes)
    c.notify("textDocument/didSave", {"textDocument": {"uri": uri_of(page)}})
    assert c.diags(uri_of(page), n)["diagnostics"] == want
    assert c.status()["open"] == 1
    n = len(c.notes)
    c.notify("textDocument/didClose", {"textDocument": {"uri": uri_of(page)}})
    assert c.diags(uri_of(page), n) == {"uri": uri_of(page), "diagnostics": []}
    assert c.status()["open"] == 0


def test_mistakes_of_another_file_are_published_and_cleared(shared: tuple[Client, Path]) -> None:
    c, folder = shared
    sub = folder / "two"
    sub.mkdir()
    tools, page = sub / "tools.bogo", sub / "page.bogo"
    tools.write_text(TOOLS_BAD, encoding="utf-8", newline="\n")
    text = in_main("print(Tools.double(4))", name="Page", top="from tools import Tools")
    n = len(c.notes)
    open_text(c, page, text)
    assert c.diags(uri_of(page), n)["diagnostics"] == []
    found = c.diags(uri_of(tools), n)
    assert found["diagnostics"] and found["diagnostics"][0]["range"]["start"]["line"] == 7
    n = len(c.notes)
    open_text(c, tools, TOOLS_GOOD)  # the open text holds in place of the file on the disk
    assert c.diags(uri_of(tools), n)["diagnostics"] == []
    n = len(c.notes)
    c.notify("textDocument/didSave", {"textDocument": {"uri": uri_of(page)}})
    assert c.diags(uri_of(page), n)["diagnostics"] == []
    for u in (page, tools):
        c.notify("textDocument/didClose", {"textDocument": {"uri": uri_of(u)}})


def test_a_text_changed_during_its_check_gets_only_the_newest_result(shared: tuple[Client, Path]) -> None:
    c, folder = shared
    page = folder / "fast.bogo"
    n = len(c.notes)
    open_text(c, page, BAD.replace("Page", "Fast"))
    for v in range(2, 6):  # quicker than a check: only the newest text is checked and published
        c.notify("textDocument/didChange", {"textDocument": {"uri": uri_of(page), "version": v},
                                            "contentChanges": [{"text": (BAD if v < 5 else GOOD).replace("Page", "Fast")}]})
    end = time.monotonic() + WAIT
    while not any(x["params"].get("version") == 5 for x in c.notes[n:] if x["params"]["uri"] == uri_of(page)):
        c.next(max(0.1, end - time.monotonic()))
    mine = [x["params"] for x in c.notes[n:] if x["params"]["uri"] == uri_of(page)]
    assert mine[-1]["diagnostics"] == [] and all(p.get("version") in (1, 5) for p in mine)
    c.notify("textDocument/didClose", {"textDocument": {"uri": uri_of(page)}})


def test_the_worker_is_replaced_after_its_checks_and_when_it_dies(shared: tuple[Client, Path]) -> None:
    c, folder = shared
    page = folder / "again.bogo"
    open_text(c, page, GOOD.replace("Page", "Again"))
    for _ in range(3):
        n = len(c.notes)
        c.notify("textDocument/didSave", {"textDocument": {"uri": uri_of(page)}})
        c.diags(uri_of(page), n)
    before = c.status()
    assert before["workerStarts"] >= 2 and before["checks"] >= 3  # workerChecks is 2
    _kill(before["worker"])
    end = time.monotonic() + 30
    while (now := c.status())["workerStarts"] == before["workerStarts"]:  # replaced at once
        assert time.monotonic() < end, now
        time.sleep(0.2)
    assert now["worker"] not in (None, before["worker"])
    n = len(c.notes)
    c.notify("textDocument/didSave", {"textDocument": {"uri": uri_of(page)}})
    assert c.diags(uri_of(page), n)["diagnostics"] == []
    c.notify("textDocument/didClose", {"textDocument": {"uri": uri_of(page)}})


def test_a_check_that_cannot_run_gives_one_mistake_with_the_reason(shared: tuple[Client, Path]) -> None:
    c, folder = shared
    page = folder / "no such folder" / "page.bogo"
    n = len(c.notes)
    open_text(c, page, GOOD)
    got = c.diags(uri_of(page), n)["diagnostics"]
    assert got == [{"range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 1}}, "severity": 1,
                    "source": "bogolang", "message": f"the check could not run\nFolder not found: {page.resolve().parent}"}]
    c.notify("textDocument/didClose", {"textDocument": {"uri": uri_of(page)}})


def test_the_server_process_never_imports_the_type_checker(shared: tuple[Client, Path]) -> None:
    c, folder = shared
    page = folder / "imports.bogo"
    n = len(c.notes)
    open_text(c, page, GOOD.replace("Page", "Imports"))
    c.diags(uri_of(page), n)
    assert c.status()["checks"] >= 1
    seen = c.err_path.read_text(encoding="utf-8", errors="replace")
    assert re.search(r"\|\s+bogolang\.lsp$", seen, re.M)  # the list of imports is there
    assert not re.search(r"\|\s+mypy(\.|$)", seen, re.M)
    c.notify("textDocument/didClose", {"textDocument": {"uri": uri_of(page)}})
