"""http_get, Reply and `bogo login --api` (DESIGN.md 26.1 and 26.2), tested from the contract.

No test contacts any host: web._fetch is replaced in every test by a function that fails it,
and the tests that need an answer replace it again with a fake that records its calls.
"""
from __future__ import annotations

import http.client
import inspect
import io
import json
import sys
import types
import urllib.error
import urllib.parse
import urllib.request
import urllib.response
from pathlib import Path
from typing import Any

import pytest

from bogolang import cli, device, web
from bogolang.units import Duration
from bogolang.web import Reply, http_get

TOKEN = "tok-EXAMPLE-0123456789abcdef"
API = "https://api.example.com"


# --- fixtures --------------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-17T03:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(web, "_warned", set())

    def no_network(*a: object, **k: object) -> None:
        raise AssertionError("a test reached the real web._fetch")

    monkeypatch.setattr(web, "_fetch", no_network)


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


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str], str]:
    s = _fake_keyring(monkeypatch)
    s[("bogolang", "api:nms")] = TOKEN
    return s


class Fake:
    """Stands in for web._fetch: records each call and gives a fixed answer or raises."""

    def __init__(self, status: int = 200, text: str = "[]", headers: dict[str, str] | None = None,
                 error: BaseException | None = None) -> None:
        self.status, self.text, self.headers, self.error = status, text, headers or {}, error
        self.calls: list[dict[str, Any]] = []

    def __call__(self, url: str, headers: dict[str, str], verify: bool, seconds: float) -> tuple[int, str, dict[str, str]]:
        self.calls.append({"url": url, "headers": dict(headers), "verify": verify, "seconds": seconds})
        if self.error is not None:
            raise self.error
        return self.status, self.text, dict(self.headers)


def _fake(monkeypatch: pytest.MonkeyPatch, **kw: Any) -> Fake:
    f = Fake(**kw)
    monkeypatch.setattr(web, "_fetch", f)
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


def _no_token(*texts: object) -> None:
    for t in texts:
        assert TOKEN not in str(t)


# --- 1. bogo login --api / logout --api ------------------------------------------------------

def test_login_api_stores_hidden_token(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    store = _fake_keyring(monkeypatch)
    prompts = _answers(monkeypatch, [], [TOKEN])
    assert cli.main(["login", "--api", "nms"]) == 0
    assert store == {("bogolang", "api:nms"): TOKEN}
    assert len(prompts) == 1
    out = capsys.readouterr()
    _no_token(out.out, out.err)


@pytest.mark.parametrize("empty", ["", "   "])
def test_login_api_empty_stores_nothing(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                        empty: str) -> None:
    store = _fake_keyring(monkeypatch)
    _answers(monkeypatch, [], [empty])
    assert cli.main(["login", "--api", "nms"]) != 0
    assert store == {}
    assert "nothing stored" in capsys.readouterr().err.lower()


def test_logout_api(store: dict[tuple[str, str], str], capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["logout", "--api", "nms"]) == 0
    assert store == {}
    assert "nms" in capsys.readouterr().out
    assert cli.main(["logout", "--api", "nms"]) != 0
    err = capsys.readouterr().err
    assert "nms" in err and "no token" in err.lower()


@pytest.mark.parametrize("name", ["c net", "a/b", "x:y", "é", "a;b", "../x", "a\\b"])
def test_login_api_bad_name(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], name: str) -> None:
    store = _fake_keyring(monkeypatch)
    _answers(monkeypatch, [], [TOKEN])
    assert cli.main(["login", "--api", name]) != 0
    assert store == {}
    out = capsys.readouterr()
    _no_token(out.out, out.err)
    assert cli.main(["logout", "--api", name]) != 0


