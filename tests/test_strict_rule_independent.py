"""Part 3 of 0.3.0, step 3b (DESIGN.md 90.45 sections 6, 7, 10.8): the project rule of strict
host keys. Independent tests.

Written from the contract (90.45, read whole, with point 15) by a worker that did not read the code.
Step 3a (the option `strict` of `ssh`) has its own file, `test_host_keys_independent.py`.

Safety. In this process: HOME and USERPROFILE in a temporary folder, a fake `keyring` in
`sys.modules`, and a guard that refuses any socket connection that is not to a test server of this
file on 127.0.0.1. Child processes get the same guard and fake keyring through a `sitecustomize` on
their PYTHONPATH; a program that opens a session first checks that this guard is loaded in its own
process, and opens nothing when it is not. Devices are 192.0.2.11 (a range kept for documents);
the guard refuses it. Every other child run uses `--replay` or opens no session.

Where the contract can be read two ways, the test takes one reading and says so in a comment
marked READING.
"""
from __future__ import annotations

import io
import json
import os
import re
import socket
import subprocess
import sys
import textwrap
import threading
import types
import zipfile
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import Any

import paramiko
import pytest

import bogolang
from bogolang import device, project
from bogolang.device import Device, ssh
from bogolang.diag import BogoError, render
from bogolang.net import IP
from bogolang.secret import Secret

# =============================================================================================
# Private names the contract allows (90.45 10.7), and only these
# =============================================================================================

SEAM = "_SSH_PORT"  # 90.45 9.4 and 10.7: the one port seam, `device._SSH_PORT`
ASKED = "_ASKED"  # 90.45 10.2 and 10.7: the logins asked in this run
# The fake `keyring` in `sys.modules` (90.45 10.2 and 10.7) is `fake_store` below.

VAR = "BOGO_STRICT_HOST_KEYS"  # 90.45 6.5: the variable is named by the contract
RULE = "strict_host_keys = true"  # 90.45 6.1, 6.2
A = "192.0.2.11"
WINDOWS = sys.platform == "win32"
EXE = ".exe" if WINDOWS else ""
PKG_PARENT = Path(bogolang.__file__).resolve().parent.parent  # the Bogolang under test (repo or a copy)
BOGO = [sys.executable, "-m", "bogolang"]

MSG_TOML = "strict_host_keys must be true or false"
HINT_TOML = "Write strict_host_keys = true, or remove the line."
MSG_CHECK = ("this project checks host keys (strict_host_keys = true in bogo.toml), so strict=False is "
             "refused")
HINT_CHECK = "Remove strict=False: every session of this project checks host keys."

try:
    import PyInstaller  # noqa: F401

    HAVE_PYINSTALLER = True
except ImportError:
    HAVE_PYINSTALLER = False

needs_pyinstaller = pytest.mark.skipif(not HAVE_PYINSTALLER, reason="PyInstaller is not installed in this Python")


# =============================================================================================
# Keys and the guards of this process (90.45 10.1, 10.2)
# =============================================================================================


@cache
def _key(name: str) -> paramiko.PKey:
    if name.startswith("ec"):
        return paramiko.ECDSAKey.generate()
    return paramiko.RSAKey.generate(2048)


def pub(name: str) -> str:
    k = _key(name)
    return f"{k.get_name()} {k.get_base64()}"


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    h = tmp_path / "home"
    (h / ".ssh").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    for v in ("BOGO_REPLAY", "BOGO_SAVE_REPLAY", VAR):
        monkeypatch.delenv(v, raising=False)
    assert Path.home() == h
    return h


ATTEMPTS: list[tuple[Any, ...]] = []
OUR_PORTS: set[int] = set()


