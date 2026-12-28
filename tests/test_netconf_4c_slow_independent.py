"""Independent tests of step 4c of part 4 of 0.4.0, the slow part (DESIGN.md 91.21): a real Ctrl+C sent to a
child program, answers of 64 MiB, and child programs. The server, and how the tests were written, are in
test_netconf_4c_independent.py.

The answers of 32 and 64 MiB are read once, on 127.0.0.1 only; the real stops run on 127.0.0.1 and ::1.
"""
from __future__ import annotations

import csv
import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("paramiko")

from conftest import PROJECT, code, in_main, make_build  # noqa: E402

from bogolang.units import Duration  # noqa: E402
from test_netconf_4c_independent import (  # noqa: E402, F401
    END, H0, H1, MARK, MIB, Conn, Env, N, Server, chunk, env, host, need, stopped, until)

pytestmark = pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")

LINE = "bogo: stopped by Ctrl+C."


# === the check of a program (NX6, NX8) ====================================================================

CHANGE = """\
    r1: Device = Device(name="R1", ip=192.0.2.1, platform="iosxe")
    with {} as nc:
        change on nc:
            apply:
                interface GigabitEthernet0/1
                 description a
            rollback:
                interface GigabitEthernet0/1
                 no description
"""


def test_nx6_a_change_on_a_netconf_session_passes_the_check(tmp_path: Path) -> None:
    need()
    assert make_build(tmp_path / "a", {"main.bogo": in_main(CHANGE.format("ssh(r1)"))}).ok
    b = make_build(tmp_path / "b", {"main.bogo": in_main(CHANGE.format("netconf(r1)"))})
    assert b.ok, b.diags  # since step 5c (DESIGN.md 91.23)


def test_nx8_a_file_with_its_own_netconf(tmp_path: Path) -> None:
    need()
    own = in_main("print(netconf.of(2))\n", top="""\
        class netconf:
            @staticmethod
            def of(n: int) -> int:
                return n + 1
        """)
    inner = in_main("""\
        def netconf(n: int) -> int:
            return n + 1
        print(netconf(2))
        """)
    for name, text in (("a", own), ("b", inner)):
        b = make_build(tmp_path / name, {"main.bogo": text})
        assert b.ok, b.diags
        p = subprocess.run([sys.executable, "-m", "bogolang._exec", str(tmp_path / name / "src"),
                            str(tmp_path / name / "gen"), str(tmp_path / name / "src" / "main.bogo")], cwd=tmp_path,
                           env={**os.environ, "PYTHONPATH": str(PROJECT)}, capture_output=True, text=True, timeout=120)
        assert p.stdout.strip() == "3", p.stderr


# === child programs =======================================================================================

# In the place of the store of logins. It can also make the connect slow, in one call that no stop ends, as the
# connect of Windows.
FAKE_KEYRING = '''\
import json, os, socket, sys
from . import errors

def get_password(service, name):
    return json.dumps({"user": "tester", "password": os.environ["NCTEST_WORD"], "enable": ""})

if os.environ.get("NCTEST_DIALING"):
    def create_connection(address, *a, **kw):
        import ctypes
        open(os.environ["NCTEST_DIALING"], "w").close()
        if sys.platform == "win32":
            ctypes.windll.kernel32.Sleep(8000)
        else:
            ctypes.CDLL(None).sleep(8)
        raise TimeoutError("timed out")
    socket.create_connection = create_connection
'''

