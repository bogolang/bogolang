"""mail_draft() and the two cures of mail() (DESIGN.md 91.24). No socket is opened, no mail is sent, and
nothing here talks to a mail program: the bytes are looked at, or read back with Python."""
from __future__ import annotations

import ctypes
import email
import email.policy
import io
import json
import mimetypes
import os
import re
import subprocess
import sys
import types
from concurrent.futures import ThreadPoolExecutor
from email.generator import BytesGenerator
from email.message import EmailMessage
from pathlib import Path

import pytest

from bogolang import device, mail as mail_mod, prelude
from bogolang.mail import mail, mail_draft

from conftest import build_and_run, in_main, make_build, show

WINDOWS = sys.platform == "win32"
NOTHING = " Nothing was written."
OCTET = "application/octet-stream"
OFFICE = {"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
          "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation"}
BAD_TYPES = ["message/rfc822", "message/partial", "Message/RFC822", "multipart/related", "MULTIPART/mixed", "weird", "a/b/c",
             "application/", "/x", "text/x y", "text/html; charset=x", " message/rfc822", "text/plain\n",
             "=?utf-8?q?a=00?=/x", "text/=?utf-8?q?a=00?=", "a\0/b", "\xe9/x", "application/" + "y" * 973]


@pytest.fixture(autouse=True)
def here(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in ("BOGO_DRY", "BOGO_REPLAY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-12-27T03:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setitem(sys.modules, "keyring", None)  # a draft reads no setting
    monkeypatch.setattr(mail_mod, "_send", lambda *a: pytest.fail("a draft was sent"))
    monkeypatch.chdir(tmp_path)


def _types(monkeypatch: pytest.MonkeyPatch, kind: str | None) -> None:
    monkeypatch.setattr(mimetypes, "guess_type", lambda *a, **k: (kind, None))


def _sent(monkeypatch: pytest.MonkeyPatch, *a: object, **k: object) -> bytes:
    """The bytes of a mail of mail(), made as smtplib makes them."""
    out: list[EmailMessage] = []
    keyring, errors = types.ModuleType("keyring"), types.ModuleType("keyring.errors")
    settings = {"server": "smtp.example.com", "port": "25", "security": "none", "sender": "noc@example.com"}
    setattr(keyring, "get_password", lambda *_: json.dumps(settings))
    setattr(errors, "KeyringError", OSError)
    monkeypatch.setitem(sys.modules, "keyring", keyring)
    monkeypatch.setitem(sys.modules, "keyring.errors", errors)
    monkeypatch.setattr(mail_mod, "_send", lambda s, m: out.append(m))
    mail(*a, **k)  # type: ignore[arg-type]
    f = io.BytesIO()
    BytesGenerator(f, policy=out[0].policy).flatten(out[0], linesep="\r\n")
    return f.getvalue()


def _draft(to: str = "noc@example.com", subject: str = "S", body: str = "B", attach: list[str] | None = None) -> bytes:
    mail_draft(to, subject, body, "d.eml", attach)
    return Path("d.eml").read_bytes()


def _read(data: bytes) -> EmailMessage:
    m = email.message_from_bytes(data, policy=email.policy.default)
    assert isinstance(m, EmailMessage)
    assert not m.defects and not [d for p in m.walk() for d in p.defects]
    return m


def _parts(data: bytes) -> list[tuple[str | None, str, object]]:
    return [(p.get_filename(), p.get_content_type(), p.get_payload(decode=True)) for p in _read(data).iter_attachments()]


def _whole(data: bytes, limit: int = 76) -> None:
    """The rules of the bytes: ASCII, CRLF, the length of the lines, and =? in Subject only."""
    assert data.isascii() and b"\0" not in data
    assert not re.search(rb"\r(?!\n)|(?<!\r)\n", data)
    field = b""
    for line in data.split(b"\r\n"):
        field = line if line[:1] not in (b" ", b"\t") else field
        name = field.split(b":")[0]
        assert len(line) <= (limit + 1 if name == b"To" else 998 if name == b"Content-Type" else limit), line
        assert b"=?" not in line or name == b"Subject", line


# --- the bytes -------------------------------------------------------------------------------

def test_the_whole_file() -> None:
    assert _draft(subject="Débit", body="Débit").decode() == (
        "X-Unsent: 1\r\nTo: noc@example.com\r\nSubject: =?utf-8?q?D=C3=A9bit?=\r\n"
        'Content-Type: text/plain; charset="utf-8"\r\nContent-Transfer-Encoding: quoted-printable\r\n'
        "MIME-Version: 1.0\r\n\r\nD=C3=A9bit\r\n")


def test_the_whole_file_with_an_attachment() -> None:
    Path("relevé").write_bytes(b"a,b\r\n1,2\r\n")
    data = _draft(subject="Débit", body="Débit", attach=["relevé"])
    found = re.search(rb'\r\n boundary="([^"]+)"', data)
    assert found
    assert data.replace(found[1], b"B").decode() == (
        "X-Unsent: 1\r\nTo: noc@example.com\r\nSubject: =?utf-8?q?D=C3=A9bit?=\r\nMIME-Version: 1.0\r\n"
        'Content-Type: multipart/mixed;\r\n boundary="B"\r\n\r\n--B\r\nContent-Type: text/plain; charset="utf-8"\r\n'
        "Content-Transfer-Encoding: quoted-printable\r\n\r\nD=C3=A9bit\r\n\r\n--B\r\n"
        "Content-Type: application/octet-stream\r\nContent-Transfer-Encoding: base64\r\n"
        "Content-Disposition: attachment; filename*=utf-8''relev%C3%A9\r\nMIME-Version: 1.0\r\n\r\n"
        "YSxiDQoxLDINCg==\r\n\r\n--B--\r\n")


@pytest.mark.parametrize("subject", ["", "Loss", "é" * 400, "x" * 1200, "回線の状態", "ok \U0001f600", 'a "b"  c', "?= a = ?b",
                                     " ".join(["été", "link"] * 100)])
def test_the_subject_comes_back(subject: str) -> None:
    data = _draft(subject=subject)
    _whole(data)
    assert _read(data)["Subject"] == subject


@pytest.mark.parametrize("body", ["", "\n", "no end", "a\r\nb\nc\rd", "end  \n\t\n", "From me\n.\n..\n", "=3D =\n", "x" * 76,
                                  "x" * 77, "x" * 3000, "é" * 3000, "é\n" + "x" * 2000, "a\u2028b", "a\fb\x1bc", "\ufeffa"])
def test_the_text_comes_back(body: str) -> None:
    data = _draft(body=body)
    _whole(data)
    part = _read(data).get_body()
    assert part is not None and "8bit" not in str(part["Content-Transfer-Encoding"])
    want = re.sub("\r\n|\r|\n", "\n", body)
    assert part.get_content().replace("\r\n", "\n") == (want if want.endswith("\n") else want + "\n")


def test_an_encoded_word_in_the_text_stays() -> None:
    part = _read(_draft(body="=?utf-8?q?a=00b?=")).get_body()
    assert part is not None and part.get_content().strip() == "=?utf-8?q?a=00b?="


def test_the_addresses_come_back_in_order() -> None:
    many = [f"user{i}@example.com" for i in range(300)] + ["user0@example.com"]
    data = _draft(to=" , " + " ,".join(many) + ", \n")
    _whole(data)
    assert [a.addr_spec for a in _read(data)["To"].addresses] == many


def test_attachments(monkeypatch: pytest.MonkeyPatch) -> None:
    (Path("z")).mkdir()
    names = ["z/same.x1", "relevé b;c.x2", "same.x1", "é" * 60 + ".x3", "empty", "z/same.x1"]
    datas = [bytes(range(256)) * 5, b"a\rb\nc\r\nd", b"2", b"3", b"", bytes(range(256)) * 5]
    for n, d in zip(names, datas):
        Path(n).write_bytes(d)
    monkeypatch.setattr(mimetypes, "guess_type", lambda n, *a: ("text/plain" if n.endswith("x2") else None, None))
    data = _draft(attach=names)
    _whole(data)
    assert _parts(data) == [(Path(n).name, "text/plain" if n.endswith("x2") else OCTET, d) for n, d in zip(names, datas)]
    assert _draft(attach=[]) == _draft()


# --- the type of an attachment, in both functions ---------------------------------------------

def _both(monkeypatch: pytest.MonkeyPatch, name: str) -> list[bytes]:
    out = [_draft(attach=[name]), _sent(monkeypatch, "a@example.com", "S", "B", attach=[name])]
    _whole(out[0])
    _whole(out[1], 78)
    return out


@pytest.mark.parametrize("kind", BAD_TYPES)
def test_a_type_no_mail_can_carry(monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    Path("f.bin").write_bytes(b"\0\n1" * 99)
    _types(monkeypatch, kind)
    for data in _both(monkeypatch, "f.bin"):
        assert b"\r\nContent-Type: application/octet-stream\r\n" in data
        assert _parts(data) == [("f.bin", OCTET, b"\0\n1" * 99)]


@pytest.mark.parametrize("kind", [*OFFICE.values(), "text/x-made-up", "application/x-message", "a%b'c*d/e`{|}~", "text/csv",
                                  *("application/" + "y" * (n - 12) for n in (62, 63, 64, 65, 127, 255, 984))])
def test_a_type_is_written_whole(monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    Path("f.eml").write_bytes(b"1")
    _types(monkeypatch, kind)
    for data in _both(monkeypatch, "f.eml"):  # the bytes: read back, a broken type looks whole
        assert f"\r\nContent-Type: {kind}\r\n".encode() in data


def test_every_type_of_this_computer(monkeypatch: pytest.MonkeyPatch) -> None:
    mimetypes.init()
    Path("f").write_bytes(b"1")
    for kind in {*mimetypes.types_map.values(), *mimetypes.common_types.values(), *OFFICE.values()}:
        with monkeypatch.context() as m:
            _types(m, kind)
            want = OCTET if kind.split("/")[0] in ("message", "multipart") else kind
            for data in _both(m, "f"):
                assert f"\r\nContent-Type: {want}\r\n".encode() in data


def test_a_draft_attached_to_a_draft_and_to_a_mail(monkeypatch: pytest.MonkeyPatch) -> None:
    mail_draft("a@example.com", "Inner é", "é", "inner.EML")
    inner = Path("inner.EML").read_bytes()
    for data in _both(monkeypatch, "inner.EML"):
        assert _parts(data) == [("inner.EML", OCTET, inner)]


def test_a_mail_with_no_such_attachment_is_the_one_of_0_3_0(monkeypatch: pytest.MonkeyPatch) -> None:
    """The policy of Python and the class of 7-32 give the same bytes; the order of the headers is the old one."""
    Path("relevé.pdf").write_bytes(b"%PDF" * 99)
    monkeypatch.setattr(mail_mod, "make_msgid", lambda: "<1@example.com>")
    monkeypatch.setattr("email.generator._make_boundary", lambda text=None: "B", raising=False)
    monkeypatch.setattr(BytesGenerator, "_make_boundary", classmethod(lambda cls, text=None: "B"))
    args = ("a@example.com, b@example.com", "Été " * 40, "Débit\n" + "x" * 90)
    new = _sent(monkeypatch, *args, attach=["relevé.pdf"])
    monkeypatch.setattr(mail_mod, "_Policy", email.policy.EmailPolicy)
    assert new == _sent(monkeypatch, *args, attach=["relevé.pdf"])
    assert re.findall(rb"(?m)^([\w-]+):", new.split(b"\r\n\r\n")[0]) == [
        b"From", b"To", b"Subject", b"Date", b"Message-ID", b"MIME-Version", b"Content-Type"]


def test_mail_takes_what_it_took(monkeypatch: pytest.MonkeyPatch) -> None:
    for to, subject in (("a@[192.0.2.1]", "S"), ("a@example.com", "=?utf-8?q?abc?="), ("a.@example.com", "a\tb")):
        assert _sent(monkeypatch, to, subject, "B")


# --- the refusals ----------------------------------------------------------------------------

FORM = " cannot be written in a draft. Write it as name@example.com, in ASCII characters, with a domain name and not an IP address."
WORD = " holds =?, the start of an encoded word, which a mail program would change. Write the text itself."
CTRL = "the subject holds a line end or a control character. Write it on one line."
IPV4 = "a@" + "192.0.2.1"
LONG = "a@" + "b" * 241 + ".example.com"
EWORD = "=?utf-8?q?x=40sub.example.com=2Cb?=@example.com"


def _refused(sentence: str, kind: type[Exception] = ValueError, *, to: str = "a@example.com", subject: str = "S", body: str = "B",
             path: str = "d.eml", attach: list[str] | None = None) -> None:
    """The exact sentence and kind, with no file at the path, then with one that keeps its bytes."""
    before = sorted(p.name for p in Path().iterdir())
    for old in (False, True):
        if old:
            Path("d.eml").write_bytes(b"old")
        with pytest.raises(kind) as e:
            mail_draft(to, subject, body, path, attach)
        assert type(e.value) is kind and str(e.value) == "mail_draft: " + sentence + NOTHING
        if not old:
            assert sorted(p.name for p in Path().iterdir()) == before
    assert Path("d.eml").read_bytes() == b"old"
    assert device.record() == []


@pytest.mark.parametrize("path", ["x.txt", "x", "", ".eml", "..eml", "x.eml.txt", "Two hosts\nchecked."])
def test_the_ending(path: str) -> None:
    _refused("the path of the draft must end in .eml, such as loss.eml.", path=path, to="", subject="\n")
    mail_draft("a@example.com", "S", "B", "x.EML")
    assert Path("x.EML").exists()


@pytest.mark.parametrize("to", ["", " , "])
def test_no_address(to: str) -> None:
    _refused("'to' holds no address.", to=to, subject="\n")


@pytest.mark.parametrize("to", [
    "someone", "a@example", "a..b@example.com", ".a@example.com", "a.@example.com", "a@example..com", "a@example.com.",
    "Nom <a@example.com>", "jos\xe9@example.com", 'a"b@example.com', "a:b@example.com", "a(b)@example.com", "a\\b@example.com",
    "a\0@example.com", "a\ud800@example.com", "a@[192.0.2.1]", IPV4, "a@[IPv6:2001:db8::1]", "a@[2001:db8::1]", LONG,
    "a@example.com\nBcc: b@example.net", "a@example.com\r\nBcc: b@example.net", "a b@example.com", "a@example.com@example.com"])
def test_an_address_that_is_refused(to: str) -> None:
    _refused(f"{to!r}{FORM}", to="ok@example.com, " + to, subject="\n")


@pytest.mark.parametrize("to", ["a'b+c@example.sub.example.com", "a_b-c@example.ex-ample.example.com", "a?=b@example.com",
                                "a@example.xn--exmple-cua.example.com", LONG[:2] + LONG[3:], "a@example.com\n", "\xa0a@example.com"])
def test_an_address_that_is_taken(to: str) -> None:
    assert [a.addr_spec for a in _read(_draft(to=to))["To"].addresses] == [to.strip()]


@pytest.mark.parametrize("to", [EWORD, "=?utf-8?q?abc?=@example.com", "a=?b@example.com", "=?us-ascii?q?a=00?=@example.com"])
def test_an_encoded_word_in_an_address(to: str) -> None:
    _refused(f"the address {to!r}{WORD}", to=to)


@pytest.mark.parametrize("sign", ["\n", "\r", "\r\n", "\t", "\0", "\x01", "\x1b", "\x7f", "\x85", "\x9f", "\u2028", "\u2029"])
def test_a_control_character_in_the_subject(sign: str) -> None:
    _refused(CTRL, subject=f"x{sign}Bcc: b@example.net =? \ud800")


@pytest.mark.parametrize("subject", ["=?utf-8?q?a=00b?=", "=?utf-8?b?AA==?=", "cost =? 5"])
def test_an_encoded_word_in_the_subject(subject: str) -> None:
    _refused("the subject" + WORD, subject=subject, body="\0")


def test_what_a_mail_cannot_hold() -> None:
    _refused("the body holds a zero byte.", body="a\0\ud800")
    _refused("the subject holds a character that UTF-8 cannot write.", subject="=?\ud800", body="\0")
    _refused("the body holds a character that UTF-8 cannot write.", body="\udfff", attach=["none"])


@pytest.mark.parametrize("name", ["none.csv", "", "folder", "x\ny.csv", "x\x1b.csv", "a\0b"])
def test_an_attachment_that_is_not_there(name: str) -> None:
    Path("folder").mkdir()
    Path("ok").write_text("1")
    _refused(f"the attachment {name!r} does not exist or is not a file.", FileNotFoundError, attach=["ok", name, "none2"])


@pytest.mark.skipif(WINDOWS, reason="Windows has no such file name")
@pytest.mark.parametrize("name, end", [
    ("a\nb.csv", " holds a line end or a control character."), ("a\tb", " holds a line end or a control character."),
    ("=?utf-8?q?a=00?=.csv", WORD), ("a\udcffb", " holds a character that UTF-8 cannot write.")])
def test_a_name_no_mail_can_hold(name: str, end: str) -> None:
    Path(name).write_text("1")
    _refused(f"the name of the attachment {name!r}{end}", attach=[name])


def test_the_draft_is_not_its_own_attachment() -> None:
    with pytest.raises(FileNotFoundError):
        mail_draft("a@example.com", "S", "B", "d.eml", ["d.eml"])
    Path("d.eml").write_bytes(b"old")
    os.link("d.eml", "other.txt")
    for given in ["d.eml", "./d.eml", str(Path("d.eml").resolve()), "other.txt", *(["D.EML"] if WINDOWS else [])]:
        _refused_same(given)
    os.chmod("d.eml", 0o444)
    _refused_same("d.eml")
    os.chmod("d.eml", 0o644)


def _refused_same(given: str) -> None:
    with pytest.raises(ValueError) as e:
        mail_draft("a@example.com", "S", "B", "d.eml", [given])
    assert str(e.value) == f"mail_draft: the draft and the attachment {given!r} are the same file. Give the draft another name." + NOTHING
    assert Path("d.eml").read_bytes() == b"old"


# --- the write -------------------------------------------------------------------------------

def _cannot(path: str) -> OSError:
    with pytest.raises(OSError) as e:
        mail_draft("a@example.com", "S", "B", path)
    assert type(e.value) is OSError
    return e.value


def test_a_path_that_cannot_be_opened() -> None:
    Path("folder.eml").mkdir()
    Path("ro.eml").write_bytes(b"old")
    os.chmod("ro.eml", 0o444)
    paths = ["none/d.eml", "folder.eml", "x.eml/"]
    if WINDOWS or os.geteuid() != 0:
        paths.append("ro.eml")
    for path in paths:
        text = str(_cannot(path))
        assert text.startswith(f"mail_draft: the draft {path!r} could not be written: ") and text.endswith("." + NOTHING)
    assert Path("ro.eml").read_bytes() == b"old"
    assert sorted(p.name for p in Path().iterdir()) == ["folder.eml", "ro.eml"]
    os.chmod("ro.eml", 0o644)
    with pytest.raises(ValueError, match="null"):
        mail_draft("a@example.com", "S", "B", "a\0.eml")


def test_all_is_ready_before_the_path_is_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    Path("d.eml").write_bytes(b"old")
    Path("a.txt").write_bytes(b"1")

    def fail(*a: object, **k: object) -> bytes:
        raise PermissionError("made up")

    for what, name in ((EmailMessage, "as_bytes"), (Path, "read_bytes")):
        with monkeypatch.context() as m:
            m.setattr(what, name, fail)
            with pytest.raises(PermissionError, match="made up"):
                mail_draft("a@example.com", "S", "B", "d.eml", ["a.txt"])
        assert Path("d.eml").read_bytes() == b"old"


def test_a_write_that_fails_part_way(monkeypatch: pytest.MonkeyPatch) -> None:
    class Full(io.BytesIO):
        def write(self, data: object) -> int:
            raise OSError(28, "No space left on device")

    monkeypatch.setattr(mail_mod, "open", lambda *a: Full(), raising=False)
    assert str(_cannot("d.eml")) == ("mail_draft: the draft 'd.eml' could not be written to its end: No space left on device. "
                                     "The file there is not complete. Do not use it.")


if sys.platform == "win32":
    def test_a_draft_held_by_another_program() -> None:
        import msvcrt
        Path("d.eml").write_bytes(b"old" * 99)
        kernel = ctypes.WinDLL("kernel32")
        kernel.CreateFileW.restype = ctypes.c_void_p
        for share, taken in ((1, False), (3, True)):  # shared for reading only, then for writing too
            handle = ctypes.c_void_p(kernel.CreateFileW("d.eml", 0x80000000, share, None, 3, 0, None))
            try:
                if taken:
                    mail_draft("a@example.com", "S", "B", "d.eml")
                else:
                    assert str(_cannot("d.eml")).endswith("Permission denied." + NOTHING)
            finally:
                kernel.CloseHandle(handle)
            assert (Path("d.eml").read_bytes() == b"old" * 99) is not taken
        with open("d.eml", "r+b") as f:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 10)
            assert "could not be written to its end: Permission denied. The file there is not complete" in str(_cannot("d.eml"))


def test_the_old_draft_is_replaced_whole(capfd: pytest.CaptureFixture[str]) -> None:
    Path("d.eml").write_bytes(b"old" * 9999)
    os.link("d.eml", "other")
    result: object = mail_draft("a@example.com", "S", "B", "d.eml")  # type: ignore[func-returns-value]
    assert result is None and Path("other").read_bytes() == Path("d.eml").read_bytes() == _draft("a@example.com")
    assert sorted(p.name for p in Path().iterdir()) == ["d.eml", "other"]
    assert device.record() == [] and capfd.readouterr() == ("", "")


def test_a_path_for_each_turn() -> None:
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda i: mail_draft("a@example.com", f"S{i}", "B" * i, f"{i}.eml"), range(80)))
    assert [_read(Path(f"{i}.eml").read_bytes())["Subject"] for i in range(80)] == [f"S{i}" for i in range(80)]


def test_nothing_is_contacted() -> None:
    """In a process of its own: an audit hook cannot be taken away."""
    program = """
import os, socket, sys
from bogolang.mail import mail_draft
open("a.txt", "w").write("1")
socket.gethostname = lambda: "madeuppcname"
mail_draft("a@example.com", "S", "B", "first.eml", ["a.txt"])
seen = []
sys.addaudithook(lambda event, args: seen.append((event, args)))
mail_draft("a@example.com", "S", "B", "d.eml", ["a.txt"])
seen = list(seen)
bad = [e for e, _ in seen if e.startswith(("socket.", "smtplib.", "subprocess.")) or e in ("os.system", "os.rename", "os.mkdir")]
assert not bad, bad
opened = [(os.path.basename(str(a[0])), a[1]) for e, a in seen if e == "open"]
assert opened[-1] == ("d.eml", "w") and [n for n, _ in opened].index("a.txt") < len(opened) - 1, opened
assert [n for n, m in opened if m and "w" in m] == ["d.eml"], opened
assert "keyring" not in sys.modules
data = open("d.eml", "rb").read().lower()
assert b"madeup" not in data and b"bogo" not in data and b"date:" not in data and b"message-id" not in data
"""
    env = {**os.environ, "USERNAME": "madeupuser", "USER": "madeupuser", "COMPUTERNAME": "madeuppcname"}
    done = subprocess.run([sys.executable, "-c", program], env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


# --- in a program ----------------------------------------------------------------------------

def test_a_program(tmp_path: Path) -> None:
    program = in_main('mail_draft("a@example.com", "Débit", "Ligne 1\\n2", "loss.eml")\nprint("done")\n')
    seen = set()
    for options in ([], ["--dry"], ["--replay", str(tmp_path)]):
        done = _bogo(tmp_path, program, *options, "--record-file", "rec.csv")
        assert (done.returncode, done.stdout, done.stderr) == (0, "done\n", ""), done.stderr
        seen.add((tmp_path / "loss.eml").read_bytes())
        (tmp_path / "loss.eml").unlink()
        assert len((tmp_path / "rec.csv").read_text().splitlines()) == 1
    assert len(seen) == 1


def _bogo(folder: Path, program: str, *options: str) -> subprocess.CompletedProcess[str]:
    (folder / "main.bogo").write_text(program, encoding="utf-8")
    return subprocess.run([sys.executable, "-m", "bogolang", "run", *options, "main.bogo"], cwd=folder,
                          capture_output=True, text=True, encoding="utf-8")


def test_the_check(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main(
        'mail_draft("a@example.com", "S", "B", "d.eml", attach="loss.csv")\n'
        'mail_draft("a@example.com", "S", "B")\n'
        'mail_draft(["a@example.com"], "S", "B", "d.eml")\n')})
    text = show(b)
    for words in ("mail_draft() wants a list[str] for attach, got a str", "mail_draft() needs a value for path",
                  "mail_draft() wants a str for argument 1, got a list[str]"):
        assert words in text, text


def test_a_name_of_the_program_wins(tmp_path: Path) -> None:
    done = build_and_run(tmp_path, {"main.bogo": in_main('print(mail_draft.x)\n', top="class mail_draft:\n    x: str = 'mine'\n")})
    assert done.stdout == "mine\n", done.stderr
    assert "mail_draft" in prelude.__all__
