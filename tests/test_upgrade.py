"""bogo upgrade, the PyPI starter and the file SHA256SUMS of a release (DESIGN.md 60.5, 66).

A release is a folder served by a web server on 127.0.0.1. No installer is ever run here: the
function that starts it is replaced.
"""

from __future__ import annotations

import base64
import functools
import hashlib
import http.server
import importlib.util
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from bogolang import upgrade

REPO = Path(__file__).resolve().parent.parent
END = "windows-x64.exe" if os.name == "nt" else "linux-x64.run"
OTHER = "linux-x64.run" if os.name == "nt" else "windows-x64.exe"


class _Quiet(http.server.SimpleHTTPRequestHandler):
    seen: list[str] = []  # the paths asked of the server, set again by the fixture for each test

    def do_GET(self) -> None:
        self.seen.append(self.path.lstrip("/"))
        super().do_GET()

    def log_message(self, *a: object) -> None:
        pass


# The keys of the tests are made in memory at each run. None is ever written to a file.
KEY = Ed25519PrivateKey.generate()
OTHER_KEY = Ed25519PrivateKey.generate()


def raw(key: Ed25519PrivateKey) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def keys(*of: Ed25519PrivateKey) -> dict[str, str]:
    return {hashlib.sha256(raw(k)).hexdigest()[:16]: base64.b64encode(raw(k)).decode("ascii") for k in of}


def sig_line(key: Ed25519PrivateKey, text: bytes, kid: str = "") -> bytes:
    kid = kid or hashlib.sha256(raw(key)).hexdigest()[:16]
    return f"ed25519 {kid} {base64.b64encode(key.sign(text)).decode('ascii')}\n".encode("ascii")


