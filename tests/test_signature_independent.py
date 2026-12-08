"""Independent tests of the signed release (DESIGN.md 89.11, contract of part 6 of 0.2.0).

Written from the contract alone, before reading the code that implements it. Every expected
value is computed here from the words of the contract: the signed text, the KEYID, the lines of
a .sig file. The keys are made in memory at run time and never written to a file. The release is
served from 127.0.0.1 by a small server of this file, which logs every path asked for.

Where the contract is silent or unclear, the test takes the most natural reading and carries the
comment "contract unclear:".
"""
from __future__ import annotations

import base64
import builtins
import contextlib
import hashlib
import importlib.util
import inspect
import json
import os
import re
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

import bogolang
from bogolang import project
from bogolang import upgrade

from conftest import PROJECT

TOOL = PROJECT / "tools" / "make_release.py"
SYS = "windows-x64.exe" if os.name == "nt" else "linux-x64.run"
OTHER = "linux-x64.run" if os.name == "nt" else "windows-x64.exe"
FIRST = "The signature of this release is not right. Nothing was downloaded."
R_READ = "Its signature file could not be read."
R_LARGE = "Its signature file is too large."
R_KNOWS = "No signature in it is made with a key this Bogolang knows."
R_MATCH = "Its signature does not match."
SUM_WRONG = "does not match its published sum"


# =============================================================================================
# 0. Own helpers: made from the contract, never from the code under test
# =============================================================================================

def raw(priv: Ed25519PrivateKey) -> bytes:
    return priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def my_key_id(public: bytes) -> str:
    """Contract 1: the first 16 hexadecimal letters (small) of the SHA-256 of the 32 raw bytes."""
    return hashlib.sha256(public).hexdigest()[:16]


def my_text(digest: str, name: str) -> bytes:
    """Contract 1: DIGEST in small letters, two spaces, NAME, one line feed, ASCII."""
    return f"{digest.lower()}  {name}\n".encode("ascii")


def my_line(priv: Ed25519PrivateKey, text: bytes, kid: str | None = None) -> str:
    """One line of a .sig: ed25519 KEYID SIGNATURE (standard base64 of the 64 bytes)."""
    kid = my_key_id(raw(priv)) if kid is None else kid
    return f"ed25519 {kid} {base64.b64encode(priv.sign(text)).decode('ascii')}"


def my_keys(*privs: Ed25519PrivateKey) -> dict[str, str]:
    """The shape of KEYS: KEYID to the 32 raw bytes of the public key in standard base64."""
    return {my_key_id(raw(p)): base64.b64encode(raw(p)).decode("ascii") for p in privs}


LINE_SHAPE = re.compile(r"^ed25519 ([0-9a-f]{16}) ([A-Za-z0-9+/]{86}==)$")


def my_check(text: bytes, sig: bytes, keys: dict[str, str]) -> bool:
    """A strict reading of the contract, used to check the files the tool writes."""
    if len(sig) > 4096:
        return False
    try:
        lines = sig.decode("ascii").split("\n")
    except UnicodeDecodeError:
        return False
    for line in lines:
        m = LINE_SHAPE.match(line)
        if not m or m[1] not in keys:
            continue
        try:
            Ed25519PublicKey.from_public_bytes(base64.b64decode(keys[m[1]])).verify(base64.b64decode(m[2]), text)
            return True
        except Exception:
            continue
    return False


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


K1 = Ed25519PrivateKey.generate()
K2 = Ed25519PrivateKey.generate()
K3 = Ed25519PrivateKey.generate()  # never in any KEYS
D1 = sha(b"installer one")
N1 = f"bogolang-0.2.1-{SYS}"
T1 = my_text(D1, N1)


def test_own_helpers_agree() -> None:
    """The own signing and the own checking agree with each other before anything else is trusted."""
    keys = my_keys(K1)
    assert len(my_key_id(raw(K1))) == 16
    assert my_check(T1, my_line(K1, T1).encode() + b"\n", keys)
    assert not my_check(T1, my_line(K3, T1).encode(), keys)
    assert not my_check(T1, my_line(K3, T1, my_key_id(raw(K1))).encode(), keys)
    assert not my_check(my_text(sha(b"x"), N1), my_line(K1, T1).encode(), keys)
    assert LINE_SHAPE.match(my_line(K1, T1))
    assert T1 == (D1 + "  " + N1 + "\n").encode()


# =============================================================================================
# 1. signed_text and key_id
# =============================================================================================

def test_signed_text_exact_bytes() -> None:
    d = "0123456789abcdef" * 4
    assert upgrade.signed_text(d, "bogolang-0.2.1-linux-x64.run") == (d + "  bogolang-0.2.1-linux-x64.run\n").encode("ascii")


def test_signed_text_digest_made_small() -> None:
    d = "0123456789ABCDEF" * 4
    got = upgrade.signed_text(d, N1)
    assert got == ("0123456789abcdef" * 4 + "  " + N1 + "\n").encode("ascii")
    assert got == upgrade.signed_text(d.lower(), N1)
    assert upgrade.signed_text("aBcDeF0123456789" * 4, N1) == my_text("abcdef0123456789" * 4, N1)


def test_signed_text_is_bytes_two_spaces_one_line_feed_nothing_more() -> None:
    got = upgrade.signed_text(D1, N1)
    assert isinstance(got, bytes)
    assert got.count(b"\n") == 1 and got.endswith(b"\n") and b"\r" not in got
    assert got[64:66] == b"  " and got[66:67] != b" "
    assert len(got) == 64 + 2 + len(N1) + 1


def test_signed_text_keeps_the_name_as_given() -> None:
    # contract unclear: only the digest is said to be made small; the name is taken as given.
    assert upgrade.signed_text(D1, "Bogolang-X") == f"{D1}  Bogolang-X\n".encode("ascii")