@pytest.mark.parametrize("name", ["nms", "A.b-c_9"])
def test_login_api_good_names(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    store = _fake_keyring(monkeypatch)
    _answers(monkeypatch, [], [TOKEN])
    assert cli.main(["login", "--api", name]) == 0
    assert store == {("bogolang", f"api:{name}"): TOKEN}


def test_plain_login_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _fake_keyring(monkeypatch)
    monkeypatch.setattr(device, "_ASKED", {})
    _answers(monkeypatch, ["netops"], ["pw-example", ""])
    assert cli.main(["login", "ops"]) == 0
    assert set(store) == {("bogolang", "ops")}
    assert cli.main(["logout", "ops"]) == 0 and store == {}


def test_snmp_login_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _fake_keyring(monkeypatch)
    _answers(monkeypatch, ["2c"], ["community-example"])
    assert cli.main(["login", "--snmp"]) == 0
    assert json.loads(store[("bogolang", "snmp:default")]) == {"version": "2c", "community": "community-example"}
    assert cli.main(["logout", "--snmp"]) == 0 and store == {}


def test_mail_login_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _fake_keyring(monkeypatch)
    _answers(monkeypatch, ["smtp.example.com", "ssl", "", "bot", "noc@example.com"], ["mail-pw-example"])
    assert cli.main(["login", "--mail"]) == 0
    assert set(store) == {("bogolang", "mail:default")}
    assert cli.main(["logout", "--mail"]) == 0 and store == {}


# --- 2. http_get -----------------------------------------------------------------------------

def test_token_sent_as_bearer(monkeypatch: pytest.MonkeyPatch, store: dict[tuple[str, str], str]) -> None:
    f = _fake(monkeypatch)
    http_get(f"{API}/v1/devices", token="nms")
    (call,) = f.calls
    auth = {k.lower(): v for k, v in call["headers"].items()}["authorization"]
    assert auth == f"Bearer {TOKEN}"
    assert call["url"] == f"{API}/v1/devices"
    assert call["verify"] is True and call["seconds"] == 10


def test_no_token_no_header(monkeypatch: pytest.MonkeyPatch) -> None:
    f = _fake(monkeypatch)
    http_get(f"{API}/v1/devices")
    assert "authorization" not in {k.lower() for k in f.calls[0]["headers"]}


def test_timeout_passed_in_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    f = _fake(monkeypatch)
    http_get(f"{API}/x", timeout=Duration(2, "min"))
    assert f.calls[0]["seconds"] == 120


def test_missing_token_says_login(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_keyring(monkeypatch)
    f = _fake(monkeypatch)
    with pytest.raises(RuntimeError, match="bogo login --api nms"):
        http_get(f"{API}/x", token="nms")
    assert f.calls == []


def test_params_added(monkeypatch: pytest.MonkeyPatch) -> None:
    f = _fake(monkeypatch)
    r = http_get(f"{API}/v1/devices", params={"site": "A B", "n": "5"})
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(f.calls[0]["url"]).query)
    assert q == {"site": ["A B"], "n": ["5"]}
    assert r.url == f.calls[0]["url"]


def test_params_keep_existing_query(monkeypatch: pytest.MonkeyPatch) -> None:
    f = _fake(monkeypatch)
    http_get(f"{API}/v1/devices?page=2", params={"n": "5"})
    parts = urllib.parse.urlsplit(f.calls[0]["url"])
    assert parts.path == "/v1/devices"
    assert urllib.parse.parse_qs(parts.query) == {"page": ["2"], "n": ["5"]}


@pytest.mark.parametrize("url", ["ftp://api.example.com/x", "file:///etc/passwd", "api.example.com/x",
                                 "javascript:alert(1)", "", "https://", "gopher://api.example.com/"])
def test_only_http_and_https(monkeypatch: pytest.MonkeyPatch, store: dict[tuple[str, str], str], url: str) -> None:
    f = _fake(monkeypatch)
    with pytest.raises(ValueError):
        http_get(url, token="nms")
    assert f.calls == []


@pytest.mark.parametrize("url", ["http://api.example.com/x", "HTTPS://api.example.com/x"])
def test_http_and_https_accepted(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    f = _fake(monkeypatch)
    assert http_get(url).status == 200
    assert len(f.calls) == 1


# --- 3. Reply --------------------------------------------------------------------------------

def _reply(data: object) -> Reply:
    return Reply(200, data if isinstance(data, str) else json.dumps(data), f"{API}/x")


def test_reply_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake(monkeypatch, status=200, text='{"a": 1}')
    r = http_get(f"{API}/x")
    assert (r.status, r.text, r.url) == (200, '{"a": 1}', f"{API}/x")


def test_rows_plain_list() -> None:
    rows = _reply([{"name": "R1", "up": True, "down": False, "note": None, "n": 3, "f": 1.5}]).rows()
    (row,) = rows
    assert row.name == "R1" and row["name"] == "R1"
    assert (row.up, row.down, row.note, row.n, row.f) == ("true", "false", "", "3", "1.5")


def test_rows_nested_is_compact_json() -> None:
    (row,) = _reply([{"tags": [1, 2], "loc": {"x": 1}}]).rows()
    assert row.tags == "[1,2]" and row.loc == '{"x":1}'


def test_rows_nested_is_json_text() -> None:
    (row,) = _reply([{"tags": ["a", "b"], "loc": {"x": 1}}]).rows()
    assert json.loads(row.tags) == ["a", "b"] and json.loads(row.loc) == {"x": 1}


def test_rows_key_and_dotted_path() -> None:
    assert _reply({"items": [{"a": "1"}]}).rows("items")[0].a == "1"
    assert _reply({"data": {"items": [{"a": "2"}]}}).rows("data.items")[0]["a"] == "2"


def test_value_path() -> None:
    r = _reply({"a": {"b": [{"c": "x"}, {"c": 7}]}, "t": True, "z": None})
    assert r.value("a.b.0.c") == "x"
    assert r.value("a.b.1.c") == "7"
    assert r.value("t") == "true" and r.value("z") == ""


def test_not_json() -> None:
    r = _reply("<html>oops</html>")
    for call in (r.rows, lambda: r.rows("items"), lambda: r.value("a")):
        with pytest.raises(ValueError, match="not JSON"):
            call()


@pytest.mark.parametrize("data", [{"a": 1}, [1, 2], '"x"', [{"a": 1}, 2]])
def test_rows_not_a_list_of_objects(data: object) -> None:
    with pytest.raises(ValueError, match="not a list of objects"):
        _reply(data).rows()


def test_missing_path_names_what_is_there() -> None:
    r = _reply({"items": [{"a": 1}], "meta": {}})
    with pytest.raises(ValueError) as e:
        r.rows("things")
    assert "things" in str(e.value) and "items" in str(e.value) and "meta" in str(e.value)
    with pytest.raises(ValueError) as e:
        r.value("items.5.a")
    assert "1" in str(e.value)
    with pytest.raises(ValueError) as e:
        r.value("items.0.b")
    assert "a" in str(e.value)
    with pytest.raises(ValueError):
        r.value("items.0.a.deeper")


# --- 4. errors -------------------------------------------------------------------------------

@pytest.mark.parametrize("status,words", [(400, ""), (500, ""), (401, "token"), (403, "not allowed"),
                                          (404, "Nothing"), (429, "Too many")])
def test_status_errors(monkeypatch: pytest.MonkeyPatch, status: int, words: str) -> None:
    _fake(monkeypatch, status=status, text="server said no")
    with pytest.raises(RuntimeError) as e:
        http_get(f"{API}/x")
    assert str(status) in str(e.value) and words in str(e.value)


def test_explained_statuses_differ_from_plain(monkeypatch: pytest.MonkeyPatch) -> None:
    def msg(status: int) -> str:
        _fake(monkeypatch, status=status)
        with pytest.raises(RuntimeError) as e:
            http_get(f"{API}/x")
        return str(e.value).replace(str(status), "")
    plain = msg(418)
    for s in (401, 403, 404, 429):
        assert len(msg(s)) > len(plain)


def test_399_is_not_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake(monkeypatch, status=304, text="")
    assert http_get(f"{API}/x").status == 304


@pytest.mark.parametrize("error", [urllib.error.URLError("no route"), TimeoutError(), ConnectionResetError(),
                                   OSError("dns failed")])
def test_network_failure(monkeypatch: pytest.MonkeyPatch, error: BaseException) -> None:
    _fake(monkeypatch, error=error)
    with pytest.raises(RuntimeError, match="api.example.com/x"):
        http_get(f"{API}/x")


def test_network_failure_value_error(monkeypatch: pytest.MonkeyPatch) -> None:
    # http.client raises a plain ValueError for a header it refuses
    _fake(monkeypatch, error=ValueError("Invalid header value"))
    with pytest.raises(RuntimeError, match="api.example.com/x"):
        http_get(f"{API}/x")


def test_network_failure_runtime_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake(monkeypatch, error=RuntimeError("connection pool broken"))
    with pytest.raises(RuntimeError, match="api.example.com/x"):
        http_get(f"{API}/x")


# --- 5. the token never appears --------------------------------------------------------------

@pytest.mark.parametrize("error", [urllib.error.URLError(f"bad header Bearer {TOKEN}"),
                                   RuntimeError(f"echo {TOKEN}"), ValueError(f"header {TOKEN} too long"),
                                   OSError(f"x {TOKEN}")])
def test_token_hidden_in_raised_errors(monkeypatch: pytest.MonkeyPatch, store: dict[tuple[str, str], str],
                                       error: BaseException) -> None:
    _fake(monkeypatch, error=error)
    with pytest.raises(Exception) as e:
        http_get(f"{API}/x", token="nms")
    _no_token(e.value, repr(e.value), *e.value.args)
    _no_token(*[(r.device, r.command, r.error) for r in device._RECORD])
    import traceback
    _no_token("".join(traceback.format_exception(e.value)))


def test_token_hidden_when_error_shows_it_escaped(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _fake_keyring(monkeypatch)
    odd = TOKEN + "\nrest"
    store[("bogolang", "api:nms")] = odd
    # the exact error http.client.HTTPConnection.putheader raises for this header
    _fake(monkeypatch, error=ValueError(f"Invalid header value {('Bearer ' + odd).encode()!r}"))
    with pytest.raises(Exception) as e:
        http_get(f"{API}/x", token="nms")
    _no_token(e.value)


@pytest.mark.parametrize("status", [401, 403, 500])
def test_token_hidden_when_server_echoes_it(monkeypatch: pytest.MonkeyPatch, store: dict[tuple[str, str], str],
                                            status: int) -> None:
    _fake(monkeypatch, status=status, text=f'{{"error": "token {TOKEN} refused"}}')
    with pytest.raises(RuntimeError) as e:
        http_get(f"{API}/x", token="nms")
    _no_token(e.value, repr(e.value))
    _no_token(*[(r.command, r.error) for r in device._RECORD])


def test_token_not_in_repr(monkeypatch: pytest.MonkeyPatch, store: dict[tuple[str, str], str]) -> None:
    _fake(monkeypatch, text='[{"a": 1}]')
    r = http_get(f"{API}/x", token="nms")
    _no_token(repr(r), str(r), repr(r.rows()))


def test_token_not_in_saved_replay(monkeypatch: pytest.MonkeyPatch, store: dict[tuple[str, str], str],
                                   tmp_path: Path) -> None:
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path / "saved"))
    _fake(monkeypatch, text="[]", headers={"Content-Type": "application/json", "X-Echo": TOKEN})
    http_get(f"{API}/x", token="nms")
    files = list((tmp_path / "saved").rglob("*"))
    assert any(f.is_file() for f in files)
    for f in files:
        if f.is_file():
            _no_token(f.read_text(encoding="utf-8"))
        _no_token(f.name)


@pytest.mark.parametrize("status", [200, 401])
def test_token_not_in_saved_replay_when_echoed(monkeypatch: pytest.MonkeyPatch, store: dict[tuple[str, str], str],
                                               tmp_path: Path, status: int) -> None:
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path / "saved"))
    _fake(monkeypatch, status=status, text=f'{{"headers": {{"Authorization": "Bearer {TOKEN}"}}}}')
    try:
        http_get(f"{API}/anything", token="nms")
    except RuntimeError:
        pass
    for f in (tmp_path / "saved").rglob("*.json"):
        _no_token(f.read_text(encoding="utf-8"))


