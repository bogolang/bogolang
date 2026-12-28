"""NETCONF, read-only: the path of a request, the modules, the YANG library, .rows, .value and .values
(DESIGN.md 91.21, step 4d). The server, the false home and the false store of logins are those of
tests/test_netconf.py: 127.0.0.1 and ::1 only. NX numbers are the cases of section 17."""
from __future__ import annotations

import copy
import hashlib
import inspect
import pickle
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from conftest import code, make_build, where

pytest.importorskip("paramiko")

from bogolang import device, netconf as nc, web  # noqa: E402
from bogolang.device import Device  # noqa: E402
from bogolang.net import IP  # noqa: E402
from bogolang.netconf import NetconfSession, XmlReply, netconf  # noqa: E402
from bogolang.output import table  # noqa: E402
from bogolang.secret import Secret  # noqa: E402
from bogolang.units import Duration  # noqa: E402
from test_netconf import (B10, B11, H1, LOGINS, NS, PW, Server, answer, both, closed_after, err, fails, files, hello,  # noqa: E402
                          opened, rows, saved, serve, store, to)

assert serve and store  # the fixtures: store guards every test of this file

pytestmark = pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")
IF, IPNS = "urn:ietf:params:xml:ns:yang:ietf-interfaces", "urn:ietf:params:xml:ns:yang:ietf-ip"
YL = "urn:ietf:params:xml:ns:yang:ietf-yang-library"
OFFER = "urn:ietf:params:netconf:capability:yang-library:1.1?revision=2019-01-04&content-id=7"
D1 = (f'<interfaces xmlns="{IF}"><interface><name>ge-0/0/0</name><description>to core</description>'
      f'<enabled>true</enabled><ipv4 xmlns="{IPNS}"><address><ip>192.0.2.1</ip><prefix-length>24</prefix-length>'
      "</address></ipv4></interface><interface><name>ge-0/0/1</name><enabled>false</enabled>"
      f'<ipv6 xmlns="{IPNS}"><address><ip>2001:db8::1</ip><prefix-length>64</prefix-length></address></ipv6>'
      "</interface></interfaces>")
OFF = 'inactive="inactive"'
J1D = ('<rpc-reply xmlns="urn:ietf:params:xml:ns:netconf:base:1.0" xmlns:junos="urn:example:junos"><data>'
       '<configuration xmlns="urn:example:junos-conf" junos:changed-seconds="1"><interfaces><interface><name>ge-0/0/0'
       f"</name><mtu>1500</mtu></interface><interface {OFF}><name>ge-0/0/1</name><mtu>9000</mtu></interface>"
       "</interfaces></configuration></data></rpc-reply>")
ALL, ONE = "ietf-interfaces:interfaces", "ietf-interfaces:interfaces/interface[name=ge-0/0/0]"
LIB = "get of its YANG library"


def fname(op: str, path: str, readable: str) -> str:
    return f"{op}_{readable}_{hashlib.sha1(path.encode()).hexdigest()[:8]}.xml"


@pytest.fixture
def given(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., XmlReply]:
    """The reply of a replay to get_config(path). data: what stands inside <data>, or a whole answer."""
    def make(data: str, path: str = "", platform: str = "iosxe", caps: list[str] = H1) -> XmlReply:
        whole = data if data.startswith("<rpc-reply") else answer(f"<data>{data}</data>")
        saved(tmp_path, {nc._file("get-config", path): whole}, "\n".join(caps))
        monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
        with netconf(Device(name="R1", ip=IP("192.0.2.1"), platform=platform)) as n:
            return n.get_config(path)
    return make


def wrong(kind: type[Exception], call: Callable[[], object]) -> str:
    with pytest.raises(kind) as e:
        call()
    assert type(e.value) is kind and e.value.__suppress_context__ and e.value.__cause__ is None
    return str(e.value)


def three(r: XmlReply, path: str) -> set[str]:
    """The sentence of the three functions."""
    return {wrong(ValueError, lambda: f(path)) for f in (r.rows, r.value, r.values)}


# --- the surface -------------------------------------------------------------------------------

def test_NX4_NX5_the_whole_signature() -> None:
    for f in (NetconfSession.get, NetconfSession.get_config):
        assert str(inspect.signature(f)) == "(self, path: 'str' = '') -> 'XmlReply'"
    for f, gives in ((XmlReply.rows, "list[Row]"), (XmlReply.value, "str"), (XmlReply.values, "list[str]")):
        assert str(inspect.signature(f)) == f"(self, path: 'str' = '') -> '{gives}'"
    assert {n for n in vars(XmlReply) if not n.startswith("_")} == {"text", "rows", "value", "values"}


EXAMPLE = """\
    edition 2027


    class read_nc:
        @staticmethod
        def main(args: list[str]) -> None:
            r1: Device = Device(name="R1", ip=192.0.2.1, platform="iosxe")
            with netconf(r1, timeout=2min) as nc:
                cfg: XmlReply = nc.get_config("ietf-interfaces:interfaces")
                for r in cfg.rows("interface"):
                    print(r.name, r.enabled)
                state: XmlReply = nc.get("ietf-interfaces:interfaces-state/interface[name=ge-0/0/0]")
                print(state.value("oper-status"))
            jump: Device = Device(name="J1", ip=198.51.100.5, platform="ios")
            sw1: Device = Device(name="SW1", ip=ip"2001:db8::10", platform="junos")
            with netconf(sw1, via=jump) as nj:
                part: XmlReply = nj.get_config("configuration/interfaces")
                for i in part.rows("interface"):
                    print(i.name)
    """


