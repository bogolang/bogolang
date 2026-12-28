"""The golden of `mail` for part 7 of 0.4.0 (DESIGN.md 91.24, section 9): what 0.3.0 hands to the mail server.

CAPTURED AT COMMIT fd896d3, IN A CLEAN WORKTREE, BEFORE ANY CODE OF STEP 7b EXISTED (bogolang/mail.py is there the one of
0.3.0, not one line changed). NEVER MADE AGAIN: the files are the record of what `mail` did, right or wrong. Where the
contract moves an outcome, the test writes the change by hand next to the golden. The program refuses to run when the
golden is there.

It writes, in the folder of this script:
  NAME.eml    for each mail of MAILS, the bytes that smtplib.send_message would send, with the boundary set to B and
              the Message-ID to <covered@example.com>
  today.json  for each mail and each case of TEXTS: the printed text, the error, the record rows

    python tests/mail_golden/capture.py

Nothing is contacted: `_send` is replaced, the protected store is a false one, and the name of the PC is not asked.
tests/test_mail_draft_independent.py loads this file and runs the same cases on the code of the day.
"""
from __future__ import annotations

import contextlib
import io
import json
import mimetypes
import os
import socket
import sys
import tempfile
import types
from email.generator import BytesGenerator
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Iterator

HERE = Path(__file__).resolve().parent
NOW = "2026-12-27T09:00:00+01:00"
SETTINGS = {"server": "smtp.example.com", "port": "587", "security": "starttls", "user": "robotuser",
            "password": "made-up-pass-7b", "sender": "noc@example.com"}

OFFICE = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}
# the types of every attachment below, so that none comes from the PC
TYPES = {".pdf": "application/pdf", ".eml": "message/rfc822", ".mht": "message/rfc822", ".mhtml": "message/rfc822",
         ".nws": "message/rfc822", ".mxrel": "multipart/related", ".mxweird": "weird", ".mxslash": "a/b/c", **OFFICE}

INNER = ("From: a@example.com\r\nTo: b@example.net\r\nSubject: inside\r\n\r\nThe text of the mail that is inside. "
         "It is long enough for more than one line of base64.\r\nSecond line.\r\n").encode()
BINARY = bytes(range(256)) * 2
FILES = {"report.pdf": b"%PDF-1.4\r\n" + BINARY, "relev\u00e9 du d\u00e9bit.pdf": b"%PDF-1.4\n" + BINARY, "in.eml": INNER,
         "in.mht": INNER, "in.mhtml": INNER, "in.nws": INNER, "in.mxrel": INNER, "in.mxweird": BINARY, "in.mxslash": BINARY,
         "a.docx": b"PK\x03\x04 d" + BINARY, "a.xlsx": b"PK\x03\x04 x" + BINARY, "a.pptx": b"PK\x03\x04 p" + BINARY}

# name: (to, subject, body, attach). Each one reaches `_send`.
ONE = "someone@example.com"
MAILS: dict[str, tuple[str, str, str, list[str] | None]] = {
    "plain": (f"{ONE}, other@example.net", "Link report", "All links up.\nSecond line.", None),
    "accents": (ONE, "D\u00e9bit du mois, relev\u00e9 complet des liaisons de la journ\u00e9e et de la nuit",
                "D\u00e9bit OK\r\nSuite \u65e5\u672c\n", None),
    "long_body": (ONE, "x" * 90, "y" * 300 + "\nshort", None),
    "empty": (ONE, "", "", None),
    "pdf": (ONE, "With a file", "See the file.", ["report.pdf"]),
    "name_accents": (ONE, "With a file", "Voir le relev\u00e9.", ["relev\u00e9 du d\u00e9bit.pdf"]),
    "messages": (ONE, "Mails inside", "See the files.", ["in.eml", "in.mht", "in.mhtml", "in.nws"]),
    "multipart": (ONE, "One inside", "See the file.", ["report.pdf", "in.mxrel"]),
    "office": (ONE, "Office files", "See the files.",
               ["a.docx", "report.pdf", "a.xlsx", "relev\u00e9 du d\u00e9bit.pdf", "a.pptx"]),
    "literal_v4": ("a@[192.0.2.1]", "S", "B", None),
    "address_accent": ("jos\u00e9@example.com", "S", "B", None),
    "subject_tab": (ONE, "one\ttwo", "B", None),
}
# name: (to, subject, body, attach, how). No bytes: the printed text, the error and the record only.
TEXTS: dict[str, tuple[str, str, str, list[str] | None, str]] = {
    "dry": (f"{ONE}, other@example.net", "D\u00e9bit", "All\nup", ["in.eml", "report.pdf"], "dry"),
    "replay": (ONE, "D\u00e9bit", "All\nup", ["in.eml"], "replay"),
    "dry_and_replay": (ONE, "S", "B", ["in.eml"], "dry replay"),
    "no_address": (" , ", "S", "B", None, ""),
    "bad_address": (f"{ONE}, someone", "S", "B", None, ""),
    "missing": (ONE, "S", "B", ["report.pdf", "none.pdf"], ""),
    "missing_dry": (ONE, "S", "B", ["none.pdf"], "dry"),
    "no_settings": (ONE, "S", "B", None, "nothing stored"),
    "damaged": (ONE, "S", "B", None, "damaged"),
    "failed_send": (ONE, "Subject", "B", ["report.pdf"], "fails"),
}


