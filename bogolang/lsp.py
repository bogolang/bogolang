"""The language server, `bogo lsp` (DESIGN.md 89.3, 89.4).

The server reads the messages of the Language Server Protocol on its standard input and answers on
its standard output, as bytes. It keeps the texts of the open files and has them checked by one
worker: a second process of the same engine that runs the same build as `bogo check --json --stdin`
and answers one line of JSON per check. The server's own process never imports the type checker,
so it stays small; the worker grows with each check and is replaced in time.

Hover, completion and go to the definition (DESIGN.md 89.5 to 89.8) are answered from memory. With
each answer the worker sends the map of the types of the open files, already in the places of the
.bogo files. The server keeps, for each file, the last check that reached the type checker: the text
it checked and that map. A line of the text of now that difflib matches to a line of that text keeps
its answers; a changed line has none. Statement words, literals and built-in names come from the
parse of the text of now, so they need no check.

`python -m bogolang.lsp` is the worker. Only the server starts it.
"""
from __future__ import annotations

import ast
import bisect
import difflib
import functools
import gc
import json
import keyword
import math
import os
import queue
import re
import subprocess
import sys
import threading
import time
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any
from urllib.parse import urlparse
from urllib.request import url2pathname

import bogolang
from bogolang import project
from bogolang.lexer import Token

DEFAULTS: dict[str, float] = {"checkDelay": 1000, "workerChecks": 200, "workerMemoryMB": 300}
WORKER_WAIT = 60.0  # seconds a check may take before its worker is taken as lost
PARENT_POLL = 3.0  # seconds between two looks at the editor process named in initialize
CAPABILITIES = {"positionEncoding": "utf-16", "textDocumentSync": {"openClose": True, "change": 1, "save": True},
                "hoverProvider": True, "completionProvider": {"triggerCharacters": ["."]}, "definitionProvider": True}


class _NoFrame(Exception):
    """A header without Content-Length: the next message cannot be found."""


@dataclass(frozen=True)
class _Doc:
    path: Path
    key: str  # the path as the answers of the worker are compared with it
    text: str
    version: int | None


def _key(path: str | Path) -> str:
    return os.path.normcase(str(Path(path).resolve()))


def _path(uri: object) -> Path | None:
    """The file of a `file:` address whose path ends in .bogo; None for any other address."""
    if not isinstance(uri, str):
        return None
    u = urlparse(uri)
    if u.scheme != "file" or not u.path.lower().endswith(".bogo"):
        return None
    host = u.netloc if u.netloc not in ("", "localhost") else ""
    path = u.path
    if sys.platform == "win32":  # VS Code escapes the colon of the drive, which url2pathname does not expect
        path = re.sub(r"^/([A-Za-z])%3[Aa]", r"/\1:", path)
    return Path(url2pathname(f"//{host}{path}" if host else path))


def _lines(text: str) -> list[str]:
    return re.split(r"\r\n|\r|\n", text)


def _utf16(line: str | None, col: int) -> int:
    """A column in characters as an editor counts it: in units of UTF-16 (lib.js, utf16)."""
    if line is None:
        return col
    head = line[:col]
    return len(head.encode("utf-16-le", "surrogatepass")) // 2 + max(0, col - len(head))


def diagnostic(d: dict[str, Any], text: str | None) -> dict[str, Any]:
    """One mistake of `bogo check --json` as the extension turns it (lib.js, diagText and toRange).
    text: the text the mistake was found in, to count its lines and columns; None when unknown."""
    lines = _lines(text) if text is not None else None
    last = len(lines) - 1 if lines is not None else math.inf

    def at(n: int) -> str | None:
        return lines[n] if lines is not None else None

    line = int(d["line"])
    start_line = int(min(max(0, line - 1), last))
    end_line = int(min(max(start_line, int(d.get("end_line") or line) - 1), last))
    start = _utf16(at(start_line), max(0, int(d["col"]) - 1))
    end = _utf16(at(end_line), max(0, int(d["end_col"])))
    if end_line == start_line and end <= start:
        end = start + 1
    hint = d.get("hint") or ""
    return {"range": {"start": {"line": start_line, "character": start}, "end": {"line": end_line, "character": end}},
            "severity": 1 if d["level"] == "error" else 2, "source": "bogolang",
            "message": f"{d['message']}\n{hint}" if hint else d["message"]}


def _dig(d: object, *names: str) -> object:
    for n in names:
        d = d.get(n) if isinstance(d, dict) else None
    return d


_ASKED = ("textDocument/hover", "textDocument/completion", "textDocument/definition")


def _could_not(path: Path, reason: str) -> dict[str, Any]:
    return {"file": str(path), "line": 1, "col": 1, "end_col": 1, "end_line": 1, "level": "error",
            "message": "the check could not run", "hint": reason}


def _options(given: object) -> dict[str, float]:
    """The initializationOptions; a value of a wrong kind is passed over and the default holds."""
    found = dict(DEFAULTS)
    if isinstance(given, dict):
        for name, low, kinds in (("checkDelay", 0, (int, float)), ("workerChecks", 1, (int,)),
                                 ("workerMemoryMB", 1, (int, float))):
            v = given.get(name)
            if isinstance(v, kinds) and not isinstance(v, bool) and math.isfinite(v) and v >= low:
                found[name] = v
    return found