PROGRAMS = {
    "Read": """\
        d: Device = Device(name="R1", ip=IP(args[0]), platform="junos")
        with netconf(d, port=int(args[1]), timeout=60s) as nc:
            print("open", flush=True)
            if args[2] == "read":
                r: XmlReply = nc.get_config()
                print(len(r.text), flush=True)
        """,
    "Leaves": """\
        d: Device = Device(name="R1", ip=IP(args[0]), platform="junos")
        nc: NetconfSession = netconf(d, port=int(args[1]))
        nc.get()
        print("open", flush=True)
        """,
    "Four": """\
        devices: list[Device] = [Device(name="R" + p, ip=IP(args[0]), platform="junos", site=p) for p in args[1:]]
        for d in devices parallel 4:
            with netconf(d, port=int(d.site)) as nc:
                r: XmlReply = nc.get_config()
                print(d.name + " " + r.text, flush=True)
        """,
}


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Callable[[], Path]:
    """The programs are checked once, at the first test that asks; each run then starts at once."""
    made: list[Path] = []

    def programs() -> Path:
        need()
        if not made:
            made.append(_build(tmp_path_factory.mktemp("programs")))
        return made[0]
    return programs


def _build(base: Path) -> Path:
    for name, body in PROGRAMS.items():
        b = make_build(base, {f"{name}.bogo": in_main(body, name=name)}, entry=f"{name}.bogo")
        assert b.ok, b.diags
    (base / "fake" / "keyring").mkdir(parents=True)
    (base / "fake" / "keyring" / "__init__.py").write_text(FAKE_KEYRING, encoding="utf-8")
    (base / "fake" / "keyring" / "errors.py").write_text("class KeyringError(Exception): ...\n", encoding="utf-8")
    return base


def _child_env(programs: Path, e: Env, **more: str) -> dict[str, str]:
    got = {k: v for k, v in os.environ.items() if not k.startswith("BOGO_")}
    got.update(PYTHONPATH=os.pathsep.join([str(programs / "fake"), str(PROJECT)]), PYTHONIOENCODING="utf-8",
               NO_COLOR="1", NCTEST_WORD=e.passwords["default"], **more)
    return got


def _command(programs: Path, name: str, *args: object) -> list[str]:
    return [sys.executable, "-m", "bogolang._exec", str(programs / "src"), str(programs / "gen"),
            str(programs / "src" / f"{name}.bogo"), *map(str, args)]