@contextlib.contextmanager
def surroundings(how: str = "") -> Iterator[list[bytes]]:
    """A false protected store, `_send` replaced, a fixed time, an empty record. Gives the list of the mails handed over."""
    from bogolang import device, mail as mail_mod

    stored = json.dumps({**SETTINGS, "port": 587})
    if how == "nothing stored":
        raw: str | None = None
    else:
        raw = "{not json" if how == "damaged" else stored
    keyring, errors = types.ModuleType("keyring"), types.ModuleType("keyring.errors")
    setattr(errors, "KeyringError", type("KeyringError", (Exception,), {}))
    setattr(keyring, "get_password", lambda s, n: raw if (s, n) == ("bogolang", "mail:default") else None)
    handed: list[bytes] = []

    def send(settings: dict[str, Any], message: EmailMessage) -> None:
        if how == "fails":
            raise OSError(f"535 bad login for {settings['password']}")
        handed.append(covered(message))

    new = {"BOGO_NOW": NOW, "BOGO_DRY": "1" if "dry" in how else None,
           "BOGO_REPLAY": str(HERE) if "replay" in how else None}
    env = {k: os.environ.get(k) for k in new}
    modules = {k: sys.modules.get(k) for k in ("keyring", "keyring.errors")}
    before = (mail_mod._send, device._RECORD, socket.getfqdn)
    try:
        for k, v in new.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        sys.modules.update({"keyring": keyring, "keyring.errors": errors})
        mail_mod._send, device._RECORD = send, []  # type: ignore[assignment]
        socket.getfqdn = lambda name="": "covered.example.com"  # type: ignore[assignment]
        yield handed
    finally:
        mail_mod._send, device._RECORD, socket.getfqdn = before  # type: ignore[assignment]
        for k, m in modules.items():
            sys.modules.pop(k, None) if m is None else sys.modules.__setitem__(k, m)
        for k, v in env.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


def covered(message: EmailMessage) -> bytes:
    """The bytes as smtplib.send_message makes them, with the two parts that change from run to run covered."""
    message.replace_header("Message-ID", "<covered@example.com>")
    if message.is_multipart():
        message.set_boundary("B")
    out = io.BytesIO()
    # send_message takes the UTF-8 form of the policy when an address is not ASCII
    policy = message.policy if str(message["To"]).isascii() else message.policy.clone(utf8=True)
    BytesGenerator(out, policy=policy).flatten(message, linesep="\r\n")
    return out.getvalue()


def run(to: str, subject: str, body: str, attach: list[str] | None, how: str = "") -> tuple[bytes | None, dict[str, Any]]:
    """One call of `mail`: the bytes handed to the server or None, and the texts."""
    from bogolang import device
    from bogolang.mail import mail

    out, err = io.StringIO(), io.StringIO()
    error = None
    with surroundings(how) as handed, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            assert mail(to, subject, body, attach=attach) is None
        except Exception as e:
            error = [type(e).__name__, str(e)]
        record = [[e.device, e.command, e.start.isoformat(), e.ok, e.error, e.said] for e in device.record()]
    assert len(handed) <= 1
    return (handed[0] if handed else None), {"out": out.getvalue(), "err": err.getvalue(), "error": error, "record": record}


@contextlib.contextmanager
def in_a_folder(folder: str) -> Iterator[None]:
    """The files of FILES in `folder`, which is the current folder, and the types of TYPES."""
    before = os.getcwd()
    for name, data in FILES.items():
        (Path(folder) / name).write_bytes(data)
    for ending, kind in TYPES.items():
        mimetypes.add_type(kind, ending)
    os.chdir(folder)
    try:
        yield
    finally:
        os.chdir(before)
        mimetypes.init()  # the table of the PC again


def main() -> None:
    sys.path.insert(0, str(HERE.parents[1]))
    if (HERE / "today.json").exists():
        raise SystemExit("The golden is there. It is never made again.")
    texts: dict[str, Any] = {}
    with tempfile.TemporaryDirectory() as tmp, in_a_folder(tmp):
        for name, args in MAILS.items():
            data, texts[name] = run(*args)
            assert data is not None, name
            (HERE / f"{name}.eml").write_bytes(data)
        for name, more in TEXTS.items():
            data, texts[name] = run(*more)
            assert data is None, name
        # a type with no "/": Python's own error, no mail
        data, texts["weird"] = run(ONE, "S", "B", ["in.mxweird"])
        assert data is None
        data, texts["slashes"] = run(ONE, "S", "B", ["in.mxslash"])
        assert data is not None
        (HERE / "slashes.eml").write_bytes(data)
    (HERE / "today.json").write_bytes((json.dumps(texts, indent=1, ensure_ascii=True) + "\n").encode())


if __name__ == "__main__":
    main()
