"""webhook, store_webhook, forget_webhook and `bogo login --webhook` (DESIGN.md 29.4 and 29.11).

Written from the contract, without reading the code. No test posts anywhere: web._post is
replaced in every test by a function that fails the test, and the tests that need an answer
replace it again with a fake that records its calls. The address of a webhook is a secret:
most tests here look for it, or a piece of it, where it must never be.
"""
from __future__ import annotations

import json
import sys
import traceback
import types
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from bogolang import cli, device, web

URL = "https://hooks.example.com/services/T0EXAMPLE/B0EXAMPLE/sEcReT0123456789"
HOST = "hooks.example.com"
PATH = "/services/T0EXAMPLE/B0EXAMPLE/sEcReT0123456789"
PIECES = (URL, HOST, PATH, "T0EXAMPLE", "B0EXAMPLE", "sEcReT0123456789")
NAME = "alerts"


# --- fixtures --------------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("BOGO_REPLAY", "BOGO_SAVE_REPLAY", "BOGO_DRY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-17T03:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])

    def no_network(*a: object, **k: object) -> int:
        raise AssertionError("a test reached the real web._post")

    monkeypatch.setattr(web, "_post", no_network, raising=False)


def _fake_keyring(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str], str]:
    store: dict[tuple[str, str], str] = {}
    kr = types.ModuleType("keyring")
    errors = types.ModuleType("keyring.errors")
    setattr(errors, "KeyringError", type("KeyringError", (Exception,), {}))
    setattr(errors, "PasswordDeleteError", type("PasswordDeleteError", (Exception,), {}))
    setattr(kr, "errors", errors)
    setattr(kr, "get_password", lambda s, n: store.get((s, n)))
    setattr(kr, "set_password", lambda s, n, v: store.__setitem__((s, n), v))

    def delete(s: str, n: str) -> None:
        if (s, n) not in store:
            raise errors.PasswordDeleteError("not found")
        del store[(s, n)]

    setattr(kr, "delete_password", delete)
    monkeypatch.setitem(sys.modules, "keyring", kr)
    monkeypatch.setitem(sys.modules, "keyring.errors", errors)
    return store


def _no_keyring(monkeypatch: pytest.MonkeyPatch) -> None:
    """A protected store that fails the test when it is touched."""
    def touched(*a: object) -> None:
        raise AssertionError("the protected store was read")
    kr = types.ModuleType("keyring")
    for fn in ("get_password", "set_password", "delete_password"):
        setattr(kr, fn, touched)
    monkeypatch.setitem(sys.modules, "keyring", kr)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str], str]:
    s = _fake_keyring(monkeypatch)
    s[("bogolang", f"webhook:{NAME}")] = URL
    return s


class Fake:
    """Stands in for web._post: records each call and gives a fixed status or raises."""

    def __init__(self, status: int = 200, error: BaseException | None = None) -> None:
        self.status, self.error = status, error
        self.calls: list[dict[str, Any]] = []

    def __call__(self, url: str, body: bytes, seconds: float) -> int:
        self.calls.append({"url": url, "body": body, "seconds": seconds})
        if self.error is not None:
            raise self.error
        return self.status


def _fake(monkeypatch: pytest.MonkeyPatch, **kw: Any) -> Fake:
    f = Fake(**kw)
    monkeypatch.setattr(web, "_post", f, raising=False)
    return f


def _answers(monkeypatch: pytest.MonkeyPatch, typed: list[str], hidden: list[str]) -> list[str]:
    """Typed answers for input(), hidden ones for getpass. Returns the getpass prompts seen."""
    t, h = iter(typed), iter(hidden)
    prompts: list[str] = []
    monkeypatch.setattr("builtins.input", lambda *a: next(t))

    def gp(prompt: str = "", *a: object) -> str:
        prompts.append(prompt)
        return next(h)

    monkeypatch.setattr("getpass.getpass", gp)
    return prompts


def _secret_absent(*texts: object, pieces: tuple[str, ...] = PIECES) -> None:
    for t in texts:
        for p in pieces:
            assert p not in str(t), f"{p!r} leaked in {t!r}"