def _run(programs: Path, e: Env, name: str, *args: object, **more: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(_command(programs, name, *args), cwd=programs, env=_child_env(programs, e, **more),
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", timeout=60)


# On Windows the stop is a console event for the whole console: a helper runs the program in a console of its
# own, with no window (as tests/test_ctrl_c_independent.py does). It presses when the file "press" is there.
_HELPER = r"""
import ctypes, json, os, subprocess, sys, time
cmd = json.loads(sys.argv[1])
k = ctypes.windll.kernel32
k.SetConsoleCtrlHandler(None, False)
with open("out.txt", "w") as out, open("err.txt", "w") as err:
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=err)
end = time.monotonic() + 40
while not os.path.exists("press") and p.poll() is None and time.monotonic() < end:
    time.sleep(0.02)
sent, t0 = False, time.monotonic()
if p.poll() is None and os.path.exists("press"):
    k.SetConsoleCtrlHandler(None, True)
    t0 = time.monotonic()
    sent = bool(k.GenerateConsoleCtrlEvent(0, 0))
try:
    code = p.wait(timeout=30)
except subprocess.TimeoutExpired:
    p.kill()
    code = "did not end"
took = time.monotonic() - t0
read = lambda n: open(n, encoding="utf-8", errors="replace").read()
with open("result.tmp", "w", encoding="utf-8") as f:
    json.dump({"sent": sent, "code": code, "took": took, "out": read("out.txt"), "err": read("err.txt")}, f)
os.replace("result.tmp", "result.json")
"""


def _default_stop() -> None:
    signal.signal(signal.SIGINT, signal.SIG_DFL)


def _press(cmd: list[str], cwd: Path, env_: dict[str, str], ready: Callable[[], object], pause: float) -> dict[str, Any]:
    """Run cmd, send it a real Ctrl+C when ready() holds, and say how it ended."""
    if sys.platform == "win32":
        (cwd / "helper.py").write_text(_HELPER, encoding="utf-8")
        h = subprocess.Popen([sys.executable, "helper.py", json.dumps(cmd)], cwd=cwd, env=env_,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            assert until(lambda: ready() or h.poll() is not None, 30)
            time.sleep(pause)
            (cwd / "press").touch()
            h.wait(90)
        finally:
            if h.poll() is None:
                h.kill()
        got: dict[str, Any] = json.loads((cwd / "result.json").read_text(encoding="utf-8"))
        assert got["code"] == 130 or got["sent"], got
        return got
    p = subprocess.Popen(cmd, cwd=cwd, env=env_, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, encoding="utf-8", start_new_session=True, preexec_fn=_default_stop)
    try:
        assert until(lambda: ready() or p.poll() is not None, 30)
        time.sleep(pause)
        t0 = time.monotonic()
        os.killpg(p.pid, signal.SIGINT)
        out, err = p.communicate(timeout=30)
        return {"code": p.returncode, "took": time.monotonic() - t0, "out": out, "err": err}
    finally:
        if p.poll() is None:
            p.kill()


def _never(c: Conn, mid: str) -> None:
    pass


def _slow_answer(c: Conn, mid: str) -> None:
    c.raw(b"\n#9000\n")
    while True:
        c.raw(b"x")
        time.sleep(0.02)


def one_chunk(size: int, unit: bytes = b"x") -> Callable[[Conn, str], None]:
    """An answer of exactly `size` bytes in one chunk. `unit` is repeated in it."""
    def answer(c: Conn, mid: str) -> None:
        head, tail = f'<rpc-reply message-id="{mid}"><data>'.encode(), b"</data></rpc-reply>"
        room = size - len(head) - len(tail)
        body = unit * (room // len(unit))
        c.raw(chunk(head + body + b" " * (room - len(body)) + tail) + END)
    return answer


CASES: dict[str, tuple[dict[str, Any], str, float]] = {  # section 3: the server, when it is ready, the pause
    "1 the connect": ({}, "dialing", 0.3),
    "2 no banner": ({"tcp": "mute"}, "conns", 0.3),
    "2 no answer to the login": ({"auth": "silent"}, "waiting", 0.3),
    "2 no answer to the subsystem": ({"subsystem": "silent"}, "waiting", 0.3),
    "2 no hello": ({"hello": None}, "hello_sent", 0.3),
    "3 a long request": ({"answers": [_never]}, "requests", 0.5),
    "4 a slow answer": ({"answers": [_slow_answer]}, "requests", 1.0),
    "5 no answer to the close": ({"on_close": "silent"}, "requests", 0.5),
    "6 a chunk of 16 MiB": ({"answers": [one_chunk(16 * MIB)]}, "requests", 0.1),
    "6 a chunk of 32 MiB": ({"answers": [one_chunk(32 * MIB)]}, "requests", 0.2),
    "6 a chunk of 64 MiB": ({"answers": [one_chunk(64 * MIB)]}, "requests", 0.4),
}


@pytest.mark.parametrize("case", CASES)
def test_nx90_a_real_ctrl_c(env: Env, host: str, built: Callable[[], Path], tmp_path: Path, case: str) -> None:
    programs = built()
    how, sign, pause = CASES[case]
    s = env.server(host, **how)
    more = {"NCTEST_DIALING": str(tmp_path / "dialing")} if case.startswith("1") else {}
    ready: Callable[[], object] = ((tmp_path / "dialing").exists if sign == "dialing" else
                                   (lambda: getattr(s, sign)) if sign in ("conns", "requests") else getattr(s, sign).is_set)
    got = _press(_command(programs, "Read", host, s.port, "leave" if case.startswith("5") else "read"), tmp_path,
                 _child_env(programs, env, **more), ready, pause)
    assert got["code"] == 130 and got["err"].splitlines() == [LINE], got
    assert got["took"] < 2, got
    if not case.startswith("1"):
        assert s.gone()
    want = {"3": ["get-config"], "4": ["get-config"], "5": ["close-session"], "6": ["get-config"]}.get(case[0], [])
    assert s.ops == want


def test_nx92_a_program_that_leaves_its_session_open(env: Env, host: str, built: Callable[[], Path]) -> None:
    programs = built()
    done: list[float] = []
    s = env.server(host, on_close="silent", answers=[lambda c, mid: (c.send(
        f'<rpc-reply message-id="{mid}"><data/></rpc-reply>'.encode()), done.append(time.monotonic()))])
    p = _run(programs, env, "Leaves", host, s.port)
    assert time.monotonic() - done[0] < 3
    assert (p.returncode, p.stdout.strip(), p.stderr) == (0, "open", "")
    assert s.gone()


def test_nx93_four_in_parallel(env: Env, host: str, built: Callable[[], Path], tmp_path: Path) -> None:
    programs = built()
    four: list[Server] = []
    for i in range(4):
        four.append(env.server(host, answers=[f"<data><me>{i}</me></data>"], slow={"hello": 0.2}))
    p = _run(programs, env, "Four", host, *(s.port for s in four), BOGO_RECORD=str(tmp_path / "rec.csv"))
    assert p.returncode == 0, p.stderr
    out = p.stdout.splitlines()
    for i, s in enumerate(four):
        assert [f"<me>{i}</me>" in x for x in out if x.startswith(f"R{s.port} ")] == [True]
        assert s.ops == ["get-config", "close-session"]
    with open(tmp_path / "rec.csv", encoding="utf-8", newline="") as f:
        rows = [(r["device"], r["command"], r["ok"]) for r in csv.DictReader(f)]
    assert sorted(rows) == sorted((f"R{s.port}", c, "True") for s in four for c in ("netconf", "netconf get-config running"))


QUIET = """\
import sys, time
from bogolang import prelude as p
d = p.Device(name="R1", ip=p.IP(sys.argv[1]), platform="junos")
try:
    p.netconf(d, port=int(sys.argv[2]))
except (ConnectionError, RuntimeError):
    print("failed")
time.sleep(1)
print("on")
"""


@pytest.mark.parametrize("how", [{"tcp": "close"}, {"session": "refuse"}, {"subsystem": "refuse"}, {"auth": "hang"}],
                         ids=str)
def test_nx98_nothing_of_the_package_on_the_screen(env: Env, host: str, built: Callable[[], Path], how: dict[str, Any]) -> None:
    programs = built()
    s = env.server(host, **how)
    p = subprocess.run([sys.executable, "-c", QUIET, host, str(s.port)], cwd=programs, env=_child_env(programs, env),
                       capture_output=True, text=True, timeout=60)
    assert (p.stdout.split(), p.stderr) == (["failed", "on"], "")


def test_nx150_bogo_test_contacts_nothing(env: Env, built: Callable[[], Path], tmp_path: Path) -> None:
    programs = built()
    s = env.server()
    (tmp_path / "test_nc.bogo").write_text(code(f"""\
        edition 2027


        class TestNc:
            def test_read(self) -> None:
                r1: Device = Device(name="R1", ip=IP("127.0.0.1"), platform="junos")
                with netconf(r1, port={s.port}) as nc:
                    print(nc.get_config().text)
        """), encoding="utf-8")
    p = subprocess.run([sys.executable, "-c", "import sys\nfrom bogolang import cli\nsys.exit(cli.main(sys.argv[1:]))",
                        "test", "test_nc.bogo"], cwd=tmp_path, env=_child_env(programs, env), stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, encoding="utf-8", timeout=300)
    text = p.stdout + p.stderr
    assert p.returncode != 0
    assert "Replay mode has no saved NETCONF hello of R1. The file needed is " in text, text
    assert s.conns == []


# === large answers (NX162, NX163, NX169, NX172) ===========================================================

@pytest.mark.parametrize("base", ["1.1", "1.0"])
def test_nx162_one_chunk_of_64_mib(env: Env, base: str) -> None:
    """Read and parsed within 30 s, and the time grows in line with the size. The same with the end mark."""
    def marked(size: int) -> Any:
        head, tail = '<rpc-reply message-id="%s"><data>', b"</data></rpc-reply>"
        return lambda c, mid: c.raw((head % mid).encode() + b"x" * (size - len(head % mid) - len(tail)) + tail + MARK)

    make = one_chunk if base == "1.1" else marked
    nc = env.open(env.server(caps=H1 if base == "1.1" else H0, answers=[make(n * MIB) for n in (64, 32) * 3]),
                  timeout=Duration(60, "s"))
    took: dict[int, list[float]] = {64: [], 32: []}
    for n in (64, 32) * 3:
        t0 = time.monotonic()
        assert len(nc.get_config().text) > n * MIB - 100
        took[n].append(time.monotonic() - t0)
    assert took[64][0] < 30, took
    assert min(took[32]) < 0.75 * min(took[64]), took  # the bound of the contract
    # That bound lets a time that grows with the square pass (0.25). This one does not: 2 in line, 4 with the square.
    assert min(took[64]) < 3 * min(took[32]), took


def test_nx163_2_mib_in_chunks_of_1_byte(env: Env) -> None:
    def answer(c: Conn, mid: str) -> None:
        whole = f'<rpc-reply message-id="{mid}"><data>{"x" * 2 * MIB}</data></rpc-reply>'.encode()
        c.raw(b"".join(b"\n#1\n%c" % b for b in whole) + END)

    nc = env.open(env.server(answers=[answer]), timeout=Duration(60, "s"))
    t0 = time.monotonic()
    assert len(nc.get().text) > 2 * MIB
    assert time.monotonic() - t0 < 30


@pytest.mark.parametrize("ends", ["stop", "limit", "size"])
def test_nx169_an_end_inside_a_large_answer(env: Env, ends: str) -> None:
    """The answer keeps coming; the call comes back within 2 s and no thread is left after 1 s."""
    block, coming = b"x" * 65536, threading.Event()

    def answer(c: Conn, mid: str) -> None:
        c.raw(b'<rpc-reply message-id="1"><data>' if ends == "size" else b"\n#%d\n" % (64 * MIB))
        for i in range(1024):
            c.raw(block)
            coming.set()
            if ends != "size":
                time.sleep(0.005)  # the whole takes 5 s and more

    if ends == "size":
        env.mp.setattr(N, "_MAX_REPLY", 32 * MIB)
    s = env.server(caps=H0 if ends == "size" else H1, answers=[answer])
    nc = env.open(s, timeout=Duration(1 if ends == "limit" else 60, "s"))
    if ends == "stop":
        assert stopped(nc.get_config, coming.is_set, 0.5) < 2
    elif ends == "limit":
        t0 = time.monotonic()
        env.fails(TimeoutError, nc.get_config)
        assert time.monotonic() - t0 < 3
    else:
        assert "is larger than 32 MiB" in env.fails(RuntimeError, nc.get_config)
    env.over()
    assert s.gone()
    env.closed(nc)


TEXTS = {"interfaces": b"<interface><name>ge-0/0/0</name><enabled>true</enabled></interface>", "escapes": b"&lt;",
         "set lines": b"set interfaces ge-0/0/0 unit 0 family inet address 192.0.2.1/24\n"}


@pytest.mark.parametrize("text", TEXTS)
def test_nx172_a_stop_inside_the_parse(env: Env, text: str) -> None:
    """The stop is sent when the parser has been given its first piece."""
    import xml.etree.ElementTree as ET
    real, begun = ET.XMLParser, threading.Event()

    class Parser(real):  # type: ignore[misc, valid-type]
        def feed(self, data: Any) -> None:
            begun.set()
            super().feed(data)

    s = env.server(answers=[one_chunk(64 * MIB, TEXTS[text])])
    nc = env.open(s, timeout=Duration(60, "s"))
    env.mp.setattr(ET, "XMLParser", Parser)
    assert stopped(nc.get_config, begun.is_set, 0.05) < 2
    env.over()
    assert s.gone() and s.ops == ["get-config"]
    env.closed(nc)
