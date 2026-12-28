"""Independent tests of `mail_draft` (step 7b of 0.4.0, DESIGN.md 91.24), written from the contract before the code existed.

This file: the bytes of the draft and the refusals. The other one, tests/test_mail_draft_run_independent.py, holds what the
function does not do, the ways to run it, and `mail` as before. A test is named after its cases (MX1 to MX93). Only what the
contract promises is used: the built-in name, the sentences MM1 to MM13, the file. No socket is opened, no mail is sent.
"""
from __future__ import annotations

import email
import email.policy
import errno
import mimetypes
import os
import re
import shutil
import smtplib
import sys
import tempfile
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Callable, Iterator

import pytest

from bogolang import device, mail as mail_mod, prelude

WINDOWS = sys.platform == "win32"
linux_only = pytest.mark.skipif(WINDOWS, reason="Windows allows no such file name")
windows_only = pytest.mark.skipif(not WINDOWS, reason="the way Windows shares and locks a file")
as_root = not WINDOWS and os.geteuid() == 0

TO = "noc@example.com"
OLD = b"the old bytes of the file\r\n" * 3
OCTET = "application/octet-stream"
CONTENT = bytes(range(256)) * 5
OFFICE = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}
WORD = r"[A-Za-z0-9!#$%&'*+\-.^_`{|}~]+"
TYPE = re.compile(f"{WORD}/{WORD}")


# ---------------------------------------------------------------- the surroundings


