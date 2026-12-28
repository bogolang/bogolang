"""The tests added by the code review of step 7b (DESIGN.md 91.24): what no other file held.

The names that Windows cannot give to a file are tried here on every system: the attachment is a stand-in, so the checks of
the name and the bytes of its header are reached with no such file on the disk. No socket is opened, no mail is sent."""
from __future__ import annotations

import unicodedata
from email.policy import EmailPolicy
from pathlib import Path

import pytest

from bogolang import mail as mail_mod
from bogolang.mail import mail_draft
from test_mail_draft import _sent
from test_mail_draft_independent import (MM3, MM4, MM6, MM8, MM9, MM10, MM11, OLD, TO, WINDOWS, alone, attached, draft,  # noqa: F401
                                         fails, read, the_name)

Patch = pytest.MonkeyPatch


@pytest.fixture
def on_disk(monkeypatch: Patch) -> None:
    """Every attachment is there and holds the same bytes."""
    monkeypatch.setattr(Path, "is_file", lambda self: True)
    monkeypatch.setattr(Path, "read_bytes", lambda self: b"a,b\r\n")


# --- the name of an attachment: MM9, then MM6, then MM10 ------------------------------------------------------

@pytest.mark.parametrize("name, sentence", [
    ("a\nb.csv", MM9("a\nb.csv")), ("a\tb.csv", MM9("a\tb.csv")), ("a\x85b.csv", MM9("a\x85b.csv")),
    ("a\u2028b.csv", MM9("a\u2028b.csv")), ("a\ud800.csv", MM6(the_name("a\ud800.csv"))),
    ("a\udcff.csv", MM6(the_name("a\udcff.csv"))), ("=?utf-8?q?a=0D=0AX:_1?=.csv", MM10(the_name("=?utf-8?q?a=0D=0AX:_1?=.csv"))),
    ("a=?.csv", MM10(the_name("a=?.csv"))), ("\udcff\n=?", MM9("\udcff\n=?")), ("\udcff=?", MM6(the_name("\udcff=?"))),
], ids=ascii)
def test_a_name_no_mail_can_hold(on_disk: None, name: str, sentence: str) -> None:
    fails(ValueError, sentence, TO, "S", "B", "a.eml", attach=["good.csv", name])


@pytest.mark.parametrize("folder", ["a=?b", "a\tb", "a\udcffb"], ids=ascii)
def test_only_the_last_part_of_the_path_is_looked_at(on_disk: None, monkeypatch: Patch, folder: str) -> None:
    """A folder is never written, so what it holds is no fault."""
    mail_draft(TO, "S", "B", "a.eml", [f"{folder}/x.csv"])
    monkeypatch.undo()


@pytest.mark.parametrize("name", ['a"b.pdf', "a\\\"b.pdf", "?=.csv", "?x.csv", "a*0*=b.csv", "a:b.csv"])
def test_a_name_of_linux_comes_back(on_disk: None, monkeypatch: Patch, name: str) -> None:
    if "\\" in name and Path(name).name != name:
        pytest.skip("Windows reads a backslash as a folder")
    mail_draft(TO, "S", "B", str(Path("a.eml").absolute()), [name])
    with open("a.eml", "rb") as f:
        data = f.read()
    assert [(n, d) for n, _, d in attached(read(data))] == [(Path(name).name, b"a,b\r\n")]


# --- the limits ----------------------------------------------------------------------------------------------

def test_the_same_file_is_looked_for_at_each_attachment() -> None:
    Path("x.bin").write_bytes(b"x")
    Path("a.eml").write_bytes(OLD)
    fails(ValueError, MM8("a.eml"), TO, "S", "B", "a.eml", attach=["x.bin", "a.eml"])


def test_every_control_character_is_refused_and_no_other() -> None:
    """Every character of the Unicode kinds Cc, Zl and Zp, one by one, and the neighbours that are none."""
    bad = [chr(n) for n in range(0x3000) if unicodedata.category(chr(n)) in ("Cc", "Zl", "Zp")]
    assert len(bad) == 67
    for sign in bad:
        fails(ValueError, MM4, TO, f"a{sign}b", "B", "a.eml")
    for sign in " ~\u00a0\u00ad\u2027\u202a\u202f":
        assert read(draft(subject=f"a{sign}b"))["Subject"] == f"a{sign}b"


def test_the_blanks_at_the_end_of_a_subject_stay() -> None:
    assert read(draft(subject="Loss  "))["Subject"] == "Loss  "
    assert b"\r\nSubject:   Loss\r\n" in draft(subject="  Loss")  # in the file; the reader takes them off (section 14)


@pytest.mark.parametrize("last", ["1a", "-a", "_a", "9-z9"])
def test_one_letter_anywhere_in_the_last_word_is_enough(last: str) -> None:
    assert f"\r\nTo: a@example.{last}\r\n".encode() in draft(f"a@example.{last}")


def test_the_longer_line_is_for_the_type_alone_in_mail(monkeypatch: Patch) -> None:
    """`mail` takes =? in an address, so the line To can hold it: that line stays as Python cuts it, as in 0.3.0."""
    monkeypatch.setattr(mail_mod, "make_msgid", lambda: "<1@example.com>")
    to = ", ".join(["a=?b@example.com", *(f"user{n}@example.com" for n in range(20))])
    new = _sent(monkeypatch, to, "S", "B")
    monkeypatch.setattr(mail_mod, "_Policy", EmailPolicy)
    old = _sent(monkeypatch, to, "S", "B")
    assert b"=?" in new and new == old


def test_mail_keeps_an_address_given_twice(monkeypatch: Patch) -> None:
    assert b"\r\nTo: b@example.com, a@example.com, b@example.com\r\n" in _sent(
        monkeypatch, "b@example.com,a@example.com, b@example.com", "S", "B")


def test_a_semicolon_does_not_part_two_addresses() -> None:
    to = "a@example.com;b@example.com"
    fails(ValueError, MM3(to), to, "S", "B", "a.eml")


def test_the_name_is_the_one_the_program_gave() -> None:
    """Not the one the disk has: other letters on Windows, a symbolic link elsewhere."""
    Path("Report.bin").write_bytes(b"x")
    if not WINDOWS:
        Path("report.bin").symlink_to("Report.bin")
    assert [n for n, _, _ in attached(read(draft(attach=["report.bin"])))] == ["report.bin"]


@pytest.mark.parametrize("old", [True, False])
def test_a_path_that_the_system_cannot_spell(monkeypatch: Patch, old: bool) -> None:
    """Linux cannot encode most halves of a surrogate pair: Python raises a UnicodeEncodeError, which is no OSError."""
    if old:
        Path("a.eml").write_bytes(OLD)
    monkeypatch.setattr(mail_mod, "open", lambda path, mode: path.encode("utf-8", "surrogateescape"), raising=False)
    why = "'utf-8' codec can't encode character '\\ud800' in position 1: surrogates not allowed"
    fails(OSError, MM11("a\ud800.eml", why), TO, "S", "B", "a\ud800.eml")