@pytest.fixture
def release(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """An empty release folder, served on 127.0.0.1, with BOGO_RELEASES, the home folder and KEYS set for the test."""
    folder = tmp_path / "release"
    folder.mkdir()
    monkeypatch.setattr(_Quiet, "seen", [])
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(folder)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("BOGO_RELEASES", f"http://127.0.0.1:{server.server_address[1]}/")
    monkeypatch.setattr(upgrade.project, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(upgrade.project, "install_dir", lambda: tmp_path / "installed")
    monkeypatch.setattr(upgrade, "KEYS", keys(KEY))
    yield folder
    server.shutdown()
    server.server_close()


def publish(folder: Path, version: str, data: bytes = b"installer", end: str = END, sums: bool = True,
            key: Ed25519PrivateKey | None = KEY) -> Path:
    """An installer, its NAME.sig made with key (none when key is None), then SHA256SUMS by the tool."""
    file = folder / f"bogolang-{version}-{end}"
    file.write_bytes(data)
    if key is not None:
        (folder / f"{file.name}.sig").write_bytes(sig_line(key, upgrade.signed_text(hashlib.sha256(data).hexdigest(), file.name)))
    if sums:
        r = subprocess.run([sys.executable, str(REPO / "tools" / "make_release.py"), str(folder)], capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr
    return file


def starter() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bogolang_starter", REPO / "starter" / "bogolang_starter.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- reading the list ------------------------------------------------------------------------------

SUM = "a" * 64


def test_newest_takes_the_highest_version_of_this_system() -> None:
    text = "\n".join([f"{SUM}  bogolang-0.9.0-{END}", f"{'b' * 64}  bogolang-0.10.2-{END}", f"{SUM}  bogolang-0.2.0-{END}",
                      f"{SUM}  bogolang-9.9.9-{OTHER}", f"{SUM}  binutils-2.44.tar.xz", ""])
    assert upgrade.newest(text) == ((0, 10, 2), f"bogolang-0.10.2-{END}", "b" * 64)  # 0.10 is above 0.9
    assert upgrade.newest(f"{SUM.upper()} *bogolang-1.0.0-{END}") == ((1, 0, 0), f"bogolang-1.0.0-{END}", SUM)
    assert upgrade.newest("") is None and upgrade.newest(f"{SUM}  bogolang-9.9.9-{OTHER}") is None


@pytest.mark.parametrize("name", [
    f"../bogolang-9.9.9-{END}", f"x/bogolang-9.9.9-{END}", f"bogolang-9.9.9-{END}.bat", f"bogolang-9.9-{END}",
    f"bogolang-9.9.9-{END} extra", f"evil-9.9.9-{END}", f"bogolang-9.9.9-..\\{END}", f"BOGOLANG-9.9.9-{END}",
])
def test_newest_takes_no_name_of_another_shape(name: str) -> None:
    assert upgrade.newest(f"{SUM}  {name}") is None
    assert upgrade.newest(f"{'a' * 63}  bogolang-9.9.9-{END}") is None  # a sum of the wrong length
    assert upgrade.newest(f"{'g' * 64}  bogolang-9.9.9-{END}") is None  # not a sum


def test_the_starter_reads_the_list_as_bogo_upgrade_does() -> None:
    s = starter()
    assert s._LINE.pattern == upgrade._LINE.pattern and s.SUMS == upgrade.SUMS and s._SYSTEM == upgrade._SYSTEM
    text = f"{SUM}  bogolang-0.9.0-{END}\n{'b' * 64}  bogolang-1.2.3-{END}\n{SUM}  ../bogolang-9.9.9-{END}\n"
    assert s.newest(text) == upgrade.newest(text)


def test_the_starter_refuses_a_machine_that_is_not_64_bit_x86(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import platform

    s = starter()
    monkeypatch.setenv("BOGO_RELEASES", "http://127.0.0.1:9/never")  # never reached: the refusal comes first
    for machine in ("aarch64", "ARM64", "armv7l", ""):
        monkeypatch.setattr(platform, "machine", lambda m=machine: m)
        assert not s.supported()
        with pytest.raises(SystemExit, match="64-bit x86 only"):
            s.fetch(tmp_path)
        assert list(tmp_path.iterdir()) == []  # nothing was downloaded
    for machine in ("AMD64", "x86_64"):
        monkeypatch.setattr(platform, "machine", lambda m=machine: m)
        assert s.supported()


# --- the address ------------------------------------------------------------------------------------


def test_the_address_must_be_https_or_this_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    for bad in ("http://files.example.net/bogolang", "ftp://files.example.net/x", "file:///tmp/x", "files.example.net"):
        monkeypatch.setenv("BOGO_RELEASES", bad)
        with pytest.raises(upgrade.UpgradeError, match="https://"):
            upgrade.base()
        with pytest.raises(SystemExit, match="https://"):
            starter().base()
    monkeypatch.setenv("BOGO_RELEASES", "https://files.example.net/bogolang/")
    assert upgrade.base() == "https://files.example.net/bogolang" == starter().base()
    monkeypatch.delenv("BOGO_RELEASES")
    # with nothing given, both read the address of the project (DESIGN.md 71); nothing is contacted here
    assert upgrade.RELEASES == starter().RELEASES == "https://bogolang.org/downloads/latest"
    assert upgrade.base() == starter().base() == upgrade.RELEASES
    monkeypatch.setattr(upgrade, "RELEASES", "")  # a build with no address says so
    with pytest.raises(upgrade.UpgradeError, match="does not know yet"):
        upgrade.base()


# --- bogo upgrade -------------------------------------------------------------------------------------


def test_nothing_to_do_when_this_version_is_the_newest(release: Path, capsys: pytest.CaptureFixture[str]) -> None:
    publish(release, upgrade.bogolang.__version__)
    publish(release, "0.0.9")
    assert upgrade.run(check=False, yes=True) == 0
    assert "is the newest version" in capsys.readouterr().out
    assert upgrade.run(check=True, yes=False) == 0


def test_check_says_a_newer_version_exists_and_fetches_no_installer(release: Path, tmp_path: Path,
                                                                    capsys: pytest.CaptureFixture[str]) -> None:
    publish(release, "99.1.0")
    assert upgrade.run(check=True, yes=False) == 1
    assert "Bogolang 99.1.0 is published" in capsys.readouterr().out
    assert [f.name for f in (tmp_path / "home" / "upgrade").iterdir()] == ["SHA256SUMS"]


def test_a_newer_installer_is_fetched_checked_and_started(release: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    publish(release, "99.1.0", b"the real installer")
    started: list[Path] = []
    monkeypatch.setattr(upgrade, "start", lambda file: started.append(file) or 0)
    assert upgrade.run(check=False, yes=True) == 0
    file = tmp_path / "home" / "upgrade" / f"bogolang-99.1.0-{END}"
    assert started == [file]
    assert started[0].read_bytes() == b"the real installer"
    assert f"Bogolang 99.1.0 is downloaded. Its signature and its sum are right: {file}" in capsys.readouterr().out
    assert _Quiet.seen == ["SHA256SUMS", f"{file.name}.sig", file.name]  # the signature before the installer


def test_without_yes_it_asks_and_no_means_nothing_is_started(release: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    publish(release, "99.1.0")
    started: list[Path] = []
    monkeypatch.setattr(upgrade, "start", lambda file: started.append(file) or 0)
    monkeypatch.setattr("builtins.input", lambda: "n")
    assert upgrade.run(check=False, yes=False) == 0 and started == []
    monkeypatch.setattr("builtins.input", lambda: "y")
    assert upgrade.run(check=False, yes=False) == 0 and len(started) == 1


def test_a_file_that_does_not_match_its_sum_is_removed_and_never_started(release: Path, tmp_path: Path,
                                                                         monkeypatch: pytest.MonkeyPatch,
                                                                         capsys: pytest.CaptureFixture[str]) -> None:
    publish(release, "99.1.0", b"as published").write_bytes(b"changed after the sums were written")
    started: list[Path] = []
    monkeypatch.setattr(upgrade, "start", lambda file: started.append(file) or 0)
    assert upgrade.run(check=False, yes=True) == 2
    assert "does not match its published sum" in capsys.readouterr().err
    assert started == [] and not (tmp_path / "home" / "upgrade" / f"bogolang-99.1.0-{END}").exists()


def test_a_release_that_cannot_be_read_is_said(release: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert upgrade.run(check=False, yes=True) == 2  # no SHA256SUMS at all
    assert "could not be read" in capsys.readouterr().err
    publish(release, "99.1.0", end=OTHER)
    assert upgrade.run(check=False, yes=True) == 2
    assert "names no installer for this system" in capsys.readouterr().err
    (release / "SHA256SUMS").write_text(f"{SUM}  bogolang-99.1.0-{END}\n", encoding="ascii")  # named, not there
    (release / f"bogolang-99.1.0-{END}.sig").write_bytes(sig_line(KEY, upgrade.signed_text(SUM, f"bogolang-99.1.0-{END}")))
    assert upgrade.run(check=False, yes=True) == 2
    assert "could not be downloaded" in capsys.readouterr().err


def test_a_bogolang_not_put_in_place_by_its_installer_says_so(monkeypatch: pytest.MonkeyPatch,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("BOGO_RELEASES", raising=False)
    monkeypatch.setattr(upgrade.project, "install_dir", lambda: None)
    assert upgrade.run(check=False, yes=True) == 2
    assert "not put in place by its installer" in capsys.readouterr().err


def test_the_command_line(release: Path, tmp_path: Path) -> None:
    publish(release, "99.1.0")
    env = {**os.environ, "PYTHONPATH": str(REPO), "NO_COLOR": "1", "BOGOLANG_HOME": str(tmp_path / "home")}
    r = subprocess.run([sys.executable, "-m", "bogolang", "upgrade", "--check"], env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 1 and "Bogolang 99.1.0 is published" in r.stdout, r.stdout + r.stderr


# --- the signature (DESIGN.md 89.11) --------------------------------------------------------------------

NAME = f"bogolang-1.2.3-{END}"
TEXT = upgrade.signed_text(SUM, NAME)


def test_the_signed_text_is_the_line_of_the_installer() -> None:
    assert upgrade.signed_text(SUM.upper(), NAME) == f"{SUM}  {NAME}\n".encode("ascii")
    assert upgrade.key_id(raw(KEY)) == hashlib.sha256(raw(KEY)).hexdigest()[:16]


def test_the_keys_of_the_repository_do_not_know_a_key_of_a_test() -> None:
    assert upgrade.KEYS and all(upgrade.key_id(base64.b64decode(v)) == k for k, v in upgrade.KEYS.items())
    assert not upgrade.verify(TEXT, sig_line(KEY, TEXT))  # this test does not set KEYS: a key of a test is refused


def test_verify_takes_a_right_signature_only() -> None:
    k = keys(KEY)
    assert upgrade.verify(TEXT, sig_line(KEY, TEXT), k)
    assert upgrade.verify(TEXT, sig_line(KEY, TEXT).rstrip(b"\n"), k)  # no line end at the end
    assert upgrade.verify(TEXT, b"\n" + sig_line(KEY, TEXT).replace(b"\n", b"\r\n"), k)
    assert not upgrade.verify(upgrade.signed_text("b" * 64, NAME), sig_line(KEY, TEXT), k)  # a wrong digest
    assert not upgrade.verify(upgrade.signed_text(SUM, f"bogolang-1.2.4-{END}"), sig_line(KEY, TEXT), k)  # a wrong name
    assert not upgrade.verify(TEXT, sig_line(OTHER_KEY, TEXT), k)  # another key
    assert not upgrade.verify(TEXT, sig_line(OTHER_KEY, TEXT, kid=next(iter(k))), k)  # another key under a known KEYID


@pytest.mark.parametrize("sig", [
    b"", b"\n", b"ed25519", b"ed25519 \n", b"\xff\xfe\x00garbage\x80", b"x" * 5000,
    b"ed25519 0123456789abcdef AAAA\n", b"ed25519 0123456789abcdef " + b"A" * 86 + b"==\n",
])
def test_verify_says_false_and_never_raises_for_a_strange_file(sig: bytes) -> None:
    assert upgrade.verify(TEXT, sig, keys(KEY)) is False


def test_verify_a_file_cut_short_or_too_large() -> None:
    good = sig_line(KEY, TEXT)
    for n in range(len(good) - 1):
        assert not upgrade.verify(TEXT, good[:n], keys(KEY)), n
    assert not upgrade.verify(TEXT, good + b"#" * 5000, keys(KEY))  # more than 4096 bytes: refused unread
    assert upgrade.verify(TEXT, good + b"#" * (4096 - len(good)), keys(KEY))  # 4096 exactly is read


def test_verify_two_keys_and_lines_of_another_shape() -> None:
    both = keys(KEY, OTHER_KEY)
    assert upgrade.verify(TEXT, sig_line(OTHER_KEY, TEXT) + sig_line(KEY, TEXT), keys(KEY))  # one of two is known
    assert upgrade.verify(TEXT, sig_line(OTHER_KEY, TEXT), both)
    wrong = sig_line(KEY, upgrade.signed_text("b" * 64, NAME))  # a known KEYID with a wrong signature
    assert upgrade.verify(TEXT, wrong + sig_line(KEY, TEXT), keys(KEY))
    assert upgrade.verify(TEXT, sig_line(KEY, TEXT) + wrong, keys(KEY))
    other = b"\n# a note\nrsa 0123 abc\nED25519 x y\n" + sig_line(KEY, TEXT).replace(b"ed25519", b"ssh-ed25519")
    assert upgrade.verify(TEXT, other + sig_line(KEY, TEXT), keys(KEY)) and not upgrade.verify(TEXT, other, keys(KEY))
    upper = sig_line(KEY, TEXT).replace(next(iter(keys(KEY))).encode(), next(iter(keys(KEY))).upper().encode())
    assert not upgrade.verify(TEXT, upper, keys(KEY))  # the KEYID is written in small letters
    bad_entry = {next(iter(keys(KEY))): base64.b64encode(raw(OTHER_KEY)).decode()}  # a KEYID that is not its key's
    assert not upgrade.verify(TEXT, sig_line(KEY, TEXT), bad_entry) and not upgrade.verify(TEXT, sig_line(KEY, TEXT), {"x": "!"})


def _refused(capsys: pytest.CaptureFixture[str], reason: str) -> None:
    assert upgrade.run(check=False, yes=True) == 2
    assert capsys.readouterr().err.strip() == f"The signature of this release is not right. Nothing was downloaded. {reason}"
    assert f"bogolang-99.1.0-{END}" not in _Quiet.seen  # the installer was never asked for
    assert not list((upgrade.project.home() / "upgrade").glob("bogolang-*"))
    _Quiet.seen.clear()


def test_an_installer_with_no_right_signature_is_never_downloaded(release: Path, monkeypatch: pytest.MonkeyPatch,
                                                                   capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(upgrade, "start", lambda file: pytest.fail("started"))
    name = f"bogolang-99.1.0-{END}"
    publish(release, "99.1.0", key=None)
    _refused(capsys, "Its signature file could not be read.")
    publish(release, "99.1.0", key=OTHER_KEY)
    _refused(capsys, "No signature in it is made with a key this Bogolang knows.")
    publish(release, "99.1.0")
    (release / name).write_bytes(b"replaced, with its sum")  # a replaced release: new sums, the old signature
    r = subprocess.run([sys.executable, str(REPO / "tools" / "make_release.py"), str(release)], capture_output=True, text=True)
    assert r.returncode == 0
    _refused(capsys, "Its signature does not match.")
    (release / f"{name}.sig").write_bytes(b"#" * 5000)
    _refused(capsys, "Its signature file is too large.")
    publish(release, "99.1.0")
    monkeypatch.setattr(upgrade, "KEYS", {})
    _refused(capsys, "No signature in it is made with a key this Bogolang knows.")


def test_an_installer_left_by_an_earlier_run_is_removed_when_the_signature_is_not_right(
        release: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    publish(release, "99.1.0", key=None)
    (tmp_path / "home" / "upgrade").mkdir(parents=True)
    (tmp_path / "home" / "upgrade" / f"bogolang-99.1.0-{END}").write_bytes(b"left before")
    _refused(capsys, "Its signature file could not be read.")


def test_check_fetches_no_signature(release: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    publish(release, "99.1.0", key=None)
    monkeypatch.setattr(upgrade, "KEYS", {})
    assert upgrade.fetch(upgrade.project.home() / "upgrade", look=True) is not None
    assert _Quiet.seen == ["SHA256SUMS"]


def test_an_older_release_is_not_taken_even_when_signed(release: Path) -> None:
    publish(release, "0.0.9")
    assert upgrade.fetch(upgrade.project.home() / "upgrade") is None
    assert _Quiet.seen == ["SHA256SUMS"]


# --- the starter ----------------------------------------------------------------------------------------


def test_the_starter_fetches_the_installer_and_checks_its_sum(release: Path, tmp_path: Path) -> None:
    publish(release, "0.1.0", b"old")
    publish(release, "0.2.0", b"new")
    s = starter()
    (tmp_path / "got").mkdir()
    file = s.fetch(tmp_path / "got")
    assert file.name == f"bogolang-0.2.0-{END}" and file.read_bytes() == b"new"
    (release / file.name).write_bytes(b"changed")
    with pytest.raises(SystemExit, match="does not match its published sum"):
        s.fetch(tmp_path / "got")
    assert not file.exists()


def test_the_starter_runs_the_installer_it_fetched(release: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    publish(release, "0.2.0", b"new")
    s = starter()
    ran: list[tuple[list[str], bytes]] = []

    def fake(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        ran.append((cmd, Path(cmd[-1]).read_bytes()))  # the file is there while the installer runs
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(s.subprocess, "run", fake)
    assert s.main() == 0
    assert ran[0][1] == b"new" and ran[0][0][-1].endswith(f"bogolang-0.2.0-{END}")
    assert ran[0][0][0] == ("sh" if os.name != "nt" else ran[0][0][-1])


def test_the_starter_uses_the_standard_library_only() -> None:
    import ast
    tree = ast.parse((REPO / "starter" / "bogolang_starter.py").read_text(encoding="utf-8"))
    names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} \
        | {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert names <= set(sys.stdlib_module_names) | {"__future__"}, names


# --- the sums of a release ------------------------------------------------------------------------------


def test_make_release_writes_one_line_for_each_file(tmp_path: Path) -> None:
    for name, data in ((f"bogolang-0.1.0-{END}", b"a"), (f"bogolang-0.1.0-{OTHER}", b"b"), ("binutils-2.44.tar.xz", b"c")):
        (tmp_path / name).write_bytes(data)
    r = subprocess.run([sys.executable, str(REPO / "tools" / "make_release.py"), str(tmp_path)], capture_output=True, text=True)
    assert r.returncode == 0 and "warning" not in r.stdout, r.stdout
    lines = (tmp_path / "SHA256SUMS").read_text(encoding="ascii").splitlines()
    assert sorted(lines) == sorted(f"{hashlib.sha256(d).hexdigest()}  {n}" for n, d in (
        (f"bogolang-0.1.0-{END}", b"a"), (f"bogolang-0.1.0-{OTHER}", b"b"), ("binutils-2.44.tar.xz", b"c")))
    (tmp_path / "binutils-2.44.tar.xz").unlink()
    r = subprocess.run([sys.executable, str(REPO / "tools" / "make_release.py"), str(tmp_path)], capture_output=True, text=True)
    assert "no source of binutils" in r.stdout  # the licence of what the Linux installer carries asks for it
