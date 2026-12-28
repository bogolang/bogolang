"""Independent tests of step 4d of part 4 of 0.4.0: the path of NETCONF, the modules, the YANG library, and
.rows, .value and .values (DESIGN.md 91.21).

Written from the contract only, before the code was seen. Each test carries the number of its case (NX) or
says what it adds. The points where the contract can be read two ways are marked READING.

The server, the throwaway home and the fake store of logins are those of test_netconf_4c_independent.py. The
tests contact 127.0.0.1 and ::1 only. The server writes down every request it receives.
"""
from __future__ import annotations

import difflib
import hashlib
import html
import inspect
import random
import re
import subprocess
import textwrap
import time
import typing
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("paramiko")

from conftest import make_build, run_prog, where  # noqa: E402

from bogolang import device  # noqa: E402
from bogolang.device import Row  # noqa: E402
from bogolang.net import IP  # noqa: E402
from bogolang.output import table  # noqa: E402
from bogolang.secret import Secret  # noqa: E402
from bogolang.units import Duration  # noqa: E402
from test_netconf_4c_independent import (  # noqa: E402, F401
    B10, B11, BASE, CFG, END, GET_CONFIG, H0, H1, MARK, OUR_HELLO, RPC, Env, N, chunk, env, err, files, folder, hello_of,
    host, replaying, reply, saved)

pytestmark = pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")

IFN = "urn:ietf:params:xml:ns:yang:ietf-interfaces"
IPN = "urn:ietf:params:xml:ns:yang:ietf-ip"
LIB = "urn:ietf:params:xml:ns:yang:ietf-yang-library"
OFFER = "urn:ietf:params:netconf:capability:yang-library:1.1?revision=2019-01-04&content-id=7"
OFFER2 = f"{LIB}?module=ietf-yang-library&revision=2019-01-04"
LIB_FILE = "get_ietf_yang_library_85658f05.xml"
Q = "ietf-interfaces:interfaces"
WHAT = f"get-config of {Q}"
ENTRY1 = "ge-0/0/0"
ENTRY2 = "ge-0/0/1"

ONE = (f'<interface><name>{ENTRY1}</name><description>to core</description><enabled>true</enabled><ipv4 xmlns="{IPN}">'
       "<address><ip>192.0.2.1</ip><prefix-length>24</prefix-length></address></ipv4></interface>")
TWO = (f'<interface><name>{ENTRY2}</name><enabled>false</enabled><ipv6 xmlns="{IPN}"><address><ip>2001:db8::1</ip>'
       "<prefix-length>64</prefix-length></address></ipv6></interface>")


def ifs(body: str) -> str:
    """A data that holds `interfaces` of ietf-interfaces with this in it."""
    return f'<data><interfaces xmlns="{IFN}">{body}</interfaces></data>'


D1 = ifs(ONE + TWO)


def junos(body: str) -> bytes:
    """A whole Junos answer: a namespace of its own, and a prefix declared on rpc-reply."""
    return (f'<rpc-reply xmlns="{BASE}" xmlns:junos="urn:example:junos" message-id="%ID%"><data><configuration '
            'xmlns="urn:example:junos-conf" junos:changed-seconds="1">'
            f"<interfaces>{body}</interfaces></configuration></data></rpc-reply>").encode()


ACTIVE = "<interface><name>ge-0/0/0</name><mtu>1500</mtu></interface>"
OFF = '<interface inactive="inactive"><name>ge-0/0/1</name><mtu>9000</mtu></interface>'
J1D = junos(ACTIVE + OFF)
JP = "configuration/interfaces"


def ask(env: Env, data: str | bytes, path: str = Q, *, op: str = "get_config", platform: str = "iosxe",
        caps: list[str] = H1, host: str = "127.0.0.1") -> Any:
    """The reply to one request, from a server that answers with `data`."""
    return getattr(env.open(env.server(host, caps=caps, answers=[data]), platform), op)(path)


def cells(rows: list[Any]) -> list[list[tuple[str, str]]]:
    return [[(c, r[c]) for c in r.columns] for r in rows]


def caps_of(*modules: str) -> list[str]:
    return [B10, B11, *modules]


Tree = tuple[str, str, list[Any]]


def tree(e: ET.Element) -> Tree:
    """An element as (tag with its namespace, text, children). Nothing may have an attribute or a tail."""
    assert not e.attrib and not e.tail, ET.tostring(e)
    return e.tag, e.text or "", [tree(c) for c in e]


def wanted(xml: str) -> list[Tree]:
    return [tree(c) for c in ET.fromstring(f"<w>{xml}</w>")]


def filter_of(raw: bytes) -> tuple[str, list[Tree]]:
    """The operation of a request, and what its one filter holds. The rest of the request is checked here."""
    rpc = ET.fromstring(raw)
    assert rpc.tag == f"{{{BASE}}}rpc" and list(rpc.attrib) == ["message-id"] and len(rpc) == 1
    op = rpc[0]
    kids = list(op)
    assert not op.attrib
    if op.tag == f"{{{BASE}}}get-config":  # the source is always there, and always running
        assert tree(kids.pop(0)) == (f"{{{BASE}}}source", "", [(f"{{{BASE}}}running", "", [])])
    assert len(kids) == 1 and kids[0].tag == f"{{{BASE}}}filter" and kids[0].attrib == {"type": "subtree"}
    assert not (kids[0].text or "").strip()
    return op.tag.split("}")[1], [tree(c) for c in kids[0]]


# === the surface (NX4, NX9, NX10) =========================================================================

def test_nx4_the_signatures_with_a_path() -> None:
    str_path = {"path": str}
    for cls, name, gives in ((N.NetconfSession, "get", N.XmlReply), (N.NetconfSession, "get_config", N.XmlReply),
                             (N.XmlReply, "rows", list[Row]), (N.XmlReply, "value", str), (N.XmlReply, "values", list[str])):
        f = getattr(cls, name)
        p = inspect.signature(f).parameters
        assert list(p) == ["self", "path"] and p["path"].default == "", name
        hints = typing.get_type_hints(f)
        assert hints == {**str_path, "return": gives}, name
    assert {n for n in dir(N.XmlReply) if not n.startswith("_")} == {"text", "rows", "value", "values"}


def test_nx9_the_repr_with_a_path(env: Env) -> None:
    r = ask(env, D1)
    assert repr(r) == f"XmlReply({WHAT}, R1, {len(r.text)} characters)"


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