@pytest.fixture(autouse=True)
def only_127(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[tuple[Any, ...]]]:
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    ATTEMPTS.clear()

    def allowed(address: Any) -> bool:
        return isinstance(address, tuple) and address[0] == "127.0.0.1" and address[1] in OUR_PORTS

    def connect(self: socket.socket, address: Any) -> None:
        if not allowed(address):
            ATTEMPTS.append(tuple(address) if isinstance(address, tuple) else (address,))
            raise ConnectionRefusedError(111, "refused by the test guard: tests contact 127.0.0.1 only")
        real_connect(self, address)

    def connect_ex(self: socket.socket, address: Any) -> int:
        if not allowed(address):
            ATTEMPTS.append(tuple(address) if isinstance(address, tuple) else (address,))
            return 111
        return real_connect_ex(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    yield ATTEMPTS
    ATTEMPTS.clear()


class Store:
    def __init__(self) -> None:
        self.data: dict[tuple[str, str], str] = {}
        self.reads: list[tuple[str, str]] = []


@pytest.fixture(autouse=True)
def fake_store(monkeypatch: pytest.MonkeyPatch) -> Store:
    st = Store()
    kr = types.ModuleType("keyring")
    errors = types.ModuleType("keyring.errors")

    class KeyringError(Exception):
        pass

    def get_password(service: str, name: str) -> str | None:
        st.reads.append((service, name))
        return st.data.get((service, name))

    def set_password(service: str, name: str, value: str) -> None:
        st.data[(service, name)] = value

    def delete_password(service: str, name: str) -> None:
        del st.data[(service, name)]

    setattr(errors, "KeyringError", KeyringError)
    for k, v in {"get_password": get_password, "set_password": set_password,
                 "delete_password": delete_password, "errors": errors}.items():
        setattr(kr, k, v)
    monkeypatch.setitem(sys.modules, "keyring", kr)
    monkeypatch.setitem(sys.modules, "keyring.errors", errors)
    monkeypatch.setattr(device, ASKED, {})
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    device.store_login("default", "tester", Secret("pw-example"), None)
    st.reads.clear()
    monkeypatch.setattr(device, ASKED, {})
    return st


# =============================================================================================
# A small SSH server on 127.0.0.1 that refuses every login (90.45 10.3)
# =============================================================================================


class _Iface(paramiko.ServerInterface):
    def __init__(self, srv: SSHServer) -> None:
        self.srv = srv

    def get_allowed_auths(self, username: str) -> str:
        return "password,publickey,keyboard-interactive"

    def check_auth_none(self, username: str) -> int:
        self.srv.auths += 1
        return paramiko.AUTH_FAILED

    def check_auth_password(self, username: str, password: str) -> int:
        self.srv.auths += 1  # the password is never kept
        return paramiko.AUTH_FAILED

    def check_auth_publickey(self, username: str, key: paramiko.PKey) -> int:
        self.srv.auths += 1
        return paramiko.AUTH_FAILED

    def check_auth_interactive(self, username: str, submethods: str) -> int:
        self.srv.auths += 1
        return paramiko.AUTH_FAILED


class SSHServer:
    def __init__(self, keys: list[str]) -> None:
        self.keys = [_key(k) for k in keys]
        self.connections = 0
        self.auths = 0
        self._stop = threading.Event()
        self._transports: list[paramiko.Transport] = []
        self._threads: list[threading.Thread] = []
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        s.listen(16)
        s.settimeout(0.1)
        self._lsock = s
        self.port = s.getsockname()[1]
        OUR_PORTS.add(self.port)
        self._spawn(self._loop)

    def _spawn(self, fn: Any, *args: Any) -> None:
        t = threading.Thread(target=fn, args=args, daemon=True)
        self._threads.append(t)
        t.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._lsock.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            self.connections += 1
            self._spawn(self._serve, conn)

    def _serve(self, sock: Any) -> None:
        try:
            t = paramiko.Transport(sock)
            for k in self.keys:
                t.add_server_key(k)
            self._transports.append(t)
            t.start_server(server=_Iface(self))
        except Exception:
            return
        while not self._stop.is_set() and t.is_active():
            try:
                t.accept(0.2)
            except Exception:
                return

    def stop(self) -> None:
        self._stop.set()
        self._lsock.close()
        OUR_PORTS.discard(self.port)
        for t in list(self._transports):
            try:
                t.close()
            except Exception:
                pass
        for th in self._threads:
            th.join(timeout=5)


@pytest.fixture
def srv(monkeypatch: pytest.MonkeyPatch) -> Iterator[SSHServer]:
    s = SSHServer(["ec1"])
    monkeypatch.setattr(device, SEAM, s.port, raising=False)
    yield s
    s.stop()


def kh() -> Path:
    return Path.home() / ".ssh" / "known_hosts"


def HKE() -> type[Exception]:
    cls = getattr(device, "HostKeyError", None)
    assert isinstance(cls, type), "bogolang.device.HostKeyError does not exist"
    return cls


def dev(name: str = "R1", ip: str = "127.0.0.1", **kw: Any) -> Device:
    return Device(name=name, ip=IP(ip), **kw)


def opens_strict(call: Any) -> Exception:
    """The call must raise a HostKeyError (returned)."""
    try:
        r = call()
    except Exception as e:
        assert isinstance(e, HKE()), f"expected a HostKeyError, got {type(e).__name__}: {e}"
        return e
    close = getattr(r, "close", None)
    if callable(close):
        close()
    raise AssertionError("no HostKeyError: the session was not strict")


def login_attempted(call: Any) -> None:
    """Not strict: the unknown key is accepted, so the test server then refuses the login."""
    with pytest.raises(Exception) as ei:
        call()
    e = ei.value
    cls = getattr(device, "HostKeyError", None)
    assert not (isinstance(cls, type) and isinstance(e, cls)), f"refused by the key check: {e}"
    assert isinstance(e, PermissionError), f"expected the refused login, got {type(e).__name__}: {e}"


# =============================================================================================
# 1. bogo.toml: the line read, refused when not a boolean, kept by save (6.2, 7)
# =============================================================================================


def toml(folder: Path, extra: str = "", packages: str = "") -> Path:
    from bogolang.project import running_engine

    folder.mkdir(parents=True, exist_ok=True)
    text = f'[project]\nname = "demo"\nedition = "2027"\nengine = "{running_engine()}"\n{extra}'
    text += "\n[packages]\n" + packages
    p = folder / "bogo.toml"
    p.write_text(text, encoding="utf-8")
    return p


def rule_value(folder: Path) -> Any:
    # READING: 6.2 "Project gains the field": the field is named as the key, `strict_host_keys`.
    p = project.load(folder)
    assert hasattr(p, "strict_host_keys"), "Project has no field strict_host_keys"
    return p.strict_host_keys


def test_toml_rule_true_is_read(tmp_path: Path) -> None:
    toml(tmp_path, RULE + "\n")
    assert rule_value(tmp_path) is True


@pytest.mark.parametrize("extra", ["", "strict_host_keys = false\n"])
def test_toml_rule_missing_or_false_means_no_rule(tmp_path: Path, extra: str) -> None:
    toml(tmp_path, extra)
    assert rule_value(tmp_path) is False


def test_toml_without_the_line_loads_and_saves_as_before(tmp_path: Path) -> None:
    """7: a project of 0.2.0 (no line) loads, and saving it writes no such line. Behaviour of today."""
    toml(tmp_path)
    p = project.load(tmp_path)
    project.save(p)
    assert "strict_host_keys" not in (tmp_path / "bogo.toml").read_text(encoding="utf-8")
    assert project.load(tmp_path) == p


@pytest.mark.parametrize("value", ['"yes"', '"true"', "1", "0", '"false"', "[true]"])
def test_toml_rule_not_a_boolean_is_a_load_error(tmp_path: Path, value: str) -> None:
    """6.2 and 7: an error of bogo.toml at its line, message and hint exact."""
    toml(tmp_path, f"strict_host_keys = {value}\n")  # line 5 of the file
    with pytest.raises(BogoError) as ei:
        project.load(tmp_path)
    d = ei.value.diags[0]
    assert Path(d.path) == tmp_path / "bogo.toml"
    assert d.line == 5
    assert d.level == "error"
    assert MSG_TOML in render(d)
    assert d.hint == HINT_TOML


def test_toml_save_keeps_the_rule(tmp_path: Path) -> None:
    toml(tmp_path, RULE + "\n", packages='netmiko = ">=4"\n')
    p = project.load(tmp_path)
    project.save(p)
    text = (tmp_path / "bogo.toml").read_text(encoding="utf-8")
    assert re.search(r"(?m)^strict_host_keys\s*=\s*true\s*$", text), text
    # 6.1: under [project]
    head = text.split("[packages]")[0]
    assert "[project]" in head and "strict_host_keys" in head, text
    assert rule_value(tmp_path) is True
    assert project.load(tmp_path) == p


# =============================================================================================
# Child processes: the guard, the command, the projects
# =============================================================================================


GUARD = textwrap.dedent("""\
    import os, socket, sys, types
    sys.modules["strict_guard_marker"] = types.ModuleType("strict_guard_marker")
    _real = socket.socket.connect
    def _note(address):
        f = os.environ.get("STRICT_ATTEMPTS_FILE")
        if f:
            with open(f, "a", encoding="utf-8") as h:
                h.write(repr(address) + "\\n")
    def _connect(self, address):
        ports = {int(x) for x in os.environ.get("HOSTKEY_TEST_PORTS", "").split(",") if x}
        if not (isinstance(address, tuple) and address[0] == "127.0.0.1" and address[1] in ports):
            _note(address)
            raise ConnectionRefusedError(111, "refused by the test guard")
        return _real(self, address)
    def _connect_ex(self, address):
        try:
            _connect(self, address)
            return 0
        except ConnectionRefusedError:
            return 111
    socket.socket.connect = _connect
    socket.socket.connect_ex = _connect_ex
    _store = {}
    kr = types.ModuleType("keyring")
    errors = types.ModuleType("keyring.errors")
    class KeyringError(Exception):
        pass
    errors.KeyringError = KeyringError
    kr.errors = errors
    def _get(s, n):
        f = os.environ.get("STRICT_READS_FILE")
        if f:
            with open(f, "a", encoding="utf-8") as h:
                h.write(repr((s, n)) + "\\n")
        return _store.get((s, n))
    def _set(s, n, v):
        _store[(s, n)] = v
    def _del(s, n):
        del _store[(s, n)]
    kr.get_password = _get
    kr.set_password = _set
    kr.delete_password = _del
    sys.modules["keyring"] = kr
    sys.modules["keyring.errors"] = errors
    if os.environ.get("STRICT_TEST_LOGIN") == "1":
        try:
            _f = os.environ.pop("STRICT_READS_FILE", None)
            from bogolang import device as _d
            from bogolang.secret import Secret as _S
            _d.store_login("default", "tester", _S("pw-example"), None)
            if _f:
                os.environ["STRICT_READS_FILE"] = _f
        except Exception as _e:
            sys.stderr.write("guard: no test login: %r\\n" % (_e,))
    """)


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    base = tmp_path_factory.mktemp("strict")
    guard = base / "guard"
    guard.mkdir()
    (guard / "sitecustomize.py").write_text(GUARD, encoding="utf-8")
    h = base / "home"
    (h / ".ssh").mkdir(parents=True)  # no known_hosts: every live strict session is `unknown`
    return {"base": base, "guard": guard, "home": h}


def child_env(w: dict[str, Path], var: str | None = None, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("BOGO_")}
    env["BOGOLANG_HOME"] = os.environ["BOGOLANG_HOME"]
    env["HOME"] = env["USERPROFILE"] = str(w["home"])
    env["PYTHONPATH"] = os.pathsep.join([str(w["guard"]), str(PKG_PARENT)])
    env["PYTHONIOENCODING"] = "utf-8"
    env["HOSTKEY_TEST_PORTS"] = ""
    env.pop("BOGO_YES", None)
    if var is not None:
        env[VAR] = var
    env.update(extra)
    return env


def bogo(w: dict[str, Path], cwd: Path, *args: str, var: str | None = None, timeout: int = 600,
         stdin: str | None = None, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([*BOGO, *args], cwd=cwd, env=child_env(w, var, **extra), capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=timeout,
                          input=stdin, stdin=None if stdin is not None else subprocess.DEVNULL)


def show(p: subprocess.CompletedProcess[str]) -> str:
    return f"rc={p.returncode}\n--- out\n{p.stdout}\n--- err\n{p.stderr}"


def prog(body: str, top: str = "", name: str = "Main") -> str:
    head = f"edition 2027\n{textwrap.dedent(top)}class {name}:\n    @staticmethod\n    def main(args: list[str]) -> None:\n"
    return head + textwrap.indent(textwrap.dedent(body), "        ")


ENV_PROG = prog("""\
    print("VAR=" + os.environ.get("BOGO_STRICT_HOST_KEYS", "none"))
    """, top="import os\n")

# The program opens sessions only when the guard is loaded in its own process.
SESSION_PROG = prog("""\
    if "strict_guard_marker" not in sys.modules:
        print("NOGUARD")
        return
    d: Device = Device(name="R1", ip=IP("192.0.2.11"))
    flag: bool = len(args) > 99
    try:
        ssh(d, strict=flag)
        print("OPENED")
    except HostKeyError as e:
        print("HKE", e.case, e.device)
    except Exception as e:
        print("OTHER", type(e).__name__)
    try:
        backup(d)
        print("OPENED")
    except HostKeyError as e:
        print("HKE", e.case, e.device)
    except Exception as e:
        print("OTHER", type(e).__name__)
    """, top="import sys\n", name="Sessions")

CHANGE_PROG = prog("""\
    if "strict_guard_marker" not in sys.modules:
        print("NOGUARD")
        return
    d: Device = Device(name="R1", ip=IP("192.0.2.11"))
    try:
        change on d:
            apply:
                interface Loopback1
                 description example
            rollback:
                interface Loopback1
                 no description
            verify:
                "example" in show("running-config interface Loopback1")
        print("DONE")
    except Exception as e:
        x: BaseException | None = e
        found: str = "none"
        while x is not None:
            if isinstance(x, HostKeyError):
                found = x.case
                break
            x = x.__cause__ or x.__context__
        print("ERR", type(e).__name__, "HKE", found)
    """, top="import sys\n", name="Changer")

REPLAY_PROG = prog("""\
    d: Device = Device(name="R1", ip=IP("192.0.2.11"))
    with ssh(d) as s:
        print("VERSION", "17.06.05" in s.show("version").text)
    """, name="Replayer")

TEST_PROG = textwrap.dedent("""\
    edition 2027
    class Test:
        def test_session(self) -> None:
            d: Device = Device(name="R1", ip=IP("192.0.2.11"))
            with ssh(d) as s:
                assert "17.06.05" in s.show("version").text
    """)


def add_rule(folder: Path, line: str = RULE) -> None:
    t = folder / "bogo.toml"
    text = t.read_text(encoding="utf-8")
    assert "[project]\n" in text, text
    t.write_text(text.replace("[project]\n", f"[project]\n{line}\n", 1), encoding="utf-8")


def saved(folder: Path) -> Path:
    (folder / "R1").mkdir(parents=True, exist_ok=True)
    (folder / "R1" / "show_version.txt").write_text("Cisco IOS XE Software, Version 17.06.05\n", encoding="utf-8")
    return folder


def new_project(w: dict[str, Path], name: str, rule: bool) -> Path:
    p = bogo(w, w["base"], "new", name, timeout=120)
    assert p.returncode == 0, show(p)
    root = w["base"] / name
    if rule:
        add_rule(root)
    return root


@pytest.fixture(scope="module")
def proj_run(world: dict[str, Path]) -> Path:
    """A project with the rule: programs that run, a test file with saved answers."""
    root = new_project(world, "withrule", True)
    for n, t in {"env.bogo": ENV_PROG.replace("class Main", "class Env"), "sessions.bogo": SESSION_PROG, "changer.bogo": CHANGE_PROG, "replayer.bogo": REPLAY_PROG}.items():
        (root / n).write_text(t, encoding="utf-8")
    (root / "tests").mkdir(exist_ok=True)
    (root / "tests" / "test_strict.bogo").write_text(TEST_PROG, encoding="utf-8")
    saved(root / "tests" / "replay")
    saved(root / "saved")
    return root


@pytest.fixture(scope="module")
def proj_plain(world: dict[str, Path]) -> Path:
    """A project without the rule."""
    root = new_project(world, "norule", False)
    (root / "env.bogo").write_text(ENV_PROG.replace("class Main", "class Env"), encoding="utf-8")
    (root / "sessions.bogo").write_text(SESSION_PROG, encoding="utf-8")
    return root


@pytest.fixture(scope="module")
def lone(world: dict[str, Path]) -> Path:
    d = world["base"] / "lone"
    d.mkdir(exist_ok=True)
    (d / "env.bogo").write_text(ENV_PROG.replace("class Main", "class Env"), encoding="utf-8")
    return d


def var_seen(p: subprocess.CompletedProcess[str]) -> str:
    m = re.findall(r"VAR=(\S+)", p.stdout)
    assert len(m) == 1, show(p)
    return m[0]


# =============================================================================================
# 2. bogo.toml through the bogo command (6.2: bogo add, bogo remove, bogo engine use keep the line)
# =============================================================================================


def test_cli_bad_value_stops_at_load(world: dict[str, Path]) -> None:
    root = new_project(world, "badvalue", False)
    add_rule(root, 'strict_host_keys = "yes"')
    p = bogo(world, root, "env", timeout=120)
    assert p.returncode == 1, show(p)
    assert re.search(r"bogo\.toml:2:\d+: error: " + re.escape(MSG_TOML), p.stderr), show(p)
    assert HINT_TOML in p.stderr and "Traceback" not in p.stderr, show(p)


def test_cli_engine_use_keeps_the_rule(world: dict[str, Path]) -> None:
    from bogolang.project import running_engine

    root = new_project(world, "engineuse", True)
    p = bogo(world, root, "engine", "use", running_engine(), timeout=120)
    assert p.returncode == 0, show(p)
    assert rule_value(root) is True
    assert RULE in (root / "bogo.toml").read_text(encoding="utf-8")


def _wheel(folder: Path) -> Path:
    """A tiny pure package as a wheel, made here: `bogo add --from` installs it with no internet."""
    folder.mkdir(parents=True, exist_ok=True)
    w = folder / "strictprobe-1.0-py3-none-any.whl"
    di = "strictprobe-1.0.dist-info"
    files = {
        "strictprobe/__init__.py": "X = 1\n",
        f"{di}/METADATA": "Metadata-Version: 2.1\nName: strictprobe\nVersion: 1.0\n",
        f"{di}/WHEEL": "Wheel-Version: 1.0\nGenerator: hand\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    record = "".join(f"{n},,\n" for n in files) + f"{di}/RECORD,,\n"
    with zipfile.ZipFile(w, "w") as z:
        for n, t in files.items():
            z.writestr(n, t)
        z.writestr(f"{di}/RECORD", record)
    return folder


def test_cli_add_and_remove_keep_the_rule(world: dict[str, Path]) -> None:
    root = new_project(world, "addremove", True)
    wheels = _wheel(world["base"] / "wheels")
    p = bogo(world, root, "add", "strictprobe", "--from", str(wheels))
    assert p.returncode == 0, show(p)
    text = (root / "bogo.toml").read_text(encoding="utf-8")
    assert "strictprobe" in text and RULE in text, text
    assert rule_value(root) is True
    p = bogo(world, root, "remove", "strictprobe")
    assert p.returncode == 0, show(p)
    text = (root / "bogo.toml").read_text(encoding="utf-8")
    assert "strictprobe" not in text and RULE in text, text
    assert rule_value(root) is True


# =============================================================================================
# 3. The check (6.4): a literal strict=False refused in a project with the rule
# =============================================================================================

CHECKED = prog("""\
    d: Device = Device(name="R1", ip=IP("192.0.2.11"))
    j: Device = Device(name="J1", ip=IP("192.0.2.12"))
    flag: bool = len(args) > 5
    a: Session = ssh(d, strict=False)
    b: Session = ssh(d, None, False)
    c: Session = ssh(d, strict=True)
    e: Session = ssh(d)
    f: Session = ssh(d, strict=flag)
    g: Session = ssh(d, j, True)
    h: Session = ssh(d, via=j, strict=False)
    print(a, b, c, e, f, g, h)
    """, name="Checked")
REFUSED_LINES = {8, 9, 14}  # line k of the body is line k + 4 of the program
COLS = {8: ("strict=False", "False"), 9: ("False)",), 14: ("strict=False", "False")}

OWN_SSH = textwrap.dedent("""\
    edition 2027
    class ssh:
        def __init__(self, d: Device, via: Device | None = None, strict: bool = False) -> None:
            self.d: Device = d
    class OwnSsh:
        @staticmethod
        def main(args: list[str]) -> None:
            d: Device = Device(name="R1", ip=IP("192.0.2.11"))
            x: ssh = ssh(d, strict=False)
            y: ssh = ssh(d, None, False)
            print(x, y)
    """)


@pytest.fixture(scope="module")
def proj_check(world: dict[str, Path]) -> Path:
    root = new_project(world, "checkrule", True)
    (root / "checked.bogo").write_text(CHECKED, encoding="utf-8")
    own = new_project(world, "ownrule", True)  # alone: a check in a project shows the other files too
    (own / "ownssh.bogo").write_text(OWN_SSH, encoding="utf-8")
    plain = world["base"] / "checkplain"
    plain.mkdir(exist_ok=True)
    (plain / "checked.bogo").write_text(CHECKED, encoding="utf-8")
    return root


def errors_of(p: subprocess.CompletedProcess[str], name: str) -> list[tuple[int, int, str]]:
    return [(int(m[0]), int(m[1]), m[2]) for m in
            re.findall(re.escape(name) + r":(\d+):(\d+): error: (.*)", p.stderr)]


def test_check_refuses_exactly_the_literal_false(world: dict[str, Path], proj_check: Path) -> None:
    p = bogo(world, proj_check, "check", "checked.bogo")
    assert p.returncode == 1, show(p)
    errs = errors_of(p, "checked.bogo")
    assert {line for line, _, _ in errs} == REFUSED_LINES, show(p)
    assert all(msg.strip() == MSG_CHECK for _, _, msg in errs), show(p)
    assert p.stderr.count(HINT_CHECK) == len(REFUSED_LINES), show(p)


def test_check_error_stands_at_the_argument(world: dict[str, Path], proj_check: Path) -> None:
    # READING: 6.4 "an error at that argument": the column (from 1) of the argument, for a keyword
    # either at `strict` or at its value `False`; for the third argument at `False`.
    p = bogo(world, proj_check, "check", "checked.bogo")
    lines = CHECKED.splitlines()
    assert len(errors_of(p, "checked.bogo")) == len(REFUSED_LINES), show(p)
    for line, col, _ in errors_of(p, "checked.bogo"):
        text = lines[line - 1]
        allowed = {text.index(x) + 1 for x in COLS[line]}
        assert col in allowed, (line, col, text, show(p))


def test_check_same_file_outside_a_project_passes(world: dict[str, Path], proj_check: Path) -> None:
    """6.4: outside such a project nothing changes. Behaviour of today."""
    p = bogo(world, world["base"] / "checkplain", "check", "checked.bogo")
    assert p.returncode == 0, show(p)
    assert MSG_CHECK not in p.stderr


def test_check_project_without_the_rule_passes(world: dict[str, Path], proj_plain: Path) -> None:
    (proj_plain / "checked.bogo").write_text(CHECKED, encoding="utf-8")
    p = bogo(world, proj_plain, "check", "checked.bogo")
    assert p.returncode == 0, show(p)


def test_check_a_file_with_its_own_ssh_passes(world: dict[str, Path], proj_check: Path) -> None:
    # READING: 6.4 "a file that gives ssh its own meaning (rule 9.2)": here a class `ssh` at the top.
    p = bogo(world, world["base"] / "ownrule", "check", "ownssh.bogo")
    assert p.returncode == 0, show(p)
    assert MSG_CHECK not in p.stderr


def test_check_json_form_carries_the_refusal(world: dict[str, Path], proj_check: Path) -> None:
    """6.4: the language server goes through `bogo check --json`."""
    p = bogo(world, proj_check, "check", "--json", "checked.bogo")
    assert MSG_CHECK in p.stdout, show(p)
    for line in p.stdout.splitlines():  # JSON lines, each one a JSON text
        if line.strip():
            json.loads(line)


def test_run_of_a_refused_file_runs_nothing(world: dict[str, Path], proj_check: Path) -> None:
    p = bogo(world, proj_check, "run", "checked.bogo")
    assert p.returncode == 1, show(p)
    assert MSG_CHECK in p.stderr and "Session" not in p.stdout, show(p)


def test_test_command_checks_with_the_rule(world: dict[str, Path]) -> None:
    """6.4: `bogo test` checks with the rule too: a test file with a literal strict=False fails."""
    root = new_project(world, "testcheck", True)
    (root / "tests").mkdir(exist_ok=True)
    (root / "tests" / "test_bad.bogo").write_text(textwrap.dedent("""\
        edition 2027
        class Test:
            def test_one(self) -> None:
                d: Device = Device(name="R1", ip=IP("192.0.2.11"))
                with ssh(d, strict=False) as s:
                    assert s is not None
        """), encoding="utf-8")
    saved(root / "tests" / "replay")
    p = bogo(world, root, "test")
    assert p.returncode != 0 and MSG_CHECK in (p.stdout + p.stderr), show(p)


# =============================================================================================
# 4. The variable, in this process (6.5): strict only when exactly `1`, read at each call
# =============================================================================================


def test_no_variable_no_rule_unknown_key_accepted(srv: SSHServer) -> None:
    """Behaviour of today: without the variable, a session that is not strict accepts any key."""
    login_attempted(lambda: ssh(dev()))
    assert srv.connections == 1


def test_variable_1_makes_ssh_strict(srv: SSHServer, monkeypatch: pytest.MonkeyPatch, fake_store: Store) -> None:
    monkeypatch.setenv(VAR, "1")
    e = opens_strict(lambda: ssh(dev()))
    assert (e.case, e.device) == ("unknown", "R1")  # type: ignore[attr-defined]
    assert srv.connections == 0 and srv.auths == 0 and not ATTEMPTS and fake_store.reads == []


def test_variable_1_overrides_a_written_strict_false(srv: SSHServer, monkeypatch: pytest.MonkeyPatch) -> None:
    """6.5, decision 8: strict=False at run time is made strict, silently."""
    monkeypatch.setenv(VAR, "1")
    flag = len(sys.argv) > 10_000
    for call in (lambda: ssh(dev(), strict=False), lambda: ssh(dev(), None, False),  # type: ignore[call-arg]
                 lambda: ssh(dev(), strict=flag)):  # type: ignore[call-arg]
        assert opens_strict(call).case == "unknown"  # type: ignore[attr-defined]
    assert srv.connections == 0


@pytest.mark.parametrize("value", ["0", "", "true", "yes", "True", " 1", "1 ", "01", "2"])
def test_only_exactly_1_means_strict(srv: SSHServer, monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv(VAR, value)
    login_attempted(lambda: ssh(dev()))
    assert srv.connections == 1


def test_variable_read_at_each_call(srv: SSHServer, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(VAR, "1")
    opens_strict(lambda: ssh(dev()))
    monkeypatch.delenv(VAR)
    login_attempted(lambda: ssh(dev()))
    monkeypatch.setenv(VAR, "1")
    opens_strict(lambda: ssh(dev()))
    monkeypatch.setenv(VAR, "0")
    login_attempted(lambda: ssh(dev()))
    assert srv.connections == 2


def test_rule_lets_a_known_host_through(srv: SSHServer, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(VAR, "1")
    kh().write_text(f"[127.0.0.1]:{srv.port} {pub('ec1')}\n", encoding="utf-8")
    login_attempted(lambda: ssh(dev()))
    assert srv.connections == 1 and srv.auths >= 1


def test_rule_changed_key_refused(srv: SSHServer, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(VAR, "1")
    kh().write_text(f"[127.0.0.1]:{srv.port} {pub('ec2')}\n", encoding="utf-8")
    e = opens_strict(lambda: ssh(dev(), strict=False))  # type: ignore[call-arg]
    assert e.case == "changed" and srv.auths == 0  # type: ignore[attr-defined]


def test_rule_covers_the_jump_host(monkeypatch: pytest.MonkeyPatch, fake_store: Store) -> None:
    monkeypatch.setenv(VAR, "1")
    e = opens_strict(lambda: ssh(dev(ip=A), via=dev("J1", "198.51.100.7")))
    assert (e.case, e.device) == ("unknown", "J1")  # type: ignore[attr-defined]
    assert not ATTEMPTS and fake_store.reads == []


@pytest.mark.parametrize("platform", ["netmiko:cisco_ios_telnet", "netmiko:cisco_ios_serial"])
def test_rule_refuses_a_platform_with_no_host_key(monkeypatch: pytest.MonkeyPatch, platform: str) -> None:
    monkeypatch.setenv(VAR, "1")
    e = opens_strict(lambda: ssh(dev(ip=A, platform=platform)))
    assert e.case == "no key" and not ATTEMPTS  # type: ignore[attr-defined]


def test_rule_keeps_the_type_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """6.5: the TypeError of 3.2 still holds."""
    monkeypatch.setenv(VAR, "1")
    with pytest.raises(TypeError, match=r"^ssh: strict takes True or False, not int\.$"):
        ssh(dev(ip=A), strict=1)  # type: ignore[call-arg]


def test_rule_under_replay_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: Store) -> None:
    """6.5 and 8: under --replay nothing is contacted and no case is raised, with the rule."""
    monkeypatch.setenv(VAR, "1")
    monkeypatch.setenv("BOGO_REPLAY", str(saved(tmp_path / "saved")))
    with ssh(dev(ip=A)) as s:
        assert "17.06.05" in s.show("version").text
    with ssh(dev(ip=A), strict=False) as s:  # type: ignore[call-arg]
        assert "17.06.05" in s.show("version").text
    assert not ATTEMPTS and fake_store.reads == []


def _builtins() -> list[tuple[str, Any]]:
    from bogolang import logs, optics, routes, snapshot, topology

    return [("backup", device.backup), ("snapshot", snapshot.snapshot), ("routes", routes.routes),
            ("logs", logs.logs), ("optics", optics.optics), ("neighbors", topology.neighbors)]


@pytest.mark.parametrize("name", ["backup", "snapshot", "routes", "logs", "optics", "neighbors"])
def test_rule_covers_the_built_in_commands(name: str, monkeypatch: pytest.MonkeyPatch, fake_store: Store) -> None:
    """6.5: every built-in command that opens its own session is strict under the rule."""
    fn = dict(_builtins())[name]
    monkeypatch.setenv(VAR, "1")
    e = opens_strict(lambda: fn(dev(ip=A)))
    assert e.case == "unknown" and not ATTEMPTS and fake_store.reads == []  # type: ignore[attr-defined]


def test_without_the_rule_the_built_in_commands_try_to_connect(monkeypatch: pytest.MonkeyPatch) -> None:
    """The control of the test above: without the variable a built-in opens a session (refused by the
    guard here). Behaviour of today."""
    with pytest.raises(Exception):
        device.backup(dev(ip=A))
    assert any(a[0] == A for a in ATTEMPTS), ATTEMPTS


def test_rule_covers_topology(monkeypatch: pytest.MonkeyPatch, fake_store: Store) -> None:
    from bogolang import topology

    monkeypatch.setenv(VAR, "1")
    t = topology.topology([dev(ip=A)])
    # READING: reference.md "A device that fails goes to .failed"; the refusal is the sentence of 5.7.
    assert "is not known" in str(t.failed), t.failed
    assert not ATTEMPTS and fake_store.reads == []


# =============================================================================================
# 5. bogo run, bogo shell, bogo test set or remove the variable (6.3, 6.5)
# =============================================================================================


@pytest.mark.parametrize("shellvar", [None, "0", "1"])
def test_run_in_a_project_with_the_rule_sets_1(world: dict[str, Path], proj_run: Path, shellvar: str | None) -> None:
    p = bogo(world, proj_run, "run", "env.bogo", var=shellvar)
    assert p.returncode == 0, show(p)
    assert var_seen(p) == "1"


@pytest.mark.parametrize("shellvar", [None, "1"])
def test_run_in_a_project_without_the_rule_removes_it(world: dict[str, Path], proj_plain: Path,
                                                      shellvar: str | None) -> None:
    p = bogo(world, proj_plain, "run", "env.bogo", var=shellvar)
    assert p.returncode == 0, show(p)
    assert var_seen(p) == "none"


def test_run_of_a_lone_file_removes_a_stray_variable(world: dict[str, Path], lone: Path) -> None:
    p = bogo(world, lone, "run", "env.bogo", var="1")
    assert p.returncode == 0, show(p)
    assert var_seen(p) == "none"


def test_the_project_is_the_one_of_the_file(world: dict[str, Path], proj_run: Path, proj_plain: Path) -> None:
    """6.3: the project of the file run, not of the current folder."""
    p = bogo(world, proj_run, "run", str(proj_plain / "env.bogo"), var="1")
    assert p.returncode == 0, show(p)
    assert var_seen(p) == "none"
    p = bogo(world, proj_plain, "run", str(proj_run / "env.bogo"))
    assert p.returncode == 0, show(p)
    assert var_seen(p) == "1"


SHELL_LINES = 'import os\nprint("VAR=" + os.environ.get("BOGO_STRICT_HOST_KEYS", "none"))\n'


def test_shell_in_a_project_with_the_rule_sets_1(world: dict[str, Path], proj_run: Path) -> None:
    p = bogo(world, proj_run, "shell", var="0", stdin=SHELL_LINES, timeout=300)
    assert var_seen(p) == "1"


def test_shell_in_a_project_without_the_rule_removes_it(world: dict[str, Path], proj_plain: Path) -> None:
    p = bogo(world, proj_plain, "shell", var="1", stdin=SHELL_LINES, timeout=300)
    assert var_seen(p) == "none"


def test_shell_outside_a_project_removes_it(world: dict[str, Path], lone: Path) -> None:
    p = bogo(world, lone, "shell", var="1", stdin=SHELL_LINES, timeout=300)
    assert var_seen(p) == "none"


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def test_run_under_the_rule_makes_ssh_and_backup_strict(world: dict[str, Path], proj_run: Path, tmp_path: Path) -> None:
    """6.5 end to end: a strict=False computed at run time and a built-in command, both strict.
    Nothing is attempted and no login is read."""
    att, reads = tmp_path / "attempts.txt", tmp_path / "reads.txt"
    p = bogo(world, proj_run, "run", "sessions.bogo", STRICT_ATTEMPTS_FILE=str(att), STRICT_READS_FILE=str(reads),
             STRICT_TEST_LOGIN="1")
    assert "NOGUARD" not in p.stdout, show(p)
    assert p.stdout.count("HKE unknown R1") == 2, show(p)
    assert _lines(att) == [] and _lines(reads) == [], (_lines(att), _lines(reads), show(p))


def test_run_without_the_rule_opens_as_today(world: dict[str, Path], proj_plain: Path, tmp_path: Path) -> None:
    """The control: the same program in a project without the rule tries to connect (refused by the
    guard), even with a variable `1` in the shell."""
    att = tmp_path / "attempts.txt"
    p = bogo(world, proj_plain, "run", "sessions.bogo", var="1", STRICT_ATTEMPTS_FILE=str(att),
             STRICT_TEST_LOGIN="1")
    assert "NOGUARD" not in p.stdout, show(p)
    assert "HKE" not in p.stdout and p.stdout.count("OTHER") == 2, show(p)
    assert any(A in x for x in _lines(att)), (_lines(att), show(p))


def test_change_block_under_the_rule_is_strict(world: dict[str, Path], proj_run: Path, tmp_path: Path) -> None:
    """6.5: a change block on a Device opens a strict session under the rule."""
    att, reads = tmp_path / "attempts.txt", tmp_path / "reads.txt"
    p = bogo(world, proj_run, "run", "changer.bogo", STRICT_ATTEMPTS_FILE=str(att), STRICT_READS_FILE=str(reads),
             STRICT_TEST_LOGIN="1")
    assert "NOGUARD" not in p.stdout, show(p)
    # READING: the contract does not say whether the change raises the HostKeyError itself or a
    # ChangeError that carries it; either is taken, found through __cause__/__context__.
    assert "HKE unknown" in p.stdout and "DONE" not in p.stdout, show(p)
    assert _lines(att) == [] and _lines(reads) == [], (_lines(att), _lines(reads), show(p))


def test_replay_under_the_rule_contacts_nothing(world: dict[str, Path], proj_run: Path, tmp_path: Path) -> None:
    """6.5 and 8: --replay under the rule. Behaviour of today that must stay."""
    att = tmp_path / "attempts.txt"
    p = bogo(world, proj_run, "run", "--replay", str(proj_run / "saved"), "replayer.bogo",
             STRICT_ATTEMPTS_FILE=str(att))
    assert p.returncode == 0 and "VERSION True" in p.stdout, show(p)
    assert _lines(att) == []


def test_bogo_test_under_the_rule_runs_on_saved_answers(world: dict[str, Path], proj_run: Path, tmp_path: Path) -> None:
    """6.5: in bogo test (always on saved answers) the rule changes nothing. Behaviour of today."""
    att = tmp_path / "attempts.txt"
    p = bogo(world, proj_run, "test", var="1", STRICT_ATTEMPTS_FILE=str(att))
    assert p.returncode == 0, show(p)
    assert _lines(att) == []


# =============================================================================================
# 6. A packed program carries the rule (6.7, decision 9). Two builds at most.
# =============================================================================================


@needs_pyinstaller
def test_packed_program_of_a_project_with_the_rule_is_strict(world: dict[str, Path], proj_run: Path) -> None:
    p = bogo(world, proj_run, "pack", "env.bogo", timeout=900)
    assert p.returncode == 0, show(p)
    exe = proj_run / "dist" / f"env{EXE}"
    assert exe.is_file(), show(p)
    for shellvar in (None, "0", ""):
        r = subprocess.run([str(exe)], cwd=world["base"], env=child_env(world, shellvar), capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=300, stdin=subprocess.DEVNULL)
        assert r.returncode == 0, show(r)
        assert var_seen(r) == "1", (shellvar, show(r))


@needs_pyinstaller
def test_packed_lone_program_ignores_a_stray_variable(world: dict[str, Path], lone: Path) -> None:
    p = bogo(world, lone, "pack", "env.bogo", timeout=900)
    assert p.returncode == 0, show(p)
    exe = lone / "dist" / f"env{EXE}"
    assert exe.is_file(), show(p)
    r = subprocess.run([str(exe)], cwd=world["base"], env=child_env(world, "1"), capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=300, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, show(r)
    assert var_seen(r) == "none"
