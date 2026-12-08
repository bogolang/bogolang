"""tools/make_release.py: the sums and the signatures of a release (DESIGN.md 89.11).

Every key here is made in memory at run time and never written in the repository. The protected
store of the system is never touched: the tool's way to it is replaced by a stand-in.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import io
import os
from pathlib import Path
from types import ModuleType

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from bogolang import upgrade

REPO = Path(__file__).resolve().parent.parent
END = "windows-x64.exe" if os.name == "nt" else "linux-x64.run"
OTHER = "linux-x64.run" if os.name == "nt" else "windows-x64.exe"


def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("make_release", REPO / "tools" / "make_release.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def raw(key: Ed25519PrivateKey) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def keys(key: Ed25519PrivateKey) -> dict[str, str]:
    return {hashlib.sha256(raw(key)).hexdigest()[:16]: base64.b64encode(raw(key)).decode("ascii")}


class Store:
    """A stand-in for the keyring module: a dict in memory."""

    def __init__(self, held: dict[tuple[str, str], str] | None = None) -> None:
        self.held = dict(held or {})

    def get_password(self, service: str, name: str) -> str | None:
        return self.held.get((service, name))

    def set_password(self, service: str, name: str, value: str) -> None:
        self.held[(service, name)] = value


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    f = tmp_path / "release"
    f.mkdir()
    for name, data in ((f"bogolang-0.2.0-{END}", b"one"), (f"bogolang-0.2.0-{OTHER}", b"two"), ("binutils-2.44.tar.xz", b"src")):
        (f / name).write_bytes(data)
    return f


def test_sign_writes_a_sig_for_each_installer_then_the_sums_over_every_file(folder: Path) -> None:
    key = Ed25519PrivateKey.generate()
    t = tool()
    sigs = t.sign(folder, key, keys(key))
    installers = sorted([f"bogolang-0.2.0-{END}", f"bogolang-0.2.0-{OTHER}"])
    assert [s.name for s in sigs] == [f"{n}.sig" for n in installers]
    files = sorted(f.name for f in folder.iterdir() if f.name != "SHA256SUMS")
    lines = (folder / "SHA256SUMS").read_bytes().decode("ascii").split("\n")
    assert lines[-1] == "" and lines[:-1] == [f"{hashlib.sha256((folder / n).read_bytes()).hexdigest()}  {n}" for n in files]
    assert len(files) == 5  # the two installers, their two .sig files, binutils
    kid = next(iter(keys(key)))
    for n in installers:
        sig = (folder / f"{n}.sig").read_bytes()
        assert sig.startswith(f"ed25519 {kid} ".encode()) and sig.endswith(b"\n") and sig.count(b"\n") == 1
        text = upgrade.signed_text(hashlib.sha256((folder / n).read_bytes()).hexdigest(), n)
        assert upgrade.verify(text, sig, keys(key))
        key.public_key().verify(base64.b64decode(sig.split()[2]), text)  # the same, without Bogolang's code
    # the lines of the .sig files are passed over by bogo upgrade
    assert upgrade.newest((folder / "SHA256SUMS").read_text(encoding="ascii")) == (
        (0, 2, 0), f"bogolang-0.2.0-{END}", hashlib.sha256(b"one").hexdigest())


def test_sign_fails_when_the_key_is_not_in_keys(folder: Path) -> None:
    key = Ed25519PrivateKey.generate()
    t = tool()
    for known in (None, keys(Ed25519PrivateKey.generate())):  # None: the keys of the repository, which do not hold this one
        with pytest.raises(t.ReleaseError, match="is not in KEYS"):
            t.sign(folder, key, known)
        assert sorted(f.name for f in folder.iterdir()) == sorted(["binutils-2.44.tar.xz", f"bogolang-0.2.0-{END}", f"bogolang-0.2.0-{OTHER}"])


def test_the_command_sign_with_the_stored_key(folder: Path, monkeypatch: pytest.MonkeyPatch,
                                              capsys: pytest.CaptureFixture[str]) -> None:
    key = Ed25519PrivateKey.generate()
    private = base64.b64encode(key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                                 serialization.NoEncryption())).decode("ascii")
    t = tool()
    monkeypatch.setattr(t, "_keyring", lambda: Store({("bogolang-release", "signing-key"): private}))
    assert t.main(["--sign", str(folder)]) == 1  # KEYS is empty
    out = capsys.readouterr()
    assert "is not in KEYS" in out.err and private not in out.out + out.err
    assert not list(folder.glob("*.sig"))
    monkeypatch.setattr(upgrade, "KEYS", keys(key))
    assert t.main(["--sign", str(folder)]) == 0
    out = capsys.readouterr()
    assert "signed: 2 installers" in out.out and private not in out.out + out.err and len(list(folder.glob("*.sig"))) == 2
    monkeypatch.setattr(t, "_keyring", lambda: Store())
    assert t.main(["--sign", str(folder)]) == 1 and "No signing key is stored" in capsys.readouterr().err


def test_the_sums_only_say_the_release_is_not_signed(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    t = tool()
    assert t.main([str(folder)]) == 0
    out = capsys.readouterr().out
    assert "This release is not signed" in out and "warning" not in out
    assert not list(folder.glob("*.sig"))


def test_the_owner_commands_refuse_without_a_terminal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    t = tool()
    monkeypatch.setattr(t, "_keyring", lambda: pytest.fail("the store was reached"))
    monkeypatch.setattr("sys.stdin", io.StringIO("export\n"))
    for args in (["--new-key"], ["--new-key", "--replace"], ["--export-key", str(tmp_path / "k.pem")]):
        assert t.main(args) == 1
        assert "standard input is not a terminal" in capsys.readouterr().err
    assert not (tmp_path / "k.pem").exists()


SPY = '''import os
import keyring.backend


class Spy(keyring.backend.KeyringBackend):
    priority = 1

    def _log(self, what):
        with open(os.environ["SPY_LOG"], "a") as f:
            f.write(what + "\\n")

    def get_password(self, service, name):
        self._log("get")
        return None

    def set_password(self, service, name, value):
        self._log("set")

    def delete_password(self, service, name):
        self._log("delete")
'''


def test_the_null_device_and_a_pipe_are_not_a_terminal(tmp_path: Path) -> None:
    """On Windows isatty() is True for the null device. The tool must still refuse, before the store."""
    import subprocess
    import sys

    (tmp_path / "spy_store.py").write_text(SPY, encoding="utf-8")
    log = tmp_path / "spy.log"
    env = {**os.environ, "PYTHONPATH": str(tmp_path), "PYTHON_KEYRING_BACKEND": "spy_store.Spy", "SPY_LOG": str(log)}
    # the spy must be the store of these processes, so that a fault reaches it and never the real one
    r = subprocess.run([sys.executable, "-c", "import keyring; print(type(keyring.get_keyring()).__name__)"],
                       env=env, capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "Spy", r.stdout + r.stderr
    copy = tmp_path / "copy.pem"  # a right file, so that only the guard can stop --import-key
    copy.write_bytes(pem(Ed25519PrivateKey.generate()))
    for args in (["--new-key"], ["--export-key", str(tmp_path / "k.pem")], ["--import-key", str(copy)]):
        for how in ({"stdin": subprocess.DEVNULL}, {"input": "export\n"}):  # the null device, then a pipe
            r = subprocess.run([sys.executable, str(REPO / "tools" / "make_release.py"), *args], env=env,
                               capture_output=True, text=True, timeout=60, **how)  # type: ignore[call-overload]
            assert r.returncode == 1 and "standard input is not a terminal" in r.stderr, (args, how, r.stdout, r.stderr)
    assert not log.exists() and not (tmp_path / "k.pem").exists()  # the store was never reached


def test_new_key_prints_only_the_public_half_and_keeps_a_stored_key(monkeypatch: pytest.MonkeyPatch,
                                                                     capsys: pytest.CaptureFixture[str]) -> None:
    t = tool()
    store = Store()
    monkeypatch.setattr(t, "_keyring", lambda: store)
    monkeypatch.setattr(t, "_is_console", lambda: True)
    assert t.main(["--new-key"]) == 0
    out = capsys.readouterr().out
    private = store.held[("bogolang-release", "signing-key")]
    key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(private))
    (kid, public), = keys(key).items()
    assert f"Its KEYID is {kid}." in out and f'"{kid}": "{public}",' in out and private not in out
    assert t.main(["--new-key"]) == 1 and "already stored" in capsys.readouterr().err
    assert store.held[("bogolang-release", "signing-key")] == private
    assert t.main(["--new-key", "--replace"]) == 0
    assert store.held[("bogolang-release", "signing-key")] != private


def test_export_key_asks_for_the_word_and_refuses_a_place_in_bogolang(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                      capsys: pytest.CaptureFixture[str]) -> None:
    t = tool()
    key = Ed25519PrivateKey.generate()
    private = base64.b64encode(key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                                 serialization.NoEncryption())).decode("ascii")
    monkeypatch.setattr(t, "_keyring", lambda: Store({("bogolang-release", "signing-key"): private}))
    monkeypatch.setattr(upgrade.project, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(t, "_is_console", lambda: True)
    outside = tmp_path / "offline"
    outside.mkdir()
    monkeypatch.setattr("sys.stdin", io.StringIO("no\n"))
    assert t.main(["--export-key", str(outside / "k.pem")]) == 1 and not (outside / "k.pem").exists()
    monkeypatch.setattr("sys.stdin", io.StringIO("export\n"))
    assert t.main(["--export-key", str(outside / "k.pem")]) == 0
    got = serialization.load_pem_private_key((outside / "k.pem").read_bytes(), password=None)
    assert isinstance(got, Ed25519PrivateKey) and raw(got) == raw(key)
    assert private not in capsys.readouterr().out
    monkeypatch.setattr("sys.stdin", io.StringIO("export\n"))
    assert t.main(["--export-key", str(outside / "k.pem")]) == 1  # never over a file that exists
    capsys.readouterr()
    for place in (REPO / "k.pem", REPO / "tools" / "k.pem", tmp_path / "home" / "k.pem"):
        monkeypatch.setattr("sys.stdin", io.StringIO("export\n"))
        assert t.main(["--export-key", str(place)]) == 1, place
        assert "The key is not written there." in capsys.readouterr().err
        assert not place.exists()
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    assert "git repository" in t.refused_place(tmp_path / "repo" / "sub" / "k.pem")
    assert t.refused_place(outside / "other.pem") == ""


def pem(key: Ed25519PrivateKey) -> bytes:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


def test_import_key_puts_back_the_exported_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                capsys: pytest.CaptureFixture[str]) -> None:
    t = tool()
    key = Ed25519PrivateKey.generate()
    copy = tmp_path / "offline" / "k.pem"
    copy.parent.mkdir()
    t.export_key(copy, key)
    before = copy.read_bytes()
    store = Store()
    monkeypatch.setattr(t, "_keyring", lambda: store)
    monkeypatch.setattr(t, "_is_console", lambda: True)
    assert t.main(["--import-key", str(copy)]) == 0
    out = capsys.readouterr()
    assert t.stored_key().public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw) == raw(key)
    (kid, public), = keys(key).items()
    assert f"Its KEYID is {kid}." in out.out and f'"{kid}": "{public}",' in out.out
    private = store.held[("bogolang-release", "signing-key")]
    secret_parts = [private, *before.decode("ascii").splitlines()[1:-1]]
    assert not any(p in out.out + out.err for p in secret_parts)  # nothing of the private key is shown
    assert copy.read_bytes() == before  # the file is not changed
    # a key is stored: refused without --replace, taken with it
    other = tmp_path / "offline" / "other.pem"
    other.write_bytes(pem(Ed25519PrivateKey.generate()))
    assert t.main(["--import-key", str(other)]) == 1 and "already stored" in capsys.readouterr().err
    assert store.held[("bogolang-release", "signing-key")] == private
    assert t.main(["--import-key", str(other), "--replace"]) == 0
    assert store.held[("bogolang-release", "signing-key")] != private


@pytest.mark.parametrize("content", [
    b"", b"not a key at all, this text must not be shown\n", b"\xff\xfe\x00\x80" * 50,
    b"-----BEGIN PRIVATE KEY-----\nTUlOVVMgVEhJUyBNVVNUIE5PVCBCRSBTSE9XTg==\n-----END PRIVATE KEY-----\n",
    "ec",  # a right PEM of another kind of key
    "password",  # the right kind, with a password
])
def test_import_key_refuses_a_file_that_is_not_a_key_and_shows_nothing_of_it(
        content: bytes | str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    from cryptography.hazmat.primitives.asymmetric import ec

    t = tool()
    if content == "ec":
        content = ec.generate_private_key(ec.SECP256R1()).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    elif content == "password":
        content = Ed25519PrivateKey.generate().private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.BestAvailableEncryption(os.urandom(12)))
    assert isinstance(content, bytes)
    file = tmp_path / "wrong.pem"
    file.write_bytes(content)
    store = Store()
    monkeypatch.setattr(t, "_keyring", lambda: store)
    monkeypatch.setattr(t, "_is_console", lambda: True)
    assert t.main(["--import-key", str(file)]) == 1
    out = capsys.readouterr()
    assert "is not an Ed25519 private key" in out.err and out.out == ""
    lines = [s for s in content.decode("ascii", "replace").splitlines() if len(s) > 8 and "-----" not in s]
    assert not any(s in out.err for s in lines)
    assert store.held == {} and file.read_bytes() == content
    assert t.main(["--import-key", str(tmp_path / "missing.pem")]) == 1 and "could not be read" in capsys.readouterr().err
