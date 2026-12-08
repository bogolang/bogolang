"""mail(): send an email through the server stored with `bogo login --mail` (DESIGN.md 24.6).

The settings live in the operating system's protected store (keyring service bogolang, name
mail:default). With BOGO_DRY=1 the mail is shown and nothing is sent.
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
from email.utils import format_datetime, make_msgid
from pathlib import Path

from bogolang import clock, device
from bogolang.device import _missing

__all__ = ["mail"]

_KEY = "mail:default"
SECURITY = ("starttls", "ssl", "none")
_ADDRESS = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>.]+")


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
    msg = EmailMessage()
    msg["From"] = str(settings["sender"])
    msg["To"] = ", ".join(addrs)
    msg["Subject"] = subject
    msg["Date"] = format_datetime(clock.now_utc())
    msg["Message-ID"] = make_msgid()
    msg.set_content(body, charset="utf-8")
    for f in files:
        kind = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        main, sub = kind.split("/", 1)
        msg.add_attachment(f.read_bytes(), maintype=main, subtype=sub, filename=f.name)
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