def test_token_not_sent_to_another_host_on_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    """Runs the real _fetch with urllib's HTTP and HTTPS handlers replaced: nothing leaves this computer."""
    seen: list[tuple[str, dict[str, str]]] = []

    def answer(req: urllib.request.Request, code: int, location: str = "") -> urllib.response.addinfourl:
        msg = http.client.HTTPMessage()
        if location:
            msg["Location"] = location
        resp = urllib.response.addinfourl(io.BytesIO(b"[]"), msg, req.full_url, code)
        resp.msg = "Found" if location else "OK"  # type: ignore[attr-defined]
        return resp

    def fake_open(self: object, req: urllib.request.Request) -> urllib.response.addinfourl:
        headers = {k.lower(): v for k, v in req.header_items()}
        seen.append((req.host, headers))
        if req.host == "api.example.com" and req.selector == "/x":
            return answer(req, 302, "https://other.example.net/landing")
        if req.host == "api.example.com" and req.selector == "/moved":
            return answer(req, 302, "https://api.example.com/here")
        return answer(req, 200)

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", fake_open)
    monkeypatch.setattr(urllib.request.HTTPHandler, "http_open", fake_open)
    # the choice made in web.py (main session): a redirect to another host is not followed at all
    with pytest.raises(RuntimeError, match="another address"):
        _REAL_FETCH(f"{API}/x", {"Authorization": f"Bearer {TOKEN}"}, True, 5.0)
    assert [h for h, _ in seen] == ["api.example.com"]  # the other host was never contacted
    # a redirect on the same host is followed
    seen.clear()
    assert _REAL_FETCH(f"{API}/moved", {"Authorization": f"Bearer {TOKEN}"}, True, 5.0)[0] == 200
    assert [h for h, _ in seen] == ["api.example.com", "api.example.com"]