def _record_clean() -> None:
    for r in device._RECORD:
        _secret_absent(r.device, r.command, r.error)


def _whole_error(e: BaseException) -> list[str]:
    """Every way an error can be shown: str, repr, args, and the full traceback with causes."""
    return [str(e), repr(e), *[str(a) for a in e.args], "".join(traceback.format_exception(e))]


# --- 1. store_webhook ------------------------------------------------------------------------

@pytest.mark.parametrize("name", [NAME, "A.b-c_9", "ops2"])
def test_store_good(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    s = _fake_keyring(monkeypatch)
    web.store_webhook(name, URL)
    assert s == {("bogolang", f"webhook:{name}"): URL}


@pytest.mark.parametrize("name", ["", "c net", "a/b", "x:y", "é", "a;b", "../x", "a\\b", "a\nb", "a\tb"])
def test_store_bad_name(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    s = _fake_keyring(monkeypatch)
    with pytest.raises(ValueError) as e:
        web.store_webhook(name, URL)
    assert s == {}
    _secret_absent(*_whole_error(e.value))


@pytest.mark.parametrize("url", [
    "",
    "   ",
    "http://hooks.example.com/services/T0EXAMPLE/B0EXAMPLE/sEcReT0123456789",
    "ftp://hooks.example.com/services/T0EXAMPLE/B0EXAMPLE/sEcReT0123456789",
    "hooks.example.com/services/T0EXAMPLE/B0EXAMPLE/sEcReT0123456789",
    "//hooks.example.com/services/T0EXAMPLE/B0EXAMPLE/sEcReT0123456789",
    "https://",
    "https:///services/T0EXAMPLE/B0EXAMPLE/sEcReT0123456789",
    "javascript:alert(1)",
    "file:///services/T0EXAMPLE/B0EXAMPLE/sEcReT0123456789",
    "https://hooks.example.com/services/T0EXAMPLE/B0EXAMPLE/sEcReT 0123456789",
    "https://hooks.example.com/services/T0EXAMPLE/B0EXAMPLE/sEcReT0123456789\r\nX-Evil: 1",
    "https://hooks.example.com/services/T0EXAMPLE/B0EXAMPLE/sEcReT\t0123456789",
    "https://hooks.example.com/services/T0EXAMPLE/B0EXAMPLE/sEcReT\x000123456789",
    "https://hooks.example.com/services/T0EXAMPLE/B0EXAMPLE/sEcReT\x7f0123456789",
])
def test_store_bad_address(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    s = _fake_keyring(monkeypatch)
    with pytest.raises(ValueError) as e:
        web.store_webhook(NAME, url)
    assert s == {}
    # the error never repeats the address, nor its secret part
    _secret_absent(*_whole_error(e.value), pieces=("T0EXAMPLE", "B0EXAMPLE", "sEcReT", "0123456789"))
    if "example" in url:  # "https://" alone may rightly appear in the advice
        assert url not in str(e.value)


@pytest.mark.parametrize("pad", ["{}\n", " {}", "\t{}\r\n"])
def test_store_trims_a_pasted_address(monkeypatch: pytest.MonkeyPatch, pad: str) -> None:
    # settled after the independent tests: space and line ends AROUND a pasted address are trimmed,
    # inside the address they are refused
    s = _fake_keyring(monkeypatch)
    web.store_webhook(NAME, pad.format(URL))
    assert s == {("bogolang", f"webhook:{NAME}"): URL}


def test_store_overwrites(monkeypatch: pytest.MonkeyPatch) -> None:
    s = _fake_keyring(monkeypatch)
    web.store_webhook(NAME, URL)
    other = "https://chat.example.net/hooks/abc"
    web.store_webhook(NAME, other)
    assert s == {("bogolang", f"webhook:{NAME}"): other}


def test_store_says_nothing(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _fake_keyring(monkeypatch)
    web.store_webhook(NAME, URL)
    out = capsys.readouterr()
    _secret_absent(out.out, out.err)
    _record_clean()


# --- 2. forget_webhook -----------------------------------------------------------------------

def test_forget(store: dict[tuple[str, str], str]) -> None:
    store[("bogolang", "api:alerts")] = "tok-EXAMPLE"
    web.forget_webhook(NAME)
    assert store == {("bogolang", "api:alerts"): "tok-EXAMPLE"}  # only the webhook went
    with pytest.raises(ValueError) as e:
        web.forget_webhook(NAME)
    assert NAME in str(e.value)


def test_forget_nothing_stored(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_keyring(monkeypatch)
    with pytest.raises(ValueError):
        web.forget_webhook("never")


@pytest.mark.parametrize("name", ["", "a/b", "x:y", "../x"])
def test_forget_bad_name(store: dict[tuple[str, str], str], name: str) -> None:
    with pytest.raises(ValueError):
        web.forget_webhook(name)
    assert ("bogolang", f"webhook:{NAME}") in store


# --- 3. webhook: what is sent ----------------------------------------------------------------

def test_posts_json_text(monkeypatch: pytest.MonkeyPatch, store: dict[tuple[str, str], str]) -> None:
    f = _fake(monkeypatch)
    web.webhook(NAME, "R1 Gi0/1 down")
    (call,) = f.calls
    assert call["url"] == URL
    assert isinstance(call["body"], bytes)
    assert json.loads(call["body"].decode("utf-8")) == {"text": "R1 Gi0/1 down"}
    assert isinstance(call["seconds"], (int, float)) and 0 < call["seconds"] <= 120


@pytest.mark.parametrize("text", ["Liaison coupée à l'est ✓", "東京 link down",
                                  'quote " and back \\ slash', "two\nlines", "emoji \U0001F525",
                                  '{"text": "inner"}'])
def test_text_survives(monkeypatch: pytest.MonkeyPatch, store: dict[tuple[str, str], str], text: str) -> None:
    f = _fake(monkeypatch)
    web.webhook(NAME, text)
    body = f.calls[0]["body"]
    data = json.loads(body.decode("utf-8"))  # strict UTF-8, valid JSON
    assert data == {"text": text}
    assert list(data) == ["text"]


def test_only_stored_address_used(monkeypatch: pytest.MonkeyPatch) -> None:
    s = _fake_keyring(monkeypatch)
    s[("bogolang", "webhook:one")] = "https://one.example.com/h/1"
    s[("bogolang", "webhook:two")] = "https://two.example.com/h/2"
    f = _fake(monkeypatch)
    web.webhook("two", "hello")
    web.webhook("one", "hello")
    assert [c["url"] for c in f.calls] == ["https://two.example.com/h/2", "https://one.example.com/h/1"]


@pytest.mark.parametrize("status", [200, 201, 202, 204, 299])
def test_success_statuses(monkeypatch: pytest.MonkeyPatch, store: dict[tuple[str, str], str], status: int,
                          capsys: pytest.CaptureFixture[str]) -> None:
    _fake(monkeypatch, status=status)
    web.webhook(NAME, "hello")
    out = capsys.readouterr()
    _secret_absent(out.out, out.err)


# --- 4. webhook: refusals --------------------------------------------------------------------

@pytest.mark.parametrize("text", ["", " ", "   ", "\n", "\t \r\n"])
def test_blank_text_refused(monkeypatch: pytest.MonkeyPatch, store: dict[tuple[str, str], str], text: str) -> None:
    f = _fake(monkeypatch)
    with pytest.raises(ValueError):
        web.webhook(NAME, text)
    assert f.calls == []


def test_blank_text_refused_in_dry_run(monkeypatch: pytest.MonkeyPatch, store: dict[tuple[str, str], str]) -> None:
    monkeypatch.setenv("BOGO_DRY", "1")
    f = _fake(monkeypatch)
    with pytest.raises(ValueError):
        web.webhook(NAME, "  ")
    assert f.calls == []


def test_nothing_stored(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_keyring(monkeypatch)
    f = _fake(monkeypatch)
    with pytest.raises(RuntimeError, match="bogo login --webhook alerts"):
        web.webhook(NAME, "hello")
    assert f.calls == []


def test_other_kinds_of_secret_not_used(monkeypatch: pytest.MonkeyPatch) -> None:
    """An API token or a login stored under the same name is not a webhook address."""
    s = _fake_keyring(monkeypatch)
    s[("bogolang", NAME)] = URL
    s[("bogolang", f"api:{NAME}")] = URL
    f = _fake(monkeypatch)
    with pytest.raises(RuntimeError, match="bogo login --webhook alerts"):
        web.webhook(NAME, "hello")
    assert f.calls == []


@pytest.mark.parametrize("name", ["", "c net", "a/b", "x:y", "../x", "é", "a\nb"])
@pytest.mark.parametrize("mode", ["live", "dry", "replay"])
def test_bad_name_every_mode(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str, mode: str,
                             capsys: pytest.CaptureFixture[str]) -> None:
    _fake_keyring(monkeypatch)
    if mode == "dry":
        monkeypatch.setenv("BOGO_DRY", "1")
    if mode == "replay":
        monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    f = _fake(monkeypatch)
    with pytest.raises(ValueError):
        web.webhook(name, "hello")
    assert f.calls == []
    assert "DRY RUN" not in capsys.readouterr().out


# --- 5. webhook: failures --------------------------------------------------------------------

@pytest.mark.parametrize("status", [300, 301, 302, 307, 308, 400, 401, 403, 404, 429, 500, 503])
def test_bad_status(monkeypatch: pytest.MonkeyPatch, store: dict[tuple[str, str], str], status: int,
                    capsys: pytest.CaptureFixture[str]) -> None:
    f = _fake(monkeypatch, status=status)
    with pytest.raises(RuntimeError) as e:
        web.webhook(NAME, "hello")
    assert NAME in str(e.value) and str(status) in str(e.value)
    assert len(f.calls) == 1  # tried once, nothing more
    _secret_absent(*_whole_error(e.value))
    (r,) = device._RECORD
    assert r.ok is False and str(status) in r.error
    _record_clean()
    out = capsys.readouterr()
    _secret_absent(out.out, out.err)


def _errors_showing_address() -> list[BaseException]:
    return [
        urllib.error.URLError(f"<urlopen error [Errno 11001] getaddrinfo failed for {HOST}>"),
        urllib.error.URLError(OSError(f"cannot reach {URL}")),
        urllib.error.HTTPError(URL, 502, "Bad Gateway", None, None),  # type: ignore[arg-type]
        TimeoutError(f"timed out posting to {URL}"),
        ConnectionResetError(f"reset by {HOST}:443"),
        OSError(f"POST {PATH} failed"),
        ValueError(f"Invalid URL {URL!r}"),
        ValueError(f"Invalid header value {URL.encode()!r}"),
        RuntimeError(f"echo {URL.upper()} {URL}"),
        KeyError(URL),
        Exception(f"https%3A%2F%2F{HOST}{PATH}"),
    ]


@pytest.mark.parametrize("error", _errors_showing_address(), ids=lambda e: type(e).__name__)
def test_failure_hides_address(monkeypatch: pytest.MonkeyPatch, store: dict[tuple[str, str], str],
                               error: BaseException, capsys: pytest.CaptureFixture[str]) -> None:
    _fake(monkeypatch, error=error)
    with pytest.raises(RuntimeError) as e:
        web.webhook(NAME, "hello")
    _secret_absent(*_whole_error(e.value))
    (r,) = device._RECORD
    assert r.ok is False and r.error
    _record_clean()
    out = capsys.readouterr()
    _secret_absent(out.out, out.err)


@pytest.mark.parametrize("error", [TimeoutError(), ConnectionRefusedError(), OSError("dns failed"),
                                   urllib.error.URLError("no route")], ids=lambda e: type(e).__name__)
def test_failure_is_runtime_error(monkeypatch: pytest.MonkeyPatch, store: dict[tuple[str, str], str],
                                  error: BaseException) -> None:
    _fake(monkeypatch, error=error)
    with pytest.raises(RuntimeError):
        web.webhook(NAME, "hello")


def test_failure_shows_no_address_even_lower_case(monkeypatch: pytest.MonkeyPatch,
                                                  store: dict[tuple[str, str], str]) -> None:
    _fake(monkeypatch, error=OSError(f"no route to {HOST.upper()}"))
    with pytest.raises(RuntimeError) as e:
        web.webhook(NAME, "hello")
    for t in _whole_error(e.value):
        assert HOST not in t.lower()


# --- 6. run record ---------------------------------------------------------------------------

def test_record_one_line_per_call(monkeypatch: pytest.MonkeyPatch, store: dict[tuple[str, str], str]) -> None:
    text = "UNIQUE-TEXT-7f3a link down"
    _fake(monkeypatch)
    web.webhook(NAME, text)
    web.webhook(NAME, text)
    _fake(monkeypatch, status=500)
    with pytest.raises(RuntimeError):
        web.webhook(NAME, text)
    _fake(monkeypatch, error=TimeoutError())
    with pytest.raises(RuntimeError):
        web.webhook(NAME, text)
    rec = device._RECORD
    assert [(r.device, r.ok) for r in rec] == [(f"webhook:{NAME}", True), (f"webhook:{NAME}", True),
                                              (f"webhook:{NAME}", False), (f"webhook:{NAME}", False)]
    assert rec[0].error == "" and rec[1].error == "" and rec[2].error and rec[3].error
    assert all(isinstance(r, device.RecordEntry) for r in rec)
    _record_clean()
    for r in rec:
        for field in (r.device, r.command, r.error):
            assert "UNIQUE-TEXT-7f3a" not in field


# --- 7. dry run ------------------------------------------------------------------------------

def test_dry_run_shows_and_sends_nothing(monkeypatch: pytest.MonkeyPatch,
                                         capsys: pytest.CaptureFixture[str]) -> None:
    _no_keyring(monkeypatch)
    monkeypatch.setenv("BOGO_DRY", "1")
    f = _fake(monkeypatch, error=AssertionError("sent in a dry run"))
    web.webhook(NAME, "R1 Gi0/1 down")
    assert f.calls == []
    out = capsys.readouterr()
    assert any(line.startswith(f"DRY RUN: webhook {NAME}") for line in out.out.splitlines())
    assert "R1 Gi0/1 down" in out.out
    _record_clean()


def test_dry_run_with_address_stored_never_shows_it(monkeypatch: pytest.MonkeyPatch,
                                                     store: dict[tuple[str, str], str],
                                                     capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("BOGO_DRY", "1")
    f = _fake(monkeypatch)
    web.webhook(NAME, "hello")
    assert f.calls == []
    out = capsys.readouterr()
    _secret_absent(out.out, out.err)
    _record_clean()


def test_dry_run_non_ascii(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _no_keyring(monkeypatch)
    monkeypatch.setenv("BOGO_DRY", "1")
    web.webhook(NAME, "Liaison coupée")
    assert "Liaison coupée" in capsys.readouterr().out


# --- 8. replay -------------------------------------------------------------------------------

def test_replay_sends_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                              capsys: pytest.CaptureFixture[str]) -> None:
    _no_keyring(monkeypatch)
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    f = _fake(monkeypatch, error=AssertionError("sent in a replay"))
    web.webhook(NAME, "hello")
    assert f.calls == []
    # shown as mail shows it, and no line in the run record: nothing left (DESIGN.md 74.4)
    assert capsys.readouterr().out == f"REPLAY: webhook {NAME}. Nothing is sent.\nhello\n"
    assert device._RECORD == []


# --- 9. saved replay files -------------------------------------------------------------------

@pytest.mark.parametrize("kw", [{}, {"status": 500}, {"error": OSError(f"no route to {URL}")}])
def test_address_not_in_saved_files(monkeypatch: pytest.MonkeyPatch, store: dict[tuple[str, str], str],
                                    tmp_path: Path, kw: dict[str, Any]) -> None:
    saved = tmp_path / "saved"
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(saved))
    _fake(monkeypatch, **kw)
    try:
        web.webhook(NAME, "hello")
    except RuntimeError:
        pass
    for f in saved.rglob("*") if saved.exists() else []:
        _secret_absent(str(f.relative_to(tmp_path)))
        if f.is_file():
            _secret_absent(f.read_bytes().decode("utf-8", errors="replace"))


# --- 10. bogo login --webhook / logout --webhook ---------------------------------------------

def test_login_webhook_stores_hidden_address(monkeypatch: pytest.MonkeyPatch,
                                             capsys: pytest.CaptureFixture[str]) -> None:
    s = _fake_keyring(monkeypatch)
    prompts = _answers(monkeypatch, [], [URL])
    assert cli.main(["login", "--webhook", NAME]) == 0
    assert s == {("bogolang", f"webhook:{NAME}"): URL}
    assert len(prompts) == 1
    _secret_absent(*prompts)
    out = capsys.readouterr()
    _secret_absent(out.out, out.err)


def test_login_webhook_keeps_other_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    s = _fake_keyring(monkeypatch)
    s[("bogolang", f"api:{NAME}")] = "tok-EXAMPLE"
    s[("bogolang", NAME)] = "login-EXAMPLE"
    _answers(monkeypatch, [], [URL])
    assert cli.main(["login", "--webhook", NAME]) == 0
    assert s[("bogolang", f"api:{NAME}")] == "tok-EXAMPLE" and s[("bogolang", NAME)] == "login-EXAMPLE"
    assert s[("bogolang", f"webhook:{NAME}")] == URL


@pytest.mark.parametrize("answer", ["", "   ", "http://hooks.example.com/services/T0EXAMPLE/B0EXAMPLE/sEcReT0123456789",
                                    "hooks.example.com/services/T0EXAMPLE/B0EXAMPLE/sEcReT0123456789",
                                    "https://hooks.example.com/services/T0EXAMPLE/B0EXAMPLE/sEcReT 0123456789"])
def test_login_webhook_bad_address(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                   answer: str) -> None:
    s = _fake_keyring(monkeypatch)
    _answers(monkeypatch, [], [answer])
    assert cli.main(["login", "--webhook", NAME]) != 0
    assert s == {}
    out = capsys.readouterr()
    _secret_absent(out.out, out.err, pieces=("T0EXAMPLE", "B0EXAMPLE", "sEcReT", "0123456789"))


@pytest.mark.parametrize("name", ["c net", "a/b", "x:y", "é", "a;b", "../x", "a\\b"])
def test_login_webhook_bad_name(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                name: str) -> None:
    s = _fake_keyring(monkeypatch)
    _answers(monkeypatch, [], [URL])
    assert cli.main(["login", "--webhook", name]) != 0
    assert s == {}
    out = capsys.readouterr()
    _secret_absent(out.out, out.err)
    assert cli.main(["logout", "--webhook", name]) != 0


@pytest.mark.parametrize("name", [NAME, "A.b-c_9"])
def test_login_webhook_good_names(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    s = _fake_keyring(monkeypatch)
    _answers(monkeypatch, [], [URL])
    assert cli.main(["login", "--webhook", name]) == 0
    assert s == {("bogolang", f"webhook:{name}"): URL}


def test_logout_webhook(store: dict[tuple[str, str], str], capsys: pytest.CaptureFixture[str]) -> None:
    store[("bogolang", f"api:{NAME}")] = "tok-EXAMPLE"
    assert cli.main(["logout", "--webhook", NAME]) == 0
    assert store == {("bogolang", f"api:{NAME}"): "tok-EXAMPLE"}
    out = capsys.readouterr()
    assert NAME in out.out
    _secret_absent(out.out, out.err)
    assert cli.main(["logout", "--webhook", NAME]) != 0
    out = capsys.readouterr()
    assert NAME in out.err
    _secret_absent(out.out, out.err)


def test_login_then_webhook_then_logout(monkeypatch: pytest.MonkeyPatch,
                                        capsys: pytest.CaptureFixture[str]) -> None:
    _fake_keyring(monkeypatch)
    _answers(monkeypatch, [], [URL])
    assert cli.main(["login", "--webhook", NAME]) == 0
    f = _fake(monkeypatch)
    web.webhook(NAME, "hello")
    assert f.calls[0]["url"] == URL
    assert cli.main(["logout", "--webhook", NAME]) == 0
    with pytest.raises(RuntimeError, match="bogo login --webhook alerts"):
        web.webhook(NAME, "hello")
    assert len(f.calls) == 1
    out = capsys.readouterr()
    _secret_absent(out.out, out.err)