@pytest.mark.parametrize("priv", [K1, K2, K3])
def test_key_id(priv: Ed25519PrivateKey) -> None:
    got = upgrade.key_id(raw(priv))
    assert got == hashlib.sha256(raw(priv)).hexdigest()[:16]
    assert isinstance(got, str) and re.fullmatch(r"[0-9a-f]{16}", got)


def test_key_id_fixed_value() -> None:
    assert upgrade.key_id(bytes(32)) == hashlib.sha256(bytes(32)).hexdigest()[:16] == "66687aadf862bd77"


def test_keys_of_the_repository_are_public_keys_under_their_own_name() -> None:
    """Contract 2: KEYS holds the 32 raw bytes of each public key in base64, under its KEYID. It was
    empty until the owner made his key (DESIGN.md 89.35); it holds one or two keys, never many."""
    assert isinstance(upgrade.KEYS, dict) and 1 <= len(upgrade.KEYS) <= 2
    for name, value in upgrade.KEYS.items():
        public = base64.b64decode(value, validate=True)
        assert len(public) == 32 and name == hashlib.sha256(public).hexdigest()[:16]


# =============================================================================================
# 2. verify with own keys and own signatures
# =============================================================================================

def _v(text: bytes, sig: bytes | str, keys: dict[str, str] | None) -> bool:
    got = upgrade.verify(text, sig.encode("latin-1") if isinstance(sig, str) else sig, keys)
    assert got is True or got is False, f"verify must give a bool, gave {got!r}"
    return got


KEYS1 = my_keys(K1)
RIGHT = my_line(K1, T1)
WRONG_KNOWN = my_line(K3, T1, my_key_id(raw(K1)))  # the KEYID of K1, the signature of K3
UNKNOWN = my_line(K3, T1)


def test_verify_right_signature() -> None:
    assert _v(T1, RIGHT + "\n", KEYS1)
    assert _v(T1, RIGHT, KEYS1)  # no line feed at the end of the file


def test_verify_wrong_digest() -> None:
    assert not _v(my_text(sha(b"another"), N1), RIGHT + "\n", KEYS1)


def test_verify_wrong_name() -> None:
    assert not _v(my_text(D1, f"bogolang-0.2.2-{SYS}"), RIGHT + "\n", KEYS1)
    assert not _v(my_text(D1, f"bogolang-0.2.1-{OTHER}"), RIGHT + "\n", KEYS1)


@pytest.mark.parametrize("where", [0, 10, 63, 64, 65, 70, len(T1) - 2, len(T1) - 1])
def test_verify_one_sign_of_the_text_changed(where: int) -> None:
    bad = bytearray(T1)
    bad[where] = ord("0") if bad[where] != ord("0") else ord("1")
    assert not _v(bytes(bad), RIGHT + "\n", KEYS1)


def test_verify_text_cut_or_longer() -> None:
    assert not _v(T1[:-1], RIGHT + "\n", KEYS1)
    assert not _v(T1 + b"\n", RIGHT + "\n", KEYS1)
    assert not _v(T1.replace(b"  ", b" "), RIGHT + "\n", KEYS1)
    assert not _v(T1.upper(), RIGHT + "\n", KEYS1)


def test_verify_key_not_in_keys() -> None:
    assert not _v(T1, UNKNOWN + "\n", KEYS1)


def test_verify_known_keyid_with_signature_of_another_key() -> None:
    assert not _v(T1, WRONG_KNOWN + "\n", KEYS1)


def test_verify_right_line_after_wrong_lines() -> None:
    sig = "\n".join([WRONG_KNOWN, UNKNOWN, "rubbish", "", "ed25519 x y", RIGHT]) + "\n"
    assert _v(T1, sig, KEYS1)


def test_verify_right_line_before_wrong_lines() -> None:
    sig = "\n".join([RIGHT, WRONG_KNOWN, UNKNOWN, "rubbish", ""]) + "\n"
    assert _v(T1, sig, KEYS1)


def test_verify_two_known_keys() -> None:
    both = my_keys(K1, K2)
    assert _v(T1, my_line(K2, T1) + "\n", both)
    assert _v(T1, my_line(K1, T1) + "\n", both)
    assert _v(T1, my_line(K1, T1) + "\n" + my_line(K2, T1) + "\n", both)
    assert not _v(T1, UNKNOWN + "\n", both)


def test_verify_two_lines_of_which_one_key_is_known() -> None:
    assert _v(T1, my_line(K2, T1) + "\n" + RIGHT + "\n", KEYS1)
    assert _v(T1, RIGHT + "\n" + my_line(K2, T1) + "\n", KEYS1)


def test_verify_keys_empty() -> None:
    assert not _v(T1, RIGHT + "\n", {})


def test_verify_default_keys_is_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not _v(T1, RIGHT + "\n", None)  # KEYS is empty in the repository
    monkeypatch.setitem(upgrade.KEYS, my_key_id(raw(K1)), KEYS1[my_key_id(raw(K1))])
    assert upgrade.verify(T1, (RIGHT + "\n").encode()) is True
    assert upgrade.verify(T1, (UNKNOWN + "\n").encode()) is False


B64 = RIGHT.split(" ")[2]
KID1 = my_key_id(raw(K1))