_REAL_FETCH = web._fetch  # captured at import, before any fixture replaces it


# --- 6. verify=False -------------------------------------------------------------------------

def test_verify_false_warns_once_per_host(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    f = _fake(monkeypatch)
    http_get(f"{API}/a", verify=False)
    http_get(f"{API}/b", verify=False, params={"x": "1"})
    http_get("https://other.example.net/c", verify=False)
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if line.strip()]
    assert len(lines) == 2
    assert "api.example.com" in lines[0] and "other.example.net" in lines[1]
    assert all("certificate" in line for line in lines)
    assert [c["verify"] for c in f.calls] == [False, False, False]


def test_verify_true_is_silent(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _fake(monkeypatch)
    http_get(f"{API}/a")
    out = capsys.readouterr()
    assert out.err == "" and out.out == ""


# --- 7. replay -------------------------------------------------------------------------------

def _save(monkeypatch: pytest.MonkeyPatch, folder: Path, url: str, params: dict[str, str] | None,
          text: str) -> None:
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(folder))
    _fake(monkeypatch, text=text)
    http_get(url, params=params)
    monkeypatch.delenv("BOGO_SAVE_REPLAY")


def test_replay_reads_without_network_or_keyring(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    folder = tmp_path / "saved"
    _save(monkeypatch, folder, f"{API}/v1/devices", {"b": "2", "a": "1"}, '[{"name": "R1"}]')
    saved = [json.loads(p.read_text(encoding="utf-8")) for p in (folder / "web").glob("*.json")]
    assert len(saved) == 1 and {"status", "text", "headers"} <= set(saved[0])

    def no_keyring(*a: object) -> None:
        raise AssertionError("the keyring was read in a replay")
    kr = types.ModuleType("keyring")
    setattr(kr, "get_password", no_keyring)
    monkeypatch.setitem(sys.modules, "keyring", kr)
    monkeypatch.setattr(web, "_fetch", Fake(error=AssertionError("sent in a replay")))
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    r = http_get(f"{API}/v1/devices", token="nothing-stored", params={"a": "1", "b": "2"})
    assert r.rows()[0].name == "R1"


def test_replay_missing_names_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    with pytest.raises(RuntimeError) as e:
        http_get(f"{API}/v1/devices")
    assert str(tmp_path / "web") in str(e.value) and ".json" in str(e.value)


def test_replay_hand_written_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    folder = tmp_path / "saved"
    _save(monkeypatch, folder, f"{API}/v1/x", None, "[]")
    (f,) = (folder / "web").glob("*.json")
    f.write_text(json.dumps({"status": 200, "text": '{"a": {"b": "hi"}}', "headers": {}}), encoding="utf-8")
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    assert http_get(f"{API}/v1/x").value("a.b") == "hi"


@pytest.mark.parametrize("one,two", [
    ((f"{API}/v1/a", None), (f"{API}/v1/b", None)),
    ((f"{API}/v1/a", {"n": "1"}), (f"{API}/v1/a", {"n": "2"})),
    ((f"{API}/v1/a", None), (f"{API}/v1/a", {"n": "1"})),
    ((f"{API}/v1/a?x=1", None), (f"{API}/v1/a?x=2", None)),
])
def test_different_requests_different_files(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                            one: tuple[str, dict[str, str] | None],
                                            two: tuple[str, dict[str, str] | None]) -> None:
    folder = tmp_path / "saved"
    _save(monkeypatch, folder, one[0], one[1], '"one"')
    _save(monkeypatch, folder, two[0], two[1], '"two"')
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    assert http_get(one[0], params=one[1]).text == '"one"'
    assert http_get(two[0], params=two[1]).text == '"two"'


@pytest.mark.parametrize("one,two", [
    ("http://api.example.com/v1/a", "https://api.example.com/v1/a"),
    (f"{API}/v1/a-b", f"{API}/v1/a_b"),
    (f"{API}/v1/Items", f"{API}/v1/items"),
    ("https://api.example.com:8443/x", "https://api.example.com/8443/x"),
])
def test_different_requests_never_share_a_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                               one: str, two: str) -> None:
    folder = tmp_path / "saved"
    _save(monkeypatch, folder, one, None, '"one"')
    _save(monkeypatch, folder, two, None, '"two"')
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    assert http_get(one).text == '"one"'
    assert http_get(two).text == '"two"'