def test_NX10_NX142_the_example_and_the_names_of_the_files(tmp_path: Path) -> None:
    state = (f'<interfaces-state xmlns="{IF}"><interface><name>ge-0/0/0</name><oper-status>up</oper-status></interface>'
             "</interfaces-state>")
    saved(tmp_path / "saved", {
        "get_config_ietf_interfaces_interfaces_41489723.xml": answer(f"<data>{D1}</data>"),
        "get_ietf_interfaces_interfaces_state_interface_name_ge_0_0_0_55bb6822.xml": answer(f"<data>{state}</data>"),
    }, "\n".join(H1))
    two = tmp_path / "saved" / "SW1" / "netconf"
    two.mkdir(parents=True)
    (two / "hello.txt").write_text(B10 + "\n", encoding="utf-8")
    (two / "get_config_configuration_interfaces_52464dac.xml").write_text(J1D, encoding="utf-8")
    (tmp_path / "read_nc.bogo").write_text(code(EXAMPLE), encoding="utf-8")
    r = subprocess.run([sys.executable, "-m", "bogolang", "run", "--replay", "saved", "read_nc.bogo"], cwd=tmp_path,
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert (r.returncode, r.stdout.split()) == (0, ["ge-0/0/0", "true", "ge-0/0/1", "false", "up", "ge-0/0/0"]), r.stderr
    assert nc._file("get", nc._LIBRARY) == "get_ietf_yang_library_85658f05.xml"
    assert (nc._file("get-config", ""), nc._file("get", "")) == ("get_config_all_da39a3ee.xml", "get_all_da39a3ee.xml")


def test_the_check_refuses_a_secret_as_a_path(tmp_path: Path) -> None:
    text = code("""\
        edition 2027
        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                with netconf(Device(name="R1", ip=192.0.2.1, platform="junos")) as nc:
                    print(nc.get("a").rows("a")[0].name)
        """)
    assert make_build(tmp_path, {"main.bogo": text}).ok
    assert where(make_build(tmp_path, {"main.bogo": text.replace('get("a")', 'get(Secret("a"))')})) == {("main.bogo", 6)}


# --- the grammar -------------------------------------------------------------------------------

@pytest.mark.parametrize("path, want", [
    ("", []),
    (ALL, [("ietf-interfaces", "interfaces", {})]),
    ("/" + ALL + "/interface", [("ietf-interfaces", "interfaces", {}), ("", "interface", {})]),
    (ONE + "/enabled", [("ietf-interfaces", "interfaces", {}), ("", "interface", {"name": "ge-0/0/0"}), ("", "enabled", {})]),
    (ALL + "/interface/ietf-ip:ipv4", [("ietf-interfaces", "interfaces", {}), ("", "interface", {}), ("ietf-ip", "ipv4", {})]),
    ("configuration/system/services", [("", "configuration", {}), ("", "system", {}), ("", "services", {})]),
    ("route[prefix=192.0.2.0/24][next-hop=192.0.2.1]", [("", "route", {"prefix": "192.0.2.0/24", "next-hop": "192.0.2.1"})]),
    ("_a.b-1:C_2", [("_a.b-1", "C_2", {})])])
def test_NX99_the_steps(path: str, want: list[Any]) -> None:
    text, steps = nc._steps(path)
    assert text == path.removeprefix("/") and [tuple(s) for s in steps] == want


@pytest.mark.parametrize("bracket, want", [
    ("[ b = x ]", "x"), ("[b=x]", "x"), ('[b= "x" ]', "x"), ('[b=x"y]', 'x"y'), ("[b='a\"b']", 'a"b'), ("[b=a=b]", "a=b"),
    ('[b="a]b"]', "a]b"), ("[b=a b]", "a b"), ("[b=  a  ]", "a"), ('[b="  a  "]', "  a  "), ("[b=ge-0/0/0]", "ge-0/0/0"),
    ("[b=2001:db8::1]", "2001:db8::1"), ("[b=192.0.2.0/24]", "192.0.2.0/24"), ("[b=a\\]", "a\\"), ("[b=a[1]", "a[1"),
    ("[b=\u00e9]", "\u00e9"), ("[b=x'y']", "x'y'")])
def test_NX101_a_bracket(bracket: str, want: str) -> None:
    assert nc._steps(f"x:a{bracket}/c")[1] == [("x", "a", {"b": want}), ("", "c", {})]


EMPTY, OPEN, QUOTE = "a step is empty", "a bracket is not closed", "a quote is not closed"
CONTROL = "the value of b holds a line break or a control character"


@pytest.mark.parametrize("path, why, shown", [
    ("a//b", EMPTY, ""), ("a/", EMPTY, ""), ("/", EMPTY, ""), ("//a", EMPTY, ""), ("a/[b=c]", EMPTY, ""),
    ("a[b=c]/", EMPTY, ""),
    ("a[b=c", OPEN, ""), ("a[b", OPEN, ""), ("a[", OPEN, ""), ("a[b=", OPEN, ""), ("a[=", OPEN, ""), ('a[b="c"', OPEN, ""),
    ('a[b="c"d', OPEN, ""),
    ("a[1]", "[1] is not [name=value]", ""), ("a[b]", "[b] is not [name=value]", ""),
    ("a[b]c=d]", "[b] is not [name=value]", ""), ("a[=x]", "[=x] is not [name=value]", ""), ("a[]", "[] is not [name=value]", ""),
    ('x:a["x"y]', '["x"y] is not [name=value]', ""), ('x:a[b="x"y]', '[b="x"y] is not [name=value]', ""),
    ("a b", "'a b' is not a name", ""), ("../x", "'..' is not a name", ""), ("a/*", "'*' is not a name", ""),
    ("  ", "'  ' is not a name", ""), ("x:interface=ge-0%2F0%2F0", "'interface=ge-0%2F0%2F0' is not a name", ""),
    ("x:\u00e9", "'\u00e9' is not a name", ""), ("x:", "'x:' is not a name", ""), (":x", "':x' is not a name", ""),
    ("a:b:c", "'b:c' is not a name", ""), ("1a", "'1a' is not a name", ""), ("a\u0663", "'a\u0663' is not a name", ""),
    ("x:a[m:b=c]", "'m:b' is not a name", ""), ("a[b=c]d", "'a[b=c]d' is not a name", ""),
    ("a[b=c]d/e", "'a[b=c]d' is not a name", ""), ("a\n", "'a\\n' is not a name", "a\\n"),
    ("x:a[b=]", "the value of b is empty", ""), ('x:a[b=""]', "the value of b is empty", ""),
    ("x:a[b=  ]", "the value of b is empty", ""), ("x:a[b=c][b=d]", "b is given twice", ""),
    ('x:a[b="x]', QUOTE, ""), ("x:a[b='x]", QUOTE, ""),
    ('x:a[b="x\n"]', CONTROL, 'x:a[b="x\\n"]'), ('x:a[b="x\n', CONTROL, 'x:a[b="x\\n'), ("x:a[b=\x9f]", CONTROL, "x:a[b=\\x9f]"),
    ("x:a[b=\x00]", CONTROL, "x:a[b=\\x00]"), ("x:a[b=\t]", CONTROL, "x:a[b=\\t]"),
    ("x:a[b=\ud800]", CONTROL, "x:a[b=\\ud800]"), ("x:a[b=\uffff]", CONTROL, "x:a[b=\\uffff]")])
def test_NX100_a_path_that_is_not_one(path: str, why: str, shown: str, given: Any) -> None:
    text = (f"'{shown or path}' is not a NETCONF path: {why}. Write it as in the data model, for example "
            "ietf-interfaces:interfaces/interface[name=ge-0/0/0].")
    assert wrong(ValueError, lambda: nc._steps(path)) == text
    assert three(given("<a/>"), path) == {text}


@pytest.mark.parametrize("platform", ["junos", "iosxe"])
def test_NX102_NX103_NX105_NX106_NX199_refused_before_anything_is_sent(platform: str, serve: Any) -> None:
    s = serve()
    n = netconf(to(s, platform), port=s.port)
    more = " The configuration of Junos itself is written configuration/system, with no module." * (platform == "junos")

    def check() -> None:
        for call in (n.get, n.get_config):
            for path in ["interfaces", "/interfaces/ietf-ip:ipv4"] + ["configuration/system"] * (platform == "iosxe"):
                assert wrong(ValueError, lambda: call(path)) == (
                    f"'{path.removeprefix('/')}' names no module. Write the module in front of the first name, as in "
                    f"ietf-interfaces:interfaces.{more}")
            if platform == "junos":
                assert wrong(ValueError, lambda: call("configuration/ietf-ip:x")) == (
                    "'configuration/ietf-ip:x': under configuration, the model of Junos itself, no step takes a module.")
            assert "a step is empty" in wrong(ValueError, lambda: call("a//b"))
            assert wrong(TypeError, lambda: call(Secret(PW))) == "A NETCONF path is a text, not Secret."
            assert wrong(TypeError, lambda: call(None)) == "A NETCONF path is a text, not NoneType."

    check()
    assert s.ops() == [] and rows() == [("netconf", True, "")]
    n.close()
    check()  # the same on a closed session
    assert wrong(RuntimeError, lambda: n.get("nowhere:x")).startswith("The NETCONF session to R1 is closed.")
    assert rows() == [("netconf", True, "")]


def test_NX199_the_device_closed_the_session(serve: Any) -> None:
    s = serve(caps=[*H1, OFFER])
    n = opened(s)
    s.transports[0].close()
    assert s.seen_end()
    while not n._link.idle_closed():  # type: ignore[union-attr]
        pass
    text = "R1 closed the NETCONF session. get of nowhere:x was not sent. Open a new one with netconf(d)."
    assert wrong(ConnectionError, lambda: n.get("nowhere:x")) == text
    assert rows()[1:] == [("netconf get nowhere:x", False, text)] and s.ops() == []


# --- the request on the wire -------------------------------------------------------------------

def sent(s: Server) -> str:
    """What stood inside the filter of the last request."""
    found = re.fullmatch(r'<nc:rpc xmlns:nc="[^"]+" message-id="\d+"><nc:(get|get-config)>(?:<nc:source><nc:running/></nc:source>)?'
                         r'(?:<nc:filter type="subtree">(.*)</nc:filter>)?</nc:\1></nc:rpc>', s.got[-1])
    assert found, s.got[-1]
    return found[2] or ""


@both
def test_NX55_NX104_NX166_the_forms(host: str, serve: Any) -> None:
    s = serve(host)
    with opened(s) as n:
        n.get_config(ALL)
        assert s.got[-1] == (
            f'<nc:rpc xmlns:nc="{NS}" message-id="1"><nc:get-config><nc:source><nc:running/></nc:source><nc:filter '
            f'type="subtree"><interfaces xmlns="{IF}"/></nc:filter></nc:get-config></nc:rpc>')
        n.get("configuration/system/services")
        assert s.got[-1] == (f'<nc:rpc xmlns:nc="{NS}" message-id="2"><nc:get><nc:filter type="subtree"><configuration>'
                             "<system><services/></system></configuration></nc:filter></nc:get></nc:rpc>")
        for path, want in {
            ALL: f'<interfaces xmlns="{IF}"/>',
            ALL + "/interface": f'<interfaces xmlns="{IF}"><interface/></interfaces>',
            ONE: f'<interfaces xmlns="{IF}"><interface><name>ge-0/0/0</name></interface></interfaces>',
            ONE + "/enabled": f'<interfaces xmlns="{IF}"><interface><name>ge-0/0/0</name><enabled/></interface></interfaces>',
            ALL + "/interface/ietf-ip:ipv4":
                f'<interfaces xmlns="{IF}"><interface><ipv4 xmlns="{IPNS}"/></interface></interfaces>',
            ALL + "/ietf-interfaces:interface/ietf-ip:ipv4/address[ip=192.0.2.1][prefix-length=24]/ip":
                f'<interfaces xmlns="{IF}"><interface><ipv4 xmlns="{IPNS}"><address><ip>192.0.2.1</ip><prefix-length>24'
                "</prefix-length><ip/></address></ipv4></interface></interfaces>",
            "configuration": "<configuration/>",
        }.items():
            for one in (path, "/" + path):
                r = n.get_config(one)
                assert sent(s) == want and repr(r) == f"XmlReply(get-config of {path}, R1, {len(r.text)} characters)"
                assert rows()[-1] == (f"netconf get-config running {path}", True, "")


@pytest.mark.parametrize("caps", [H1, [B10, *H1[2:]]])
@pytest.mark.parametrize("value", ["a<b", "a&b", '"x"', "\u00e9t\u00e9", "</name></interface><x/>", "]]>]]>", "&#38;",
                                   "<!--", "a>b", "\\n##\\n"])
@both
def test_NX58_NX59_NX165_a_value_is_only_a_text(host: str, value: str, caps: list[str], serve: Any) -> None:
    s = serve(host, caps=caps)
    path = f"{ALL}/interface[name='{value}']/enabled"
    with opened(s) as n:
        n.get(path)
    root = ET.fromstring(s.got[1])
    assert [e.tag.rpartition("}")[2] for e in root.iter()] == ["rpc", "get", "filter", "interfaces", "interface", "name",
                                                              "enabled"]
    assert [e.text for e in root.iter() if e.tag == f"{{{IF}}}name"] == [value]
    assert s.ops() == ["get", "close-session"]


def test_a_namespace_is_only_a_text(serve: Any) -> None:
    space = "urn:x\"'><y a=\"&b"
    caps = hello([B11, f"{space}?module=evil"]).replace("<y", "&lt;y")
    s = serve(say=caps.encode() + b"]]>]]>")
    with opened(s) as n:
        n.get("evil:a/b")
    root = ET.fromstring(s.got[1])
    assert [e.tag for e in root.iter()][-2:] == [f"{{{space}}}a", f"{{{space}}}b"]


@both
def test_NX167_a_server_that_stops_reading(host: str, serve: Any) -> None:
    s = serve(host)

    def talk(ch: Any, t: Any) -> None:
        ch.sendall(s.hello)
        s.free.wait(30)

    s.talk = talk
    n = opened(s, timeout=Duration(1, "s"))
    path = f"{ALL}/interface[name={'x' * (4 << 20)}]"  # more than the window of SSH holds
    assert fails(TimeoutError, lambda: n.get(path)) == (
        f"R1 did not finish its answer to get of {path} in 1s. The session is closed. Ask for a smaller part, or give more "
        "time with timeout=.")
    closed_after(s, n)


# --- the modules -------------------------------------------------------------------------------

@pytest.mark.parametrize("capability, space", [
    ("urn:a?module=m", "urn:a"), ("urn:a?module=m&revision=1", "urn:a"), ("urn:a?revision=1&features=x&module=m", "urn:a"),
    ("urn:a?b=c?module=m&revision=1", "urn:a?b=c"), ("urn:a?revision=1", ""), ("urn:a", ""), ("urn:a?submodule=m", ""),
    ("urn:a?xmodule=m", ""), ("urn:a?module=", ""), ("urn:a?module", ""), ("?module=m", ""), ("urn:a?Module=m", "")])
def test_NX107_NX108_a_module_in_a_capability(capability: str, space: str) -> None:
    assert nc._of_hello([B11, capability]).hello == ({"m": [space]} if space else {})


def test_NX109_NX110_NX112_a_module_that_is_not_known(serve: Any) -> None:
    s = serve()
    with opened(s) as n:
        for module, more in {"ietf-interface": "Near names: ietf-interfaces.", "IETF-interfaces": "Near names: ietf-interfaces.",
                             "zzz": "No name there is near it.", "submodule": "No name there is near it."}.items():
            text = f"R1 does not name the module '{module}' in its hello. {more}"
            assert wrong(LookupError, lambda: n.get(f"{module}:x")) == text
            assert wrong(LookupError, lambda: n.get(f"{ALL}/{module}:x")) == text
        assert D1[:20] in n.get().text  # the session is open
    assert s.ops() == ["get", "close-session"] and len(rows()) == 2
    with opened(serve(caps=[B11])) as n:
        assert wrong(LookupError, lambda: n.get("m:x")) == (
            "R1 does not name the module 'm' in its hello. It names no YANG module there.")


def test_near_names_are_at_most_three(serve: Any) -> None:
    with opened(serve(caps=[B11] + [f"urn:{i}?module=ietf-if-{i}" for i in range(5)])) as n:
        text = wrong(LookupError, lambda: n.get("ietf-if-:x"))
        assert text.count("ietf-if-") == 4 and text.endswith(".")


def library(*modules: tuple[str, str], old: bool = False) -> str:
    inner = "".join(f"<module><name>{m}</name><namespace>{ns}</namespace></module>" for m, ns in modules)
    return (f'<modules-state xmlns="{YL}">{inner}</modules-state>' if old else
            f'<yang-library xmlns="{YL}"><module-set><name>all</name>{inner}</module-set></yang-library>')


def lib_server(serve: Any, inner: str, host: str = "127.0.0.1", caps: list[str] | None = None) -> Server:
    """It offers its library and answers it with inner. Every other read gets D1."""
    s: Server = serve(host, caps=caps or [*H1, OFFER])
    s.reply = lambda text, mid: s.frame(answer("<ok/>" if "close-session" in text else inner if YL in text else
                                               f"<data>{D1}</data>", mid))
    return s


ASKS = (f'<yang-library xmlns="{YL}"><module-set><module><name/><namespace/></module></module-set></yang-library>'
        f'<modules-state xmlns="{YL}"><module><name/><namespace/></module></modules-state>')


@pytest.mark.parametrize("caps", [[*H1, OFFER], [*H1, f"{YL}?module=ietf-yang-library&revision=2016-06-21"]])
@pytest.mark.parametrize("old", [False, True])
@both
def test_NX56_NX111_NX115_NX117_the_library(host: str, old: bool, caps: list[str], serve: Any, tmp_path: Path,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    s = lib_server(serve, f"<data>{library(('more', 'urn:more'), ('none', ''), old=old)}</data>", host, caps)

    def run() -> Any:
        with netconf(to(s), port=s.port) as n:
            n.get_config(ALL)  # a module of the hello is never asked of the library
            text = n.get("more:a").text
            missing = [wrong(LookupError, lambda: n.get(f"{m}:a")) for m in ("other", "none")]
            n.get_config("more:b")
        found = (text, missing, rows())
        device._RECORD.clear()
        return found

    live = run()
    ops = s.got[1:]
    assert s.ops() == ["get-config", "get", "get", "get-config", "close-session"]
    assert f'<nc:get><nc:filter type="subtree">{ASKS}</nc:filter></nc:get>' in ops[1]
    assert '<a xmlns="urn:more"/>' in ops[2] and '<b xmlns="urn:more"/>' in ops[3]
    assert live[1] == [f"R1 does not name the module '{m}' in its hello or in its YANG library. No name there is near it."
                       for m in ("other", "none")]
    assert [r[0] for r in live[2]] == ["netconf", f"netconf get-config running {ALL}", "netconf get ietf-yang-library",
                                       "netconf get more:a", "netconf get-config running more:b"]
    assert (tmp_path / "R1" / "netconf" / "get_ietf_yang_library_85658f05.xml").is_file()
    monkeypatch.delenv("BOGO_SAVE_REPLAY")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    assert run() == live


def test_NX113_the_library_is_refused_once(serve: Any) -> None:
    s = lib_server(serve, err() + err())
    with opened(s) as n:
        for _ in range(2):
            text = wrong(LookupError, lambda: n.get("ietf-interface:a"))
            assert rows()[1][:2] == ("netconf get ietf-yang-library", False) and len(rows()) == 2
            why = rows()[1][2].removeprefix(f"R1 refused {LIB}: ").removesuffix(".")
            assert why.endswith("It gave 1 more error")
            assert text == (f"R1 does not name the module 'ietf-interface' in its hello. Its YANG library could not be read: "
                            f"{why}. Near names: ietf-interfaces.")
        assert n.get(ALL).values("interface/name") == ["ge-0/0/0", "ge-0/0/1"]
    assert s.ops() == ["get", "get", "close-session"]


def test_NX114_the_library_times_out_or_cannot_be_used(serve: Any) -> None:
    s = serve(caps=[*H1, OFFER])
    s.reply = lambda text, mid: None
    n = opened(s, timeout=Duration(1, "s"))
    text = fails(TimeoutError, lambda: n.get("more:a"))
    assert text.startswith(f"R1 did not finish its answer to {LIB} in 1s.")
    assert rows()[1:] == [("netconf get ietf-yang-library", False, text)]
    closed_after(s, n)
    s = lib_server(serve, "<ok/>")
    n = opened(s)
    assert fails(RuntimeError, lambda: n.get("more:a")) == (
        f"R1: the answer to {LIB} cannot be used: it holds neither data nor an error. The session is closed.")
    closed_after(s, n)


def test_NX115_a_replay_with_no_library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = saved(tmp_path, {}, "\n".join([*H1, OFFER]))
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    with netconf(Device(name="R1", ip=IP("192.0.2.1"), platform="iosxe")) as n:
        text = (f"Replay mode has no saved answer for {LIB} on R1. The file needed is "
                f"{folder / 'get_ietf_yang_library_85658f05.xml'}.")
        for _ in range(2):
            assert wrong(RuntimeError, lambda: n.get("more:a")) == text
        assert rows()[1:] == [("netconf get ietf-yang-library", False, text)] * 2
        saved(tmp_path, {"get_ietf_yang_library_85658f05.xml": answer(err())}, "\n".join([*H1, OFFER]))
        assert "Its YANG library could not be read: " in wrong(LookupError, lambda: n.get("more:a"))


def test_NX116_two_namespaces(serve: Any) -> None:
    two = "R1 gives the module 'm' two namespaces, urn:a and urn:b, and Bogolang cannot tell which is right."
    s = serve(caps=[B11, "urn:a?module=m&revision=1", "urn:b?module=m", "urn:c?module=k&revision=1", "urn:c?module=k"])
    with opened(s) as n:
        assert wrong(ValueError, lambda: n.get("m:x")) == two
        r = n.get("k:x")
        assert three(r, "m:x") == {two}
    assert s.ops() == ["get", "close-session"] and len(rows()) == 2
    s = lib_server(serve, f"<data>{library(('m', 'urn:a'), ('k', 'urn:c'))}{library(('m', 'urn:b'), ('k', 'urn:c'), old=True)}"
                          "</data>")
    with opened(s) as n:
        assert wrong(ValueError, lambda: n.get("m:x")) == two
        n.get("k:x")


def test_NX185_long_names_of_a_device_are_cut(serve: Any, given: Any) -> None:
    big = "n" * 5000
    cut = "n" * 200 + "..."
    with opened(serve(caps=[B11, f"urn:{big}?module=m", f"urn:x{big}?module=m", f"urn:y?module={big}"])) as n:
        assert "two namespaces, urn:" + "n" * 196 + "..., and" not in (t := wrong(ValueError, lambda: n.get("m:x")))
        assert f"two namespaces, urn:{'n' * 196}... and urn:x{'n' * 195}..., and" in t
        assert wrong(LookupError, lambda: n.get(f"{big}n:x")).endswith(f"module '{cut}' in its hello. Near names: {cut}.")
    r = given(f"<a><{big}>1</{big}></a>")
    assert wrong(LookupError, lambda: r.value("a/b")).endswith(f" Names there: {cut}.")
    assert f"it holds {cut}. Use" in wrong(ValueError, lambda: r.value("a"))


def test_a_password_in_a_name_of_the_answer_is_hidden(serve: Any) -> None:
    s = serve()
    s.reply = lambda text, mid: s.frame(answer("<ok/>" if "close" in text else f"<data><a><{PW}>1</{PW}></a></data>", mid))
    with opened(s) as n:
        r = n.get()
    for text in (wrong(ValueError, lambda: r.value("a")), wrong(LookupError, lambda: r.value("a/b"))):
        assert PW not in text and "***" in text
    assert PW not in repr(r)


# --- the values --------------------------------------------------------------------------------

def cells(found: list[Any]) -> list[dict[str, str]]:
    return [{c: r[c] for c in r.columns} for r in found]


def test_NX118_to_NX122_rows_and_values(given: Any, capsys: pytest.CaptureFixture[str]) -> None:
    r = given(D1, ALL)
    got = r.rows("interface")
    assert cells(got) == [{"name": "ge-0/0/0", "description": "to core", "enabled": "true"},
                          {"name": "ge-0/0/1", "enabled": "false"}]
    assert [x.columns for x in got] == [["name", "description", "enabled"], ["name", "enabled"]]
    table(got)
    assert re.search(r"ge-0/0/1\W+false", capsys.readouterr().out)
    with pytest.raises(KeyError, match="this table has no column 'description'"):
        got[1]["description"]
    assert cells(r.rows("interface/ipv4/address")) == [{"ip": "192.0.2.1", "prefix-length": "24"}]
    assert cells(r.rows("/interface/ipv6/address")) == [{"ip": "2001:db8::1", "prefix-length": "64"}]
    assert r.values("interface/name") == ["ge-0/0/0", "ge-0/0/1"]
    assert r.values("interface/nothing") == r.rows("interface/nothing") == r.values("no/no") == []
    assert r.value("interface[name=ge-0/0/1]/enabled") == "false"
    assert r.value("interface/ipv4/address/prefix-length") == "24"  # NX140: a text


def test_NX123_nothing_there(given: Any) -> None:
    r = given(D1, ALL)
    start = f"The answer of R1 to get-config of {ALL} holds nothing at "
    assert wrong(LookupError, lambda: r.value("interface/mtu")) == (
        start + "'interface/mtu'. Names there: name, description, enabled, ipv4, ipv6.")
    assert wrong(LookupError, lambda: r.value("/unit")) == start + "'unit'. Names there: interface."
    assert wrong(LookupError, lambda: r.value("no/no")) == start + "'no/no'."
    many = given("<a>" + "".join(f"<n{i}>1</n{i}>" for i in range(12)) + "</a>")
    assert wrong(LookupError, lambda: many.value("a/b")).endswith(
        "holds nothing at 'a/b'. Names there: n0, n1, n2, n3, n4, n5, n6, n7, n8, n9 and 2 more.")
    eleven = given("<a>" + "".join(f"<n{i}>1</n{i}><n{i}/>" for i in range(10)) + "</a>")
    assert wrong(LookupError, lambda: eleven.value("a/b")).endswith("n8, n9.")


def test_NX124_NX125_NX187_not_one_value(given: Any) -> None:
    r = given(D1, ALL)
    assert wrong(ValueError, lambda: r.value("interface/name")) == (
        f"The answer of R1 to get-config of {ALL} holds 2 values at 'interface/name'. Name one entry with its key, as in "
        "interface[name=ge-0/0/0], or use .values(path).")
    for call in (r.value, r.values):
        assert wrong(ValueError, lambda: call("interface/ipv4")) == (
            "'interface/ipv4' in the answer of R1 is not one value: it holds address. Use .rows(path), or go on to one of "
            "these names.")
        assert "'interface' in the answer of R1 is not one value: it holds name, " in wrong(ValueError, lambda: call("interface"))
        assert wrong(ValueError, call).startswith("the start in the answer of R1 is not one value: it holds interface.")
    mixed = given("<a>1</a><a><b/></a>")
    assert "is not one value: it holds b." in wrong(ValueError, lambda: mixed.values("a"))


def test_NX126_not_a_table(given: Any) -> None:
    r = given(D1, ALL)
    assert wrong(ValueError, lambda: r.rows("interface/name")) == (
        "'interface/name' in the answer of R1 is a plain value, with no names under it. Use .value(path) or .values(path).")
    assert wrong(ValueError, r.rows) == (
        "the start in the answer of R1 holds no value directly: it holds interface. Go on to one of these names.")
    assert "is a plain value" in wrong(ValueError, lambda: given("<a><b/></a><a>1</a>").rows("a"))


def test_NX127_a_list_of_values(given: Any) -> None:
    r = given("<a><s>1</s><t>x</t><s>2</s></a>")
    assert cells(r.rows("a")) == [{"s": "1 2", "t": "x"}] and r.values("a/s") == ["1", "2"]


def test_NX128_NX129_two_modules(given: Any) -> None:
    r = given(f'<a><up xmlns="{IF}">1</up><up xmlns="{IPNS}">2</up><MTU>3</MTU></a>')
    text = ("Two different values in one row at 'a' in the answer of R1 have the column '{}'. Read each with .value(path), "
            "with its module in front of the name.")
    assert wrong(ValueError, lambda: r.rows("a")) == text.format("up")
    assert (r.value("a/ietf-interfaces:up"), r.value("a/ietf-ip:up")) == ("1", "2")
    assert r.values("a/up") == ["1", "2"] and r.values("a/ietf-ip:MTU") == []
    assert three(given("<a><MTU>1</MTU><mtu>1</mtu></a>"), "a") >= {text.format("mtu")}
    known = len(rows())
    for f in (r.rows, r.value, r.values):
        assert wrong(LookupError, lambda: f("a/ietf-i:x")) == (
            "R1 does not name the module 'ietf-i' in its hello. Near names: ietf-ip.")
    assert len(rows()) == known


def test_NX130_NX131_where_a_path_starts(given: Any) -> None:
    entry = D1.replace(D1[D1.index("<interface><name>ge-0/0/1"):D1.index("</interfaces>")], "")
    assert given(entry, ONE).value("enabled") == "true"
    assert cells(given(entry, ONE).rows()) == [{"name": "ge-0/0/0", "description": "to core", "enabled": "true"}]
    leaf = given(entry, ONE + "/enabled")
    assert leaf.value() == "true" and leaf.values() == ["true"] and "is a plain value" in wrong(ValueError, leaf.rows)
    assert given(D1).values("interfaces/interface/name") == ["ge-0/0/0", "ge-0/0/1"]
    gone = given(entry, ONE + "/mtu")
    assert gone.rows() == gone.values() == [] and wrong(LookupError, gone.value) == (
        f"The answer of R1 to get-config of {ONE}/mtu holds nothing at the start. Names there: name, description, enabled, "
        "ipv4.")
    assert wrong(LookupError, lambda: gone.value("x")).endswith("holds nothing at 'x'.")


def test_NX132_NX133_NX188_NX189_the_keys(given: Any) -> None:
    assert given(D1, ONE).values("name") == ["ge-0/0/0"]  # the device gave both
    six = ALL + "/interface/ietf-ip:ipv6/address[ip={}]"
    assert given(D1, six.format("2001:db8::1")).value("prefix-length") == "64"
    text = ("The answer of R1 to get-config of {} holds address, but none with ip '2001:DB8::1' as the path writes it. The "
            "device may write this value in another form: read .text.")
    r = given(D1, six.format("2001:DB8::1"))
    assert three(r, "") == three(r, "prefix-length") == {text.format(six.format("2001:DB8::1"))}
    r = given(D1, ALL)
    assert three(r, "interface/ipv6/address[ip=2001:DB8::1]") == {text.format(ALL)}
    assert r.rows("nothing[ip=1]") == r.values("interface/ipv4/nothing[ip=1]") == []
    two = given("<o><n>1</n><i><k>a</k><m>x</m></i></o><o><n>2</n><i><k>b</k><m>y</m><m>z</m></i></o>")
    assert "holds i, but none with k 'b' as" in three(two, "o[n=1]/i[k=b]").pop()
    assert "holds i, but none with m 'q' as" in three(two, "o/i[k=b][m=q]").pop()
    assert "holds i, but none with k 'q' as" in three(two, "o/i[k=q][m=q]").pop()
    assert "holds i, but none with m 'x' as" in three(two, "o/i[k=b][m=x]").pop()
    assert two.values("o/i[k=b][m=z]/m") == ["y", "z"]  # one of two children that fits is enough


def test_NX134_NX135_NX136_NX191_the_text_of_a_leaf(given: Any) -> None:
    r = given("<l>\n <a>\n  x y \r\n</a><b/><c> </c></l><l><a>z</a></l>")
    assert r.value("l[a=x y]/a") == "x y" and r.values("l/a") == ["x y", "z"] and r.value('l[a=" z "]/a') == "z"
    assert cells(r.rows("l")) == [{"a": "x y", "b": "", "c": ""}, {"a": "z"}]
    assert r.value("l/b") == r.value("l/c") == ""
    assert cells(given("<l><a>z</a></l>").rows("l")) == [{"a": "z"}]
    r = given('<l xmlns:i="urn:i">beside<a k="attr">1<!-- c -->5<?p i?>0</a>tail<t>i:eth</t></l>')
    assert cells(r.rows("l")) == [{"a": "150", "t": "i:eth"}] and "beside" in r.text and "attr" in r.text


def test_NX186_NX187_empty_places(given: Any) -> None:
    r = given("<f><inet/></f><f><inet><mtu>1</mtu></inet></f>")
    assert cells(r.rows("f/inet")) == [{}, {"mtu": "1"}]
    assert cells(given("<f><inet/></f>").rows("f/inet")) == [{}]
    r = given("<i><u><n>1</n></u></i><i><m>2</m><u><n>1</n></u></i>")
    assert cells(r.rows("i")) == [{}, {"m": "2"}]


@pytest.mark.parametrize("path", ["", ALL])
def test_NX84_an_empty_data(path: str, given: Any) -> None:
    r = given("", path)
    assert r.rows() == r.values() == []
    what = f"get-config of {path}" if path else "get-config of the whole configuration"
    assert wrong(LookupError, r.value) == f"The answer of R1 to {what} holds nothing at the start."


def test_NX137_NX138_NX190_what_junos_switched_off(given: Any) -> None:
    path = "configuration/interfaces"
    r = given(J1D, path, "junos")
    assert cells(r.rows("interface")) == [{"name": "ge-0/0/0", "mtu": "1500"}]
    assert r.values("interface/name") == ["ge-0/0/0"] and r.value("interface/mtu") == "1500" and "ge-0/0/1" in r.text
    off = "interface[name=ge-0/0/1]"
    assert r.rows(off) == r.values(off + "/mtu") == []
    assert wrong(LookupError, lambda: r.value(off)).endswith(f"holds nothing at '{off}'. Names there: interface.")
    assert "holds interface, but none with name 'x'" in three(r, "interface[name=x]").pop()
    assert "but none with name 'ge-0/0/1' as" in three(r, "interface[name=ge-0/0/1][mtu=1]").pop()  # it has not both
    assert given(J1D, f"{path}/{off}", "junos").rows() == []
    alone = given(re.sub(r"<interface><name>.*?</interface>", "", J1D), path, "junos")
    assert alone.rows(off) == [] and alone.rows("interface[name=x]") == []
    assert wrong(LookupError, lambda: alone.value(off)).endswith(f"holds nothing at '{off}'.")
    assert given(J1D, "", "iosxe").values(path + "/interface/name") == ["ge-0/0/0", "ge-0/0/1"]
    above = given(f"<configuration><a {OFF}><b><c>1</c></b></a><inactive>x</inactive><d inactive='no'>2</d></configuration>",
                  "configuration", "junos")
    assert above.rows("a/b") == above.values("a/b/c") == []
    assert cells(above.rows()) == [{"inactive": "x", "d": "2"}]
    assert wrong(LookupError, lambda: above.value("e")).endswith("Names there: inactive, d.")
    prefixed = given(f'<configuration xmlns:j="urn:j"><a j:{OFF}>1</a><a>2</a></configuration>', "configuration", "junos")
    assert prefixed.values("a") == ["2"]


@both
def test_NX141_NX143_NX148_NX149_live_saved_and_replayed(host: str, serve: Any, tmp_path: Path,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """The values after close(), the rows of the run and the errors: the same live and in a replay."""
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    s = serve(host)
    s.reply = lambda text, mid: s.frame(answer("<ok/>" if "close" in text else err() if "x9" in text else
                                               f"<data>{D1}</data>", mid))
    quoted = f'{ALL}/interface[name="ge-0/0/0"]'

    def run() -> Any:
        with netconf(to(s), port=s.port) as n:
            got = [n.get_config(ALL), n.get_config(), n.get(ONE), n.get("/" + quoted), n.get(ONE.replace("0/0/0", "0-0/0"))]
            errors = [wrong(RuntimeError, lambda: n.get(f"{ALL}/x9")), wrong(ValueError, lambda: n.get("x"))]
        values = [cells(got[0].rows("interface")), got[1].values("interfaces/interface/name"), got[2].value("description"),
                  got[3].value("name"), three(got[4], "")]
        found = ([g.text for g in got], values, errors, rows())
        device._RECORD.clear()
        return found

    live = run()
    assert live[1][1:4] == [["ge-0/0/0", "ge-0/0/1"], "to core", "ge-0/0/0"]
    assert live[2][0].startswith(f"R1 refused get of {ALL}/x9: invalid-value (application)")
    assert [r[:2] for r in live[3]] == [
        ("netconf", True), (f"netconf get-config running {ALL}", True), ("netconf get-config running", True),
        (f"netconf get {ONE}", True), (f"netconf get {quoted}", True), (f"netconf get {ONE.replace('0/0/0', '0-0/0')}", True),
        (f"netconf get {ALL}/x9", False)]
    names = {f.name for f in (tmp_path / "R1" / "netconf").iterdir()}
    same = "ietf_interfaces_interfaces_interface_name_ge_0_0_0"
    assert names == {"hello.txt", "get_config_all_da39a3ee.xml", "get_config_ietf_interfaces_interfaces_41489723.xml",
                     fname("get", ONE, same), fname("get", quoted, same), fname("get", ONE.replace("0/0/0", "0-0/0"), same),
                     fname("get", f"{ALL}/x9", "ietf_interfaces_interfaces_x9")}
    assert PW not in files(tmp_path)
    monkeypatch.delenv("BOGO_SAVE_REPLAY")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    assert run() == live


def test_NX148_long_paths() -> None:
    path = "m:" + "a" * 198
    assert nc._file("get", path) == fname("get", path, "m_" + "a" * 78)
    for path in ("a" * 79 + "/b", "Ab__c/d-e"):
        assert nc._file("get", path) == f"get_{web._slug(path)}.xml"


# --- the rulings of the merge (DESIGN.md 91.21, section 26) --------------------------------------

def test_M1_NM25_shows_the_path_without_its_leading_slash(serve: Any) -> None:
    with opened(serve()) as n:
        assert wrong(ValueError, lambda: n.get("/configuration/ietf-ip:x")) == (
            "'configuration/ietf-ip:x': under configuration, the model of Junos itself, no step takes a module.")


def test_M1_the_messages_of_a_value_show_it_without_too(given: Any) -> None:
    r = given(D1.replace("<description>", "<ENABLED/><description>"), ALL)
    for call, start in ((lambda: r.value("/interface/name"), f"The answer of R1 to get-config of {ALL} holds 2 values at 'i"),
                        (lambda: r.values("/interface/ipv4"), "'interface/ipv4' in"),
                        (lambda: r.rows("/interface/name"), "'interface/name' in"),
                        (lambda: r.rows("/interface"), "Two different values in one row at 'interface' in"),
                        (lambda: given("<a><b><c>1</c></b></a>").rows("/a"), "'a' in")):
        assert wrong(ValueError, call).startswith(start)


def test_M2_the_hello_wins_over_the_library(serve: Any) -> None:
    s = lib_server(serve, f"<data>{library(('more', 'urn:more'), ('ietf-ip', 'urn:other'))}</data>")
    with opened(s) as n:
        n.get("more:a")  # the library is read here, and it gives ietf-ip another namespace
        r = n.get("ietf-ip:a")
        assert f'<a xmlns="{IPNS}"/>' in s.got[-1]
        assert r.values("/interfaces/ietf-ip:x") == []


def test_M3_a_value_of_spaces_in_quotes(given: Any, serve: Any) -> None:
    s = serve()
    with opened(s) as n:
        n.get(f'{ALL}/interface[name="  "]')
    assert "<interface><name>  </name></interface>" in s.got[1]
    r = given("<l><a> </a><n>1</n></l><l><a/><n>2</n></l><l><a>x</a><n>3</n></l>")
    assert r.values('l[a="  "]/n') == ["1", "2"]


def test_M4_a_no_break_space_is_no_white_space(given: Any) -> None:
    r = given("<l><a> \t\r\n\u00a0x\u00a0 </a><n>1</n></l><l><a>x</a><n>2</n></l>")
    assert r.values("l/a") == ["\u00a0x\u00a0", "x"]
    assert r.value("l[a=x]/n") == "2" and r.value("l[a=\u00a0x\u00a0]/n") == "1"


def test_M5_a_password_as_the_module_of_the_script_is_hidden(serve: Any) -> None:
    with opened(serve()) as n:
        r = n.get(ALL)
        for call in (lambda: n.get(f"{PW}:x"), lambda: r.rows(f"{PW}:x")):
            assert wrong(LookupError, call) == "R1 does not name the module '***' in its hello. No name there is near it."


@pytest.mark.parametrize("live", [True, False])
def test_M6_a_reply_is_not_pickled(live: bool, serve: Any, given: Any) -> None:
    if live:
        with opened(serve()) as n:
            r = n.get_config(ALL)
    else:
        r = given(D1, ALL)
    for protocol in range(pickle.HIGHEST_PROTOCOL + 1):
        with pytest.raises(TypeError) as e:
            pickle.dumps(r, protocol)
        assert str(e.value) == NOT_PICKLED
    with pytest.raises(TypeError) as e:
        copy.deepcopy([r])
    assert str(e.value) == NOT_PICKLED
    assert copy.copy(r).values("interface/name") == r.values("interface/name") != []
    assert pickle.loads(pickle.dumps(r.text)) == r.text
    assert cells(pickle.loads(pickle.dumps(r.rows("interface")))) == cells(r.rows("interface"))


NOT_PICKLED = "An XmlReply cannot be pickled or deep-copied. Pass its .text, or the rows read from it."


# --- the review of the code (DESIGN.md 91.21, section 26, R1 to R7). M2 and M4 above close two more of its gaps --------

def password_server(serve: Any, word: str, inner: str) -> Server:
    LOGINS["default"] = word
    s: Server = serve(password=word)
    s.reply = lambda text, mid: s.frame(answer("<ok/>" if "close-session" in text else f"<data>{inner}</data>", mid))
    return s


@pytest.mark.parametrize("word", ["pw-x9secret", "Pw-x9Secret"])
def test_R1_a_password_as_a_column_is_hidden(word: str, serve: Any) -> None:
    text = ("Two different values in one row at 'a' in the answer of R1 have the column '{}'. Read each with .value(path), "
            "with its module in front of the name.")
    for other in {word, word.lower(), word.upper()}:
        for one, two in ((word, other), (other, word)):
            s = password_server(serve, word, f'<a><{one}>1</{one}><{two} xmlns="urn:b">2</{two}></a>')
            with opened(s) as n:
                r = n.get()
            assert wrong(ValueError, lambda: r.rows("a")) == text.format("***")


def test_R2_a_key_is_matched_as_its_step_is(given: Any) -> None:
    """A key of a step with a module is of that module, as in the request. Else any namespace is taken."""
    data = (f'<interfaces xmlns="{IF}"><interface><name>a</name><name xmlns="{IPNS}">b</name><mtu>1</mtu></interface>'
            "<interface><name>b</name><mtu>2</mtu></interface></interfaces>")
    r = given(data, ALL)
    assert r.values("ietf-interfaces:interface[name=b]/mtu") == ["2"]
    assert r.values("interface[name=b]/mtu") == ["1", "2"]
    assert given(data, ALL + "/ietf-interfaces:interface[name=b]").value("mtu") == "2"
    assert "but none with name 'b'" in three(given(data.replace("<name>b</name>", "<name>c</name>"), ALL),
                                              "ietf-interfaces:interface[name=b]").pop()


def test_R2_on_junos_a_switched_off_entry_too(given: Any) -> None:
    data = (f'<interfaces xmlns="{IF}"><interface {OFF}><name>a</name><name xmlns="{IPNS}">b</name></interface>'
            "<interface><name>c</name></interface></interfaces>")
    r = given(data, ALL, "junos")
    assert r.rows("ietf-interfaces:interface[name=a]") == r.rows("interface[name=b]") == []
    assert "but none with name 'b'" in three(r, "ietf-interfaces:interface[name=b]").pop()


def test_R3_many_namespaces_of_one_module_are_not_compared_with_each_other() -> None:
    compared = 0

    class Space(str):
        __hash__ = str.__hash__

        def __eq__(self, other: object) -> bool:
            nonlocal compared
            compared += 1
            return str.__eq__(self, other)

    count = 2000
    found = nc._by_name(("m", Space(f"urn:{i % count}")) for i in range(2 * count))
    assert found == {"m": [f"urn:{i}" for i in range(count)]}
    compared = 0
    nc._by_name(("m", Space(f"urn:{i % count}")) for i in range(2 * count))
    assert compared < 10 * count  # each with each other would be some millions


def test_R4_a_capability_that_only_starts_like_the_offer(serve: Any) -> None:
    s = serve(caps=[*H1, "urn:ietf:params:netconf:capability:yang-library2:1.0"])
    with opened(s) as n:
        wrong(LookupError, lambda: n.get("more:a"))
    assert s.ops() == ["close-session"]


def test_R4_a_password_in_two_namespaces(serve: Any) -> None:
    with opened(serve(caps=[*H1, f"urn:a:{PW}?module=m", f"urn:b:{PW}?module=m"])) as n:
        r = n.get()
        for call in (lambda: n.get("m:x"), lambda: r.value("m:x")):
            assert wrong(ValueError, call) == (
                "R1 gives the module 'm' two namespaces, urn:a:*** and urn:b:***, and Bogolang cannot tell which is right.")


def test_R4_a_switched_off_key_does_not_count(given: Any) -> None:
    r = given(f"<configuration><i><name {OFF}>a</name><m>1</m></i><i><name>b</name></i></configuration>",
              "configuration", "junos")
    assert "but none with name 'a'" in wrong(ValueError, lambda: r.values("i[name=a]/m"))


def test_R4_a_place_and_a_leaf_of_one_name(given: Any) -> None:
    r = given(f'<a><up><b>1</b></up><up xmlns="{IPNS}">2</up></a>')
    assert cells(r.rows("a")) == [{"up": "2"}]  # only two leaves make NM32


def test_R4_a_place_whose_names_are_all_switched_off(given: Any) -> None:
    r = given(f"<configuration><a><b {OFF}>1</b></a></configuration>", "configuration", "junos")
    assert r.values("a") == [""] and cells(r.rows()) == [{"a": ""}]


def test_R5_a_password_that_the_script_writes_in_a_path_is_not_hidden(serve: Any, tmp_path: Path,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """The ruling: it stands as the script wrote it in the message, the row and the name of the file."""
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    path = f"{ALL}/interface[name=topsecret]"
    with opened(password_server(serve, "topsecret", "<x/>")) as n:
        r = n.get(path)
        assert wrong(LookupError, lambda: r.value("topsecret")) == (
            f"The answer of R1 to get of {path} holds nothing at 'topsecret'.")
        assert wrong(LookupError, lambda: n.get("topsecret:x")).startswith("R1 does not name the module '***' in its hello.")
    assert rows()[1:] == [(f"netconf get {path}", True, "")]
    assert (tmp_path / "R1" / "netconf" / fname("get", path, "ietf_interfaces_interfaces_interface_name_topsecret")).is_file()


def test_R6_a_no_break_space_in_a_name_of_the_library_stays(serve: Any) -> None:
    s = lib_server(serve, f"<data>{library(('more\u00a0', 'urn:more'), (' kept\n', '\t urn:kept\u00a0 '))}</data>")
    with opened(s) as n:
        assert "does not name the module 'more' in its hello or in its YANG library." in wrong(
            LookupError, lambda: n.get("more:a"))
        n.get("kept:a")
    assert '<a xmlns="urn:kept\u00a0"/>' in s.got[2]
