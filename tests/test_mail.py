"""mail() (DESIGN.md 24.6). The keyring is faked and _send is replaced: nothing connects, nothing is sent."""
from __future__ import annotations

import json
import sys
import types
from email.message import EmailMessage
from pathlib import Path

import pytest

from bogolang import cli, device, mail as mail_mod
from bogolang.mail import forget_mail_login, mail, store_mail_login

PASSWORD = "pw-never-seen-42"
SETTINGS = {"server": "smtp.example.com", "port": "587", "security": "starttls", "user": "bot",
            "password": PASSWORD, "sender": "noc@example.com"}


def _fake_keyring(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str], str]:
    store: dict[tuple[str, str], str] = {}
    kr = types.ModuleType("keyring")
    errors = types.ModuleType("keyring.errors")
    setattr(errors, "KeyringError", type("KeyringError", (Exception,), {}))
    setattr(kr, "get_password", lambda s, n: store.get((s, n)))
    setattr(kr, "set_password", lambda s, n, v: store.__setitem__((s, n), v))
    setattr(kr, "delete_password", lambda s, n: store.__delitem__((s, n)))
    monkeypatch.setitem(sys.modules, "keyring", kr)
    monkeypatch.setitem(sys.modules, "keyring.errors", errors)
    return store


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> list[tuple[dict[str, str | int], EmailMessage]]:
    monkeypatch.delenv("BOGO_DRY", raising=False)
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-17T03:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    sent: list[tuple[dict[str, str | int], EmailMessage]] = []
    monkeypatch.setattr(mail_mod, "_send", lambda s, m: sent.append((s, m)))
    return sent


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str], str]:
    store = _fake_keyring(monkeypatch)
    store_mail_login(SETTINGS)
    return store


def test_store_and_forget(stored: dict[tuple[str, str], str]) -> None:
    assert json.loads(stored[("bogolang", "mail:default")]) == {**SETTINGS, "port": 587}
    forget_mail_login()
    assert stored == {}
    with pytest.raises(ValueError, match="No mail settings"):
        forget_mail_login()


@pytest.mark.parametrize("change, words", [
    ({"server": ""}, "server is missing"),
    ({"security": "tls"}, "starttls, ssl, none"),
    ({"port": "99999"}, "port"),
    ({"sender": "noc"}, "sender"),
    ({"user": ""}, "password needs a user"),
])
def test_store_refuses(monkeypatch: pytest.MonkeyPatch, change: dict[str, str], words: str) -> None:
    store = _fake_keyring(monkeypatch)
    with pytest.raises(ValueError, match=words) as e:
        store_mail_login({**SETTINGS, **change})
    assert PASSWORD not in str(e.value) and store == {}


def test_relay_without_login(monkeypatch: pytest.MonkeyPatch,
                             clean: list[tuple[dict[str, str | int], EmailMessage]]) -> None:
    _fake_keyring(monkeypatch)
    store_mail_login({**SETTINGS, "user": "", "password": "", "security": "none", "port": "25"})
    mail("someone@example.com", "Hi", "Body")
    assert clean[0][0]["user"] == "" and clean[0][0]["port"] == 25


def test_send(stored: dict[tuple[str, str], str], tmp_path: Path,
              clean: list[tuple[dict[str, str | int], EmailMessage]]) -> None:
    att = tmp_path / "report.pdf"
    att.write_bytes(b"%PDF-1.4")
    mail("someone@example.com, other@example.com", "Link report", "Débit OK\nSee the file.", attach=[str(att)])
    settings, msg = clean[0]
    assert settings["server"] == "smtp.example.com"
    assert msg["To"] == "someone@example.com, other@example.com"
    assert msg["From"] == "noc@example.com" and msg["Subject"] == "Link report"
    body = msg.get_body()
    assert body is not None and body.get_content() == "Débit OK\nSee the file.\n"
    assert body.get_content_charset() == "utf-8"
    parts = list(msg.iter_attachments())
    assert [(p.get_filename(), p.get_content_type(), p.get_content()) for p in parts] == [
        ("report.pdf", "application/pdf", b"%PDF-1.4")]
    assert PASSWORD not in msg.as_string()
    rec = device.record()
    assert [(e.device, e.command, e.ok, e.error) for e in rec] == [
        ("mail", "mail to someone@example.com, other@example.com: Link report", True, "")]
    assert all("Débit" not in str(getattr(e, f)) for e in rec for f in e.__slots__)  # the body is not recorded


