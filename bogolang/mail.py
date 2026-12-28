"""mail(): send an email through the server stored with `bogo login --mail` (DESIGN.md 24.6).
mail_draft(): write a mail to a .eml file for the engineer to open, read and send himself (91.24).

The settings live in the operating system's protected store (keyring service bogolang, name
mail:default). With BOGO_DRY=1 the mail is shown and nothing is sent.

A draft sends nothing, needs no settings, and its file is written under --dry and --replay too.
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.policy import EmailPolicy
from email.utils import format_datetime, make_msgid
from pathlib import Path

from bogolang import clock, device
from bogolang.device import _missing

__all__ = ["mail", "mail_draft"]

_KEY = "mail:default"
SECURITY = ("starttls", "ssl", "none")
_ADDRESS = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>.]+")
# the stricter address of a draft (DESIGN.md 91.24, 7-18): dotted words, a letter in the last word of the domain
_ATOM = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
_DRAFT_ADDRESS = re.compile(rf"{_ATOM}(?:\.{_ATOM})*@(?:[A-Za-z0-9_-]+\.)+[0-9_-]*[A-Za-z][A-Za-z0-9_-]*")
_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029]")  # the Unicode kinds Cc, Zl and Zp
_SURROGATE = re.compile("[\ud800-\udfff]")
# the form of the type of an attachment (7-31); 984 characters and "Content-Type: " make the 998 of a mail line (7-32)
_TOKEN = r"[A-Za-z0-9!#$%&'*+.^_`{|}~-]+"
_TYPE = re.compile(rf"(?!(?i:message|multipart)/)(?=.{{1,984}}\Z){_TOKEN}/{_TOKEN}")


class _Policy(EmailPolicy):
    """Python writes a long Content-Type, as that of a .docx, as encoded words, which no mail allows there: write it whole."""

    def fold_binary(self, name: str, value: str) -> bytes:
        folded = super().fold_binary(name, value)
        if name.lower() == "content-type" and b"=?" in folded:
            folded = EmailPolicy.fold_binary(self.clone(max_line_length=998), name, value)
        return folded


def _addresses(to: str) -> list[str]:
    found = [a.strip() for a in to.split(",") if a.strip()]
    if not found:
        raise ValueError("mail: 'to' holds no address.")
    for a in found:
        if not _ADDRESS.fullmatch(a):
            raise ValueError(f"mail: '{a}' does not look like a mail address (name@example.com).")
    return found


def _validate(s: dict[str, str]) -> dict[str, str | int]:
    """The settings to store. Messages name fields only, never their values."""
    security = str(s.get("security", "starttls")).lower()
    if not str(s.get("server", "")).strip():
        raise ValueError("Mail settings: the server is missing.")
    if security not in SECURITY:
        raise ValueError(f"Mail settings: security must be one of {', '.join(SECURITY)}.")
    port = str(s.get("port", ""))
    if not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError("Mail settings: the port must be a number from 1 to 65535.")
    if s.get("password") and not s.get("user"):
        raise ValueError("Mail settings: a password needs a user name.")
    if not _ADDRESS.fullmatch(str(s.get("sender", ""))):
        raise ValueError("Mail settings: the sender must be a mail address (name@example.com).")
    return {"server": str(s["server"]).strip(), "port": int(port), "security": security,
            "user": str(s.get("user", "")), "password": str(s.get("password", "")), "sender": str(s["sender"])}


def store_mail_login(settings: dict[str, str]) -> None:
    """Check and save the mail settings in the protected store (for `bogo login --mail`)."""
    value = json.dumps(_validate(settings))
    try:
        import keyring
    except ImportError:
        raise _missing("keyring") from None
    keyring.set_password("bogolang", _KEY, value)


def forget_mail_login() -> None:
    try:
        import keyring
    except ImportError:
        raise _missing("keyring") from None
    if keyring.get_password("bogolang", _KEY) is None:
        raise ValueError("No mail settings are stored on this computer.")
    keyring.delete_password("bogolang", _KEY)


def _settings() -> dict[str, str | int]:
    try:
        import keyring
        from keyring.errors import KeyringError
    except ImportError:
        raise _missing("keyring") from None
    try:
        raw = keyring.get_password("bogolang", _KEY)
    except KeyringError:
        raw = None
    if not raw:
        raise RuntimeError("No mail settings are stored. Store them first with: bogo login --mail")
    try:
        return _validate({str(k): str(v) for k, v in json.loads(raw).items()})
    except (ValueError, AttributeError):
        raise RuntimeError("The stored mail settings are damaged. Store them again with: bogo login --mail") from None


def _send(settings: dict[str, str | int], message: EmailMessage) -> None:
    """The one call that talks to the mail server. Not covered by the tests: they replace it."""
    server, port, security = str(settings["server"]), int(settings["port"]), settings["security"]
    smtp = (smtplib.SMTP_SSL(server, port, timeout=30, context=ssl.create_default_context())
            if security == "ssl" else smtplib.SMTP(server, port, timeout=30))
    with smtp:
        if security == "starttls":
            smtp.starttls(context=ssl.create_default_context())
        if settings["user"]:
            smtp.login(str(settings["user"]), str(settings["password"]))
        smtp.send_message(message)


def _fill(msg: EmailMessage, body: str, files: list[Path]) -> None:
    """The text and the attachments, for both functions."""
    msg.set_content(body, charset="utf-8")
    for f in files:
        kind = mimetypes.guess_type(f.name)[0] or ""
        main, sub = (kind if _TYPE.fullmatch(kind) else "application/octet-stream").split("/")
        msg.add_attachment(f.read_bytes(), maintype=main, subtype=sub, filename=f.name)


def mail(to: str, subject: str, body: str, attach: list[str] | None = None) -> None:
    """Send a mail. It leaves the computer and cannot be taken back: ask with confirm() first."""
    addrs = _addresses(to)
    files = [Path(a) for a in attach or []]
    for f in files:
        if not f.is_file():
            raise FileNotFoundError(f"mail: the attachment {f} does not exist. Nothing was sent.")
    dry = os.environ.get("BOGO_DRY") == "1"
    if dry or os.environ.get("BOGO_REPLAY"):  # a replay connects to nothing: no mail leaves either (DESIGN.md 63)
        print(f"{'DRY RUN' if dry else 'REPLAY'}: mail to {', '.join(addrs)}. Nothing is sent.")
        print(f"Subject: {subject}")
        print(body)
        if files:
            print(f"Attachments: {', '.join(f.name for f in files)}")
        return
    settings = _settings()
    msg = EmailMessage(_Policy())
    msg["From"] = str(settings["sender"])
    msg["To"] = ", ".join(addrs)
    msg["Subject"] = subject
    msg["Date"] = format_datetime(clock.now_utc())
    msg["Message-ID"] = make_msgid()
    _fill(msg, body, files)
    what = f"mail to {', '.join(addrs)}: {subject}"
    start, t0 = clock.now_utc(), time.monotonic()
    try:
        _send(settings, msg)
    except Exception as e:
        error = str(e)
        if settings["password"]:
            error = error.replace(str(settings["password"]), "***")
        device._RECORD.append(device.RecordEntry("mail", what, start, time.monotonic() - t0, False, error))
        raise RuntimeError(f"The mail to {', '.join(addrs)} did not leave: {error}") from None
    device._RECORD.append(device.RecordEntry("mail", what, start, time.monotonic() - t0, True, ""))


def _no_surrogate(what: str, text: str) -> None:
    if _SURROGATE.search(text):
        raise ValueError(f"mail_draft: {what} holds a character that UTF-8 cannot write. Nothing was written.")


def _no_encoded_word(what: str, text: str) -> None:
    if "=?" in text:
        raise ValueError(f"mail_draft: {what} holds =?, the start of an encoded word, which a mail program would change. "
                         "Write the text itself. Nothing was written.")


def mail_draft(to: str, subject: str, body: str, path: str, attach: list[str] | None = None) -> None:
    """Write a mail to a .eml file and send nothing. Open the file in a mail program, read it, then
    send it. A file already at path is replaced."""
    if Path(path).suffix.lower() != ".eml":
        raise ValueError("mail_draft: the path of the draft must end in .eml, such as loss.eml. Nothing was written.")
    addrs = [a.strip() for a in to.split(",") if a.strip()]
    if not addrs:
        raise ValueError("mail_draft: 'to' holds no address. Nothing was written.")
    for a in addrs:
        _no_encoded_word(f"the address {a!r}", a)
        if len(a) > 254 or not _DRAFT_ADDRESS.fullmatch(a):
            raise ValueError(f"mail_draft: {a!r} cannot be written in a draft. Write it as name@example.com, in ASCII "
                             "characters, with a domain name and not an IP address. Nothing was written.")
    if _CONTROL.search(subject):
        raise ValueError("mail_draft: the subject holds a line end or a control character. Write it on one line. "
                         "Nothing was written.")
    _no_surrogate("the subject", subject)
    _no_encoded_word("the subject", subject)
    if "\0" in body:
        raise ValueError("mail_draft: the body holds a zero byte. Nothing was written.")
    _no_surrogate("the body", body)
    files = [Path(a) for a in attach or []]
    for given, f in zip(attach or [], files):
        if not f.is_file():
            raise FileNotFoundError(f"mail_draft: the attachment {given!r} does not exist or is not a file. Nothing was written.")
        what = f"the name of the attachment {f.name!r}"
        if _CONTROL.search(f.name):
            raise ValueError(f"mail_draft: {what} holds a line end or a control character. Nothing was written.")
        _no_surrogate(what, f.name)
        _no_encoded_word(what, f.name)
        if os.path.exists(path) and os.path.samefile(path, f):
            raise ValueError(f"mail_draft: the draft and the attachment {given!r} are the same file. Give the draft "
                             "another name. Nothing was written.")
    msg = EmailMessage(_Policy(linesep="\r\n", cte_type="7bit", max_line_length=76))
    msg["X-Unsent"] = "1"  # asks a mail program to open the file for writing
    msg["To"] = ", ".join(addrs)
    msg["Subject"] = subject
    _fill(msg, body, files)
    data = msg.as_bytes()  # all of it before path is opened: until here an error leaves the old file
    try:
        out = open(path, "wb")
    except (OSError, UnicodeEncodeError) as e:  # the second: a path Linux cannot encode
        why = getattr(e, "strerror", None) or e
        raise OSError(f"mail_draft: the draft {path!r} could not be written: {why}. Nothing was written.") from None
    try:
        with out:
            out.write(data)
    except OSError as e:
        raise OSError(f"mail_draft: the draft {path!r} could not be written to its end: {e.strerror or e}. The file there "
                      "is not complete. Do not use it.") from None