# --- 8. run record ---------------------------------------------------------------------------

def test_record_ok_and_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake(monkeypatch)
    http_get(f"{API}/v1/a", params={"n": "1"})
    _fake(monkeypatch, status=404)
    with pytest.raises(RuntimeError):
        http_get(f"{API}/v1/b")
    _fake(monkeypatch, error=TimeoutError())
    with pytest.raises(RuntimeError):
        http_get("https://other.example.net/c")
    rec = device._RECORD
    assert [(r.device, r.command, r.ok) for r in rec] == [
        ("api.example.com", f"GET {API}/v1/a?n=1", True),
        ("api.example.com", f"GET {API}/v1/b", False),
        ("other.example.net", "GET https://other.example.net/c", False),
    ]
    assert rec[0].error == "" and "404" in rec[1].error and rec[2].error


def test_record_replay_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    with pytest.raises(RuntimeError):
        http_get(f"{API}/v1/a")
    (r,) = device._RECORD
    assert r.ok is False and r.error and r.command == f"GET {API}/v1/a"


# --- 9. only reading -------------------------------------------------------------------------

def test_fetch_always_uses_get() -> None:
    src = inspect.getsource(_REAL_FETCH)
    methods = [m.strip("'\"") for m in __import__("re").findall(r"method\s*=\s*([^,)\s]+)", src)]
    assert methods == ['GET']
    assert "data=" not in src.replace(" ", "")
    for verb in ("POST", "PUT", "PATCH", "DELETE"):
        assert verb not in src


def test_no_write_verbs_offered() -> None:
    public = [n for n in dir(web) if not n.startswith("_")]
    for n in public:
        assert not any(v in n.lower() for v in ("post", "put", "patch", "delete", "send")), n
    # webhook is the one thing that sends (DESIGN.md 29.4): one text, to one stored address
    assert set(web.__all__) == {"Reply", "http_get", "webhook"}
    params = inspect.signature(http_get).parameters
    assert list(params) == ["url", "token", "params", "verify", "timeout"]
    assert "method" not in inspect.signature(web.request).parameters