def _alive(pid: int) -> bool:
    """Whether the process pid still runs. Nothing is sent to it."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE: enough to wait on it
        if not handle:
            return ctypes.get_last_error() == 5  # access denied: it runs, under another user
        try:
            return int(k.WaitForSingleObject(handle, 0)) == 0x102  # WAIT_TIMEOUT: not ended
        finally:
            k.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _memory_mb() -> float:
    """The memory this process holds: private bytes on Windows, the resident set elsewhere."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        *[(n, ctypes.c_size_t) for n in (
                            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                            "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage",
                            "PeakPagefileUsage", "PrivateUsage")]]

        c = Counters()
        c.cb = ctypes.sizeof(c)
        k = ctypes.WinDLL("kernel32")
        k.GetCurrentProcess.restype = wintypes.HANDLE
        k.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        if not k.K32GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(c), c.cb):
            return 0.0
        return float(c.PrivateUsage) / 2**20
    try:
        pages = int(Path("/proc/self/statm").read_text().split()[1])
    except (OSError, IndexError, ValueError):
        return 0.0
    return pages * os.sysconf("SC_PAGE_SIZE") / 2**20


class _Worker:
    """One worker process and the lines it answers."""

    def __init__(self, ended: threading.Condition) -> None:
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.CREATE_NO_WINDOW  # an editor has no console: no window may open for it
        # The same engine, isolated when this process is (the installed Bogolang, DESIGN.md 44.4).
        self.proc = subprocess.Popen([sys.executable, *project.FLAGS, "-m", "bogolang.lsp"],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, creationflags=flags)
        self.answered = 0
        self.ended = False
        self._answers: queue.Queue[bytes | None] = queue.Queue()
        self._signal = ended
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self._answers.put(line)
        self._answers.put(None)
        with self._signal:
            self.ended = True
            self._signal.notify_all()

    def _line(self) -> tuple[dict[str, Any] | None, str]:
        try:
            line = self._answers.get(timeout=WORKER_WAIT)
        except queue.Empty:
            return None, f"the worker did not answer for {WORKER_WAIT:.0f} seconds"
        if line is None:
            return None, "the worker ended during the check"
        try:
            got = json.loads(line)
        except ValueError:
            return None, "the worker gave an answer that is not JSON"
        return (got, "") if isinstance(got, dict) else (None, "the worker gave a wrong answer")

    def ask(self, file: Path, texts: dict[str, str]) -> tuple[dict[str, Any] | None, str]:
        """The answer of one check, or None and the reason the worker is lost."""
        assert self.proc.stdin is not None
        try:
            self.proc.stdin.write(json.dumps({"file": str(file), "texts": texts}).encode("utf-8") + b"\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):  # ValueError: its input is already closed
            return None, "the worker had ended"
        return self._line()

    def memory(self) -> float | None:
        """The memory the worker holds after its cure, which it sends after each answer."""
        got, _ = self._line()
        mb = got.get("mb") if got is not None else None
        return float(mb) if isinstance(mb, (int, float)) else None

    def stop(self) -> None:
        """End the worker: its input closes, and it is killed if it is still there 2 s later."""
        try:
            if self.proc.stdin is not None:
                self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(2)
        except subprocess.TimeoutExpired:
            self.proc.kill()  # in a venv on Windows this is the launcher; its engine goes with it
            self.proc.wait()


class Server:
    """The state of one session with an editor."""

    def __init__(self, inp: IO[bytes], out: IO[bytes]) -> None:
        self._in, self._out = inp, out
        self._write = threading.Lock()
        self._state = threading.Condition()  # guards what follows; the thread of the checks waits on it
        self._ready = self._shut = self._stopping = False
        self._options = dict(DEFAULTS)
        self._docs: dict[str, _Doc] = {}  # address: newest text
        self._due: dict[str, float] = {}  # address: when its check is due (time.monotonic)
        self._shown: dict[str, str] = {}  # address with mistakes shown: the address whose check showed them
        self._worker: _Worker | None = None
        self._starts = self._checks = 0
        self._markdown = False
        self._good: dict[str, Good] = {}  # address: its last good check (DESIGN.md 89.5)
        self._members: dict[str, dict[str, list[Any]]] = {}  # class: its public members, from the checks
        self._now: dict[str, Now] = {}  # address: the reading of its newest text

    # ------------------------------------------------------------ messages

    def run(self) -> int:
        """Read and answer messages until the session ends. Gives the exit code."""
        while True:
            try:
                body = self._frame()
            except _NoFrame:
                print("bogo lsp: a message came without Content-Length; the server stops.", file=sys.stderr)
                return self.end(1)
            if body is None:
                return self.end(0 if self._shut else 1)
            try:
                msg = json.loads(body)
            except ValueError:
                self._error(None, -32700, "the message is not JSON")
                continue
            code = self._message(msg)
            if code is not None:
                return self.end(code)

    def _frame(self) -> bytes | None:
        """The body of the next message; None at the end of the input."""
        length: int | None = None
        while True:
            line = self._in.readline()
            if not line:
                return None
            if not line.strip():
                break
            name, _, value = line.decode("ascii", "replace").partition(":")
            if name.strip().lower() == "content-length":
                try:
                    length = int(value.strip())
                except ValueError:
                    length = None
        if length is None or length < 0:
            raise _NoFrame
        body = self._in.read(length)
        return body if len(body) == length else None

    def _send(self, msg: dict[str, Any]) -> None:
        data = json.dumps({"jsonrpc": "2.0", **msg}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        with self._write:
            try:
                self._out.write(b"Content-Length: %d\r\n\r\n" % len(data) + data)
                self._out.flush()
            except (OSError, ValueError):
                pass  # the editor is gone; the end of the input follows

    def _error(self, id: object, code: int, message: str) -> None:
        self._send({"id": id, "error": {"code": code, "message": message}})

    def _message(self, msg: object) -> int | None:
        """Answer one message. Gives an exit code when the session ends."""
        if not isinstance(msg, dict):
            self._error(None, -32600, "a message must be a JSON object")
            return None
        method, has_id, id = msg.get("method"), "id" in msg, msg.get("id")
        if not isinstance(method, str):
            if not (has_id and ("result" in msg or "error" in msg)):  # an answer: the server asks nothing
                self._error(id, -32600, "a message needs a method")
            return None
        if method == "exit":
            return 0 if self._shut else 1
        params = msg.get("params")
        if not has_id:
            if self._ready and not self._shut and not method.startswith("$/"):
                self._notified(method, params if isinstance(params, dict) else {})
        elif not self._ready and method != "initialize":
            self._error(id, -32002, "server not initialized")
        elif self._shut:
            self._error(id, -32600, "the server is shut down; only exit is accepted")
        elif method == "initialize":
            if self._ready:
                self._error(id, -32600, "the server is already initialized")
            else:
                self._initialize(params if isinstance(params, dict) else {})
                self._send({"id": id, "result": {"capabilities": CAPABILITIES,
                                                 "serverInfo": {"name": "bogolang", "version": bogolang.__version__}}})
        elif method == "shutdown":
            self._shut = True
            self._send({"id": id, "result": None})
        elif method in _ASKED:
            self._send({"id": id, "result": self._asked(method, params if isinstance(params, dict) else {})})
        elif method == "bogolang/status":
            with self._state:
                alive = self._worker is not None and self._worker.proc.poll() is None
                status = {"worker": self._worker.proc.pid if alive and self._worker else None,
                          "workerStarts": self._starts, "checks": self._checks, "open": len(self._docs)}
            self._send({"id": id, "result": status})
        else:
            self._error(id, -32601, f"method not found: {method}")
        return None

    def _asked(self, method: str, params: dict[str, Any]) -> Any:
        """Hover, completion or definition, from memory: no check is started or waited for. A text
        that is wrong never gets an error: what cannot be answered gives null (completion: [])."""
        empty: list[Any] | None = [] if method == "textDocument/completion" else None
        td, pos = params.get("textDocument"), params.get("position")
        uri = td.get("uri") if isinstance(td, dict) else None
        if not isinstance(uri, str) or not isinstance(pos, dict):
            return empty
        line, char = pos.get("line"), pos.get("character")
        if not isinstance(line, int) or not isinstance(char, int) or isinstance(line, bool) or isinstance(char, bool):
            return empty
        with self._state:
            doc, good = self._docs.get(uri), self._good.get(uri)
            others = {d.key: u for u, d in self._docs.items()}
        if doc is None:
            return empty
        try:
            now = self._now.get(uri)
            if now is None or now.text != doc.text:
                now = Now(doc.text, doc.path, self._now.get(uri))
                self._now[uri] = now
            if method == "textDocument/hover":
                return hover(now, good, line, char, self._markdown)
            if method == "textDocument/completion":
                return complete(now, good, self._members, line, char)
            return define(now, good, doc.key, uri, others, line, char)
        except Exception as e:  # never an error for a text: the answer is empty, the reason goes to stderr
            print(f"bogo lsp: {method} failed: {type(e).__name__}: {e}", file=sys.stderr)
            return empty

    def _initialize(self, params: dict[str, Any]) -> None:
        self._ready = True
        hover = _dig(params, "capabilities", "textDocument", "hover", "contentFormat")
        self._markdown = isinstance(hover, list) and "markdown" in hover
        self._options = _options(params.get("initializationOptions"))
        threading.Thread(target=self._check_loop, daemon=True).start()
        threading.Thread(target=_builtins, daemon=True).start()  # the reference loads now, not at the first hover
        pid = params.get("processId")
        if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
            threading.Thread(target=self._watch, args=(pid,), daemon=True).start()

    def _notified(self, method: str, params: dict[str, Any]) -> None:
        td = params.get("textDocument")
        td = td if isinstance(td, dict) else {}
        uri = td.get("uri")
        path = _path(uri)
        if path is None or not isinstance(uri, str):
            return
        version = td.get("version") if isinstance(td.get("version"), int) else None
        now = time.monotonic()
        with self._state:
            if method == "textDocument/didOpen" and isinstance(td.get("text"), str):
                self._docs[uri] = _Doc(path, _key(path), td["text"], version)
                self._due[uri] = now
            elif method == "textDocument/didChange" and uri in self._docs:
                changes = params.get("contentChanges")
                texts = [c["text"] for c in changes if isinstance(c, dict) and isinstance(c.get("text"), str)] \
                    if isinstance(changes, list) else []
                if texts:
                    self._docs[uri] = _Doc(path, self._docs[uri].key, texts[-1], version)
                    self._due[uri] = now + self._options["checkDelay"] / 1000
            elif method == "textDocument/didSave" and uri in self._docs:
                self._due[uri] = now
            elif method == "textDocument/didClose" and uri in self._docs:
                del self._docs[uri]
                self._good.pop(uri, None)
                self._now.pop(uri, None)
                self._due.pop(uri, None)
                self._shown.pop(uri, None)
                self._publish(uri, [], None)
            self._state.notify_all()

    # ------------------------------------------------------------ the end

    def _watch(self, pid: int) -> None:
        """End the server when the editor process named in initialize is gone."""
        while _alive(pid):
            time.sleep(PARENT_POLL)
        print(f"bogo lsp: the editor process {pid} has ended; the server stops.", file=sys.stderr)
        self.end(1)
        os._exit(1)  # the main thread may wait on an input that never ends

    def end(self, code: int) -> int:
        """Stop the checks and the worker. Gives code back."""
        with self._state:
            self._stopping = True
            worker, self._worker = self._worker, None
            self._state.notify_all()
        if worker is not None:
            worker.stop()
        return code

    # ------------------------------------------------------------ the checks

    def _check_loop(self) -> None:
        """One check at a time, of the file whose check is due first."""
        while True:
            with self._state:
                while True:
                    if self._stopping:
                        return
                    w = self._worker
                    if w is not None and w.ended:  # it ended by itself, between two checks
                        self._worker = None
                        if w.answered:  # a worker that never answered is not started again in a loop
                            self._start()
                        threading.Thread(target=w.stop, daemon=True).start()
                        continue
                    now = time.monotonic()
                    ready = sorted((t, uri) for uri, t in self._due.items() if t <= now)
                    if ready:
                        uri = ready[0][1]
                        break
                    self._state.wait(min(self._due.values()) - now if self._due else None)
                del self._due[uri]
                doc = self._docs[uri]
                texts = {d.key: (d.path, d.text) for d in self._docs.values()}
            self._check(uri, doc, texts)

    def _start(self) -> _Worker | None:
        """A new worker, if the server is not stopping and the engine starts. Called with the
        state held."""
        if self._stopping:
            return None
        try:
            self._worker = _Worker(self._state)
        except OSError as e:
            print(f"bogo lsp: the worker cannot start: {e}", file=sys.stderr)
            return None
        self._starts += 1
        return self._worker

    def _check(self, uri: str, doc: _Doc, texts: dict[str, tuple[Path, str]]) -> None:
        given = {str(path): text for path, text in texts.values()}
        reason = ""
        for _ in range(2):  # a check lost with its worker runs once more, on a new worker
            with self._state:
                w = self._worker if self._worker is not None and not self._worker.ended else self._start()
                if self._stopping:
                    return
            if w is None:
                reason = "the worker cannot start; the standard error of the server says why"
                continue
            answer, reason = w.ask(doc.path, given)
            if answer is not None:
                break
            with self._state:
                if self._worker is w:
                    self._worker = None
            w.stop()
        else:
            self._show(uri, doc, texts, [_could_not(doc.path, reason)])
            return
        with self._state:  # counted before it is published: a status asked after the marks holds it
            self._checks += 1
        self._keep(answer.get("data"), texts)
        if "error" in answer:
            self._show(uri, doc, texts, [_could_not(doc.path, str(answer["error"]))])
        else:
            self._show(uri, doc, texts, [d for d in answer.get("diags", []) if isinstance(d, dict)])
        w.answered += 1
        mb = w.memory()
        with self._state:
            if self._worker is w and (w.answered >= self._options["workerChecks"] or mb is None
                                      or mb > self._options["workerMemoryMB"]):
                self._worker = None
                self._start()
            else:
                return
        w.stop()

    def _keep(self, data: object, texts: dict[str, tuple[Path, str]]) -> None:
        """Keep the map of a check that reached the type checker, as the last good check of each
        open file it holds, with the text that was checked (DESIGN.md 89.5)."""
        if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
            return
        members = data.get("members")
        with self._state:
            if isinstance(members, dict):
                self._members.update(members)
            for path, rows in data["files"].items():
                key = _key(path)
                if key not in texts or not isinstance(rows, list):
                    continue
                checked = texts[key][1]
                for u, d in self._docs.items():
                    if d.key == key:
                        self._good[u] = Good(checked, key, rows)

    def _show(self, uri: str, doc: _Doc, texts: dict[str, tuple[Path, str]], found: list[dict[str, Any]]) -> None:
        """Publish the mistakes of one check: for the checked file always, and for each other file
        it found mistakes in. A file whose text changed since the check gets nothing of it."""
        by_key: dict[str, list[dict[str, Any]]] = {}
        for d in found:
            by_key.setdefault(_key(str(d["file"])), []).append(d)
        sends: list[tuple[str, list[dict[str, Any]], int | None]] = []
        with self._state:
            now = self._docs.get(uri)
            mine = by_key.pop(doc.key, [])
            if now is not None and now.text == doc.text:
                sends.append((uri, [diagnostic(d, doc.text) for d in mine], now.version))
            open_now = {d.key: (u, d) for u, d in self._docs.items()}
            for key, ds in by_key.items():
                if key in open_now:
                    u, other = open_now[key]
                    if key not in texts or texts[key][1] != other.text:
                        continue
                    sends.append((u, [diagnostic(d, other.text) for d in ds], other.version))
                else:
                    file = Path(str(ds[0]["file"]))
                    try:
                        text: str | None = file.read_text(encoding="utf-8-sig")
                    except (OSError, UnicodeDecodeError):
                        text = None
                    sends.append((file.as_uri(), [diagnostic(d, text) for d in ds], None))
            sent = {u for u, _, _ in sends}
            for u, owner in list(self._shown.items()):  # files this check showed mistakes in before, clean now
                if owner == uri and u not in sent and u != uri:
                    sends.append((u, [], None))
            for u, ds, _ in sends:
                if ds:
                    self._shown[u] = uri
                else:
                    self._shown.pop(u, None)
        for u, ds, version in sends:
            self._publish(u, ds, version)

    def _publish(self, uri: str, diagnostics: list[dict[str, Any]], version: int | None) -> None:
        params: dict[str, Any] = {"uri": uri, "diagnostics": diagnostics}
        if version is not None:
            params["version"] = version
        self._send({"method": "textDocument/publishDiagnostics", "params": params})


# ---------------------------------------------------------------- hover, completion, definition

# DESIGN.md 89.5 to 89.8 and the contract of part 3. Places inside this part: lines from 1 and
# columns in characters from 0, as the parser counts them. The protocol's zero-based lines and
# UTF-16 columns are turned at the edge, in hover, complete and define.

Row = list[Any]  # one expression of a check: line, col, end line, end col, name, role, text, where, classes
_STRUCTURE = ("newline", "nl", "indent", "dedent", "endmarker")
_OPENERS = frozenset({"wait", "retry", "every", "only", "watch", "alert", "change", "rule", "on"})
_PART_WORDS = frozenset({"where", "parallel", "until", "timeout", "every", "between", "when", "on", "revert_after",
                         "per", "as", "from", "matching"})
_IN_METHOD = ("wait", "retry", "every", "only", "watch", "alert", "change")
_IN_CLASS = ("rule", "on")
_QUIET = ("string", "comment", "number", "literal", "fstring_middle", "tstring_middle", "device")


def _from16(line: str, unit: int) -> int:
    """A column in UTF-16 units as a column in characters; -1 when it is past the end of the line."""
    n = 0
    for k, ch in enumerate(line):
        if n >= unit:
            return k
        n += 2 if ord(ch) > 0xFFFF else 1
    return len(line) if n == unit else -1


def _line_map(old: list[str], new: list[str]) -> tuple[dict[int, int], dict[int, int]]:
    """The unchanged lines, matched by difflib: new line to old line, and old to new (from 1)."""
    there: dict[int, int] = {}
    for a, b, size in difflib.SequenceMatcher(None, old, new, autojunk=False).get_matching_blocks():
        for k in range(size):
            there[b + k + 1] = a + k + 1
    return there, {o: n for n, o in there.items()}


class Good:
    """The last good check of a file: the text that was checked, and its expressions."""

    def __init__(self, text: str, key: str, rows: list[Row]) -> None:
        self.lines = _lines(text)
        self.key = key
        self.rows = [r for r in rows if isinstance(r, list) and len(r) == 9]
        self.by_end: dict[tuple[int, int], list[Row]] = {}
        for r in self.rows:
            self.by_end.setdefault((r[2], r[3]), []).append(r)
        self._map: tuple[list[str], dict[int, int], dict[int, int]] | None = None

    def lines_to(self, now: list[str]) -> tuple[dict[int, int], dict[int, int]]:
        if self._map is None or self._map[0] is not now:
            self._map = (now, *_line_map(self.lines, now))
        return self._map[1], self._map[2]


class Now:
    """The reading of the newest text of a file: its tokens and the statement words of its tree, and
    the names it gives, from the newest text that parses (the one before when this one does not)."""

    def __init__(self, text: str, path: Path, before: Now | None) -> None:
        from bogolang.parser import parse
        from bogolang.tree import Section, Statement, walk
        from bogolang.writer import write

        self.text = text
        self.lines = _lines(text)
        f = parse("\n".join(self.lines), str(path))
        self.tokens = [t for t in f.tokens if t.kind not in _STRUCTURE]
        self.starts = [(t.line, t.col) for t in self.tokens]
        self.words: dict[tuple[int, int], str] = {}  # the place of a statement word: its statement kind
        toks = f.tokens
        for st in walk(f.body):
            if not isinstance(st, Statement):
                continue
            t0 = toks[st.first]
            if t0.text == st.kind and st.kind in _OPENERS:
                self.words[(t0.line, t0.col)] = st.kind
            for name, span in st.parts.items():
                k = span.first - 1
                while k > st.first and toks[k].kind in ("nl", "comment"):
                    k -= 1
                if name in _PART_WORDS and toks[k].kind == "name" and toks[k].text == name:
                    self.words[(toks[k].line, toks[k].col)] = st.kind
            if st.kind == "change":
                for sec in st.body:
                    if isinstance(sec, Section):
                        self.words[(toks[sec.first].line, toks[sec.first].col)] = "change"
        for t in self.tokens:  # where in a comprehension (reference 8.1.5)
            if t.kind == "name" and t.text == "where" and t.python == "if":
                self.words[(t.line, t.col)] = "for"
        self.given: list[tuple[str, int]] = before.given if before is not None else []  # name, completion kind
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                tree = ast.parse(write(f).text)
        except (SyntaxError, ValueError):
            return
        self.given = _given(tree)

    def token(self, line: int, col: int) -> Token | None:
        """The token that holds this sign, or None."""
        k = bisect.bisect_right(self.starts, (line, col)) - 1
        if k >= 0:
            t = self.tokens[k]
            if (line, col) < (t.end_line, t.end_col):
                return t
        return None

    def before(self, t: Token) -> Token | None:
        k = bisect.bisect_left(self.starts, (t.line, t.col)) - 1
        return self.tokens[k] if k >= 0 else None


def _given(tree: ast.Module) -> list[tuple[str, int]]:
    """The names a file gives, with their kind of completion item: its classes (7), the methods (2)
    and fields (5) of its classes, the parameters and local names of its methods (6), the names it
    imports (9). The names of every method come together (a stated limit, DESIGN.md 89.7)."""
    out: dict[str, int] = {}

    def add(name: str, kind: int) -> None:
        if not name.startswith("__bogo_"):
            out.setdefault(name, kind)

    def look(node: ast.AST, in_class: bool) -> None:
        for n in ast.iter_child_nodes(node):
            if isinstance(n, ast.ClassDef):
                add(n.name, 7)
                look(n, True)
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                add(n.name, 2 if in_class else 3)
                a = n.args
                for arg in (*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg):
                    if arg is not None:
                        add(arg.arg, 6)
                look(n, False)
            elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                add(n.id, 5 if in_class else 6)
            elif isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store) \
                    and isinstance(n.value, ast.Name) and n.value.id == "self":
                add(n.attr, 5)
            elif isinstance(n, ast.alias):
                add((n.asname or n.name).split(".")[0], 9)
            else:
                look(n, in_class and isinstance(n, (ast.AnnAssign, ast.Assign)))

    look(tree, False)
    return list(out.items())


@functools.cache
def _builtins() -> tuple[frozenset[str], list[tuple[str, int]]]:
    """The built-in names and their completion kind: 7 for a type, 3 for a function."""
    import inspect

    from bogolang import docs, prelude

    found = [(n, 7 if inspect.isclass(getattr(prelude, n)) else 3) for n in docs.names()]
    return frozenset(n for n, _ in found), found


def _paragraph(name: str) -> tuple[str, str]:
    """The signature line of a built-in name in docs.entry, and the first paragraph of its text."""
    from bogolang import docs

    parts = docs.entry(name).rstrip().split("\n\n")
    text = parts[1] if len(parts) > 1 and not parts[1].startswith("  .") else ""
    return parts[0].split("\n")[0], text


def _hover_text(parts: list[tuple[str, bool]], markdown: bool) -> str:
    """The parts of a hover, each a line of code or a text, a blank line between two."""
    out = [(f"```bogo\n{p}\n```" if markdown else p) if code else p for p, code in parts if p]
    return "\n\n".join(out)


def _range(lines: list[str], line: int, col: int, end_line: int, end_col: int) -> dict[str, Any]:
    def at(n: int) -> str | None:
        return lines[n - 1] if 1 <= n <= len(lines) else None

    return {"start": {"line": line - 1, "character": _utf16(at(line), col)},
            "end": {"line": end_line - 1, "character": _utf16(at(end_line), end_col)}}


def _place(now: Now, line: int, char: int, end_ok: bool = False) -> tuple[int, int] | None:
    """The protocol's place as a line from 1 and a column in characters, or None when it lies
    outside the text. end_ok: the place just after the last sign of a line is inside."""
    if not 0 <= line < len(now.lines) or char < 0:
        return None
    col = _from16(now.lines[line], char)
    if col < 0 or (col == len(now.lines[line]) and not end_ok):
        return None
    return line + 1, col


def _expr(good: Good | None, now: Now, t: Token) -> Row | None:
    """The expression of the last good check that a name token of the text of now names: on an
    unchanged line, a name at that place, or an attribute that ends there. The smallest one."""
    if good is None:
        return None
    there, _ = good.lines_to(now.lines)
    old = there.get(t.line)
    if old is None:
        return None
    best: Row | None = None
    for r in good.by_end.get((old, t.end_col), []):
        if r[4] == t.text and r[2] == old and (r[0], r[1]) <= (old, t.col):
            if best is None or (r[0], r[1]) > (best[0], best[1]):
                best = r
    if best is None or best[4].startswith("__bogo_") or "__bogo_" in str(best[6]):
        return None
    return best


def hover(now: Now, good: Good | None, line: int, char: int, markdown: bool) -> dict[str, Any] | None:
    """textDocument/hover: the rows of the contract, the first that applies."""
    from bogolang import docs

    p = _place(now, line, char)
    t = now.token(*p) if p is not None else None
    if t is None or t.kind in ("string", "comment", "device") or t.kind.startswith(("fstring", "tstring")):
        return None
    text = ""
    kind = now.words.get((t.line, t.col))
    if kind is not None:  # row 1: a statement word at its place
        form, said, section = docs.words()[kind]
        text = _hover_text([(form, True), (said, False), (f"Reference: section {section}", False)], markdown)
    elif t.kind == "literal":  # row 2
        lit = f"`{t.text}`" if markdown else t.text
        first = _paragraph(t.type)[1] if t.type in _builtins()[0] else ""
        a = "an" if t.type[:1] in "AEIOU" else "a"
        text = _hover_text([(f"{lit} is {a} {t.type}", False), (first, False)], markdown)
    elif t.kind == "name" and not keyword.iskeyword(t.text):
        prev = now.before(t)
        member = prev is not None and prev.kind == "op" and prev.text == "."
        if not member and t.text in _builtins()[0] and t.text not in {n for n, _ in now.given}:  # row 3
            sig, first = _paragraph(t.text)
            text = _hover_text([(sig, True), (first, False)], markdown)
        else:  # row 4
            r = _expr(good, now, t)
            if r is None:
                return None
            code = f"class {t.text}" if r[5] == "class" else str(r[6]) if r[5] == "def" else f"{t.text}: {r[6]}"
            text = _hover_text([(code, True)], markdown)
    if not text or "__bogo_" in text:
        return None
    return {"contents": {"kind": "markdown" if markdown else "plaintext", "value": text},
            "range": _range(now.lines, t.line, t.col, t.end_line, t.end_col)}


def _method(lines: list[str], line: int, indent: int) -> tuple[str, int]:
    """Where a place stands, by the indentation of the lines above it: in a method ("method" and
    the line of its def), in the body of a class outside a method ("class"), or at the top."""
    for n in range(line - 1, 0, -1):
        s = lines[n - 1]
        body = s.lstrip()
        if not body or body.startswith("#"):
            continue
        i = len(s) - len(body)
        if i < indent:
            if re.match(r"(async\s+)?def\b", body):
                return "method", n
            if re.match(r"class\b", body):
                return "class", n
            indent = i
    return "top", 1


def _nearest(now: Now, good: Good, name: str, line: int, col: int) -> tuple[str, ...] | None:
    """The classes the last good check gave the nearest use of a plain name above this place, inside
    the same method, on an unchanged line (step 2 of the contract)."""
    _, back = good.lines_to(now.lines)
    s = now.lines[line - 1]
    indent = len(s) - len(s.lstrip()) if s[:col].strip() else col
    where, first = _method(now.lines, line, indent)
    best: tuple[tuple[int, int], Row] | None = None
    for r in good.rows:
        n = back.get(r[0])
        if r[4] != name or n is None or r[2] != r[0] or r[3] - r[1] != len(name) or n < first:
            continue
        if (n, r[1]) < (line, col) and (best is None or (n, r[1]) > best[0]):
            best = ((n, r[1]), r)
    return tuple(best[1][8]) if best is not None and best[1][8] else None


def _members_of(members: dict[str, dict[str, list[Any]]], classes: tuple[str, ...]) -> list[dict[str, Any]]:
    items: dict[str, dict[str, Any]] = {}
    for c in classes:
        for name, (role, text, _) in members.get(c, {}).items():
            if not name.startswith("_") and name not in items:
                items[name] = {"label": name, "kind": 2 if role == "def" else 5, **({"detail": text} if text else {})}
    return list(items.values())


def complete(now: Now, good: Good | None, members: dict[str, dict[str, list[Any]]], line: int,
             char: int) -> list[dict[str, Any]]:
    """textDocument/completion: the members after a dot, else the names that may stand there."""
    from bogolang import docs

    p = _place(now, line, char, end_ok=True)
    if p is None:
        return []
    ln, col = p
    s = now.lines[ln - 1]
    start = col - len(re.search(r"\w*$", s[:col])[0])  # type: ignore[index]  # the word being typed
    t = now.token(ln, col - 1) if col > 0 else None
    if t is not None and (t.kind in _QUIET or t.kind.startswith(("fstring", "tstring"))):
        return []  # inside a text, a comment, a number or a literal
    if t is None and _open_text(s[:col]):
        return []
    before = s[:start].rstrip()
    if before.endswith("."):  # after a dot: the members of the type of what stands before it
        end = len(before) - 1
        recv = before[:end].rstrip()
        r = now.token(ln, len(recv) - 1) if recv else None
        if r is not None and r.kind == "literal" and r.end_col == len(recv):
            try:
                found = docs.members(r.type)
            except KeyError:
                return []
            return list({how.split("(")[0]: {"label": how.split("(")[0], "kind": 2 if k == "method" else 5,
                                             "detail": how} for how, _, k in found}.values())
        if good is None:
            return []
        there, _ = good.lines_to(now.lines)
        classes: tuple[str, ...] | None = None
        old = there.get(ln)
        if old is not None:  # step 1: the expression that ends at the dot
            ends = [x for x in good.by_end.get((old, len(recv)), []) if x[2] == old]
            if ends:
                x = max(ends, key=lambda x: (x[0], x[1]))
                classes = tuple(x[8]) or None
        chain = re.search(r"(?<![\w.)\]])[A-Za-z_]\w*(?:\s*\.\s*[A-Za-z_]\w*)*$", recv)
        if classes is None and chain is not None:  # steps 2 and 3
            names = [n.strip() for n in chain[0].split(".")]
            classes = _nearest(now, good, names[0], ln, chain.start())
            for name in names[1:]:
                if classes is None:
                    break
                m = next((members[c][name] for c in classes if name in members.get(c, {})), None)
                classes = tuple(m[2]) if m is not None and m[0] == "value" and m[2] else None
        return _members_of(members, classes) if classes else []
    s_indent = len(s) - len(s.lstrip()) if s[:col].strip() else col
    where, _ = _method(now.lines, ln, s_indent)
    items: dict[str, dict[str, Any]] = {}
    for name, kind in [*now.given, *_builtins()[1], *((k, 14) for k in keyword.kwlist),
                       *((w, 14) for w in (_IN_METHOD if where == "method" else _IN_CLASS if where == "class" else ()))]:
        if name not in items and not name.startswith("__bogo_"):
            items[name] = {"label": name, "kind": kind}
    return list(items.values())


def _open_text(head: str) -> bool:
    """Whether the end of this piece of a line is inside a text or a comment, read sign by sign:
    for a line the tokenizer stopped before (a text not closed yet)."""
    quote = ""
    for ch in head:
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "\"'":
            quote = ch
        elif ch == "#":
            return True
    return bool(quote)


def define(now: Now, good: Good | None, key: str, uri: str, others: dict[str, str], line: int,
           char: int) -> dict[str, Any] | None:
    """textDocument/definition: the place where a name is defined, from the last good check."""
    p = _place(now, line, char)
    t = now.token(*p) if p is not None else None
    if t is None or t.kind != "name" or keyword.iskeyword(t.text) or (t.line, t.col) in now.words:
        return None
    r = _expr(good, now, t)
    if r is None or good is None or not isinstance(r[7], list) or len(r[7]) != 4:
        return None
    path, wl, c16, e16 = r[7]
    if _key(path) == key:  # this file: carried to the text of now by the unchanged lines
        _, back = good.lines_to(now.lines)
        n = back.get(wl)
        if n is None:
            return None
        return {"uri": uri, "range": {"start": {"line": n - 1, "character": c16}, "end": {"line": n - 1, "character": e16}}}
    target = others.get(_key(path)) or Path(path).as_uri()
    return {"uri": target, "range": {"start": {"line": wl - 1, "character": c16}, "end": {"line": wl - 1, "character": e16}}}


def extended(b: Any, wanted: set[str]) -> dict[str, Any] | None:
    """In the worker: the extended map of a check (DESIGN.md 89.5) in the places of the .bogo
    files, for the files the server holds open, and the members of the classes met. None when the
    check did not reach the type checker or gave no map."""
    from bogolang import typemap

    if b.types is None:
        return None
    outs = {os.path.normcase(os.path.abspath(out)): v for out, v in b.sources.items()}
    written: dict[str, list[str]] = {}

    def where(w: tuple[str, int, int] | None, name: str) -> list[Any] | None:
        got = outs.get(os.path.normcase(os.path.abspath(w[0]))) if w is not None and name else None
        if got is None or w is None:
            return None
        bogo, src, hdr = got
        if w[1] == hdr + 1:
            return None
        wl = w[1] - (w[1] > hdr)
        lines = written.setdefault(str(bogo), src.text.split("\n"))
        q = src.place(wl, typemap.chars(lines[wl - 1] if wl <= len(lines) else "", w[2]))
        text = src.lines[q.line - 1] if 1 <= q.line <= len(src.lines) else ""
        m = re.compile(rf"(?<!\w){re.escape(name)}(?!\w)").search(text, q.col)
        if m is None or m.start() > q.col + 80:
            return None
        return [str(bogo), q.line, _utf16(text, m.start()), _utf16(text, m.end())]

    files: dict[str, list[Row]] = {}
    members: dict[str, dict[str, list[Any]]] = {}
    for bogo, src, hdr in b.sources.values():
        m = b.types.get(bogo)
        if m is None:
            continue
        for c, ms in m.members.items():
            members.setdefault(c, {n: list(v) for n, v in ms.items() if "__bogo_" not in v[1]})
        if _key(bogo) not in wanted:
            continue
        rows: list[Row] = []
        for i in m.info:
            line, col, end_line, end_col = i.place
            if hdr + 1 in (line, end_line) or i.name.startswith("__bogo_") or "__bogo_" in i.text:
                continue
            line, end_line = line - (line > hdr), end_line - (end_line > hdr)
            q = src.place(line, col, end_line, end_col)
            rows.append([q.line, q.col, q.end_line, q.end_col, i.name, i.role, i.text, where(i.where, i.name),
                         list(i.classes)])
        files[str(bogo)] = rows
    return {"files": files, "members": members}


def serve() -> int:
    """`bogo lsp`: one session on the standard input and output."""
    out = sys.stdout.buffer
    sys.stdout = sys.stderr  # nothing but protocol messages may reach the output
    return Server(sys.stdin.buffer, out).run()


# ---------------------------------------------------------------- the worker

def _one(ask: dict[str, Any]) -> dict[str, Any]:
    """One check, as `bogo check --json --stdin` makes it, with the texts of all open files."""
    from bogolang import cli, diag

    file = Path(ask["file"])
    if not file.parent.is_dir():  # as bogo check --stdin says it
        return {"error": f"Folder not found: {file.parent}"}
    diag.GIVEN.clear()
    diag.GIVEN.update({Path(p).resolve(): t for p, t in ask["texts"].items()})
    try:
        b, _ = cli._build(file, show=False)
        try:
            data = extended(b, {_key(p) for p in ask["texts"]})
        except Exception as e:  # the map is extra: its failure never hides the mistakes of the check
            print(f"bogo lsp worker: no map for the editor: {type(e).__name__}: {e}", file=sys.stderr)
            data = None
        return {"diags": [diag.as_json(d) for d in b.diags], **({"data": data} if data is not None else {})}
    except diag.BogoError as e:
        return {"diags": [diag.as_json(d) for d in e.diags]}
    except OSError as e:
        return {"error": str(e) if e.args and not e.filename else f"{e.strerror}: {e.filename}"}
    except Exception as e:  # the worker answers every check; the server shows the reason
        return {"error": f"{type(e).__name__}: {e}"}
    finally:
        diag.GIVEN.clear()


def work() -> None:
    """The worker: one check for each line of its input, one answer for each on its output, then a
    line with its memory after the cure of DESIGN.md 89.21."""
    from bogolang import typemap

    typemap.EXTRA = True  # the worker asks for the text of each type, the definitions and the members
    project.own_resources()
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)  # what a check prints goes to the standard error, never into an answer
    sys.stdout = sys.stderr
    for line in sys.stdin.buffer:
        try:
            ask = json.loads(line)
            answer = _one(ask) if isinstance(ask, dict) else {"error": "a request must be a JSON object"}
        except ValueError:
            answer = {"error": "a request that is not JSON"}
        out.write(json.dumps(answer).encode("utf-8") + b"\n")
        out.flush()
        typemap.forget()
        gc.collect()
        out.write(json.dumps({"mb": round(_memory_mb(), 1)}).encode("utf-8") + b"\n")
        out.flush()


if __name__ == "__main__":
    work()