def test_nx10_the_example(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    answers = tmp_path / "answers"
    state = (f'<rpc-reply><data><interfaces-state xmlns="{IFN}"><interface><name>ge-0/0/0</name>'
             "<oper-status>up</oper-status></interface></interfaces-state></data></rpc-reply>")
    saved(answers, f"<rpc-reply>{D1}</rpc-reply>".encode(), file="get_config_ietf_interfaces_interfaces_41489723.xml")
    saved(answers, state.encode(),
          file="get_ietf_interfaces_interfaces_state_interface_name_ge_0_0_0_55bb6822.xml")
    saved(answers, J1D, "SW1", file="get_config_configuration_interfaces_52464dac.xml")
    b = make_build(tmp_path, {"read_nc.bogo": EXAMPLE}, "read_nc.bogo")
    assert b.ok, b.diags
    monkeypatch.setenv("BOGO_REPLAY", str(answers))
    p = run_prog(tmp_path, "read_nc.bogo")
    assert p.stdout.splitlines() == ["ge-0/0/0 true", "ge-0/0/1 false", "up", "ge-0/0/0"], p.stderr


def test_the_check_refuses_a_path_that_is_no_text(tmp_path: Path) -> None:
    """Section 13: the check refuses a Secret as a path. The good line before it shows that a path is taken."""
    text = textwrap.dedent("""\
        edition 2027
        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                word: Secret = Secret("x")
                nc: NetconfSession = netconf(Device(name="R1", ip=192.0.2.1, platform="junos"))
                a: XmlReply = nc.get_config("configuration")
                b: XmlReply = nc.get_config(word)
                c: XmlReply = nc.get(5)
                d: list[str] = a.values(word)
        """)
    b = make_build(tmp_path, {"main.bogo": text})
    assert where(b) == {("main.bogo", 8), ("main.bogo", 9), ("main.bogo", 10)}, b.diags


# === what a path asks for (NX55, NX58, NX59, NX99, NX101, NX165, NX166) ===================================

IF = f'xmlns="{IFN}"'
FORMS = [
    (Q, f"<interfaces {IF}/>"),
    (f"{Q}/interface", f"<interfaces {IF}><interface/></interfaces>"),
    (f"{Q}/interface[name=ge-0/0/0]", f"<interfaces {IF}><interface><name>ge-0/0/0</name></interface></interfaces>"),
    (f"{Q}/interface[name=ge-0/0/0]/enabled",
     f"<interfaces {IF}><interface><name>ge-0/0/0</name><enabled/></interface></interfaces>"),
    (f"{Q}/interface/ietf-ip:ipv4", f'<interfaces {IF}><interface><ipv4 xmlns="{IPN}"/></interface></interfaces>'),
    # the module goes on to the next step and to the key (NF53)
    (f"{Q}/interface[name=a]/ietf-ip:ipv4/address[ip=192.0.2.1]/prefix-length",
     f'<interfaces {IF}><interface><name>a</name><ipv4 xmlns="{IPN}"><address><ip>192.0.2.1</ip><prefix-length/></address>'
     "</ipv4></interface></interfaces>"),
    (f"{Q}/interface/ietf-ip:ipv4/ietf-interfaces:x",
     f'<interfaces {IF}><interface><ipv4 xmlns="{IPN}"><x {IF}/></ipv4></interface></interfaces>'),
    (f"{Q}/route[prefix=192.0.2.0/24][next-hop=192.0.2.1]/metric",
     f"<interfaces {IF}><route><prefix>192.0.2.0/24</prefix><next-hop>192.0.2.1</next-hop><metric/></route></interfaces>"),
    (f"{Q}[a=1]/b", f"<interfaces {IF}><a>1</a><b/></interfaces>"),
    (f"{Q}/_a.b-9", f"<interfaces {IF}><_a.b-9/></interfaces>"),
]
JFORMS = [
    ("configuration", "<configuration/>"),
    ("configuration/system/services", "<configuration><system><services/></system></configuration>"),
    ("configuration/interfaces/interface[name=ge-0/0/0]/unit[name=0]",
     "<configuration><interfaces><interface><name>ge-0/0/0</name><unit><name>0</name></unit></interface></interfaces>"
     "</configuration>"),
]


@pytest.mark.parametrize("platform", ["iosxe", "junos"])
def test_nx55_nx99_the_forms_on_the_wire(env: Env, host: str, platform: str) -> None:
    forms = FORMS + (JFORMS if platform == "junos" else [])
    s = env.server(host)
    with env.open(s, platform) as nc:
        for path, _ in forms:
            nc.get_config(path)
            nc.get(path)
        nc.get_config("")
        nc.get("")
    asked = [filter_of(r) for r in s.requests[:2 * len(forms)]]
    assert asked == [(op, wanted(xml)) for _, xml in forms for op in ("get-config", "get")]
    n = 2 * len(forms)
    assert s.requests[n] == (RPC % (n + 1, GET_CONFIG)).encode()  # no path: no filter at all
    assert s.requests[n + 1] == (RPC % (n + 2, "<nc:get/>")).encode()


def test_nx166_byte_for_byte(env: Env, host: str) -> None:
    s = env.server(host)
    nc = env.open(s)
    nc.get_config(Q)
    nc.get_config("configuration/interfaces")
    nc.get(Q)
    src = "<nc:source><nc:running/></nc:source>"
    one = f'<nc:filter type="subtree"><interfaces xmlns="{IFN}"/></nc:filter>'
    want = [f"<nc:get-config>{src}{one}</nc:get-config>",
            f'<nc:get-config>{src}<nc:filter type="subtree"><configuration><interfaces/></configuration></nc:filter>'
            "</nc:get-config>", f"<nc:get>{one}</nc:get>"]
    sent = [(RPC % (i, body)).encode() for i, body in enumerate(want, 1)]
    assert s.requests == sent
    assert s.conns[0].raw_in == OUR_HELLO + MARK + b"".join(chunk(r) + END for r in sent)


BRACKETS = [
    ("[ b = x ]", "x"), ('[b= "x" ]', "x"), ('[b=x"y]', 'x"y'), ("[b='a\"b']", 'a"b'), ("[b=ge-0/0/0]", "ge-0/0/0"),
    ("[b=a=b]", "a=b"), ('[b="a]b"]', "a]b"), ("[b='a]/c[d=e]']", "a]/c[d=e]"), ("[b=a b]", "a b"), ("[b= a ]", "a"),
    ('[b=" a "]', " a "), ("[b=2001:db8::1]", "2001:db8::1"), ("[b=192.0.2.0/24]", "192.0.2.0/24"),
    ("[b=a[1]", "a[1"), ("[b=x'y]", "x'y"), (r"[b=a\n]", r"a\n"), (r'[b="a\"]', "a\\"),  # a backslash is a plain sign
    ("[b=a<b]", "a<b"), ("[b=a&b]", "a&b"), ("[b='\"x\"']", '"x"'), ("[b=caf\xe9]", "caf\xe9"),  # NX58
    ("[b=&lt;&#60;]", "&lt;&#60;"), ("[b=\U0001f600]", "\U0001f600"),
    ("[b=</name></interface><x/>]", "</name></interface><x/>"),  # NX59
]


def test_nx58_nx59_nx101_the_value_of_a_key(env: Env, host: str) -> None:
    s = env.server(host)
    nc = env.open(s)
    for text, _ in BRACKETS:
        nc.get(f"{Q}/a{text}/c")
    got = [filter_of(r)[1] for r in s.requests]
    tag = f"{{{IFN}}}"
    assert [t[0][2][0][2][0][1] for t in got] == [v for _, v in BRACKETS]
    assert got == [[(tag + "interfaces", "", [(tag + "a", "", [(tag + "b", v, []), (tag + "c", "", [])])])]
                   for _, v in BRACKETS]


@pytest.mark.parametrize("caps", [H0, H1], ids=["1.0", "1.1"])
def test_nx165_an_end_mark_in_a_key(env: Env, host: str, caps: list[str]) -> None:
    s = env.server(host, caps=caps)
    nc = env.open(s)
    for value in ("]]>]]>", "x]]>]]><nc:rpc/>"):
        nc.get_config(f'{Q}/a[b="{value}"]')
        assert filter_of(s.requests[-1])[1][0][2][0][2][0][1] == value
    assert len(s.requests) == 2


# === the wall, for every path (NF8, NF9) ==================================================================

PIECES = ["<", ">", "&", "'", '"', "]", "[", "/", "=", ":", "]]>", "]]>]]>", "</b>", "</nc:filter>", "</nc:get-config>",
          "<nc:edit-config/>", "</nc:rpc>", '<nc:rpc message-id="1">', "<nc:commit/>", "<nc:candidate/>", "<!--", "-->",
          "<![CDATA[", "<?x ", "<!DOCTYPE a>", "&#10;", "&amp;", "&x;", " ", "\xe9", "\\", "{", "}", "%s", "%ID%", "##", "#5",
          'xmlns="urn:x"', "v"]


@pytest.mark.parametrize("caps", [H0, H1], ids=["1.0", "1.1"])
def test_no_value_leaves_its_element(env: Env, caps: list[str]) -> None:
    pick = random.Random(91)
    values = ["v" + "".join(pick.choices(PIECES, k=pick.randint(1, 7))) + "v" for _ in range(150)]
    quoted = [(f'"{v}"' if '"' not in v else f"'{v}'", v) for v in values if '"' not in v or "'" not in v]
    assert len(quoted) > 80
    s = env.server(caps=caps)
    with env.open(s) as nc:
        for q, _ in quoted:
            nc.get_config(f"{Q}/a[b={q}]")
    tag = f"{{{IFN}}}"
    assert len(s.requests) == len(quoted) + 1  # and the close
    for raw, (_, v) in zip(s.requests, quoted):
        assert filter_of(raw) == ("get-config", [(tag + "interfaces", "", [(tag + "a", "", [(tag + "b", v, [])])])])
    assert s.ops[-1] == "close-session" and set(s.ops) == {"get-config", "close-session"}


def test_whatever_the_path_only_reads_are_sent(env: Env) -> None:
    """Any text at all: an error of the path with nothing sent, or one read whose filter holds names only."""
    pick = random.Random(4)
    parts = [*PIECES, Q, Q, "/interface", "[name=x]", "configuration", "a", "ietf-ip:b", "nc:edit-config", "nc:rpc", "..", "*",
             "\n", "\t", "candidate"]
    s = env.server()
    nc = env.open(s)  # junos: both forms of a path
    sent = 0
    for _ in range(1500):
        path = "".join(pick.choices(parts, k=pick.randint(1, 5)))
        if pick.random() < 0.6:
            path = Q + path
        before = len(s.requests)
        try:
            nc.get_config(path) if pick.random() < 0.5 else nc.get(path)
        except (ValueError, LookupError):
            assert len(s.requests) == before, path
            continue
        sent += 1
        assert len(s.requests) == before + 1, path
        op, inside = filter_of(s.requests[-1])
        assert op in ("get", "get-config") and len(inside) == 1, path

        def names(t: Tree) -> None:
            assert re.fullmatch(r"\{[^}]*\}[A-Za-z_][\w.-]*|[A-Za-z_][\w.-]*", t[0]), path
            assert not t[0].startswith(f"{{{BASE}}}"), path
            for c in t[2]:
                names(c)
        names(inside[0])
    assert sent > 30
    assert set(s.ops) <= {"get", "get-config"}


def test_a_namespace_of_the_device_is_escaped(env: Env) -> None:
    bad = 'urn:x"><nc:edit-config/><a b="&amp;\''
    sent = hello_of(caps_of("SPOT?module=evil")).replace(b"SPOT", html.escape(bad).encode())
    s = env.server(hello=sent)
    env.open(s).get_config("evil:top/a")
    assert filter_of(s.requests[0]) == ("get-config", [(f"{{{bad}}}top", "", [(f"{{{bad}}}a", "", [])])])


def test_nx56_the_operations_of_a_whole_session(env: Env, host: str) -> None:
    s = env.server(host, caps=[*H1, OFFER], answers=[library(("m-new", "urn:example:new")), "<data/>", "<data/>"])
    with env.open(s) as nc:
        nc.get_config("m-new:top")
        nc.get(Q)
        for bad in ("nomod:x", "a//b", "plain"):
            with pytest.raises((ValueError, LookupError)):
                nc.get(bad)
    assert s.ops == ["get", "get-config", "get", "close-session"]


def test_no_argument_beside_the_path(env: Env) -> None:
    """NF7, with a path."""
    s = env.server()
    nc = env.open(s)
    nc.get_config(path=Q)
    for more in ({"source": "candidate"}, {"datastore": "startup"}, {"filter": "<a/>"}):
        with pytest.raises(TypeError):
            nc.get_config(Q, **more)
    with pytest.raises(TypeError):
        nc.get_config(Q, "candidate")
    assert s.ops == ["get-config"]


# === a path that is refused (NX100, NX102 to NX106) =======================================================

def nm23(path: str, reason: str) -> str:
    return (f"'{path}' is not a NETCONF path: {reason}. Write it as in the data model, for example "
            "ietf-interfaces:interfaces/interface[name=ge-0/0/0].")


EMPTY = "a step is empty"
CONTROL = "the value of b holds a line break or a control character"
# READING: TEXT of "is not a name" is the name alone, without the module and its colon before it; a word that has
# no module is itself. PATH is shown as the script wrote it, the leading "/" too (only WHAT is said without it).
REFUSED: list[tuple[str, str]] = [
    ("a//b", EMPTY), ("a/", EMPTY), ("/", EMPTY), ("//a", EMPTY), (f"{Q}/", EMPTY), (f"/{Q}//interface", EMPTY),
    ("a[b=c", "a bracket is not closed"), ("x:a[b=c/d", "a bracket is not closed"), ("x:a[b=c][", "a bracket is not closed"),
    ("a[1]", "[1] is not [name=value]"), ("a[b]", "[b] is not [name=value]"), ('x:a["x"y]', '["x"y] is not [name=value]'),
    ('x:a[b="x"y]', '[b="x"y] is not [name=value]'), ("x:a[b='x''y']", "[b='x''y'] is not [name=value]"),
    ("a b", "'a b' is not a name"), ("  ", "'  ' is not a name"), ("../x", "'..' is not a name"), ("a/*", "'*' is not a name"),
    ("x:interface=ge-0%2F0%2F0", "'interface=ge-0%2F0%2F0' is not a name"), ("x:\xe9", "'\xe9' is not a name"),
    ("x:a/9b", "'9b' is not a name"), ("x:a/-b", "'-b' is not a name"), ("x:a/\u0661", "'\u0661' is not a name"),
    ("x:a[m:b=c]", "'m:b' is not a name"), ("x:a[\xe9=c]", "'\xe9' is not a name"),
    ("x:a[b=]", "the value of b is empty"), ('x:a[b=""]', "the value of b is empty"), ("x:a[b='']", "the value of b is empty"),
    ("x:a[b=  ]", "the value of b is empty"),
    ('x:a[b="x]', "a quote is not closed"), ("x:a[b='x\"]", "a quote is not closed"),
    ("x:a[b=c][b=d]", "b is given twice"), ("x:a[b=c][e=f][ b =c]", "b is given twice"),
    # the first one from the left
    ("a b[c=]", "'a b' is not a name"), ("x:a[b=]/c d", "the value of b is empty"), ("a//b c", EMPTY),
]
CONTROLS = ["\n", "\t", "\r", "\x00", "\x1f", "\x7f", "\x85", "\x9f", "\ud800", "\udfff", "\ufffe", "\uffff"]


def refused(env: Env, nc: Any, path: Any, kind: type[Exception] = ValueError) -> str:
    texts = {env.fails(kind, lambda: f(path)) for f in (nc.get_config, nc.get)}
    assert len(texts) == 1
    return texts.pop()


def test_nx100_nx106_each_reason(env: Env, host: str) -> None:
    s = env.server(host, caps=[*H1, OFFER])
    nc = env.open(s)
    assert {p: refused(env, nc, p) for p, _ in REFUSED} == {p: nm23(p, why) for p, why in REFUSED}
    assert s.requests == [] and len(env.rows) == 1


def test_nx100_a_control_character(env: Env) -> None:
    s = env.server()
    nc = env.open(s)
    for sign in CONTROLS:
        for q in ("", '"'):
            text = refused(env, nc, f"x:a[b={q}x{sign}y{q}]")
            assert CONTROL in text, repr(sign)
            if sign < "\ud800":  # for the others the contract does not say how they are shown
                shown = repr(sign)[1:-1]
                assert text == nm23(f"x:a[b={q}x{shown}y{q}]", CONTROL) and sign not in text
    assert s.requests == [] and len(env.rows) == 1


def test_nx100_text_after_a_bracket(env: Env) -> None:
    """READING: the contract refuses `a[b=c]d` with NM23 but names no reason that fits it alone. Not judged."""
    nc = env.open(env.server())
    for path in ("a[b=c]d", "x:a[b=c] ", f"{Q}[b=c]d/e", "x:a]"):
        text = refused(env, nc, path)
        assert text.startswith(f"'{path}' is not a NETCONF path: ") and text.endswith(nm23("", "")[-60:]), text
    assert len(env.rows) == 1


def nm24(path: str, on_junos: bool = False) -> str:
    more = " The configuration of Junos itself is written configuration/system, with no module." if on_junos else ""
    return f"'{path}' names no module. Write the module in front of the first name, as in {Q}.{more}"


@pytest.mark.parametrize("platform", ["iosxe", "junos"])
def test_nx102_nx106_no_module(env: Env, platform: str) -> None:
    s = env.server(caps=[*H1, OFFER])
    nc = env.open(s, platform)
    paths = ["interfaces", "interfaces/ietf-ip:ipv4", "interfaces/ietf-interfaces:interface[name=a]", "Configuration",
             "configurations/system", "system/configuration"]
    if platform == "iosxe":
        paths += ["configuration", "configuration/system", "configuration/ietf-ip:ipv4"]
    for path in paths:
        assert refused(env, nc, path) == nm24(path, platform == "junos")
    assert s.requests == [] and len(env.rows) == 1


def test_nx103_nx106_a_module_in_the_junos_form(env: Env) -> None:
    s = env.server(caps=[*H1, OFFER, "urn:example:jc?module=junos-conf-root"])
    nc = env.open(s)
    for path in ("configuration/ietf-ip:ipv4", "configuration/interfaces/ietf-interfaces:interface[name=a]/mtu",
                 "configuration/nomod:x"):
        assert refused(env, nc, path) == (f"'{path}': under configuration, the model of Junos itself, no step takes a "
                                          "module.")
    assert s.requests == [] and len(env.rows) == 1
    nc.get_config("junos-conf-root:configuration/ietf-ip:x")  # with a module it is a path like any other
    assert filter_of(s.requests[0])[1] == wanted(
        f'<configuration xmlns="urn:example:jc"><x xmlns="{IPN}"/></configuration>')


def test_nx104_a_leading_slash(env: Env, folder: Path, host: str) -> None:
    path = f"{Q}/interface[name=ge-0/0/0]"
    s = env.server(host, answers=[D1, D1, "<data/>", "<data/>"])
    nc = env.open(s)
    one, two = nc.get_config(path), nc.get_config("/" + path)
    a, b = (r.replace(b'message-id="2"', b'message-id="1"') for r in s.requests)
    assert a == b and repr(one) == repr(two) == f"XmlReply(get-config of {path}, R1, {len(one.text)} characters)"
    assert env.rows[1] == env.rows[2] == ("R1", f"netconf get-config running {path}", True, "")
    assert len(files(folder)) == 2 and two.value("/enabled") == "true"  # and in the path of an answer
    nc.get("configuration")
    nc.get("/configuration")
    assert filter_of(s.requests[2]) == filter_of(s.requests[3])


def test_nx105_nx106_not_a_text(env: Env) -> None:
    s = env.server(answers=[D1])
    nc = env.open(s)
    r = nc.get_config()
    word = "HushHush"
    for bad, name in ((Secret(word), "Secret"), (None, "NoneType"), (5, "int"), (b"a:b", "bytes"), ([Q], "list"),
                      (IP("192.0.2.1"), type(IP("192.0.2.1")).__name__)):
        want = f"A NETCONF path is a text, not {name}."
        assert refused(env, nc, bad, TypeError) == want
        for f in (r.rows, r.value, r.values):
            assert env.fails(TypeError, lambda: f(bad)) == want
    assert not [t for t in env.seen if word in t]
    assert s.ops == ["get-config"] and len(env.rows) == 2


# === the modules (NX107 to NX110, NX112, NX116) ===========================================================

def test_nx107_nx108_the_capability_of_a_module(env: Env, host: str) -> None:
    caps = caps_of("urn:a?module=m-first&revision=1", "urn:b?revision=1&module=m-last", "urn:c?module=m-alone",
                   "http://example.com/q?x=1?module=m-query&revision=2", "urn:d", "urn:e?submodule=m-sub",
                   "urn:f?xmodule=m-x", "urn:g?module=", "urn:h?revision=1&module=m-mid&deviations=m-dev")
    s = env.server(host, caps=caps)
    nc = env.open(s)
    good = {"m-first": "urn:a", "m-last": "urn:b", "m-alone": "urn:c", "m-query": "http://example.com/q?x=1", "m-mid": "urn:h"}
    for m in good:
        nc.get(f"{m}:top")
    assert [filter_of(r)[1] for r in s.requests] == [[(f"{{{ns}}}top", "", [])] for ns in good.values()]
    for m in ("m-sub", "m-x", "m-dev"):
        refused(env, nc, f"{m}:top", LookupError)
    assert len(s.requests) == len(good)


def near(word: str, *known: str) -> str:
    got = difflib.get_close_matches(word, known)
    return f" Near names: {', '.join(got)}." if got else " No name there is near it."


def nm26(module: str, *known: str) -> str:
    return f"R1 does not name the module '{module}' in its hello.{near(module, *known)}"


def test_nx109_nx110_nx112_a_module_that_is_not_there(env: Env, host: str) -> None:
    s = env.server(host)
    nc = env.open(s)
    known = ("ietf-interfaces", "ietf-ip")
    assert nm26("ietf-interface", *known).endswith("Near names: ietf-interfaces.")
    for m in ("ietf-interface", "IETF-interfaces", "zzz"):
        assert refused(env, nc, f"{m}:interfaces", LookupError) == nm26(m, *known)
    assert refused(env, nc, f"{Q}/interface/ietf-ipp:ipv4", LookupError) == nm26("ietf-ipp", *known)
    assert s.requests == [] and len(env.rows) == 1  # 4-50: no row


def test_nx109_no_module_at_all(env: Env) -> None:
    s = env.server(caps=caps_of("urn:d", "urn:e?submodule=y", "urn:f?xmodule=y", "urn:g?module="))
    assert refused(env, env.open(s), "y:top", LookupError) == (
        "R1 does not name the module 'y' in its hello. It names no YANG module there.")
    assert s.requests == []


def test_nx109_at_most_three_near_names(env: Env) -> None:
    known = [f"ietf-aa{i}" for i in range(1, 6)]
    s = env.server(caps=caps_of(*(f"urn:{m}?module={m}" for m in known)))
    text = refused(env, env.open(s), "ietf-aa:x", LookupError)
    assert text == nm26("ietf-aa", *known) and text.count("ietf-aa") == 4


def test_nx116_two_namespaces(env: Env, host: str) -> None:
    s = env.server(host, caps=[*H1, OFFER, "urn:one?module=m", "urn:two?module=m&revision=1", "urn:s?module=same&revision=1",
                               "urn:s?module=same&revision=2"])
    nc = env.open(s)
    assert refused(env, nc, "m:top") == ("R1 gives the module 'm' two namespaces, urn:one and urn:two, and Bogolang cannot "
                                         "tell which is right.")
    assert s.requests == [] and len(env.rows) == 1
    nc.get("same:top")  # one module, one namespace, two lines
    nc.get(Q)
    assert [filter_of(r)[1][0][0] for r in s.requests] == ["{urn:s}top", f"{{{IFN}}}interfaces"]


def test_nx116_the_same_line_twice(env: Env) -> None:
    s = env.server(caps=[*H1, *H1])
    env.open(s).get(Q)
    assert s.ops == ["get"]


# === the YANG library (NX111, NX113 to NX117) =============================================================

def _modules(mods: tuple[tuple[str, str], ...], tag: str = "module") -> str:
    return "".join(f"<{tag}><name>{m}</name><revision>2020-01-01</revision><namespace>{ns}</namespace></{tag}>"
                   for m, ns in mods)


def library(*mods: tuple[str, str], old: tuple[tuple[str, str], ...] = (), more: str = "") -> str:
    """The library: `mods` in yang-library, `old` in modules-state."""
    new = f'<yang-library xmlns="{LIB}"><module-set><name>all</name>{_modules(mods)}{more}</module-set></yang-library>'
    return "<data>" + (new if mods or more else "") + (
        f'<modules-state xmlns="{LIB}">{_modules(old)}</modules-state>' if old else "") + "</data>"


LIB_FILTER = (f'<yang-library xmlns="{LIB}"><module-set><module><name/><namespace/></module></module-set></yang-library>'
              f'<modules-state xmlns="{LIB}"><module><name/><namespace/></module></modules-state>')
LIB_ROW = "netconf get ietf-yang-library"


@pytest.mark.parametrize("offer", [OFFER, OFFER2], ids=["capability", "module"])
@pytest.mark.parametrize("place", ["yang-library", "modules-state"])
def test_nx111_the_library_is_read_once(env: Env, host: str, offer: str, place: str) -> None:
    mods = (("m-new", "urn:example:new"), ("m-other", "urn:example:other"))
    s = env.server(host, caps=[*H1, offer], answers=[library(*mods) if place == "yang-library" else library(old=mods)])
    nc = env.open(s)
    nc.get_config("m-new:top")
    # READING: "one get with the two filters" is one filter element that holds the two trees, in the order written
    assert [filter_of(r) for r in s.requests] == [("get", wanted(LIB_FILTER)),
                                                  ("get-config", [("{urn:example:new}top", "", [])])]
    nc.get("m-other:top")
    text = refused(env, nc, "m-nex:top", LookupError)
    known = ["ietf-interfaces", "ietf-ip", *(["ietf-yang-library"] if offer == OFFER2 else []), "m-new", "m-other"]
    assert text == "R1 does not name the module 'm-nex' in its hello or in its YANG library." + near("m-nex", *known)
    assert "m-new" in text and s.ops == ["get", "get-config", "get"]  # one read of the library, no other
    assert env.rows[1:] == [("R1", LIB_ROW, True, ""), ("R1", "netconf get-config running m-new:top", True, ""),
                            ("R1", "netconf get m-other:top", True, "")]


def test_nx111_what_is_not_a_module_of_the_library(env: Env) -> None:
    """Only yang-library/module-set/module and modules-state/module are read, of the namespace of the library."""
    more = (_modules((("m-import", "urn:i"),), "import-only-module")
            + "<module><name>m-real</name><namespace>urn:r</namespace><submodule><name>m-sub</name></submodule></module>")
    other = '<modules-state xmlns="urn:example:not-it"><module><name>m-fake</name><namespace>urn:f</namespace></module></modules-state>'
    s = env.server(caps=[*H1, OFFER], answers=[library(more=more).replace("</data>", other + "</data>")])
    nc = env.open(s)
    for m in ("m-import", "m-sub", "m-fake"):
        assert "in its hello or in its YANG library." in refused(env, nc, f"{m}:x", LookupError)
    nc.get("m-real:x")
    assert s.ops == ["get", "get"] and filter_of(s.requests[1])[1] == [("{urn:r}x", "", [])]


def test_nx112_nx117_when_the_library_is_not_asked(env: Env, host: str) -> None:
    s = env.server(host, caps=[*H1, "urn:ietf:params:netconf:capability:yang-librarian:1.0", "urn:x?module=ietf-yang-library2"])
    refused(env, env.open(s), "m-new:top", LookupError)
    assert s.requests == []  # NX112: not offered
    s = env.server(host, caps=[*H1, OFFER, OFFER2])
    env.open(s).get(f"{Q}/interface/ietf-ip:ipv4")
    assert len(s.requests) == 1 and filter_of(s.requests[0])[1][0][0] == f"{{{IFN}}}interfaces"  # NX117


def test_nx113_the_library_is_refused(env: Env, host: str) -> None:
    s = env.server(host, caps=[*H1, OFFER], answers=[err("not for you.", "access-denied", "application") + err("m", "t")])
    nc = env.open(s)
    want = ("R1 does not name the module '{}' in its hello. Its YANG library could not be read: access-denied "
            "(application), not for you. It gave 1 more error.{}")
    for m in ("zzz", "ietf-ipp"):
        assert refused(env, nc, f"{m}:x", LookupError) == want.format(m, near(m, "ietf-interfaces", "ietf-ip"))
    assert s.ops == ["get"]  # kept, also when it was a refusal
    assert env.rows[1:] == [("R1", LIB_ROW, False, "R1 refused get of its YANG library: access-denied (application), not "
                             "for you. It gave 1 more error.")]
    nc.get_config(Q)  # the session stays open
    assert s.ops == ["get", "get-config"]


def test_nx114_the_library_times_out(env: Env, host: str) -> None:
    s = env.server(host, caps=[*H1, OFFER], answers=[lambda c, mid: None])
    wait = Duration(500, "ms")
    nc = env.open(s, timeout=wait)
    text = env.fails(TimeoutError, lambda: nc.get_config("m-new:top"))
    assert text == (f"R1 did not finish its answer to get of its YANG library in {wait}. The session is closed. Ask for a "
                    "smaller part, or give more time with timeout=.")
    # READING: the row is that of the library; the request itself was never made, so it has none
    assert env.rows[1:] == [("R1", LIB_ROW, False, text)]
    env.closed(nc)
    assert s.gone() and s.ops == ["get"]


def test_nx115_the_library_saved_and_replayed(env: Env, folder: Path, host: str) -> None:
    s = env.server(host, caps=[*H1, OFFER], answers=[library(("m-new", "urn:n")), '<data><top xmlns="urn:n"><a>1</a></top></data>'])
    nc = env.open(s)
    assert nc.get_config("m-new:top").value("m-new:a") == "1"
    live, near_live = env.rows, refused(env, nc, "m-nex:top", LookupError)
    place = folder / "R1" / "netconf"
    assert LIB_FILE in files(folder) and len(files(folder)) == 3
    assert (place / LIB_FILE).read_text(encoding="utf-8") == reply(library(("m-new", "urn:n"))).decode().replace(
        ' message-id="%ID%"', "")
    env.mp.setattr(device, "_RECORD", [])
    nr = replaying(env, folder)
    assert nr.get_config("m-new:top").value("m-new:a") == "1"
    assert refused(env, nr, "m-nex:top", LookupError) == near_live and env.rows == live


def test_nx115_a_replay_with_no_saved_library(env: Env, tmp_path: Path) -> None:
    f = saved(tmp_path, caps=[*H1, OFFER], file=LIB_FILE)
    env.mp.setenv("BOGO_REPLAY", str(tmp_path))
    nc = N.netconf(env.device())
    text = f"Replay mode has no saved answer for get of its YANG library on R1. The file needed is {f}."
    assert refused(env, nc, "m-new:top", RuntimeError) == text  # get_config, then get: again at the next try
    assert env.rows[1:] == [("R1", LIB_ROW, False, text)] * 2


def test_nx116_two_namespaces_in_the_library(env: Env) -> None:
    s = env.server(caps=[*H1, OFFER], answers=[library(("m", "urn:one"), ("ok", "urn:k"), ("ok", "urn:k"), old=(("m", "urn:two"),))])
    nc = env.open(s)
    assert refused(env, nc, "m:top") == ("R1 gives the module 'm' two namespaces, urn:one and urn:two, and Bogolang cannot "
                                         "tell which is right.")
    nc.get("ok:top")
    assert s.ops == ["get", "get"]


# === the values, on D1 (NX118 to NX136, NX140, NX141, NX84) ===============================================

def nm28(what: str, path: str, names: str = "") -> str:
    at = f"'{path}'" if path else "the start"
    return f"The answer of R1 to {what} holds nothing at {at}." + (f" Names there: {names}." if names else "")


def nm29(n: int, path: str, what: str = WHAT) -> str:
    at = f"'{path}'" if path else "the start"
    return (f"The answer of R1 to {what} holds {n} values at {at}. Name one entry with its key, as in "
            "interface[name=ge-0/0/0], or use .values(path).")


def nm30(path: str, names: str) -> str:
    at = f"'{path}'" if path else "the start"
    return (f"{at} in the answer of R1 is not one value: it holds {names}. Use .rows(path), or go on to one of these "
            "names.")


def nm31(path: str) -> str:
    at = f"'{path}'" if path else "the start"
    return f"{at} in the answer of R1 is a plain value, with no names under it. Use .value(path) or .values(path)."


def nm32(path: str, column: str) -> str:
    return (f"Two different values in one row at '{path}' in the answer of R1 have the column '{column}'. Read each with "
            ".value(path), with its module in front of the name.")


def nm33(name: str, key: str, value: str, what: str = WHAT) -> str:
    return (f"The answer of R1 to {what} holds {name}, but none with {key} '{value}' as the path writes it. The device may "
            "write this value in another form: read .text.")


def nm43(path: str, names: str) -> str:
    at = f"'{path}'" if path else "the start"
    return f"{at} in the answer of R1 holds no value directly: it holds {names}. Go on to one of these names."


def test_nx118_nx120_nx122_nx140_rows_and_values(env: Env, host: str) -> None:
    r = ask(env, D1, host=host)
    rows = r.rows("interface")
    assert all(type(x) is Row for x in rows) and cells(rows) == [
        [("name", ENTRY1), ("description", "to core"), ("enabled", "true")], [("name", ENTRY2), ("enabled", "false")]]
    assert rows[1]["enabled"] == rows[1].enabled == "false"
    v4, v6 = r.rows("interface/ipv4/address"), r.rows("interface/ipv6/address")
    assert cells(v4) == [[("ip", "192.0.2.1"), ("prefix-length", "24")]]
    assert cells(v6) == [[("ip", "2001:db8::1"), ("prefix-length", "64")]]
    assert IP(v6[0]["ip"]) == IP("2001:db8::1")
    assert r.values("interface/name") == [ENTRY1, ENTRY2] and r.values("interface/enabled") == ["true", "false"]
    assert r.value("interface[name=ge-0/0/1]/enabled") == "false"
    got = r.value("interface/ipv4/address/prefix-length")
    assert got == "24" and type(got) is str and type(r.values("interface/name")) is list


def test_nx119_a_table_of_the_rows(env: Env) -> None:
    rows = ask(env, D1).rows("interface")
    env.capsys.readouterr()
    table(rows)
    assert env.capsys.readouterr().out.splitlines() == [
        "name      description  enabled", "--------  -----------  -------", "ge-0/0/0  to core      true",
        "ge-0/0/1               false"]
    with pytest.raises(KeyError, match="this table has no column 'description'. Columns: name, enabled."):
        rows[1]["description"]


def test_nx121_nothing_there_gives_an_empty_list(env: Env) -> None:
    r = ask(env, D1)
    for path in ("zzz", "interface/zzz", "interface/zzz/a", "interface[name=ge-0/0/1]/description", "Interface",
                 "interface[name=ge-0/0/1]/ipv4/address", "zzz[a=b]/c", "interface/zzz[a=b]"):
        assert (r.rows(path), r.values(path)) == ([], []), path


def test_nx123_nothing_there(env: Env) -> None:
    r = ask(env, D1)
    want = {
        "interface[name=ge-0/0/0]/mtu": "name, description, enabled, ipv4",
        "interface/mtu": "name, description, enabled, ipv4, ipv6",  # the different names, in their order
        "zzz": "interface",
        "interface/ipv4/address/zzz": "ip, prefix-length",
        # READING: "the place before the missing step" is the place before the last step. When that one is not
        # there either: the short sentence, whatever stands above it
        "zzz/mtu": "", "interface[name=ge-0/0/0]/zzz/mtu": "",
    }
    assert {p: env.fails(LookupError, lambda: r.value(p)) for p in want} == {p: nm28(WHAT, p, n) for p, n in want.items()}


def test_nx123_more_than_ten_names(env: Env) -> None:
    def body(n: int) -> str:
        return "<interface>" + "".join(f"<n{i}>1</n{i}>" for i in range(1, n + 1)) + "<n1>2</n1></interface>"

    ten = ", ".join(f"n{i}" for i in range(1, 11))
    for n, names in ((10, ten), (11, f"{ten} and 1 more"), (13, f"{ten} and 3 more")):
        r = ask(env, ifs(body(n)))
        assert env.fails(LookupError, lambda: r.value("interface/x")) == nm28(WHAT, "interface/x", names)
        assert env.fails(ValueError, lambda: r.value("interface")) == nm30("interface", names)


def test_nx124_nx125_not_one_value(env: Env) -> None:
    r = ask(env, D1)
    assert env.fails(ValueError, lambda: r.value("interface/name")) == nm29(2, "interface/name")
    for f in (r.value, r.values):
        p = "interface[name=ge-0/0/0]"
        assert env.fails(ValueError, lambda: f(p)) == nm30(p, "name, description, enabled, ipv4")
        assert env.fails(ValueError, lambda: f("")) == nm30("", "interface")
        # NX187: a place comes before the count of the values
        assert env.fails(ValueError, lambda: f("interface")).startswith("'interface' in the answer of R1 is not one value: "
                                                                        "it holds name, description, enabled, ipv4")
    r = ask(env, ifs("<a>1</a><a><b>2</b></a>"))
    for f in (r.value, r.values):
        assert env.fails(ValueError, lambda: f("a")) == nm30("a", "b")


def test_nx126_not_rows(env: Env) -> None:
    r = ask(env, D1)
    assert env.fails(ValueError, lambda: r.rows("interface/name")) == nm31("interface/name")
    assert env.fails(ValueError, r.rows) == nm43("", "interface")
    r = ask(env, D1, "")
    assert env.fails(ValueError, r.rows) == nm43("", "interfaces")
    assert env.fails(ValueError, lambda: r.rows("interfaces")) == nm43("interfaces", "interface")


def test_nx127_a_leaf_list(env: Env) -> None:
    r = ask(env, ifs("<interface><name>ae0</name><lower-layer-if>a</lower-layer-if><mtu>1</mtu><lower-layer-if>b"
                     "</lower-layer-if></interface>"))
    assert cells(r.rows("interface")) == [[("name", "ae0"), ("lower-layer-if", "a b"), ("mtu", "1")]]
    assert r.values("interface/lower-layer-if") == ["a", "b"]
    assert env.fails(ValueError, lambda: r.value("interface/lower-layer-if")) == nm29(2, "interface/lower-layer-if")


def test_nx128_two_values_for_one_column(env: Env) -> None:
    r = ask(env, ifs(f'<interface><name>a</name><mtu>1500</mtu><mtu xmlns="{IPN}">1400</mtu></interface>'))
    assert env.fails(ValueError, lambda: r.rows("interface")) == nm32("interface", "mtu")
    assert r.value("interface/ietf-interfaces:mtu") == "1500" and r.value("interface/ietf-ip:mtu") == "1400"
    assert r.values("interface/mtu") == ["1500", "1400"]
    r = ask(env, ifs("<interface><MTU>1</MTU><mtu>2</mtu></interface>"))
    # READING: COLUMN is the column as Row keeps it, in small letters
    assert env.fails(ValueError, lambda: r.rows("interface")) == nm32("interface", "mtu")
    assert (r.value("interface/MTU"), r.value("interface/mtu")) == ("1", "2")


def test_the_order_of_the_errors_of_rows(env: Env) -> None:
    r = ask(env, ifs("<a><m>1</m><M>2</M></a><a>text</a>"))
    assert env.fails(ValueError, lambda: r.rows("a")) == nm31("a")
    r = ask(env, ifs("<a><b><c/></b></a><a><m>1</m><M>2</M></a>"))
    assert env.fails(ValueError, lambda: r.rows("a")) == nm32("a", "m")


def test_nx129_a_step_with_a_module(env: Env) -> None:
    s = env.server(caps=[*H1, OFFER], answers=[D1, library(("m-new", "urn:n")), D1])
    nc = env.open(s)
    r = nc.get_config(Q)
    assert len(r.rows("ietf-interfaces:interface/ietf-ip:ipv4/address")) == 1
    assert r.values("interface/ietf-interfaces:ipv4") == [] and r.values("ietf-ip:interface/name") == []
    # a step after one with a module goes by its local name, in any namespace
    assert r.values("ietf-interfaces:interface/ipv4/address/ip") == ["192.0.2.1"]
    # the key too
    assert r.value("ietf-interfaces:interface[name=ge-0/0/1]/ietf-ip:ipv6/address[ip=2001:db8::1]/prefix-length") == "64"
    for f in (r.rows, r.value, r.values):
        assert env.fails(LookupError, lambda: f("interface/m-new:x")) == nm26("m-new", "ietf-interfaces", "ietf-ip")
    assert s.ops == ["get-config"] and len(env.rows) == 2  # nothing was sent, though the library is offered
    nc.get("m-new:top")
    late = nc.get_config(Q)
    assert late.values("interface/m-new:x") == []  # known when this answer came
    for f in (r.rows, r.value, r.values):  # and still not known to the first one
        env.fails(LookupError, lambda: f("interface/m-new:x"))
    assert s.ops == ["get-config", "get", "get", "get-config"]


def test_nx130_where_the_paths_start(env: Env) -> None:
    entry = f"{Q}/interface[name=ge-0/0/1]"
    r = ask(env, ifs(TWO), entry)
    assert r.value("enabled") == "false" and r.values("name") == [ENTRY2]
    assert cells(r.rows()) == [[("name", ENTRY2), ("enabled", "false")]] and len(r.rows("ipv6/address")) == 1
    r = ask(env, ifs(f"<interface><name>{ENTRY2}</name><enabled>false</enabled></interface>"), f"{entry}/enabled")
    assert (r.value(), r.values()) == ("false", ["false"])  # the key that came back is not part of it
    assert env.fails(ValueError, r.rows) == nm31("")
    r = ask(env, D1, f"{Q}/interface")
    assert len(r.rows()) == 2 and r.values("name") == [ENTRY1, ENTRY2]
    assert env.fails(ValueError, r.value).startswith("the start in the answer of R1 is not one value: it holds name")
    r = ask(env, D1, f"{Q}/interface/name")
    assert env.fails(ValueError, r.value) == nm29(2, "", f"get-config of {Q}/interface/name")


def test_the_start_is_found_by_the_rule_of_an_answer(env: Env) -> None:
    """4-36: a step with a module takes that namespace only, a step without one takes any."""
    other = '<data><interfaces xmlns="urn:example:x"><interface><name>no</name></interface></interfaces></data>'
    r = ask(env, other)
    assert (r.rows("interface"), r.values("interface/name")) == ([], [])
    assert env.fails(LookupError, lambda: r.value("interface/name")).startswith(nm28(WHAT, "interface/name"))
    r = ask(env, ifs('<interface xmlns="urn:example:x"><name>yes</name></interface>'), f"{Q}/interface")
    assert r.values("name") == ["yes"]


def test_nx131_an_empty_request_path(env: Env) -> None:
    r = ask(env, D1, "")
    assert r.values("interfaces/interface/name") == r.values(f"{Q}/interface/name") == [ENTRY1, ENTRY2]
    assert env.fails(LookupError, lambda: r.value("interfaces/x")) == nm28(CFG, "interfaces/x", "interface")
    r = ask(env, D1, op="get")
    assert env.fails(LookupError, lambda: r.value("interface/ipv4/x")) == nm28(f"get of {Q}", "interface/ipv4/x", "address")


def test_nx132_the_device_ignores_the_key(env: Env, host: str) -> None:
    r = ask(env, D1, f"{Q}/interface[name=ge-0/0/1]", host=host)
    assert r.value("enabled") == "false" and r.values("name") == [ENTRY2] and len(r.rows()) == 1
    assert r.values("ipv4/address/ip") == []
    assert ENTRY1 in r.text


@pytest.mark.parametrize("tail", ["", "/prefix-length"])
def test_nx133_the_key_in_another_form(env: Env, host: str, tail: str) -> None:
    path = f"{Q}/interface[name=ge-0/0/1]/ietf-ip:ipv6/address[ip=2001:db8::1]{tail}"
    r = ask(env, D1.replace("2001:db8::1", "2001:DB8::1"), path, host=host)
    for f in (r.rows, r.value, r.values):
        for p in ("", "x"):
            assert env.fails(ValueError, lambda: f(p)) == nm33("address", "ip", "2001:db8::1", f"get-config of {path}")


def test_nx134_white_space_round_a_leaf(env: Env) -> None:
    body = "<interface>\n <name>\n  ge-0/0/0 \t</name>\n <descr>  a  b\n</descr>\n <none>\n </none>\n</interface>"
    r = ask(env, ifs(body), f'{Q}/interface[name=" ge-0/0/0 "]')
    assert cells(r.rows()) == [[("name", ENTRY1), ("descr", "a  b"), ("none", "")]]
    assert r.value("name") == ENTRY1 and r.values("descr") == ["a  b"] and r.value("none") == ""
    r = ask(env, ifs(body))
    assert r.value("interface[name=ge-0/0/0]/descr") == r.value('interface[name=" ge-0/0/0 "]/descr') == "a  b"


def test_nx135_a_leaf_with_no_text(env: Env) -> None:
    r = ask(env, ifs("<interface><name>a</name><description/><x></x></interface>"))
    assert r.value("interface/description") == "" and r.values("interface/x") == [""]
    assert cells(r.rows("interface")) == [[("name", "a"), ("description", ""), ("x", "")]]
    assert env.fails(LookupError, lambda: r.value("interface/mtu")) == nm28(WHAT, "interface/mtu", "name, description, x")


def test_nx136_one_entry_and_two(env: Env) -> None:
    one, two = ask(env, ifs(ONE)).rows("interface"), ask(env, ifs(ONE + ONE)).rows("interface")
    assert type(one) is type(two) is list and cells(two) == cells(one) * 2


def test_nx141_after_the_close(env: Env, host: str) -> None:
    s = env.server(host, answers=[D1])
    with env.open(s) as nc:
        r = nc.get_config(Q)
    s.close()
    assert len(r.rows("interface")) == 2 and r.value("interface/ietf-ip:ipv4/address/ip") == "192.0.2.1"
    assert r.values("interface/enabled") == ["true", "false"]


def test_nx84_an_empty_data(env: Env) -> None:
    for path, what in (("", CFG), (Q, WHAT)):
        r = ask(env, "<data/>", path)
        assert (r.rows(), r.values(), r.rows("a"), r.values("a[b=c]/d")) == ([], [], [], [])
        assert env.fails(LookupError, r.value) == nm28(what, "")
        assert env.fails(LookupError, lambda: r.value("a/b")) == nm28(what, "a/b")


def test_the_path_of_an_answer_has_the_same_grammar(env: Env) -> None:
    r = ask(env, D1)
    # READING: the message of a bad answer path is NM23, as for a request
    for path, why in REFUSED:
        for f in (r.rows, r.value, r.values):
            assert env.fails(ValueError, lambda: f(path)) == nm23(path, why)
    assert r.value('/interface[ name = "ge-0/0/1" ]/enabled') == "false"
    assert len(env.rows) == 2


# === the values, on Junos (NX137, NX138, NX190) ===========================================================

def test_nx137_a_junos_answer(env: Env, host: str) -> None:
    r = ask(env, J1D, JP, platform="junos", host=host)
    assert cells(r.rows("interface")) == [[("name", ENTRY1), ("mtu", "1500")]]
    assert r.values("interface/name") == [ENTRY1] and r.value("interface/mtu") == "1500"
    assert ENTRY2 in r.text and "9000" in r.text
    r = ask(env, J1D, "", platform="junos", host=host)
    assert r.values("configuration/interfaces/interface/mtu") == ["1500"]


def test_nx137_the_same_text_on_iosxe(env: Env) -> None:
    r = ask(env, J1D, "")
    assert r.values("configuration/interfaces/interface/name") == [ENTRY1, ENTRY2]
    assert len(r.rows("configuration/interfaces/interface")) == 2


def test_nx138_what_is_switched_off(env: Env) -> None:
    body = ('<interface inactive="inactive"><name>a</name><unit><name>0</name></unit></interface>'
            '<interface junos:inactive="inactive"><name>b</name></interface>'  # by the local name of the attribute
            '<interface inactive="active"><name>c</name><mtu inactive="inactive">9</mtu></interface>'
            '<interface active="inactive"><name>d</name><inactive>inactive</inactive></interface>')
    r = ask(env, junos(body), JP, platform="junos")
    assert cells(r.rows("interface")) == [[("name", "c")], [("name", "d"), ("inactive", "inactive")]]
    assert r.values("interface/unit/name") == [] and r.values("interface/mtu") == []
    assert r.value("interface/inactive") == "inactive"
    r = ask(env, J1D.replace(b"<interfaces>", b'<interfaces inactive="inactive">'), JP, platform="junos")
    assert (r.rows(), r.rows("interface"), r.values("interface/name")) == ([], [], [])
    env.fails(LookupError, r.value)


@pytest.mark.parametrize("beside", [ACTIVE, ""], ids=["beside an active one", "alone"])
def test_nx190_the_key_of_a_switched_off_entry(env: Env, beside: str) -> None:
    s = env.server(answers=[junos(beside + OFF)] * 2)
    nc = env.open(s)
    r = nc.get_config(JP)
    path = "interface[name=ge-0/0/1]"
    assert (r.rows(path), r.values(path + "/mtu")) == ([], [])
    assert env.fails(LookupError, lambda: r.value(path + "/mtu")) == nm28(f"get-config of {JP}", path + "/mtu")
    asked = nc.get_config(f"{JP}/{path}")
    assert (asked.rows(), asked.values("mtu"), asked.rows("unit")) == ([], [], [])
    env.fails(LookupError, lambda: asked.value("mtu"))
    none = "interface[name=ge-9/9/9]"
    if beside:
        for f in (r.rows, r.value, r.values):
            assert env.fails(ValueError, lambda: f(none)) == nm33("interface", "name", "ge-9/9/9", f"get-config of {JP}")
    else:
        # READING: what is switched off is "as if it were not in the answer", so no interface is there at all
        assert r.rows(none) == []


def test_nx190_the_names_there(env: Env) -> None:
    r = ask(env, junos('<interface><name>a</name><mtu inactive="inactive">9</mtu><off inactive="inactive"><x/></off><vlan>1'
                       "</vlan></interface>"), JP, platform="junos")
    what = f"get-config of {JP}"
    assert env.fails(LookupError, lambda: r.value("interface/zzz")) == nm28(what, "interface/zzz", "name, vlan")
    assert env.fails(LookupError, lambda: r.value("interface/mtu")) == nm28(what, "interface/mtu", "name, vlan")
    assert env.fails(ValueError, lambda: r.value("interface")) == nm30("interface", "name, vlan")


# === the values: rows and keys (NX186 to NX189, NX191) ====================================================

def test_nx186_an_empty_family(env: Env) -> None:
    def unit(n: int, inet: str) -> str:
        return f"<interface><unit><name>{n}</name><family>{inet}</family></unit></interface>"

    r = ask(env, junos(unit(0, "<inet><mtu>1500</mtu></inet>") + unit(1, "<inet/>") + unit(2, "<inet><mtu>9000</mtu></inet>")),
            JP, platform="junos")
    assert cells(r.rows("interface/unit/family/inet")) == [[("mtu", "1500")], [], [("mtu", "9000")]]


def test_nx187_a_row_with_only_places(env: Env) -> None:
    r = ask(env, ifs("<interface><a><b>1</b></a></interface><interface><name>x</name></interface>"))
    assert cells(r.rows("interface")) == [[], [("name", "x")]]
    env.fails(ValueError, lambda: r.value("interface"))
    r = ask(env, ifs("<interface><a/></interface><interface/>"))
    assert cells(r.rows("interface")) == [[("a", "")], []]
    r = ask(env, ifs("<interface/><interface/>"))
    assert cells(r.rows("interface")) == [[], []]  # empty elements only: no place, so no NM43
    r = ask(env, ifs("<interface/><interface><a><b/></a></interface>"))
    assert env.fails(ValueError, lambda: r.rows("interface")) == nm43("interface", "a")


def test_nx188_the_keys_of_an_answer_path(env: Env) -> None:
    r = ask(env, D1)
    for tail in ("", "/prefix-length"):
        for f in (r.rows, r.value, r.values):
            assert env.fails(ValueError, lambda: f(f"interface/ipv6/address[ip=2001:DB8::1]{tail}")) == nm33(
                "address", "ip", "2001:DB8::1")
    missing = "interface/ipv6/neighbor[ip=2001:db8::2]"
    assert (r.rows(missing), r.values(missing)) == ([], [])
    env.fails(LookupError, lambda: r.value(missing))


def test_nx189_which_key_is_named(env: Env) -> None:
    def entry(name: str, *units: int) -> str:
        return f"<interface><name>{name}</name>" + "".join(f"<unit><id>{u}</id><v>{name}{u}</v></unit>" for u in units) + "</interface>"

    r = ask(env, ifs(entry("a", 0) + entry("b", 1) + entry("c")
                     + "<route><p>1</p><h>x</h></route><route><p>2</p><h>y</h></route><route><p>2</p><p>3</p><h>z</h></route>"))
    assert r.value("interface[name=b]/unit[id=1]/v") == "b1"
    assert env.fails(ValueError, lambda: r.values("interface[name=a]/unit[id=1]/v")) == nm33("unit", "id", "1")
    assert r.values("interface[name=c]/unit[id=1]/v") == []  # no unit there at all
    assert env.fails(ValueError, lambda: r.values("interface[name=z]/unit[id=1]")) == nm33("interface", "name", "z")
    assert r.value("route[p=2][h=y]/h") == "y"
    assert r.value("route[p=3]/h") == "z"  # two children of that name: one that fits is enough
    for path, key, value in (("route[p=2][h=q]", "h", "q"), ("route[p=1][h=y]", "h", "y"), ("route[p=9][h=q]", "p", "9"),
                             ("route[none=1]", "none", "1")):
        for f in (r.rows, r.value, r.values):
            assert env.fails(ValueError, lambda: f(path)) == nm33("route", key, value)


def test_nx191_what_is_in_text_only(env: Env) -> None:
    r = ask(env, ifs('<interface state="SENTINEL">loose<name>on<!-- c -->e<?p q?>!</name>tail<type xmlns:ianaift="urn:t">'
                     "ianaift:ethernetCsmacd</type></interface>"))
    assert cells(r.rows("interface")) == [[("name", "one!"), ("type", "ianaift:ethernetCsmacd")]]
    assert r.value("interface/name") == "one!" and r.value("interface/type") == "ianaift:ethernetCsmacd"
    assert all(w in r.text for w in ("SENTINEL", "loose", "tail", "<!-- c -->"))


# === names of the device in the sentences (4-68, NX185) ===================================================

def test_nx185_long_names_are_cut(env: Env) -> None:
    cut = "{}..."
    m, a, b = "m" * 5000, "urn:" + "a" * 4996, "urn:" + "b" * 4996
    nc = env.open(env.server(caps=caps_of(f"{a}?module=m", f"{b}?module=m")))
    assert refused(env, nc, "m:x") == (f"R1 gives the module 'm' two namespaces, {cut.format(a[:200])} and "
                                       f"{cut.format(b[:200])}, and Bogolang cannot tell which is right.")
    # READING: the module of NM26 is cut too, though it is a word of the script
    assert refused(env, nc, f"{m}:x", LookupError) == nm26(cut.format(m[:200]), "m")
    word = "".join(random.Random(1).choices("abcdefghijklmnopqrstuvwxyz", k=199))
    long = word + "0" * 41  # 240 signs, near to the 199 that the script writes
    nc = env.open(env.server(caps=caps_of(f"urn:l?module={long}")))
    assert refused(env, nc, f"{word}:x", LookupError) == (f"R1 does not name the module '{word}' in its hello. Near names: "
                                                          f"{cut.format(long[:200])}.")
    e = "e" * 5000
    r = ask(env, ifs(f"<{e}>1</{e}><b>2</b>"))
    names = cut.format(e[:200]) + ", b"
    assert env.fails(LookupError, lambda: r.value("zzz")) == nm28(WHAT, "zzz", names)
    assert env.fails(ValueError, r.value) == nm30("", names)


def test_the_password_as_a_name_of_the_device(env: Env) -> None:
    pw = env.passwords["default"]
    nc = env.open(env.server(caps=[*H1, f"urn:p?module={pw}"], answers=[ifs(f"<{pw}>1</{pw}><b><c/></b>")]), "iosxe")
    r = nc.get_config(Q)
    assert env.fails(LookupError, lambda: r.value("zzz")) == nm28(WHAT, "zzz", "***, b")
    assert env.fails(ValueError, r.value) == nm30("", "***, b")
    assert refused(env, nc, f"{pw[:-1]}:x", LookupError).endswith(" Near names: ***.")


# === replay, save, record (NX142 to NX149) ================================================================

NAMES = {
    ("get_config", ""): "get_config_all_da39a3ee.xml",
    ("get_config", Q): "get_config_ietf_interfaces_interfaces_41489723.xml",
    ("get_config", JP): "get_config_configuration_interfaces_52464dac.xml",
    ("get", f"{Q}-state/interface[name=ge-0/0/0]"):
        "get_ietf_interfaces_interfaces_state_interface_name_ge_0_0_0_55bb6822.xml",
}


def test_nx142_nx143_save_then_replay(env: Env, folder: Path, host: str) -> None:
    state = (f'<data><interfaces-state xmlns="{IFN}"><interface><name>ge-0/0/0</name><s>\xe9</s></interface>'
             "</interfaces-state></data>")
    s = env.server(host, answers=["<data/>", D1.replace("><", ">\r\n<"), J1D, state])
    nc = env.open(s)
    live = [getattr(nc, op)(path) for op, path in NAMES]
    assert files(folder) == sorted([*NAMES.values(), "hello.txt"])  # the sixth, the library, is in NX115
    for r, name in zip(live, NAMES.values()):
        assert (folder / "R1" / "netconf" / name).read_bytes() == r.text.encode()
    rows = env.rows
    env.mp.setattr(device, "_RECORD", [])
    nr = replaying(env, folder)
    again = [getattr(nr, op)(path) for op, path in NAMES]
    assert [r.text for r in again] == [r.text for r in live] and [repr(r) for r in again] == [repr(r) for r in live]
    assert env.rows == rows

    def told(r: Any) -> list[object]:
        got: list[object] = []
        for path in ("", "interface", "interface/name", "s", "interface/ietf-ip:ipv4/address", "interface[name=x]", "nomod:x"):
            for f in (r.rows, r.value, r.values):
                try:
                    v = f(path)
                    got.append(cells(v) if f == r.rows else v)
                except (ValueError, LookupError) as e:
                    got.append(str(e))
        return got
    assert [told(r) for r in again] == [told(r) for r in live]
    assert told(live[3])[10:12] == ["\xe9", ["\xe9"]]  # .value("s") and .values("s")


def missing(env: Env, folder: Path, path: str, op: str = "get") -> str:
    """The name of the file that a replay looks for."""
    nc = N.netconf(env.device())
    text = env.fails(RuntimeError, lambda: getattr(nc, op)(path))
    m = re.fullmatch(rf"Replay mode has no saved answer for {op.replace('_', '-')} of {re.escape(path.removeprefix('/'))} on R1. "
                     r"The file needed is (.*)\.", text)
    assert m and Path(m[1]).parent == folder / "R1" / "netconf", text
    return Path(m[1]).name


def test_nx148_the_names_of_the_files(env: Env, tmp_path: Path) -> None:
    saved(tmp_path)
    env.mp.setenv("BOGO_REPLAY", str(tmp_path))
    for (op, path), name in NAMES.items():
        if path:
            assert missing(env, tmp_path, path, op) == missing(env, tmp_path, "/" + path, op) == name

    def mark(path: str) -> str:
        return hashlib.sha1(path.encode()).hexdigest()[:8]

    same = [f"{Q}/a-b", f"{Q}/a_b", f"{Q}/a.b", f"{Q}/A-b", f"{Q}/a[b=\xe9]", f"{Q}/a[b=\xe8]", f'{Q}/a[b="\xe9"]']
    got = [missing(env, tmp_path, p) for p in same]
    assert got == [f"get_ietf_interfaces_interfaces_a_b_{mark(p)}.xml" for p in same] and len(set(got)) == len(same)
    long = "configuration/" + "x" * 186
    assert missing(env, tmp_path, long) == f"get_configuration_{'x' * 66}_{mark(long)}.xml"
    # 79 signs then "/b": the cut comes after the ends are cleaned, as in web._slug, so the 80th sign is "_"
    edge = "configuration/" + "x" * 65 + "/b"
    assert missing(env, tmp_path, edge) == f"get_configuration_{'x' * 65}__{mark(edge)}.xml"


def test_nx144_nx146_a_file_of_a_path(env: Env, folder: Path) -> None:
    s = env.server(answers=[err("bad element", "unknown-element", "application", "/x"), "<data><a></data>"])
    nc = env.open(s)
    live = env.fails(RuntimeError, lambda: nc.get_config(Q))
    assert live == f"R1 refused {WHAT}: unknown-element (application), bad element, at /x."
    assert env.rows[1] == ("R1", f"netconf get-config running {Q}", False, live)
    text = env.fails(RuntimeError, lambda: nc.get(Q))
    assert text == f"R1: the answer to get of {Q} cannot be used: it is not XML that can be read. The session is closed."
    kept = NAMES["get_config", Q]
    assert files(folder) == [kept, "hello.txt"]
    nr = replaying(env, folder)
    assert env.fails(RuntimeError, lambda: nr.get_config(Q)) == live
    f = folder / "R1" / "netconf" / kept
    f.write_bytes(b"<!DOCTYPE a><rpc-reply><data/></rpc-reply>")
    nr = N.netconf(env.device())
    assert env.fails(RuntimeError, lambda: nr.get_config(Q)) == (
        f"The saved answer {f} cannot be used: it holds a DOCTYPE, which NETCONF never uses. Save it again with "
        "--save-replay.")


def test_nx149_the_rows(env: Env, folder: Path, host: str) -> None:
    def run(nc: Any) -> None:
        nc.get_config()
        nc.get_config(Q)
        nc.get(f"/{Q}/interface[name=ge-0/0/0]")
        env.fails(RuntimeError, lambda: nc.get(Q))
        for bad in ("a//b", "plain", "configuration/x:y", "nomod:x"):
            env.fails(Exception, lambda: nc.get(bad))  # refused for what the script wrote: no row
        nc.close()

    run(env.open(env.server(host, answers=["<data/>", D1, D1, err("m", "t")])))
    live = env.rows
    assert live == [("R1", "netconf", True, ""), ("R1", "netconf get-config running", True, ""),
                    ("R1", f"netconf get-config running {Q}", True, ""),
                    ("R1", f"netconf get {Q}/interface[name=ge-0/0/0]", True, ""),
                    ("R1", f"netconf get {Q}", False, f"R1 refused get of {Q}: t, m.")]
    env.mp.setattr(device, "_RECORD", [])
    run(replaying(env, folder))
    assert env.rows == live


def test_nx106_nx145_the_same_refusals_in_a_replay(env: Env, tmp_path: Path) -> None:
    saved(tmp_path)
    env.mp.setenv("BOGO_REPLAY", str(tmp_path))
    nc = N.netconf(env.device())
    assert refused(env, nc, "a//b") == nm23("a//b", EMPTY) and refused(env, nc, "plain") == nm24("plain", True)
    assert refused(env, nc, "zzz:x", LookupError) == nm26("zzz", "ietf-interfaces", "ietf-ip")
    assert refused(env, nc, None, TypeError) == "A NETCONF path is a text, not NoneType."
    assert len(env.rows) == 1 and env.events == []


# === the order of the checks (NX199) ======================================================================

def test_nx199_on_a_closed_session(env: Env, host: str) -> None:
    s = env.server(host, caps=[*H1, OFFER, "urn:1?module=two", "urn:2?module=two"])
    nc = env.open(s)
    nc.close()
    n = len(env.rows)
    assert refused(env, nc, 5, TypeError) == "A NETCONF path is a text, not int."
    assert refused(env, nc, "a//b") == nm23("a//b", EMPTY) and refused(env, nc, "plain") == nm24("plain", True)
    assert "no step takes a module" in refused(env, nc, "configuration/a:b")
    for path in ("nomod:x", "two:x", Q):
        assert refused(env, nc, path, RuntimeError) == "The NETCONF session to R1 is closed. Open a new one with netconf(d)."
    assert len(env.rows) == n and s.ops == ["close-session"]


def test_nx199_on_a_session_that_the_device_closed(env: Env, host: str) -> None:
    s = env.server(host, caps=[*H1, OFFER])
    nc = env.open(s)
    s.conns[0].hang()
    assert s.gone()
    time.sleep(0.5)  # the client sees the end a moment after the server
    assert refused(env, nc, "a//b") == nm23("a//b", EMPTY)
    text = env.fails(ConnectionError, lambda: nc.get_config("nomod:x"))
    assert text == "R1 closed the NETCONF session. get-config of nomod:x was not sent. Open a new one with netconf(d)."
    assert env.rows[1:] == [("R1", "netconf get-config running nomod:x", False, text)] and s.requests == []
    env.closed(nc)