@pytest.mark.parametrize("sig", [
    pytest.param(b"", id="empty"),
    pytest.param(b"\n\n\n", id="empty lines"),
    pytest.param(RIGHT[: len(RIGHT) // 2].encode(), id="cut in the middle"),
    pytest.param(RIGHT[:-3].encode() + b"\n", id="cut near the end"),
    pytest.param(f"ed25519 {KID1} !!!!not*base64!!!!".encode(), id="not base64"),
    pytest.param(f"ed25519 {KID1} {base64.b64encode(K1.sign(T1)[:63]).decode()}".encode(), id="63 bytes"),
    pytest.param(f"ed25519 {KID1} {base64.b64encode(K1.sign(T1) + b'x').decode()}".encode(), id="65 bytes"),
    pytest.param(f"ed25519 {KID1} {base64.b64encode(K1.sign(T1) * 2).decode()}".encode(), id="128 bytes"),
    pytest.param(f"ed25519 {KID1} ".encode(), id="no signature"),
    pytest.param(f"ed25519 {KID1}".encode(), id="two parts"),
    pytest.param(f"ed25519 {KID1} {B64} extra".encode(), id="four parts"),
    pytest.param(b"\xff\xfe\x00\x80" * 50, id="bytes not ascii"),
    pytest.param(RIGHT.replace(" ", "\xa0", 1).encode("latin-1"), id="not ascii space"),
    pytest.param(RIGHT.replace(" ", "\t").encode(), id="tabs"),
    pytest.param(RIGHT.replace(" ", "\t", 1).encode(), id="one tab"),
    pytest.param(RIGHT.replace(" ", "  ").encode(), id="two spaces"),
    pytest.param(RIGHT.replace("ed25519", "ED25519").encode(), id="capitals"),
    pytest.param(RIGHT.replace("ed25519", "ed448").encode(), id="other word"),
    pytest.param(RIGHT.replace("ed25519", "rsa").encode(), id="rsa"),
    pytest.param(("x" + RIGHT).encode(), id="word glued in front"),
    pytest.param(RIGHT.replace(KID1, KID1.upper()).encode(), id="keyid in capitals"),
    pytest.param(RIGHT.replace(KID1, KID1[:15]).encode(), id="keyid 15"),
    pytest.param(RIGHT.replace(KID1, hashlib.sha256(raw(K1)).hexdigest()).encode(), id="keyid 64"),
    pytest.param(f"ed25519 {KID1} {base64.b64encode(bytes(64)).decode()}".encode(), id="zero signature"),
    pytest.param(f"ed25519 {KID1} {base64.b64encode(raw(K1) * 2).decode()}".encode(), id="key in place of signature"),
])
def test_verify_strange_sig_is_false(sig: bytes) -> None:
    """Each of these must give False and never raise. The tab and the two spaces: the contract says
    'One space between the three parts', so a tab is a line of another shape and is passed over.
    contract unclear: a tab in place of a space, a KEYID in capitals, and an ED25519 in capitals are
    read as 'a line of another shape' (passed over), by the words 'one space', '(small)' and
    'another word than ed25519'."""
    assert not _v(T1, sig, KEYS1)
    assert not _v(T1, sig, my_keys(K1, K2))


def test_verify_crlf_line_ends() -> None:
    # contract unclear: a CRLF line end. The contract speaks of lines; a line ended by CRLF is
    # read as a line, so the right line is taken.
    assert _v(T1, RIGHT + "\r\n", KEYS1)
    assert _v(T1, UNKNOWN + "\r\n" + RIGHT + "\r\n", KEYS1)


def test_verify_spaces_around() -> None:
    # contract unclear: spaces before or after a line. Both readings are safe (the signature
    # must still be right), so only "no raise and a bool" is required here.
    _v(T1, " " + RIGHT + " \n", KEYS1)
    _v(T1, RIGHT + "   \n", KEYS1)
    # A wrong line stays wrong whatever is around it.
    assert not _v(T1, " " + UNKNOWN + " \n", KEYS1)


def test_verify_non_ascii_line_next_to_right_line() -> None:
    # contract unclear: whether one non-ASCII line makes the whole file refused or is passed over.
    _v(T1, RIGHT.encode() + b"\n\xff\xfe\n", KEYS1)
    _v(T1, b"\xc3\xa9\n" + RIGHT.encode() + b"\n", KEYS1)


def _padded(size: int) -> bytes:
    """A .sig of exactly `size` bytes: the right line first, then empty lines."""
    head = (RIGHT + "\n").encode()
    return head + b"\n" * (size - len(head))


def test_verify_large_sig_refused() -> None:
    """Contract 1 places the rule in the format of the file: 'A .sig file larger than 4096 bytes
    is refused unread', and contract 6.1 lists 'a .sig of 5000 bytes' under 'sign and verify'.
    contract unclear: the rule is read as holding in verify too."""
    assert not _v(T1, _padded(5000), KEYS1)
    assert not _v(T1, _padded(4097), KEYS1)
    big = (RIGHT + "\n") * 80  # right lines only, more than 4096 bytes
    assert len(big) > 4096 and not _v(T1, big, KEYS1)


def test_verify_4096_bytes_taken() -> None:
    """Only LARGER than 4096 is refused."""
    assert _v(T1, _padded(4096), KEYS1)


def test_verify_never_raises_on_mutations() -> None:
    """Each sign of a right line replaced by others, and random bytes: never raises."""
    import random

    rnd = random.Random(20261126)
    base = (RIGHT + "\n").encode()
    for i in range(len(base)):
        for c in (b" ", b"\n", b"\x00", b"=", b"\xff", b"A"):
            _v(T1, base[:i] + c + base[i + 1:], KEYS1)
    for _ in range(300):
        _v(T1, bytes(rnd.randrange(256) for _ in range(rnd.randrange(200))), KEYS1)


def test_verify_broken_entry_in_keys_does_not_raise() -> None:
    # contract unclear: keys are trusted input; a broken entry next to a good one is read as passed over.
    keys = dict(KEYS1)
    keys[my_key_id(raw(K3))] = "!!not base64!!"
    _v(T1, UNKNOWN + "\n" + RIGHT + "\n", keys)


# =============================================================================================
# 3. fetch against a release served from 127.0.0.1
# =============================================================================================

class _Served:
    def __init__(self, files: dict[str, bytes], status: dict[str, int]) -> None:
        self.files = files
        self.status = status
        self.log: list[str] = []
        self.lock = threading.Lock()
        self.base = ""

    def asked(self) -> list[str]:
        with self.lock:
            return [p.rsplit("/", 1)[-1] for p in self.log]


@contextlib.contextmanager
def served(files: dict[str, bytes], status: dict[str, int] | None = None) -> Iterator[_Served]:
    """A release under /rel on 127.0.0.1, in a thread, with a log of every path asked for."""
    state = _Served(files, status or {})

    class Handler(BaseHTTPRequestHandler):
        timeout = 20

        def do_GET(self) -> None:
            with state.lock:
                state.log.append(self.path)
            name = self.path.split("?", 1)[0]
            name = name[len("/rel/"):] if name.startswith("/rel/") else "\x00"
            code = state.status.get(name)
            if code is None and name not in state.files:
                code = 404
            if code is not None:
                self.send_response(code)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = state.files[name]
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        state.base = f"http://127.0.0.1:{server.server_address[1]}/rel"
        yield state
    finally:
        stopper = threading.Thread(target=server.shutdown, daemon=True)
        stopper.start()
        stopper.join(timeout=10)
        server.server_close()
        thread.join(timeout=10)


def release(version: str = "0.2.1", body: bytes = b"the installer of the test\n" * 50,
            sig: bytes | None = None, extra: dict[str, bytes] | None = None,
            listed_digest: str | None = None) -> dict[str, bytes]:
    """The files of a release as the real one will be: SHA256SUMS naming the installers, the
    source, and the .sig files themselves."""
    name = f"bogolang-{version}-{SYS}"
    digest = listed_digest or sha(body)
    if sig is None:
        sig = (my_line(K1, my_text(digest, name)) + "\n").encode()
    other = f"bogolang-{version}-{OTHER}"
    files = {name: body, name + ".sig": sig, other: b"other system", "binutils-2.45.tar.xz": b"source"}
    files.update(extra or {})
    lines = [f"{digest}  {name}"] + [f"{sha(v)}  {k}" for k, v in sorted(files.items()) if k != name]
    files["SHA256SUMS"] = ("\n".join(lines) + "\n").encode("ascii")
    return files


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[..., None]:
    """Set the releases address, the version of this Bogolang, and KEYS for one test."""
    for name in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setenv("BOGOLANG_HOME", str(tmp_path / "home"))

    def setup(base: str, mine: str = "0.1.9", keys: dict[str, str] | None = None) -> None:
        monkeypatch.setenv("BOGO_RELEASES", base)
        monkeypatch.setattr(bogolang, "__version__", mine)
        if hasattr(upgrade, "mine"):
            monkeypatch.setattr(upgrade, "mine", lambda: tuple(int(x) for x in mine.split(".")))
        for k in list(upgrade.KEYS):
            monkeypatch.delitem(upgrade.KEYS, k)
        # In place, so that a default bound when verify was made still sees the test key.
        for k, v in (KEYS1 if keys is None else keys).items():
            monkeypatch.setitem(upgrade.KEYS, k, v)

    return setup


def _left(folder: Path, name: str) -> list[str]:
    """Files of the folder that are the installer or a part of it (the .sig is not one)."""
    if not folder.exists():
        return []
    return [f.name for f in folder.iterdir() if f.name.startswith(name) and f.name != name + ".sig"]


def refused(srv: _Served, folder: Path, reason: str, version: str = "0.2.1") -> None:
    name = f"bogolang-{version}-{SYS}"
    with pytest.raises(upgrade.UpgradeError) as e:
        upgrade.fetch(folder)
    # contract unclear: 'followed, on the same line, by one short reason' is read as one space between.
    assert str(e.value) == f"{FIRST} {reason}"
    assert name not in srv.asked(), f"the installer was requested: {srv.log}"
    assert _left(folder, name) == []


def test_fetch_right_signature(env: Callable[..., None], tmp_path: Path) -> None:
    files = release()
    name = f"bogolang-0.2.1-{SYS}"
    with served(files) as srv:
        env(srv.base)
        got = upgrade.fetch(tmp_path / "f")
        asked = srv.asked()
    assert got is not None
    version, file = got
    assert version == (0, 2, 1)
    assert Path(file) == tmp_path / "f" / name and Path(file).read_bytes() == files[name]
    assert asked[0] == "SHA256SUMS"
    assert name + ".sig" in asked and name in asked
    assert asked.index(name + ".sig") < asked.index(name), f"the .sig must come BEFORE the installer: {asked}"
    assert f"bogolang-0.2.1-{OTHER}" not in asked


def test_fetch_right_signature_with_two_keys_one_known(env: Callable[..., None], tmp_path: Path) -> None:
    name = f"bogolang-0.2.1-{SYS}"
    body = b"two keys"
    t = my_text(sha(body), name)
    files = release(body=body, sig=(my_line(K3, t) + "\n" + my_line(K1, t) + "\n").encode())
    with served(files) as srv:
        env(srv.base, keys=my_keys(K1, K2))
        got = upgrade.fetch(tmp_path / "f")
    assert got is not None and Path(got[1]).read_bytes() == body


def test_fetch_missing_sig(env: Callable[..., None], tmp_path: Path) -> None:
    files = release()
    del files[f"bogolang-0.2.1-{SYS}.sig"]  # the list still names it: the server answers 404
    with served(files) as srv:
        env(srv.base)
        refused(srv, tmp_path / "f", R_READ)
        assert f"bogolang-0.2.1-{SYS}.sig" in srv.asked()


def test_fetch_sig_server_error(env: Callable[..., None], tmp_path: Path) -> None:
    with served(release(), {f"bogolang-0.2.1-{SYS}.sig": 500}) as srv:
        env(srv.base)
        refused(srv, tmp_path / "f", R_READ)


def test_fetch_wrong_sig(env: Callable[..., None], tmp_path: Path) -> None:
    name = f"bogolang-0.2.1-{SYS}"
    body = b"wrong sig"
    with served(release(body=body, sig=(my_line(K3, my_text(sha(body), name), KID1) + "\n").encode())) as srv:
        env(srv.base)
        refused(srv, tmp_path / "f", R_MATCH)


def test_fetch_sig_of_unknown_key(env: Callable[..., None], tmp_path: Path) -> None:
    name = f"bogolang-0.2.1-{SYS}"
    body = b"unknown key"
    with served(release(body=body, sig=(my_line(K3, my_text(sha(body), name)) + "\n").encode())) as srv:
        env(srv.base)
        refused(srv, tmp_path / "f", R_KNOWS)


@pytest.mark.parametrize("sig", [b"", b"rubbish\n", b"\xff\xfe\n"])
def test_fetch_sig_with_no_line(env: Callable[..., None], tmp_path: Path, sig: bytes) -> None:
    # contract unclear: an empty or strange .sig names no known key: read as the reason 'No signature in it ...'.
    with served(release(sig=sig)) as srv:
        env(srv.base)
        refused(srv, tmp_path / "f", R_KNOWS)


@pytest.mark.parametrize("size", [5000, 4097, 200_000])
def test_fetch_sig_too_large(env: Callable[..., None], tmp_path: Path, size: int) -> None:
    name = f"bogolang-0.2.1-{SYS}"
    body = b"large sig"
    line = (my_line(K1, my_text(sha(body), name)) + "\n").encode()
    with served(release(body=body, sig=line + b"\n" * (size - len(line)))) as srv:
        env(srv.base)
        refused(srv, tmp_path / "f", R_LARGE)


def test_fetch_sig_of_4096_bytes_taken(env: Callable[..., None], tmp_path: Path) -> None:
    name = f"bogolang-0.2.1-{SYS}"
    body = b"sig of the limit"
    line = (my_line(K1, my_text(sha(body), name)) + "\n").encode()
    with served(release(body=body, sig=line + b"\n" * (4096 - len(line)))) as srv:
        env(srv.base)
        got = upgrade.fetch(tmp_path / "f")
    assert got is not None and Path(got[1]).read_bytes() == body


def test_fetch_keys_empty_refuses_right_signature(env: Callable[..., None], tmp_path: Path) -> None:
    with served(release()) as srv:
        env(srv.base, keys={})
        refused(srv, tmp_path / "f", R_KNOWS)


def test_fetch_right_sig_but_installer_does_not_match_sum(env: Callable[..., None], tmp_path: Path) -> None:
    name = f"bogolang-0.2.1-{SYS}"
    listed = sha(b"what was signed")
    files = release(body=b"what is served instead", listed_digest=listed)
    with served(files) as srv:
        env(srv.base)
        with pytest.raises(upgrade.UpgradeError) as e:
            upgrade.fetch(tmp_path / "f")
        asked = srv.asked()
    assert SUM_WRONG in str(e.value)
    assert asked.index(name + ".sig") < asked.index(name)
    assert not (tmp_path / "f" / name).exists()


def test_fetch_look_fetches_only_the_list(env: Callable[..., None], tmp_path: Path) -> None:
    files = release()
    del files[f"bogolang-0.2.1-{SYS}.sig"]  # not even there: look verifies nothing
    with served(files) as srv:
        env(srv.base)
        got = upgrade.fetch(tmp_path / "f", look=True)
        asked = srv.asked()
    assert got is not None and got[0] == (0, 2, 1)
    assert asked == ["SHA256SUMS"]


def test_fetch_look_with_keys_empty(env: Callable[..., None], tmp_path: Path) -> None:
    with served(release()) as srv:
        env(srv.base, keys={})
        got = upgrade.fetch(tmp_path / "f", look=True)
        assert srv.asked() == ["SHA256SUMS"]
    assert got is not None and got[0] == (0, 2, 1)


def test_fetch_already_newest(env: Callable[..., None], tmp_path: Path) -> None:
    with served(release()) as srv:
        env(srv.base, mine="0.2.1")
        assert upgrade.fetch(tmp_path / "f") is None
        assert srv.asked() == ["SHA256SUMS"]


def test_fetch_older_release_with_right_signature_not_taken(env: Callable[..., None], tmp_path: Path) -> None:
    with served(release(version="0.4.0")) as srv:
        env(srv.base, mine="0.5.0")
        assert upgrade.fetch(tmp_path / "f") is None
        assert upgrade.fetch(tmp_path / "f", look=True) is None
        assert srv.asked() == ["SHA256SUMS", "SHA256SUMS"]
    assert _left(tmp_path / "f", "bogolang-0.4.0") == []


def test_fetch_sums_name_the_sig_files(env: Callable[..., None], tmp_path: Path) -> None:
    """The .sig lines of SHA256SUMS, before and after the installer line, are passed over."""
    name = f"bogolang-0.2.1-{SYS}"
    files = release()
    sums = files["SHA256SUMS"].decode().splitlines()
    sig_line = f"{sha(files[name + '.sig'])}  {name}.sig"
    assert sig_line in sums
    sums.remove(sig_line)
    # also a .sig named for a newer version, and one with the * of binary mode
    new_sig = f"{sha(b'x')}  bogolang-9.9.9-{SYS}.sig"
    files["SHA256SUMS"] = ("\n".join([sig_line, new_sig, f"{sha(b'y')} *bogolang-9.9.8-{SYS}.sig"] + sums) + "\n").encode()
    with served(files) as srv:
        env(srv.base)
        got = upgrade.fetch(tmp_path / "f")
        asked = srv.asked()
    assert got is not None and got[0] == (0, 2, 1) and Path(got[1]).name == name
    assert not any("9.9." in a for a in asked)


def test_fetch_newer_version_under_installer_signed_for_another_name(env: Callable[..., None], tmp_path: Path) -> None:
    """An attacker takes a genuine signed installer of 0.2.1 and serves it as 0.3.0: refused."""
    body = b"genuine installer of 0.2.1"
    genuine = (my_line(K1, my_text(sha(body), f"bogolang-0.2.1-{SYS}")) + "\n").encode()
    with served(release(version="0.3.0", body=body, sig=genuine)) as srv:
        env(srv.base)
        refused(srv, tmp_path / "f", R_MATCH, version="0.3.0")


def test_fetch_installer_of_other_system_signature_refused(env: Callable[..., None], tmp_path: Path) -> None:
    body = b"installer"
    other_sig = (my_line(K1, my_text(sha(body), f"bogolang-0.2.1-{OTHER}")) + "\n").encode()
    with served(release(body=body, sig=other_sig)) as srv:
        env(srv.base)
        refused(srv, tmp_path / "f", R_MATCH)


def test_fetch_newest_unsigned_does_not_fall_back(env: Callable[..., None], tmp_path: Path) -> None:
    """The newest installer is taken (contract 3.1); its missing .sig stops the upgrade."""
    files = release()
    newer = f"bogolang-0.3.0-{SYS}"
    files[newer] = b"newer, unsigned"
    files["SHA256SUMS"] += f"{sha(files[newer])}  {newer}\n".encode()
    with served(files) as srv:
        env(srv.base)
        refused(srv, tmp_path / "f", R_READ, version="0.3.0")
        assert f"bogolang-0.2.1-{SYS}" not in srv.asked()


# =============================================================================================
# 4. No back door
# =============================================================================================

DOORS = ("BOGO_KEYS", "BOGO_RELEASE_KEY", "BOGO_NO_VERIFY", "BOGO_SKIP_SIGNATURE", "BOGO_INSECURE", "BOGO_TEST_KEY")
PUB1 = base64.b64encode(raw(K1)).decode()
DOOR_VALUES = ["1", PUB1, f"{KID1}:{PUB1}", f"{KID1}={PUB1}", json.dumps({KID1: PUB1}), raw(K1).hex()]


@pytest.mark.parametrize("value", DOOR_VALUES)
def test_no_environment_variable_opens_a_door(env: Callable[..., None], tmp_path: Path,
                                              monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    for name in DOORS:
        monkeypatch.setenv(name, value)
    with served(release()) as srv:
        env(srv.base, keys={})
        refused(srv, tmp_path / "f", R_KNOWS)
    assert upgrade.verify(T1, (RIGHT + "\n").encode()) is False


@pytest.mark.parametrize("value", ["1", f"{KID1}:{PUB1}", json.dumps({KID1: PUB1})])
def test_no_environment_variable_at_import(value: str, tmp_path: Path) -> None:
    """A door read when the module is imported: a fresh process with every name set."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("BOGO_")}
    env.update({name: value for name in DOORS})
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(PROJECT), env.get("PYTHONPATH")]))
    env["BOGOLANG_HOME"] = str(tmp_path / "home")
    prog = ("import sys\nfrom bogolang import upgrade\n"
            "print(len(upgrade.KEYS), upgrade.verify(bytes.fromhex(sys.argv[1]), bytes.fromhex(sys.argv[2])))\n")
    p = subprocess.run([sys.executable, "-c", prog, T1.hex(), (RIGHT + "\n").encode().hex()], env=env,
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120, cwd=tmp_path)
    assert p.returncode == 0, p.stderr
    # no key came in by a variable: the keys are those written in the repository, and the test key is refused
    assert p.stdout.split() == [str(len(upgrade.KEYS)), "False"] and KID1 not in upgrade.KEYS


# =============================================================================================
# 5. The command bogo upgrade
# =============================================================================================

def _cli(*args: str) -> int:
    from bogolang import cli

    return cli.main(list(args))


def test_command_check_with_no_sig_on_the_server(env: Callable[..., None], capsys: pytest.CaptureFixture[str]) -> None:
    files = release()
    for k in [k for k in files if k.endswith(".sig")]:
        del files[k]
    with served(files) as srv:
        env(srv.base)
        rc = _cli("upgrade", "--check")
        asked = srv.asked()
    out = capsys.readouterr().out
    assert rc == 1
    assert "Bogolang 0.2.1 is published. This one is 0.1.9. Type: bogo upgrade" in out
    assert asked == ["SHA256SUMS"]


def test_command_check_already_newest(env: Callable[..., None], capsys: pytest.CaptureFixture[str]) -> None:
    with served(release()) as srv:
        env(srv.base, mine="0.2.1")
        assert _cli("upgrade", "--check") == 0
    assert "Bogolang 0.2.1 is the newest version." in capsys.readouterr().out


def _no_install(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[object]:
    started: list[object] = []
    monkeypatch.setattr(project, "install_dir", lambda *a, **k: tmp_path)
    monkeypatch.setattr(upgrade, "start", lambda *a, **k: started.append(a) or 0)

    def no_keyboard(*a: object) -> str:
        raise EOFError

    monkeypatch.setattr(builtins, "input", no_keyboard)
    return started


def test_command_good_download_line(env: Callable[..., None], monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                    capsys: pytest.CaptureFixture[str]) -> None:
    started = _no_install(monkeypatch, tmp_path)
    with served(release()) as srv:
        env(srv.base)
        rc = _cli("upgrade")
    out = capsys.readouterr().out
    assert rc == 0 and started == []
    m = re.search(r"^Bogolang 0\.2\.1 is downloaded\. Its signature and its sum are right: (.+)$", out, re.M)
    assert m, out
    assert Path(m[1].strip()).name == f"bogolang-0.2.1-{SYS}"
    assert "Nothing was installed." in out


def test_command_refused_exit_2(env: Callable[..., None], monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                capsys: pytest.CaptureFixture[str]) -> None:
    started = _no_install(monkeypatch, tmp_path)
    with served(release()) as srv:
        env(srv.base, keys={})
        rc = _cli("upgrade", "--yes")
        asked = srv.asked()
    err = capsys.readouterr().err
    assert rc == 2 and started == []
    assert f"{FIRST} {R_KNOWS}" in err
    assert f"bogolang-0.2.1-{SYS}" not in asked


# =============================================================================================
# 6. tools/make_release.py
# =============================================================================================

INSTALLERS = [f"bogolang-0.2.1-{SYS}", f"bogolang-0.2.1-{OTHER}"]


def _release_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "rel"
    folder.mkdir()
    (folder / INSTALLERS[0]).write_bytes(b"installer A\n" * 1000)
    (folder / INSTALLERS[1]).write_bytes(b"installer B\n" * 900)
    (folder / "binutils-2.45.tar.xz").write_bytes(b"source of binutils")
    return folder


def _sums(folder: Path) -> dict[str, str]:
    text = (folder / "SHA256SUMS").read_bytes().decode("ascii")
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = re.fullmatch(r"([0-9a-f]{64})  (\S+)", line)
        assert m, f"a line of SHA256SUMS of another shape: {line!r}"
        out[m[2]] = m[1]
    return out


SPY = '''\
import os
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError, PasswordSetError


class Spy(KeyringBackend):
    """Stands in for the protected store: logs every use, holds nothing."""
    priority = 1

    def _log(self, what):
        with open(os.environ["SPY_LOG"], "a", encoding="utf-8") as f:
            f.write(what + "\\n")

    def get_password(self, service, username):
        self._log(f"get {service} {username}")
        return None

    def get_credential(self, service, username):
        self._log(f"credential {service} {username}")
        return None

    def set_password(self, service, username, password):
        self._log(f"set {service} {username}")
        raise PasswordSetError("spy")

    def delete_password(self, service, username):
        self._log(f"delete {service} {username}")
        raise PasswordDeleteError("spy")
'''


def _tool(tmp_path: Path, *args: str, stdin_text: str | None = None) -> tuple[subprocess.CompletedProcess[str], str]:
    """Run the tool as a subprocess: standard input not a terminal, the store replaced by a spy."""
    spy_dir = tmp_path / "spy"
    spy_dir.mkdir(exist_ok=True)
    (spy_dir / "spy_ring.py").write_text(SPY, encoding="utf-8")
    log = tmp_path / "spy.log"
    env = {k: v for k, v in os.environ.items() if not k.startswith("BOGO_")}
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(spy_dir), str(PROJECT), env.get("PYTHONPATH")]))
    env["PYTHON_KEYRING_BACKEND"] = "spy_ring.Spy"
    env["SPY_LOG"] = str(log)
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOGOLANG_HOME"] = str(tmp_path / "home")
    p = subprocess.run([sys.executable, str(TOOL), *args], env=env, cwd=tmp_path,
                       input=stdin_text, stdin=None if stdin_text is not None else subprocess.DEVNULL,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    return p, (log.read_text(encoding="utf-8") if log.exists() else "")


def _no_key_material(text: str, *privs: Ed25519PrivateKey, strict: bool = True) -> None:
    """Nothing in the output looks like a key of 32 bytes or more: base64 or hex, or a PEM block.
    Not strict: where sums and signatures may rightly be printed, only the private keys given are looked for."""
    if strict:
        assert not re.search(r"[A-Za-z0-9+/]{43,}", text), text
        assert not re.search(r"[0-9a-fA-F]{64,}", text), text
    assert "PRIVATE KEY" not in text
    for priv in privs:
        b = priv.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
        assert base64.b64encode(b).decode()[:20] not in text and b.hex()[:20] not in text


def test_tool_plain_run(tmp_path: Path) -> None:
    folder = _release_folder(tmp_path)
    p, spied = _tool(tmp_path, str(folder))
    assert p.returncode == 0, p.stdout + p.stderr
    sums = _sums(folder)
    files = sorted(f.name for f in folder.iterdir() if f.name != "SHA256SUMS")
    assert sorted(sums) == files
    for name, digest in sums.items():
        assert sha((folder / name).read_bytes()) == digest
    assert not list(folder.glob("*.sig"))
    # contract unclear: the exact words; read as one line that holds 'not signed'.
    said = [line for line in (p.stdout + p.stderr).splitlines() if "not signed" in line.lower()]
    assert len(said) == 1, p.stdout + p.stderr
    assert spied == "", f"the plain run used the protected store: {spied}"


def test_tool_sign_through_main_without_stored_key(tmp_path: Path) -> None:
    """--sign as the owner would type it, with the store replaced by a spy that holds nothing:
    it looks under the service and name of the contract, fails, and writes no .sig."""
    folder = _release_folder(tmp_path)
    p, spied = _tool(tmp_path, "--sign", str(folder))
    assert p.returncode != 0, p.stdout + p.stderr  # contract unclear: the code for a missing key is not given
    assert not list(folder.glob("*.sig"))
    assert "bogolang-release" in spied and "signing-key" in spied, spied
    assert not re.search(r"^(set|delete)", spied, re.M), spied
    _no_key_material(p.stdout + p.stderr)


@pytest.mark.parametrize("args, stdin_text", [
    (["--new-key"], None),
    (["--new-key"], "y\n"),
    (["--export-key", "{out}"], None),
    (["--export-key", "{out}"], "export\n"),
])
def test_tool_owner_commands_refuse_without_terminal(tmp_path: Path, args: list[str], stdin_text: str | None) -> None:
    """--new-key and --export-key refuse when the standard input is not a terminal, print no key
    material and do not touch the protected store. Never run with --replace."""
    out = tmp_path / "outside" / "key.txt"
    out.parent.mkdir()
    args = [a.replace("{out}", str(out)) for a in args]
    assert "--replace" not in args
    p, spied = _tool(tmp_path, *args, stdin_text=stdin_text)
    # contract unclear: the exit code of a refusal is not given; read as not 0.
    assert p.returncode != 0, p.stdout + p.stderr
    assert spied == "", f"the protected store was touched: {spied}"
    assert not out.exists()
    _no_key_material(p.stdout + p.stderr)


# --- --sign through the function of the tool that takes the key as an argument ----------------

KEY_NAMES = {"key", "private", "private_key", "signing_key", "priv", "secret"}
FOLDER_NAMES = {"folder", "path", "directory", "dir", "release", "where", "root"}


class _StoreSpy:
    def __init__(self) -> None:
        self.used: list[str] = []

    def __getattr__(self, name: str) -> Callable[..., Any]:
        def spy(*a: object, **k: object) -> Any:
            self.used.append(name)
            raise AssertionError(f"the protected store was used: {name}")
        return spy


def _load_tool(monkeypatch: pytest.MonkeyPatch) -> tuple[ModuleType, _StoreSpy]:
    """The tool as a module, with the store library replaced by a spy before it is loaded."""
    import keyring
    import keyring.core

    spy = _StoreSpy()
    for mod in (keyring, keyring.core):
        for name in ("get_password", "set_password", "delete_password", "get_credential"):
            monkeypatch.setattr(mod, name, getattr(spy, name), raising=False)
        monkeypatch.setattr(mod, "get_keyring", lambda: spy, raising=False)
    spec = importlib.util.spec_from_file_location("make_release_under_test", TOOL)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, spy


def _sign_function(module: ModuleType) -> tuple[Callable[..., Any], str, str]:
    """contract unclear: the contract says 'the functions of the tool take the key as an argument
    (an object of cryptography)' but does not name the function that signs a folder. It is looked
    for by its signature: a function of the tool with one parameter for the key (annotated as a
    private key of cryptography, or named as a key) and one for the folder, every other parameter
    having a default; when more than one fits, the one whose name holds 'sign'. When none or several
    fit, the test fails and says what it found: it does not guess further."""
    seen: list[str] = []
    found: list[tuple[str, Callable[..., Any], str, str]] = []
    for name, f in vars(module).items():
        if not inspect.isfunction(f) or f.__module__ != module.__name__:
            continue
        params = list(inspect.signature(f).parameters.values())
        seen.append(f"{name}({', '.join(f'{p.name}: {p.annotation}' for p in params)})")
        keyp = [p for p in params if "PrivateKey" in str(p.annotation) or p.name in KEY_NAMES]
        rest = [p for p in params if p not in keyp]
        folderp = [p for p in rest if "Path" in str(p.annotation) or p.name in FOLDER_NAMES]
        others = [p for p in rest if p not in folderp and p.default is p.empty]
        if len(keyp) == 1 and len(folderp) == 1 and not others:
            found.append((name, f, keyp[0].name, folderp[0].name))
    pick = [x for x in found if "sign" in x[0].lower()] or found
    if len(pick) != 1:
        pytest.fail("Could not find ONE function of tools/make_release.py that signs a folder with a key "
                    f"given as an argument. Fitting: {[x[0] for x in found]}. Functions seen: {seen}")
    name, f, key_name, folder_name = pick[0]

    def call(folder: Path, key: Ed25519PrivateKey) -> Any:
        return f(**{folder_name: folder, key_name: key})

    call.__name__ = name
    return call, key_name, folder_name


def test_tool_sign_function_writes_right_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                               capsys: pytest.CaptureFixture[str]) -> None:
    module, spy = _load_tool(monkeypatch)
    sign, _, _ = _sign_function(module)
    folder = _release_folder(tmp_path)
    for k in list(upgrade.KEYS):
        monkeypatch.delitem(upgrade.KEYS, k)
    monkeypatch.setitem(upgrade.KEYS, KID1, PUB1)
    result = sign(folder, K1)
    assert result in (None, 0, True) or not isinstance(result, (int, bool)), f"{sign.__name__} gave {result!r}"
    out = capsys.readouterr()
    assert spy.used == []
    sigs = sorted(f.name for f in folder.glob("*.sig"))
    assert sigs == sorted(n + ".sig" for n in INSTALLERS), sigs  # each installer, and nothing else
    sums = _sums(folder)
    every = sorted(f.name for f in folder.iterdir() if f.name != "SHA256SUMS")
    assert sorted(sums) == every, "SHA256SUMS must name every file of the folder, the .sig files included"
    for name, digest in sums.items():
        assert sha((folder / name).read_bytes()) == digest, name
    for name in INSTALLERS:
        data = (folder / (name + ".sig")).read_bytes()
        text = data.decode("ascii")
        lines = text.split("\n")
        assert lines[-1] == "" and len(lines) == 2 or len(lines) == 1, f"one line: {text!r}"
        m = LINE_SHAPE.match(lines[0])
        assert m and m[1] == KID1, lines[0]
        signed = my_text(sha((folder / name).read_bytes()), name)
        assert signed == (f"{sums[name]}  {name}\n").encode()  # the line of SHA256SUMS is the signed text
        assert my_check(signed, data, {KID1: PUB1})
        assert not my_check(my_text(sums[name], INSTALLERS[0] if name != INSTALLERS[0] else INSTALLERS[1]), data, {KID1: PUB1})
    _no_key_material(out.out + out.err, K1, strict=False)
    priv = K1.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    for f in tmp_path.rglob("*"):
        if f.is_file():
            body = f.read_bytes()
            assert priv not in body and base64.b64encode(priv) not in body and priv.hex().encode() not in body, f


@pytest.mark.parametrize("keys", [{}, my_keys(K2)], ids=["keys empty", "another key"])
def test_tool_sign_function_fails_when_key_not_in_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                       capsys: pytest.CaptureFixture[str], keys: dict[str, str]) -> None:
    module, spy = _load_tool(monkeypatch)
    sign, _, _ = _sign_function(module)
    folder = _release_folder(tmp_path)
    for k in list(upgrade.KEYS):
        monkeypatch.delitem(upgrade.KEYS, k)
    for k, v in keys.items():
        monkeypatch.setitem(upgrade.KEYS, k, v)
    # contract unclear: the contract gives the exit code 1 of the tool; a function may return 1,
    # end with SystemExit(1) or raise. All three are taken as the failure.
    said = ""
    failed = False
    try:
        result = sign(folder, K1)
        failed = result == 1
    except SystemExit as e:
        failed = e.code == 1
        said = str(e.code)
    except Exception as e:
        failed = True
        said = str(e)
    out = capsys.readouterr()
    said += out.out + out.err
    assert failed, f"{sign.__name__} did not fail with the key not in KEYS: {said}"
    assert "KEYS" in said, f"the message must say the public key is not in KEYS: {said!r}"
    assert not list(folder.glob("*.sig")), "the .sig files must be removed"
    assert spy.used == []
    _no_key_material(said, K1, strict=False)