def test_send_fails_is_recorded_without_password(stored: dict[tuple[str, str], str],
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(s: dict[str, str | int], m: EmailMessage) -> None:
        raise OSError(f"535 bad login for {s['password']}")

    monkeypatch.setattr(mail_mod, "_send", refuse)
    with pytest.raises(RuntimeError, match="did not leave: 535 bad login for \\*\\*\\*") as e:
        mail("someone@example.com", "S", "B")
    assert PASSWORD not in str(e.value)
    (entry,) = device.record()
    assert not entry.ok and PASSWORD not in entry.error and "535" in entry.error


@pytest.mark.parametrize("to", ["someone", "someone@example", "a@example.com, b", "", " , "])
def test_bad_address_sends_nothing(stored: dict[tuple[str, str], str], to: str,
                                   clean: list[tuple[dict[str, str | int], EmailMessage]]) -> None:
    with pytest.raises(ValueError):
        mail(to, "S", "B")
    assert clean == [] and device.record() == []


def test_missing_attachment_sends_nothing(stored: dict[tuple[str, str], str], tmp_path: Path,
                                          clean: list[tuple[dict[str, str | int], EmailMessage]]) -> None:
    with pytest.raises(FileNotFoundError, match="Nothing was sent"):
        mail("someone@example.com", "S", "B", attach=[str(tmp_path / "none.pdf")])
    assert clean == []


def test_nothing_stored(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_keyring(monkeypatch)
    with pytest.raises(RuntimeError, match="bogo login --mail"):
        mail("someone@example.com", "S", "B")


def test_damaged_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_keyring(monkeypatch)[("bogolang", "mail:default")] = "{not json"
    with pytest.raises(RuntimeError, match="damaged"):
        mail("someone@example.com", "S", "B")


def test_dry_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str],
                 clean: list[tuple[dict[str, str | int], EmailMessage]]) -> None:
    monkeypatch.setitem(sys.modules, "keyring", None)  # no stored settings needed, not even the package
    monkeypatch.setenv("BOGO_DRY", "1")
    att = tmp_path / "a.csv"
    att.write_text("x")
    mail("someone@example.com", "Weekly", "All links up.", attach=[str(att)])
    assert capsys.readouterr().out.splitlines() == [
        "DRY RUN: mail to someone@example.com. Nothing is sent.", "Subject: Weekly", "All links up.",
        "Attachments: a.csv"]
    assert clean == [] and device.record() == []


def test_a_replay_sends_no_mail(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                clean: list[tuple[dict[str, str | int], EmailMessage]]) -> None:
    """bogo run --replay says "connect to nothing": a mail must not leave either (DESIGN.md 63)."""
    monkeypatch.setitem(sys.modules, "keyring", None)
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    mail("someone@example.com", "Weekly", "All links up.")
    assert capsys.readouterr().out.splitlines()[0] == "REPLAY: mail to someone@example.com. Nothing is sent."
    assert clean == [] and device.record() == []


# --- bogo login --mail -----------------------------------------------------------------------

def test_cli_login_and_logout(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    store = _fake_keyring(monkeypatch)
    answers = iter(["smtp.example.com", "ssl", "", "bot", "noc@example.com"])
    monkeypatch.setattr("builtins.input", lambda: next(answers))
    monkeypatch.setattr("getpass.getpass", lambda prompt="": PASSWORD)
    assert cli.main(["login", "--mail"]) == 0
    got = json.loads(store[("bogolang", "mail:default")])
    assert got == {"server": "smtp.example.com", "port": 465, "security": "ssl", "user": "bot",
                   "password": PASSWORD, "sender": "noc@example.com"}
    out = capsys.readouterr()
    assert "Port [465]" in out.err and PASSWORD not in out.out + out.err
    assert cli.main(["logout", "--mail"]) == 0
    assert store == {}
    assert cli.main(["logout", "--mail"]) == 2
    assert "No mail settings" in capsys.readouterr().err


def test_cli_login_relay_skips_password(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    store = _fake_keyring(monkeypatch)
    answers = iter(["relay.example.com", "none", "", "", "noc@example.com"])
    monkeypatch.setattr("builtins.input", lambda: next(answers))
    monkeypatch.setattr("getpass.getpass", lambda prompt="": pytest.fail("no password for a relay"))
    assert cli.main(["login", "--mail"]) == 0
    assert json.loads(store[("bogolang", "mail:default")])["port"] == 25
    assert "Port [25]" in capsys.readouterr().err
