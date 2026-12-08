"""The Untyped type (DESIGN.md 15.3) and the jump host (DESIGN.md 5.2)."""
from __future__ import annotations

from pathlib import Path

import pytest
from conftest import build_and_run, code, in_main, make_build, where

from bogolang import device
from bogolang.net import IP
from bogolang.secret import Secret

# a package with no types: a plain .py file beside the program
OLD = code("""\
    class Conn:
        def __init__(self, host):
            self.host = host
            self.timeout = 1
            self.open = True

        def banner(self):
            return "hello from " + self.host

        def count(self):
            return "seven"

        def rows(self):
            return ["a", "b"]

        def close(self):
            self.open = False

    def connect(host):
        return Conn(host)
    """)


def test_an_untyped_object_is_called_and_each_result_gets_its_type(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"old.py": OLD, "main.bogo": in_main("""\
        conn: Untyped = old.connect("r1")
        conn.timeout = 5
        banner: str = conn.banner()
        t: int = conn.timeout
        print(banner, t)
        for r in conn.rows():
            print(r)
        conn.close()
        still: bool = conn.open
        print(still)
        """, top="import old")})
    assert p.returncode == 0, p.stderr
    assert p.stdout.split() == ["hello", "from", "r1", "5", "a", "b", "False"]


def test_a_result_of_the_wrong_type_stops_the_run_on_its_line(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"old.py": OLD, "main.bogo": in_main("""\
        conn: Untyped = old.connect("r1")
        n: int = conn.count()
        print("not reached")
        """, top="import old")})
    assert p.returncode == 1
    assert "expected int, got str" in p.stderr and "not reached" not in p.stdout


def test_an_untyped_result_cannot_go_where_a_type_is_asked(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"old.py": OLD, "main.bogo": code("""\
        edition 2027
        import old
        class Calc:
            @staticmethod
            def double(n: int) -> int:
                return n * 2
        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                conn: Untyped = old.connect("r1")
                print(Calc.double(conn.count()))
                total: int = 0
                total = conn.count()
                x: int = conn.count() + 1
        """)})
    assert where(b) == {("main.bogo", 11), ("main.bogo", 13), ("main.bogo", 14)}
    assert any(d.message == "this result has no type yet" for d in b.diags)


def test_a_value_written_out_in_a_call_to_untyped_code_is_not_unknown(tmp_path: Path) -> None:
    # json.dumps takes "anything": the checker then types a dict written in the call from that
    # parameter and called it unknown, though every part of it is written right there
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        x: int = 2
        print(json.dumps({"x": x}))
        print(json.dumps([x, 1]))
        print(json.dumps({"a": {"b": x}, "c": [n * 2 for n in range(3)]}))
        print(json.dumps({x, 3} == {2, 3}))
        """, top="import json")})
    assert p.stdout.splitlines() == ['{"x": 2}', "[2, 1]", '{"a": {"b": 2}, "c": [0, 2, 4]}', "true"], p.stderr


def test_an_unknown_part_of_a_written_out_value_is_still_refused(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        x: int = 2
        print(json.dumps({"x": x}))
        print(json.dumps({"x": json.loads("1")}))
        print(json.dumps([x, json.loads("1")]))
        """, top="import json")})
    assert where(b) == {("main.bogo", 8), ("main.bogo", 9)}
    assert all(d.message == "the type of this value is unknown" for d in b.diags if d.level == "error")
    # the message points at the unknown part, not at the whole dict
    eight = next(d for d in b.diags if d.line == 8 and d.level == "error")
    assert (eight.col, eight.end_col) == (32, 46)


def test_check_lists_every_untyped_line(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"old.py": OLD, "main.bogo": in_main("""\
        conn: Untyped = old.connect("r1")
        banner: str = conn.banner()
        """, top="import old")})
    assert b.ok and [(d.path.name, d.line) for d in b.untyped] == [("main.bogo", 6)]


class _FakeChannel:
    pass


class _FakeJump:
    made: list[_FakeJump] = []

    def __init__(self) -> None:
        self.closed = False
        self.host = ""
        self.user = ""
        self.asked: tuple[object, ...] = ()
        _FakeJump.made.append(self)

    def set_missing_host_key_policy(self, policy: object) -> None:
        pass

    def connect(self, host: str, **kw: object) -> None:
        self.host, self.user = host, str(kw["username"])

    def get_transport(self) -> _FakeJump:
        return self

    def open_channel(self, kind: str, dest: tuple[str, int], src: tuple[str, int], timeout: int) -> _FakeChannel:
        self.asked = (kind, dest)
        return _FakeChannel()

    def close(self) -> None:
        self.closed = True


class _FakeConn:
    last: dict[str, object] = {}

    def __init__(self, **kw: object) -> None:
        _FakeConn.last = kw

    def send_command(self, command: str) -> str:
        return "ok " + command

    def disconnect(self) -> None:
        pass


def test_a_session_through_a_jump_host(monkeypatch: pytest.MonkeyPatch) -> None:
    import netmiko
    import paramiko

    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setattr(paramiko, "SSHClient", _FakeJump)
    monkeypatch.setattr(netmiko, "ConnectHandler", _FakeConn)
    monkeypatch.setattr(device, "_login", lambda d, ask=True: (f"user-of-{d.name}", Secret("x"), None))
    _FakeJump.made.clear()
    jump = device.Device(name="bastion", ip=IP("10.20.30.5"), platform="ios")
    target = device.Device(name="r1", ip=IP("10.20.30.101"), platform="ios")

    with device.ssh(target, via=jump) as s:
        assert s.show("version").text == "ok show version"
        (j,) = _FakeJump.made
        assert (j.host, j.user) == ("10.20.30.5", "user-of-bastion")
        assert j.asked == ("direct-tcpip", ("10.20.30.101", 22))
        assert isinstance(_FakeConn.last["sock"], _FakeChannel) and _FakeConn.last["username"] == "user-of-r1"
        assert not j.closed
    assert j.closed


def test_replay_needs_no_jump_host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "r1").mkdir()
    (tmp_path / "r1" / "show_version.txt").write_text("saved", encoding="utf-8")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    jump = device.Device(name="bastion", ip=IP("10.20.30.5"))
    with device.ssh(device.Device(name="r1", ip=IP("10.20.30.101")), via=jump) as s:
        assert s.show("version").text == "saved"