@pytest.fixture(autouse=True)
def alone(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """An empty current folder, no option of a run, an empty record, and nothing that could send."""
    monkeypatch.chdir(tmp_path)
    for name in ("BOGO_DRY", "BOGO_REPLAY", "BOGO_SAVE_REPLAY", "BOGO_RECORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(device, "_RECORD", [])

    def never(*a: object, **k: object) -> None:
        pytest.fail("something was about to be sent")

    monkeypatch.setattr(mail_mod, "_send", never)
    monkeypatch.setattr(smtplib, "SMTP", never)
    monkeypatch.setattr(smtplib, "SMTP_SSL", never)


@pytest.fixture
def set_type() -> Iterator[Callable[[str, str], None]]:
    """mimetypes.add_type for one test: the table of the PC comes back after it."""
    mimetypes.init()
    yield lambda kind, ending: mimetypes.add_type(kind, ending)
    mimetypes.init()


@pytest.fixture
def short() -> Iterator[Path]:
    """A folder with a short path, for long file names."""
    folder = Path(tempfile.mkdtemp(prefix="m"))
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


# ---------------------------------------------------------------- helpers


def the_function() -> Any:
    found = getattr(prelude, "mail_draft", None)
    if found is None:
        pytest.fail("the built-in name mail_draft does not exist yet")
    return found


def draft(to: str = TO, subject: str = "S", body: str = "B", path: str = "a.eml", attach: list[str] | None = None) -> bytes:
    """One good call. Every file is held to the rules of section 4 (MX10) and to the general case (MX92)."""
    assert the_function()(to, subject, body, path, attach=attach) is None
    data = Path(path).read_bytes()
    look_at_lines(data)
    if "=?" not in body:
        look_at_encoded_words(data)
    return data


def look_at_lines(data: bytes) -> None:
    """MX10: ASCII, CRLF only, the width of a line and its three exceptions."""
    assert max(data) < 128
    assert data.endswith(b"\r\n")
    rest = data.replace(b"\r\n", b"")
    assert b"\r" not in rest and b"\n" not in rest
    header = ""
    for line in data.decode("ascii").split("\r\n"):
        if not line.startswith((" ", "\t")):
            header = line.split(":")[0]
        assert len(line) <= 998
        if len(line) <= 76:
            continue
        if header == "To":  # 77 behind a comma; longer only for a long address
            assert len(line) == 77 and line.endswith(",") or max(len(a) for a in line.strip(" ,").split(", ")) > 75, line
        else:  # a type longer than 62 characters, whole on its line
            assert line.startswith("Content-Type: ") and TYPE.fullmatch(line[14:]), line


def look_at_encoded_words(data: bytes) -> None:
    """MX92: `=?` stands in the lines of Subject only, those of the head of the mail."""
    head, _, rest = data.partition(b"\r\n\r\n")
    owner = b""
    for line in head.split(b"\r\n"):
        if not line.startswith((b" ", b"\t")):
            owner = line.split(b":")[0]
        assert b"=?" not in line or owner == b"Subject", line
    assert b"=?" not in rest


def read(data: bytes) -> EmailMessage:
    """Read back as the contract says, with no defect in any part or header."""
    message = email.message_from_bytes(data, policy=email.policy.default)
    assert isinstance(message, EmailMessage)
    for part in message.walk():
        assert part.defects == []
        for name, value in part.items():
            assert tuple(value.defects) == (), (name, value)
    return message


def text_of(message: EmailMessage) -> str:
    part = message.get_body()
    assert part is not None
    return str(part.get_content())


def as_written(body: str) -> str:
    """Section 4, point 4: each line end becomes CRLF, and one is added when the last line has none."""
    lines = re.split("\r\n|\r|\n", body)
    if lines[-1] == "" and len(lines) > 1:
        lines.pop()
    return "".join(line + "\r\n" for line in lines)


def attached(message: EmailMessage) -> list[tuple[str | None, str, bytes]]:
    return [(p.get_filename(), p.get_content_type(), p.get_payload(decode=True))  # type: ignore[misc]
            for p in message.iter_attachments()]


def raw_parts(data: bytes) -> list[bytes]:
    """The parts after the text, as raw bytes: nothing is decoded."""
    found = re.search(rb'\bboundary="([^"\r\n]+)"', data)
    assert found is not None
    pieces = data.split(b"--" + found[1])
    assert pieces[-1] == b"--\r\n"
    return [p.removeprefix(b"\r\n") for p in pieces[2:-1]]


def raw_types(data: bytes) -> list[str]:
    """The text of each `Content-Type` line of the attachments, as it stands in the bytes. The type is on that line, or
    whole on the next one (section 4, point 8)."""
    out = []
    for part in raw_parts(data):
        found = re.search(rb"^Content-Type:(?: |\r\n )([^\r\n]*)\r\n(?![ \t])", part, re.M)
        assert found is not None, part[:300]
        out.append(found[1].decode("ascii"))
    return out


def the_type(kind: str) -> str:
    """7-22, 7-31 and 7-32: what the type of the PC becomes."""
    if not TYPE.fullmatch(kind) or len(kind) > 984 or kind.split("/")[0].lower() in ("message", "multipart"):
        return OCTET
    return kind


def tree(root: Path) -> dict[str, bytes | None]:
    return {p.relative_to(root).as_posix(): p.read_bytes() if p.is_file() else None for p in root.rglob("*")}


def fails(kind: type[BaseException], sentence: str, *args: Any, attach: list[str] | None = None) -> None:
    function = the_function()
    before = tree(Path.cwd())
    with pytest.raises(kind) as e:
        function(*args, attach=attach)
    assert str(e.value) == sentence
    assert type(e.value) is kind
    assert tree(Path.cwd()) == before
    assert device.record() == []  # MX41


def refused(kind: type[BaseException], sentence: str, to: str = TO, subject: str = "S", body: str = "B", path: str = "a.eml",
            attach: list[str] | None = None) -> None:
    """The exact sentence and kind, and no file made. Then again with a file at PATH, whose bytes stay."""
    fails(kind, sentence, to, subject, body, path, attach=attach)
    if path and not Path(path).exists():
        Path(path).write_bytes(OLD)
        fails(kind, sentence, to, subject, body, path, attach=attach)
        assert Path(path).read_bytes() == OLD


def why(path: str) -> str:
    """The text of the system when `path` is opened for writing, for a path that cannot be."""
    with pytest.raises(OSError) as e:
        open(path, "wb")
    assert e.value.strerror
    return e.value.strerror


MM1 = "mail_draft: the path of the draft must end in .eml, such as loss.eml. Nothing was written."
MM2 = "mail_draft: 'to' holds no address. Nothing was written."
MM4 = "mail_draft: the subject holds a line end or a control character. Write it on one line. Nothing was written."
MM5 = "mail_draft: the body holds a zero byte. Nothing was written."


def MM3(address: str) -> str:
    return (f"mail_draft: {address!r} cannot be written in a draft. Write it as name@example.com, in ASCII characters, with a "
            "domain name and not an IP address. Nothing was written.")


def MM6(what: str) -> str:
    return f"mail_draft: {what} holds a character that UTF-8 cannot write. Nothing was written."


def MM7(file: str) -> str:
    return f"mail_draft: the attachment {file!r} does not exist or is not a file. Nothing was written."


def MM8(file: str) -> str:
    return (f"mail_draft: the draft and the attachment {file!r} are the same file. Give the draft another name. "
            "Nothing was written.")


def MM9(name: str) -> str:
    return f"mail_draft: the name of the attachment {name!r} holds a line end or a control character. Nothing was written."


def MM10(what: str) -> str:
    return (f"mail_draft: {what} holds =?, the start of an encoded word, which a mail program would change. Write the text "
            "itself. Nothing was written.")


def MM11(path: str, reason: str) -> str:
    return f"mail_draft: the draft {path!r} could not be written: {reason}. Nothing was written."


def MM13(path: str, reason: str) -> str:
    return (f"mail_draft: the draft {path!r} could not be written to its end: {reason}. The file there is not complete. "
            "Do not use it.")


def the_address(address: str) -> str:
    return f"the address {address!r}"


def the_name(name: str) -> str:
    return f"the name of the attachment {name!r}"


# ---------------------------------------------------------------- the file

EXAMPLE_1 = (b"X-Unsent: 1\r\nTo: noc@example.com\r\nSubject: =?utf-8?q?D=C3=A9bit?=\r\n"
             b'Content-Type: text/plain; charset="utf-8"\r\nContent-Transfer-Encoding: quoted-printable\r\n'
             b"MIME-Version: 1.0\r\n\r\nD=C3=A9bit\r\n")
EXAMPLE_2 = (b"X-Unsent: 1\r\nTo: noc@example.com\r\nSubject: =?utf-8?q?D=C3=A9bit?=\r\nMIME-Version: 1.0\r\n"
             b'Content-Type: multipart/mixed;\r\n boundary="B"\r\n\r\n--B\r\n'
             b'Content-Type: text/plain; charset="utf-8"\r\nContent-Transfer-Encoding: quoted-printable\r\n\r\n'
             b"D=C3=A9bit\r\n\r\n--B\r\n"
             b"Content-Type: application/octet-stream\r\nContent-Transfer-Encoding: base64\r\n"
             b"Content-Disposition: attachment; filename*=utf-8''relev%C3%A9\r\nMIME-Version: 1.0\r\n\r\n"
             b"YSxiDQoxLDINCg==\r\n\r\n--B--\r\n")


def test_MX1_the_first_example_byte_for_byte() -> None:
    assert draft(TO, "D\u00e9bit", "D\u00e9bit") == EXAMPLE_1


def test_MX2_a_plain_ascii_mail_byte_for_byte() -> None:
    assert draft(TO, "Link report", "All links up.\nLoss: 0 %\nEnd.") == (
        b"X-Unsent: 1\r\nTo: noc@example.com\r\nSubject: Link report\r\n"
        b'Content-Type: text/plain; charset="utf-8"\r\nContent-Transfer-Encoding: 7bit\r\nMIME-Version: 1.0\r\n\r\n'
        b"All links up.\r\nLoss: 0 %\r\nEnd.\r\n")


def test_MX3_the_second_example_byte_for_byte() -> None:
    Path("relev\u00e9").write_bytes(b"a,b\r\n1,2\r\n")
    data = draft(TO, "D\u00e9bit", "D\u00e9bit", attach=["relev\u00e9"])
    found = re.search(rb'boundary="([^"]+)"', data)
    assert found is not None
    assert data.replace(found[1], b"B") == EXAMPLE_2


@pytest.mark.parametrize("with_file", [False, True])
def test_MX4_the_headers_and_their_order(with_file: bool) -> None:
    Path("x.bin").write_bytes(b"x")
    data = draft(TO, "S", "B", attach=["x.bin"] if with_file else None)
    names = [k for k in read(data).keys()]
    tail = ["MIME-Version", "Content-Type"] if with_file else ["Content-Type", "Content-Transfer-Encoding", "MIME-Version"]
    assert names == ["X-Unsent", "To", "Subject", *tail]
    assert data.startswith(b"X-Unsent: 1\r\n")
    everywhere = {line.split(b":")[0].strip().lower() for line in data.split(b"\r\n") if b":" in line}
    assert not everywhere & {b"from", b"sender", b"reply-to", b"cc", b"bcc", b"date", b"message-id", b"x-mailer", b"user-agent"}


MANY = [f"user{n}@example.com" for n in range(300)]


@pytest.mark.parametrize("to, expected", [
    ("a@example.com", ["a@example.com"]),
    ("a@example.com,b@example.net", ["a@example.com", "b@example.net"]),
    ("  b@example.net , , a@example.com ,,", ["b@example.net", "a@example.com"]),
    ("a@example.com, b@example.net, a@example.com", ["a@example.com", "b@example.net", "a@example.com"]),
    (",".join(MANY), MANY),
], ids=["one", "two", "blanks", "double", "300"])
def test_MX5_the_addresses(to: str, expected: list[str]) -> None:
    data = draft(to)
    message = read(data)
    assert [a.addr_spec for a in message["To"].addresses] == expected
    assert str(message["To"]) == ", ".join(expected)
    unfolded = re.search(rb"^To: (.*(?:\r\n .*)*)\r\nSubject:", data, re.M)
    assert unfolded is not None and re.sub(rb"\r\n", b"", unfolded[1]).decode() == ", ".join(expected)


MIX = " ".join(f"d\u00e9bit{n} link{n}" for n in range(60))
SUBJECTS = {"ascii": "Loss on link 3", "400e": "\u00e9" * 400, "1200x": "x" * 1200, "japanese": "\u65e5\u672c\u8a9e\u306e\u4ef6\u540d",
            "emoji": "Link \U0001f600 up", "quotes": "the \"core\" and 'edge' link", "two blanks": "a  b", "mix": MIX,
            "ascii words": "word " * 60 + "end"}


@pytest.mark.parametrize("name", SUBJECTS)
def test_MX6_the_subject_comes_back(name: str) -> None:
    assert read(draft(subject=SUBJECTS[name]))["Subject"] == SUBJECTS[name]


def test_MX7_an_empty_subject() -> None:
    data = draft(subject="")
    assert re.search(rb"\r\nSubject: ?\r\n", data)
    assert b"\r\nSubject:\r\n" in data
    assert read(data)["Subject"] == ""


BODIES = {
    "empty": "", "one LF": "\n", "no last end": "a\nb", "mixed ends": "a\r\nb\nc\rd\n\ne\r\r\nf",
    "blanks at the end": "a   \nb\t\n  \n", "mail words": "From me\n.\n..\nFrom: x\n", "equal signs": "=3D =\n=", "two ends": "a\n\n",
}


@pytest.mark.parametrize("name", BODIES)
def test_MX8_the_body_comes_back(name: str) -> None:
    assert text_of(read(draft(body=BODIES[name]))) == as_written(BODIES[name])


HARD = {"3000x": "x" * 3000, "3000e": "\u00e9" * 3000, "e then x": "\u00e9" + "x" * 2000, "u2028": "a\u2028b", "form feed": "a\x0cb",
        "escape": "a\x1b[1mb", "bom first": "\ufeffa", "emoji": "\U0001f600" * 50}


@pytest.mark.parametrize("name", HARD)
def test_MX9_a_hard_body_comes_back_and_is_never_8bit(name: str) -> None:
    data = draft(body=HARD[name])
    message = read(data)
    assert text_of(message) == as_written(HARD[name])
    assert message["Content-Transfer-Encoding"] in ("7bit", "quoted-printable", "base64")


def test_MX10_every_line(set_type: Callable[[str, str], None]) -> None:
    """draft() holds every file of this test file to look_at_lines(). Here all of it in one mail, with each type length
    around the limit."""
    Path("relev\u00e9 " * 9 + ".pdf").write_bytes(CONTENT)
    files = ["relev\u00e9 " * 9 + ".pdf"]
    for size in (61, 62, 63, 64, 65):
        set_type("application/" + "y" * (size - 12), f".mx{size}")
        Path(f"f.mx{size}").write_bytes(b"x")
        files.append(f"f.mx{size}")
    for subject in ("word " * 60 + "end", MIX):
        draft(",".join(MANY), subject, ("y" * 77 + "\n") * 3 + "\u00e9", attach=files)


def test_MX11_the_longest_address() -> None:
    for address in ("a" * 242 + "@example.com", "a@" + "b" * 240 + ".example.com"):
        assert len(address) == 254
        data = draft(address)
        assert [a.addr_spec for a in read(data)["To"].addresses] == [address]
        assert address.encode() in data
        both = draft(f"{TO}, {address}")
        assert [a.addr_spec for a in read(both)["To"].addresses] == [TO, address]


def test_MX12_the_bytes_of_the_attachments() -> None:
    contents = {"all.bin": CONTENT, "empty.bin": b"", "ends.txt": b"a\rb\nc\r\nd\r\r\n\n", "empty.txt": b""}
    for name, data in contents.items():
        Path(name).write_bytes(data)
    message = read(draft(attach=list(contents)))
    assert [(n, d) for n, _, d in attached(message)] == list(contents.items())
    for part in message.iter_attachments():
        assert part["Content-Transfer-Encoding"] == "base64" and part.get_content_disposition() == "attachment"
        assert list(part.keys()) == ["Content-Type", "Content-Transfer-Encoding", "Content-Disposition", "MIME-Version"]


@pytest.mark.parametrize("name", [
    "relev\u00e9.csv", pytest.param('a"b.pdf', marks=linux_only), "a;b.pdf", "a b.pdf", "a%20b.txt", "a'b.txt", "\u00e9" * 120 + ".pdf",
    "\u65e5\u672c\u8a9e.pdf",
], ids=["accent", "quote", "semicolon", "blank", "percent", "apostrophe", "120e", "japanese"])
def test_MX13_the_name_of_an_attachment(name: str, short: Path) -> None:
    try:
        (short / name).write_bytes(b"x")
    except OSError as e:
        pytest.skip(f"the disk refuses this name: {e}")
    data = draft(attach=[str(short / name)])
    assert [(n, d) for n, _, d in attached(read(data))] == [(name, b"x")]
    if name == "relev\u00e9.csv":
        assert b"filename*=utf-8''relev%C3%A9.csv" in data


def test_MX14_the_order_of_the_parts_and_no_folder() -> None:
    files = {"firstfolder/same.txt": b"1", "secondfolder/same.txt": b"2", "secondfolder/a.bin": b"3"}
    for name, content in files.items():
        Path(name).parent.mkdir(exist_ok=True)
        Path(name).write_bytes(content)
    data = draft(attach=list(files))
    message = read(data)
    assert text_of(message) == "B\r\n"
    assert [(n, d) for n, _, d in attached(message)] == [("same.txt", b"1"), ("same.txt", b"2"), ("a.bin", b"3")]
    parts = list(message.iter_parts())
    assert len(parts) == 4 and parts[0].get_content_type() == "text/plain" and not parts[0].is_attachment()
    assert b"folder" not in data and Path.cwd().name.encode() not in data


def test_MX15_an_attached_mail(set_type: Callable[[str, str], None]) -> None:
    for ending in (".eml", ".mht", ".mhtml", ".nws"):
        set_type("message/rfc822", ending)
    inner = draft(TO, "inn\u00e9r", "D\u00e9bit", "inner.eml")
    names = ["inner.eml", "x.mht", "x.mhtml", "x.nws", "x.EML", "x.eml.gz"]
    for name in names[1:]:
        Path(name).write_bytes(inner)
    data = draft(attach=names)
    assert attached(read(data)) == [(n, OCTET, inner) for n in names]
    assert raw_types(data) == [OCTET] * 6
    again = read(attached(read(data))[0][2])
    assert again["Subject"] == "inn\u00e9r" and text_of(again) == "D\u00e9bit\r\n"


@pytest.mark.parametrize("kind", ["application/pdf", "image/png", "text/plain", None])
def test_MX16_a_plain_type(kind: str | None, set_type: Callable[[str, str], None]) -> None:
    if kind:
        set_type(kind, ".mxa")
    Path("x.mxa").write_bytes(b"a\r\nb\nc")
    data = draft(attach=["x.mxa"])
    assert raw_types(data) == [kind or OCTET]
    assert attached(read(data)) == [("x.mxa", kind or OCTET, b"a\r\nb\nc")]


def test_MX17_the_same_call_gives_the_same_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_NOW", "2026-12-27T09:00:00+01:00")
    first = draft(TO, MIX, MIX)
    monkeypatch.setenv("BOGO_NOW", "2031-01-02T03:04:05+00:00")
    assert draft(TO, MIX, MIX, "b.eml") == first


# ---------------------------------------------------------------- the refusals


@pytest.mark.parametrize("path", ["x.txt", "x", "", ".eml", "..eml", "x.eml.txt"])
def test_MX19_the_ending_of_the_path(path: str) -> None:
    refused(ValueError, MM1, path=path)


def test_MX19_capital_letters_in_the_ending() -> None:
    assert draft(path="x.EML") == draft(path="y.eml")
    assert sorted(p.name for p in Path.cwd().iterdir()) == ["x.EML", "y.eml"]


def test_MX20_body_and_path_in_the_wrong_order() -> None:
    body = "The password of the day\nis a secret text"
    fails(ValueError, MM1, TO, "S", "loss.eml", body)


@pytest.mark.parametrize("to", ["", " , "])
def test_MX21_no_address(to: str) -> None:
    refused(ValueError, MM2, to=to)


SECTION_7 = ["a@[192.0.2.1]", "a@" + "192.0.2.1", "a@[IPv6:2001:db8::1]", "a@[2001:db8::1]"]
BAD = {
    22: ["someone", "a@example", "a..b@example.com", ".a@example.com", "a.@example.com", "a@example..com", "a@example.com.",
         "Nom <a@example.com>"],
    23: ["jos\u00e9@example.com", "a@example.ex\u00e4mple.example.com"],
    24: ['a"b@example.com', "a:b@example.com", "a(b)@example.com", "a\\b@example.com", "a\x00@example.com"],
    25: SECTION_7,
    26: ["a" * 243 + "@example.com"],
}


@pytest.mark.parametrize("address", [pytest.param(a, id=f"MX{n}-{i}") for n, them in BAD.items() for i, a in enumerate(them)])
def test_MX22_to_MX26_an_address_in_another_form(address: str) -> None:
    refused(ValueError, MM3(address), to=address)


def test_MX26_it_names_the_bad_one() -> None:
    assert len(BAD[26][0]) == 255
    refused(ValueError, MM3("b@example"), to="a@example.com, b@example , c@example.com, d")


@pytest.mark.parametrize("address", ["a'b+c@example.sub.example.com", "a_b-c@example.ex-ample.example.com",
                                     "a@example.xn--exmple-cua.example.com", "a?=b@example.com",
                                     "!#$%&'*+/=^_`{|}~-@example.com", "a.b.c@example.a_b.example.com", "a@example.1.example.c0m"])
def test_MX27_an_address_that_is_taken(address: str) -> None:
    data = draft(address)
    assert f"\r\nTo: {address}\r\n".encode() in data
    assert [a.addr_spec for a in read(data)["To"].addresses] == [address]


CONTROL = ["\n", "\r", "\r\n", "\t", "\x00", "\x01", "\x1b", "\x7f", "\x85", "\x9f", "\u2028", "\u2029"]


@pytest.mark.parametrize("bad", CONTROL, ids=[ascii(c) for c in CONTROL])
@pytest.mark.parametrize("form", ["a{}b", "{}b", "a{}"])
def test_MX28_a_control_character_in_the_subject(bad: str, form: str) -> None:
    refused(ValueError, MM4, subject=form.format(bad))


def test_MX28_a_second_header_is_never_made() -> None:
    refused(ValueError, MM4, subject="x\nBcc: b@example.net")


@pytest.mark.parametrize("body", ["\x00", "a\x00b", "a\n\x00"])
def test_MX29_a_zero_byte_in_the_body(body: str) -> None:
    refused(ValueError, MM5, body=body)


@pytest.mark.parametrize("half", ["\ud800", "\udc80"], ids=ascii)
def test_MX30_half_of_a_surrogate_pair(half: str) -> None:
    refused(ValueError, MM6("the subject"), subject=f"a{half}")
    Path("a.eml").unlink()
    refused(ValueError, MM6("the body"), body=f"a{half}b")


@linux_only
def test_MX30_half_of_a_surrogate_pair_in_a_name() -> None:
    name = os.fsdecode(b"a\xff.bin")
    Path(name).write_bytes(b"x")
    refused(ValueError, MM6(the_name(name)), attach=[name])


def test_MX31_an_attachment_that_is_not_there() -> None:
    Path("good.bin").write_bytes(b"x")
    Path("folder").mkdir()
    for files, named in ((["none.pdf"], "none.pdf"), (["folder"], "folder"), ([""], ""), (["good.bin", "none.pdf"], "none.pdf"),
                         (["one.pdf", "two.pdf"], "one.pdf"), (["./folder/none.pdf"], "./folder/none.pdf")):
        refused(FileNotFoundError, MM7(named), attach=files)
        Path("a.eml").unlink()
    assert "the attachment '' does" in MM7("")


@pytest.mark.parametrize("how", ["same", "dot", "absolute path", "absolute attachment", "hard link",
                                 pytest.param("other letters", marks=windows_only)])
def test_MX32_the_draft_is_its_own_attachment(how: str) -> None:
    Path("a.eml").write_bytes(OLD)
    whole = str(Path("a.eml").resolve())
    if how == "hard link":
        os.link("a.eml", "link.bin")
    path, file = {"same": ("a.eml", "a.eml"), "dot": ("a.eml", "./a.eml"), "absolute path": (whole, "a.eml"),
                  "absolute attachment": ("a.eml", whole), "hard link": ("a.eml", "link.bin"),
                  "other letters": ("a.eml", "A.EML")}[how]
    refused(ValueError, MM8(file), path=path, attach=[file])
    assert Path("a.eml").read_bytes() == OLD


def test_MX33_the_attachment_is_the_draft_to_be_made() -> None:
    fails(FileNotFoundError, MM7("a.eml"), TO, "S", "B", "a.eml", attach=["a.eml"])


@linux_only
@pytest.mark.parametrize("name", ["a\nb.csv", "a\tb.csv", "a\x7fb.csv", "a\u2028b.csv"], ids=ascii)
def test_MX34_a_control_character_in_a_name(name: str) -> None:
    Path(name).write_bytes(b"x")
    refused(ValueError, MM9(name), attach=[name])


BOTH_WORD = "=?utf-8?q?a?=\u00e9@example.com"
PAIRS: dict[str, tuple[type[Exception], str, dict[str, Any]]] = {
    "MM1 MM2": (ValueError, MM1, {"path": "x.txt", "to": ""}),
    "MM1 MM10": (ValueError, MM1, {"path": "x.txt", "to": "a=?b@example.com"}),
    "MM1 MM3": (ValueError, MM1, {"path": "x.txt", "to": "someone"}),
    "MM2 MM4": (ValueError, MM2, {"to": "", "subject": "a\n"}),
    "MM10 MM3 one address": (ValueError, MM10(the_address(BOTH_WORD)), {"to": BOTH_WORD}),
    "MM3 MM10 two addresses": (ValueError, MM3("someone"), {"to": "someone, a=?b@example.com"}),
    "MM10 MM3 two addresses": (ValueError, MM10(the_address("a=?b@example.com")), {"to": "a=?b@example.com, someone"}),
    "MM3 MM4": (ValueError, MM3("someone"), {"to": "someone", "subject": "a\n"}),
    "MM4 MM6": (ValueError, MM4, {"subject": "\ud800\n"}),
    "MM6 MM10": (ValueError, MM6("the subject"), {"subject": "=? \ud800"}),
    "MM10 MM5": (ValueError, MM10("the subject"), {"subject": "=?", "body": "\x00"}),
    "MM5 MM6": (ValueError, MM5, {"body": "\ud800\x00"}),
    "MM6 MM7": (ValueError, MM6("the body"), {"body": "\ud800", "attach": ["none.pdf"]}),
    "MM7 MM9": (FileNotFoundError, MM7("a\nb.csv"), {"attach": ["a\nb.csv"]}),
    "MM7 MM10": (FileNotFoundError, MM7("a=?b.csv"), {"attach": ["a=?b.csv"]}),
    "MM7 MM11": (FileNotFoundError, MM7("none.pdf"), {"attach": ["none.pdf"], "path": "no folder/a.eml"}),
}


@pytest.mark.parametrize("name", PAIRS)
def test_MX35_the_first_of_two_faults_speaks(name: str) -> None:
    kind, sentence, faults = PAIRS[name]
    if "/" in faults.get("path", ""):
        fails(kind, sentence, TO, "S", "B", faults["path"], attach=faults["attach"])
    else:
        refused(kind, sentence, **faults)


@linux_only
def test_MX35_the_faults_of_a_name() -> None:
    for name, sentence in (("\udcff\n.bin", MM9("\udcff\n.bin")), ("\udcff=?.bin", MM6(the_name("\udcff=?.bin")))):
        Path(name).write_bytes(b"x")
        refused(ValueError, sentence, attach=[name])
        Path("a.eml").unlink()
    Path("a=?.eml").write_bytes(OLD)  # MM10 before MM8
    fails(ValueError, MM10(the_name("a=?.eml")), TO, "S", "B", "a=?.eml", attach=["a=?.eml"])


def test_MX35_all_of_the_first_attachment_then_the_next() -> None:
    Path("a.eml").write_bytes(OLD)
    fails(ValueError, MM8("a.eml"), TO, "S", "B", "a.eml", attach=["a.eml", "none.pdf"])
    fails(FileNotFoundError, MM7("none.pdf"), TO, "S", "B", "a.eml", attach=["none.pdf", "a.eml"])


def test_MX35_the_same_file_before_the_right_to_write() -> None:
    Path("a.eml").write_bytes(OLD)
    os.chmod("a.eml", 0o444)
    try:
        fails(ValueError, MM8("a.eml"), TO, "S", "B", "a.eml", attach=["a.eml"])
    finally:
        os.chmod("a.eml", 0o644)


def test_MX36_no_such_folder() -> None:
    fails(OSError, MM11("no folder/a.eml", os.strerror(errno.ENOENT)), TO, "S", "B", "no folder/a.eml")
    assert not Path("no folder").exists()


def test_MX36_the_path_is_a_folder() -> None:
    Path("d.eml").mkdir()
    Path("d.eml/inside.txt").write_bytes(b"x")
    fails(OSError, MM11("d.eml", why("d.eml")), TO, "S", "B", "d.eml")


# ---------------------------------------------------------------- added after the paper review

WORDS_IN_TO = ["=?utf-8?q?x=40sub.example.com=2Cb?=@example.com", "=?utf-8?q?abc?=@example.com", "a=?b@example.com",
               "=?us-ascii?q?a=00?=@example.com", "=?utf-8?q?a=0D=0ABcc:_b?=@example.com", "=?utf-8?q?=C3=A9?=@example.com"]


@pytest.mark.parametrize("address", WORDS_IN_TO, ids=["MX61-1", "MX61-2", "MX61-3", "MX62-1", "MX62-2", "MX62-3"])
def test_MX61_MX62_an_encoded_word_in_an_address(address: str) -> None:
    refused(ValueError, MM10(the_address(address)), to=address)
    fails(ValueError, MM10(the_address(address)), f"{TO}, {address}", "S", "B", "a.eml")


@pytest.mark.parametrize("subject", ["=?utf-8?q?a=00b?=", "=?utf-8?q?a=1Bb?=", "=?utf-8?q?a=0D=0ABcc:_b@example.net?=",
                                     "=?utf-8?b?AA==?=", "=?utf-8?q?abc?=", "cost =? 5"])
def test_MX63_an_encoded_word_in_the_subject(subject: str) -> None:
    refused(ValueError, MM10("the subject"), subject=subject)


@linux_only
@pytest.mark.parametrize("name", ["=?utf-8?q?a=0D=0AX:_1?=.csv", "=?utf-8?q?a=00?=.csv", "=?utf-8?q?a=2Cb?=.csv"])
def test_MX64_an_encoded_word_in_a_name(name: str) -> None:
    Path(name).write_bytes(b"x")
    refused(ValueError, MM10(the_name(name)), attach=[name])


@pytest.mark.parametrize("subject", ["?=", "a = ?b", "= ?utf-8?q?a?="])
def test_MX65_signs_that_start_nothing(subject: str) -> None:
    assert read(draft(subject=subject))["Subject"] == subject


def test_MX65_an_encoded_word_in_the_body() -> None:
    assert text_of(read(draft(body="=?utf-8?q?a=00b?="))) == "=?utf-8?q?a=00b?=\r\n"


@pytest.mark.parametrize("body", ["y" * 76, "y" * 77, "y" * 78, "y" * 77 + "\u00e9"], ids=["76", "77", "78", "77 and e"])
def test_MX66_a_line_around_the_limit(body: str) -> None:
    message = read(draft(body=body))
    assert text_of(message) == body + "\r\n"
    assert (message["Content-Transfer-Encoding"] == "7bit") == (len(body) == 76)  # section 4, point 5


def test_MX66_long_subject_and_long_names(short: Path) -> None:
    subject = " ".join(f"mot{n}\u00e9" for n in range(200))
    names = ["n" * 196 + ".bin", "\u00e9" * 45 + "m" * 140 + ".bin", ("word " * 40)[:195] + ".bin"]
    for name in names:
        try:
            (short / name).write_bytes(b"x")
        except OSError as e:
            pytest.skip(f"the disk refuses this name: {e}")
    message = read(draft(subject=subject, attach=[str(short / n) for n in names]))
    assert message["Subject"] == subject
    assert [n for n, _, _ in attached(message)] == names


@windows_only
def test_MX74_the_old_draft_is_open_in_another_program() -> None:
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                wintypes.HANDLE]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    Path("a.eml").write_bytes(OLD)
    for share in (1, 3):
        handle = k32.CreateFileW("a.eml", 0x80000000, share, None, 3, 0, None)  # GENERIC_READ, OPEN_EXISTING
        assert handle not in (None, ctypes.c_void_p(-1).value)
        try:
            if share == 1:
                fails(OSError, MM11("a.eml", why("a.eml")), TO, "S", "B", "a.eml")
                assert Path("a.eml").read_bytes() == OLD
            else:
                assert draft(TO, "D\u00e9bit", "D\u00e9bit") == EXAMPLE_1
        finally:
            k32.CloseHandle(handle)


@windows_only
@pytest.mark.parametrize("size", [3, 200_000])
def test_MX86_the_first_bytes_are_locked_by_another_program(size: int) -> None:
    import msvcrt

    Path("a.eml").write_bytes(OLD)
    function = the_function()
    with open("a.eml", "rb+") as other:
        msvcrt.locking(other.fileno(), msvcrt.LK_NBLCK, 10)
        try:
            with pytest.raises(OSError) as e:
                function(TO, "S", "x" * size, "a.eml")
        finally:
            other.seek(0)
            msvcrt.locking(other.fileno(), msvcrt.LK_UNLCK, 10)
    assert str(e.value) == MM13("a.eml", "Permission denied")
    assert type(e.value) is OSError and "Nothing was written" not in str(e.value)


@pytest.mark.parametrize("kind", ["hard", pytest.param("symbolic", marks=pytest.mark.skipif(WINDOWS, reason="needs a right"))])
def test_MX77_the_path_is_a_link(kind: str) -> None:
    Path("other.txt").write_bytes(OLD)
    os.link("other.txt", "a.eml") if kind == "hard" else os.symlink("other.txt", "a.eml")
    data = draft()
    assert Path("other.txt").read_bytes() == data and os.path.samefile("other.txt", "a.eml")
    assert Path("a.eml").is_symlink() == (kind == "symbolic")
    assert len(list(Path.cwd().iterdir())) == 2


@pytest.mark.parametrize("end", ["\n", "\r", "\r\n"], ids=ascii)
def test_MX79_a_line_end_inside_an_address(end: str) -> None:
    to = f"a@example.com{end}Bcc: b@example.net"
    refused(ValueError, MM3(to), to=to)
    assert ascii(end).strip("'") in MM3(to)


@pytest.mark.parametrize("to", ["a@example.com\n", "\u00a0a@example.com", "\r\n a@example.com\t"], ids=ascii)
def test_MX80_blanks_around_an_address(to: str) -> None:
    assert draft(to) == draft("a@example.com", path="b.eml")


def test_MX81_a_path_that_ends_with_a_stroke() -> None:
    fails(OSError, MM11("x.eml/", why("x.eml/")), TO, "S", "B", "x.eml/")
    assert list(Path.cwd().iterdir()) == []


def test_MX81_a_zero_byte_in_the_path() -> None:
    function = the_function()
    for path in ("x\x00.eml", "\x00/x.eml"):
        with pytest.raises(ValueError) as words:
            open(path, "wb")
        with pytest.raises(ValueError) as e:
            function(TO, "S", "B", path)
        assert type(e.value) is ValueError and str(e.value) == str(words.value)
    assert list(Path.cwd().iterdir()) == []


@pytest.mark.skipif(as_root, reason="root may write a read-only file")
def test_MX81_a_read_only_file_at_the_path() -> None:
    Path("a.eml").write_bytes(OLD)
    os.chmod("a.eml", 0o444)
    try:
        fails(OSError, MM11("a.eml", os.strerror(errno.EACCES)), TO, "S", "B", "a.eml")
    finally:
        os.chmod("a.eml", 0o644)
    assert Path("a.eml").read_bytes() == OLD


@pytest.mark.parametrize("name", ["x\ny.csv", "x\x1b[31my.csv"], ids=ascii)
def test_MX82_a_missing_attachment_is_shown_on_one_line(name: str) -> None:
    refused(FileNotFoundError, MM7(name), attach=[name])
    assert "\n" not in MM7(name) and "\x1b" not in MM7(name)


def test_MX83_the_same_file_twice() -> None:
    Path("x.bin").write_bytes(CONTENT)
    data = draft(attach=["x.bin", "x.bin"])
    assert [(n, d) for n, _, d in attached(read(data))] == [("x.bin", CONTENT)] * 2
    first, second = raw_parts(data)
    assert first == second


def test_MX84_no_attachment_said_in_two_ways() -> None:
    data = draft(attach=[])
    assert data == draft(attach=None, path="b.eml") and b"multipart" not in data


@pytest.mark.parametrize("old", [True, False])
def test_MX85_nothing_is_opened_before_the_mail_is_built(old: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    class Planned(Exception):
        pass

    def broken(*a: object, **k: object) -> bytes:
        raise Planned("made up")

    if old:
        Path("a.eml").write_bytes(OLD)
    monkeypatch.setattr(EmailMessage, "as_bytes", broken)
    fails(Planned, "made up", TO, "S", "B", "a.eml")
