"""Independent tests of `install_engine` and `bogo engine install`, written from the contract.

No test touches the network: `web._fetch` and `web.download` are fakes.
No test starts a real engine: the run of the unpacked engine is a fake.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from bogolang import cli, project, web

# A version Bogolang does not run on, so it is never "already installed".
VER = "3.97"
MARK = b"FAKE-ENGINE-FOR-TESTS"
TAG = "20991231"


@pytest.fixture(autouse=True)
def bogo_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "bogohome"
    monkeypatch.setenv("BOGOLANG_HOME", str(home))
    # Keep any temporary folder of the code inside tmp_path too.
    systmp = tmp_path / "systmp"
    systmp.mkdir()
    for name in ("TMP", "TEMP", "TMPDIR"):
        monkeypatch.setenv(name, str(systmp))
    monkeypatch.setattr(tempfile, "tempdir", str(systmp))
    return home


def engines_dir(home: Path) -> Path:
    return home / "engines"


def on_windows() -> bool:
    return "windows" in project._engine_system()


def exe_in_archive() -> str:
    return "python/python.exe" if on_windows() else "python/bin/python3"


def exe_installed(home: Path, version: str) -> Path:
    base = engines_dir(home) / version
    return base / "python.exe" if on_windows() else base / "bin" / "python3"


def make_tar(path: Path, members: dict[str, bytes]) -> Path:
    """Write a .tar.gz with these members (name to bytes)."""
    with tarfile.open(path, "w:gz") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(data))
    return path


def good_tar(tmp_path: Path, name: str = "engine.tar.gz") -> Path:
    src = tmp_path / "src"
    src.mkdir(exist_ok=True)
    return make_tar(src / name, {
        exe_in_archive(): MARK,
        "python/Lib/marker_module.py": b"# marker\n",
    })


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Engine:
    """Fake run of the unpacked engine. Other commands run for real."""

    def __init__(self, answer: str = VER, code: int = 0) -> None:
        self.answer = answer
        self.code = code
        self.calls: list[list[str]] = []

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        real = subprocess.run

        def fake_run(cmd: Any, *a: Any, **k: Any) -> Any:
            first = cmd[0] if isinstance(cmd, (list, tuple)) else str(cmd).split()[0]
            p = Path(str(first))
            try:
                ours = p.is_file() and p.read_bytes() == MARK
            except OSError:
                ours = False
            if not ours:
                return real(cmd, *a, **k)
            self.calls.append([str(c) for c in cmd])
            out: Any = self.answer + "\n"
            err: Any = "" if self.code == 0 else "it broke\n"
            if not k.get("text") and not k.get("universal_newlines") and not k.get("encoding"):
                out, err = out.encode(), err.encode()
            return subprocess.CompletedProcess(cmd, self.code, out, err)

        # project uses the subprocess module, so this is project.subprocess.run.
        monkeypatch.setattr(subprocess, "run", fake_run)


class Net:
    """Fakes of web._fetch and web.download."""

    def __init__(self, status: int, body: str, files: dict[str, bytes]) -> None:
        self.status = status
        self.body = body
        self.files = files  # url to the bytes that arrive
        self.fetches: list[tuple[Any, ...]] = []
        self.downloads: list[tuple[str, Path]] = []

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def fake_fetch(*a: Any, **k: Any) -> tuple[int, str, dict[str, str]]:
            self.fetches.append(a + tuple(k.values()))
            return self.status, self.body, {}

        def fake_download(*a: Any, **k: Any) -> Any:
            args = list(a) + list(k.values())
            url, to = str(args[0]), Path(str(args[1]))
            self.downloads.append((url, to))
            to.parent.mkdir(parents=True, exist_ok=True)
            to.write_bytes(self.files[url])
            return to

        monkeypatch.setattr(web, "_fetch", fake_fetch)
        monkeypatch.setattr(web, "download", fake_download)


def no_net(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a: Any, **k: Any) -> Any:
        pytest.fail("the network was used")

    monkeypatch.setattr(web, "_fetch", boom)
    monkeypatch.setattr(web, "download", boom)


def asset(name: str, data: bytes | None = None, digest: str | None = "auto") -> dict[str, Any]:
    a: dict[str, Any] = {
        "name": name,
        "size": len(data or b""),
        "browser_download_url": f"https://example.invalid/dl/{name}",
    }
    if digest == "auto":
        a["digest"] = "sha256:" + hashlib.sha256(data or b"").hexdigest()
    elif digest is not None:
        a["digest"] = digest
    return a


def wanted(version: str, patch: str = "3", system: str | None = None,
           kind: str = "install_only_stripped.tar.gz") -> str:
    system = system or project._engine_system()
    return f"cpython-{version}.{patch}+{TAG}-{system}-{kind}"


def other_system() -> str:
    return "x86_64-unknown-linux-gnu" if on_windows() else "x86_64-pc-windows-msvc"


def release(assets: Sequence[dict[str, Any]]) -> str:
    return json.dumps({"tag_name": TAG, "assets": list(assets)})


def assert_clean(home: Path, version: str) -> None:
    """Contract point 12, after a failure."""
    eng = engines_dir(home)
    if eng.exists():
        left = sorted(p.name for p in eng.iterdir())
        assert left == [], f"left behind in engines: {left}"
    assert version not in project.engines()


def assert_only_versions(home: Path) -> None:
    """Contract point 12, after a success."""
    for p in engines_dir(home).iterdir():
        assert p.is_dir() and re.fullmatch(r"\d+\.\d+", p.name), f"left behind: {p.name}"


def raises(fn: Callable[[], object], match: str | None = None) -> str:
    with pytest.raises(RuntimeError, match=match) as e:
        fn()
    return str(e.value)


# ---------- 1. the version word ----------

@pytest.mark.parametrize("bad", ["3", "3.15.1", "abc", "../x", "", "3.", ".15", "3.15 ", "3,15", "../../3.15"])
def test_bad_version_refused(bad: str, tmp_path: Path, bogo_home: Path,
                             monkeypatch: pytest.MonkeyPatch) -> None:
    no_net(monkeypatch)
    eng = Engine(bad)
    eng.install(monkeypatch)
    f = good_tar(tmp_path)
    raises(lambda: project.install_engine(bad, f))
    raises(lambda: project.install_engine(bad))
    assert eng.calls == []
    eng_dir = engines_dir(bogo_home)
    assert not eng_dir.exists() or list(eng_dir.iterdir()) == []
    assert not (bogo_home / "x").exists() and not (tmp_path / "x").exists()


# ---------- 2. already installed ----------

def test_refuses_running_engine(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    no_net(monkeypatch)
    run = project.running_engine()
    eng = Engine(run)
    eng.install(monkeypatch)
    raises(lambda: project.install_engine(run, good_tar(tmp_path)))
    raises(lambda: project.install_engine(run))
    assert not (engines_dir(bogo_home) / run).exists()


def test_refuses_engine_in_home(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    no_net(monkeypatch)
    Engine().install(monkeypatch)
    exe = exe_installed(bogo_home, VER)
    exe.parent.mkdir(parents=True)
    exe.write_text("old engine")
    keep = engines_dir(bogo_home) / VER / "keep.txt"
    keep.write_text("keep me")
    assert VER in project.engines()
    raises(lambda: project.install_engine(VER, good_tar(tmp_path)))
    raises(lambda: project.install_engine(VER))
    assert exe.read_text() == "old engine" and keep.read_text() == "keep me"
    assert sorted(p.name for p in engines_dir(bogo_home).iterdir()) == [VER]


def test_refuses_engine_in_home_other_layout(tmp_path: Path, bogo_home: Path,
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    """engines() lists a folder that holds python.exe OR bin/python3, whatever the system."""
    no_net(monkeypatch)
    Engine().install(monkeypatch)
    base = engines_dir(bogo_home) / VER
    exe = base / "bin" / "python3" if on_windows() else base / "python.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("old engine")
    if VER not in project.engines():
        pytest.skip("engines() does not list the other layout on this system")
    raises(lambda: project.install_engine(VER, good_tar(tmp_path)))
    assert exe.read_text() == "old engine"


# ---------- 3. choice of the asset ----------

def test_download_picks_the_right_asset(tmp_path: Path, bogo_home: Path,
                                        monkeypatch: pytest.MonkeyPatch) -> None:
    data = good_tar(tmp_path).read_bytes()
    decoy = b"decoy, not an archive"
    good = asset(wanted(VER), data)
    assets = [
        asset(wanted(VER, system=other_system()), decoy),
        asset(wanted(VER, kind="install_only.tar.gz"), decoy),
        asset(wanted(VER) + ".sha256", decoy),
        asset(wanted("3.9"), decoy),
        asset(wanted(VER, system="aarch64-apple-darwin"), decoy),
        asset(wanted(VER, kind="debug-full.tar.zst"), decoy),
        good,
        asset(wanted("3.98"), decoy),
    ]
    files = {a["browser_download_url"]: (data if a is good else decoy) for a in assets}
    net = Net(200, release(assets), files)
    net.install(monkeypatch)
    eng = Engine()
    eng.install(monkeypatch)
    got = project.install_engine(VER)
    assert len(net.fetches) == 1
    assert [u for u, _ in net.downloads] == [good["browser_download_url"]]
    assert Path(got) == exe_installed(bogo_home, VER)
    assert Path(got).read_bytes() == MARK
    assert project.engines()[VER] == exe_installed(bogo_home, VER)
    assert_only_versions(bogo_home)


@pytest.mark.parametrize("ask, decoy_version", [("3.15", "3.1"), ("3.1", "3.15")])
def test_short_and_long_versions_not_mixed(ask: str, decoy_version: str, tmp_path: Path, bogo_home: Path,
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    if project.running_engine() == ask:
        pytest.skip("Bogolang runs on this version")
    data = good_tar(tmp_path).read_bytes()
    decoy = b"decoy"
    # The decoy comes first, so a loose match would take it.
    decoy_a = asset(wanted(decoy_version, patch="5"), decoy)
    good = asset(wanted(ask, patch="2"), data)
    net = Net(200, release([decoy_a, good]),
              {decoy_a["browser_download_url"]: decoy, good["browser_download_url"]: data})
    net.install(monkeypatch)
    Engine(ask).install(monkeypatch)
    project.install_engine(ask)
    assert [u for u, _ in net.downloads] == [good["browser_download_url"]]


@pytest.mark.parametrize("ask, only", [("3.15", "3.1"), ("3.1", "3.15")])
def test_short_and_long_versions_alone(ask: str, only: str, tmp_path: Path, bogo_home: Path,
                                       monkeypatch: pytest.MonkeyPatch) -> None:
    if project.running_engine() == ask:
        pytest.skip("Bogolang runs on this version")
    a = asset(wanted(only, patch="5"), b"decoy")
    net = Net(200, release([a]), {a["browser_download_url"]: b"decoy"})
    net.install(monkeypatch)
    Engine(ask).install(monkeypatch)
    raises(lambda: project.install_engine(ask))
    assert net.downloads == []
    assert_clean(bogo_home, ask)


# ---------- 4. bad status ----------

@pytest.mark.parametrize("status", [404, 403, 500, 301])
def test_bad_status(status: int, tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = good_tar(tmp_path).read_bytes()
    a = asset(wanted(VER), data)
    net = Net(status, release([a]), {a["browser_download_url"]: data})
    net.install(monkeypatch)
    Engine().install(monkeypatch)
    raises(lambda: project.install_engine(VER))
    assert net.downloads == []
    assert_clean(bogo_home, VER)


# ---------- 5. no asset fits ----------

def test_no_asset_names_published_versions(tmp_path: Path, bogo_home: Path,
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    assets = [
        asset(wanted("3.12", patch="11"), b"x"),
        asset(wanted("3.13", patch="4"), b"x"),
        asset(wanted(VER, system=other_system()), b"x"),
        asset(wanted(VER, kind="install_only.tar.gz"), b"x"),
    ]
    net = Net(200, release(assets), {a["browser_download_url"]: b"x" for a in assets})
    net.install(monkeypatch)
    Engine().install(monkeypatch)
    msg = raises(lambda: project.install_engine(VER))
    assert "3.12" in msg and "3.13" in msg, msg
    assert net.downloads == []
    assert_clean(bogo_home, VER)


def test_empty_asset_list(bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    net = Net(200, release([]), {})
    net.install(monkeypatch)
    raises(lambda: project.install_engine(VER))
    assert net.downloads == []
    assert_clean(bogo_home, VER)


# ---------- 6. digest missing or of another kind ----------

@pytest.mark.parametrize("digest", [None, "", "md5:0123456789abcdef0123456789abcdef", "sha512:00", "SHA1:00"])
def test_no_sha256_digest_no_download(digest: str | None, tmp_path: Path, bogo_home: Path,
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    data = good_tar(tmp_path).read_bytes()
    a = asset(wanted(VER), data, digest=digest)
    net = Net(200, release([a]), {a["browser_download_url"]: data})
    net.install(monkeypatch)
    eng = Engine()
    eng.install(monkeypatch)
    raises(lambda: project.install_engine(VER))
    assert net.downloads == []
    assert eng.calls == []
    assert_clean(bogo_home, VER)


def test_digest_null_no_download(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = good_tar(tmp_path).read_bytes()
    a = asset(wanted(VER), data)
    a["digest"] = None  # GitHub gives null for old assets
    net = Net(200, release([a]), {a["browser_download_url"]: data})
    net.install(monkeypatch)
    raises(lambda: project.install_engine(VER))
    assert net.downloads == []
    assert_clean(bogo_home, VER)


# ---------- 7. the digest is checked before anything is used ----------

def test_digest_mismatch(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    published = good_tar(tmp_path, "published.tar.gz").read_bytes()
    src = tmp_path / "src"
    arrived = make_tar(src / "arrived.tar.gz", {
        exe_in_archive(): MARK,
        "python/UNIQUE_MARKER_7.txt": b"must never be unpacked",
    }).read_bytes()
    assert hashlib.sha256(arrived).digest() != hashlib.sha256(published).digest()
    a = asset(wanted(VER), published)
    net = Net(200, release([a]), {a["browser_download_url"]: arrived})
    net.install(monkeypatch)
    eng = Engine()
    eng.install(monkeypatch)
    raises(lambda: project.install_engine(VER))
    assert len(net.downloads) == 1
    assert eng.calls == [], "the engine was run before its digest was checked"
    assert list(tmp_path.rglob("UNIQUE_MARKER_7.txt")) == [], "the file was unpacked"
    assert_clean(bogo_home, VER)


def test_digest_upper_case_accepted(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = good_tar(tmp_path).read_bytes()
    a = asset(wanted(VER), data, digest="sha256:" + hashlib.sha256(data).hexdigest().upper())
    net = Net(200, release([a]), {a["browser_download_url"]: data})
    net.install(monkeypatch)
    Engine().install(monkeypatch)
    got = project.install_engine(VER)
    assert Path(got) == exe_installed(bogo_home, VER)
    assert_only_versions(bogo_home)


def test_downloaded_wrong_version(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = good_tar(tmp_path).read_bytes()
    a = asset(wanted(VER), data)
    net = Net(200, release([a]), {a["browser_download_url"]: data})
    net.install(monkeypatch)
    Engine("3.11").install(monkeypatch)
    msg = raises(lambda: project.install_engine(VER))
    assert VER in msg and "3.11" in msg, msg
    assert_clean(bogo_home, VER)


# ---------- 8. from a file ----------

def test_from_file_no_network_and_prints_sha(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch,
                                             capsys: pytest.CaptureFixture[str]) -> None:
    no_net(monkeypatch)
    eng = Engine()
    eng.install(monkeypatch)
    f = good_tar(tmp_path)
    got = project.install_engine(VER, f)
    err = capsys.readouterr().err
    assert sha(f) in err.lower(), err
    assert Path(got) == exe_installed(bogo_home, VER)
    assert Path(got).is_file() and Path(got).read_bytes() == MARK
    assert (engines_dir(bogo_home) / VER / "Lib" / "marker_module.py").is_file()
    assert project.engines()[VER] == exe_installed(bogo_home, VER)
    assert len(eng.calls) >= 1
    assert f.is_file(), "the source file was removed"
    assert_only_versions(bogo_home)


def test_from_missing_file(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    no_net(monkeypatch)
    Engine().install(monkeypatch)
    raises(lambda: project.install_engine(VER, tmp_path / "nothing.tar.gz"))
    assert_clean(bogo_home, VER)


def test_from_a_folder(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    no_net(monkeypatch)
    Engine().install(monkeypatch)
    raises(lambda: project.install_engine(VER, tmp_path))
    assert_clean(bogo_home, VER)


# ---------- 9. what the archive holds ----------

def test_not_a_tar(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    no_net(monkeypatch)
    Engine().install(monkeypatch)
    f = tmp_path / "junk.tar.gz"
    f.write_bytes(b"this is not an archive at all" * 50)
    raises(lambda: project.install_engine(VER, f))
    assert_clean(bogo_home, VER)


def test_empty_file(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    no_net(monkeypatch)
    Engine().install(monkeypatch)
    f = tmp_path / "empty.tar.gz"
    f.write_bytes(b"")
    raises(lambda: project.install_engine(VER, f))
    assert_clean(bogo_home, VER)


def test_zip_is_not_a_tar(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import zipfile

    no_net(monkeypatch)
    Engine().install(monkeypatch)
    f = tmp_path / "engine.tar.gz"
    with zipfile.ZipFile(f, "w") as z:
        z.writestr(exe_in_archive(), MARK)
    raises(lambda: project.install_engine(VER, f))
    assert_clean(bogo_home, VER)


def test_tar_without_engine(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    no_net(monkeypatch)
    eng = Engine()
    eng.install(monkeypatch)
    f = make_tar(tmp_path / "e.tar.gz", {"python/Lib/os.py": b"# no engine here\n"})
    raises(lambda: project.install_engine(VER, f))
    assert eng.calls == []
    assert_clean(bogo_home, VER)


def test_tar_with_wrong_top_folder(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    no_net(monkeypatch)
    Engine().install(monkeypatch)
    rel = exe_in_archive().replace("python/", "cpython/", 1)
    f = make_tar(tmp_path / "e.tar.gz", {rel: MARK})
    raises(lambda: project.install_engine(VER, f))
    assert_clean(bogo_home, VER)


def test_tar_with_engine_of_other_system(tmp_path: Path, bogo_home: Path,
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    no_net(monkeypatch)
    Engine().install(monkeypatch)
    other = "python/bin/python3" if on_windows() else "python/python.exe"
    f = make_tar(tmp_path / "e.tar.gz", {other: MARK})
    raises(lambda: project.install_engine(VER, f))
    assert_clean(bogo_home, VER)


def test_downloaded_not_a_tar(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = b"not an archive" * 20
    a = asset(wanted(VER), data)
    net = Net(200, release([a]), {a["browser_download_url"]: data})
    net.install(monkeypatch)
    Engine().install(monkeypatch)
    raises(lambda: project.install_engine(VER))
    assert_clean(bogo_home, VER)


# ---------- 10. the engine is asked its version ----------

def test_engine_does_not_start(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    no_net(monkeypatch)
    eng = Engine(VER, code=1)
    eng.install(monkeypatch)
    raises(lambda: project.install_engine(VER, good_tar(tmp_path)))
    assert len(eng.calls) >= 1
    assert_clean(bogo_home, VER)


def test_engine_of_other_version(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    no_net(monkeypatch)
    Engine("3.12").install(monkeypatch)
    msg = raises(lambda: project.install_engine(VER, good_tar(tmp_path)))
    assert VER in msg and "3.12" in msg, msg
    assert_clean(bogo_home, VER)


def test_engine_version_prefix_is_not_enough(tmp_path: Path, bogo_home: Path,
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    """An engine that says 3.1 is not the asked 3.15 (and the reverse)."""
    no_net(monkeypatch)
    Engine("3.9").install(monkeypatch)
    raises(lambda: project.install_engine("3.97", good_tar(tmp_path)))
    assert_clean(bogo_home, "3.97")


def test_engine_says_longer_version(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    no_net(monkeypatch)
    Engine("3.971").install(monkeypatch)
    raises(lambda: project.install_engine(VER, good_tar(tmp_path)))
    assert_clean(bogo_home, VER)


# ---------- 11 and 12. success, then a second install ----------

def test_two_engines_side_by_side(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    no_net(monkeypatch)
    eng = Engine()
    eng.install(monkeypatch)
    project.install_engine(VER, good_tar(tmp_path, "a.tar.gz"))
    eng.answer = "3.98"
    got = project.install_engine("3.98", good_tar(tmp_path, "b.tar.gz"))
    assert Path(got) == exe_installed(bogo_home, "3.98")
    found = project.engines()
    assert VER in found and "3.98" in found
    assert sorted(p.name for p in engines_dir(bogo_home).iterdir()) == [VER, "3.98"]
    # And a second install of the same version is refused.
    raises(lambda: project.install_engine(VER, good_tar(tmp_path, "c.tar.gz")))


def test_empty_version_folder_left_before(tmp_path: Path, bogo_home: Path,
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty engines/<version> folder (no engine inside) is not an installed engine.
    The install must then either put the engine at engines/<version>/ or refuse cleanly."""
    no_net(monkeypatch)
    Engine().install(monkeypatch)
    (engines_dir(bogo_home) / VER).mkdir(parents=True)
    assert VER not in project.engines()
    try:
        got = project.install_engine(VER, good_tar(tmp_path))
    except RuntimeError:
        return
    assert Path(got) == exe_installed(bogo_home, VER)
    assert exe_installed(bogo_home, VER).is_file()


def test_hostile_asset_name(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The asset name comes from the network. It must not steer where the download is written."""
    data = good_tar(tmp_path).read_bytes()
    system = project._engine_system()
    name = f"cpython-{VER}./../../../escaped_{tmp_path.name}-{system}-install_only_stripped.tar.gz"
    a = asset(name, data)
    net = Net(200, release([a]), {a["browser_download_url"]: data})
    net.install(monkeypatch)
    Engine().install(monkeypatch)
    try:
        project.install_engine(VER)
    except RuntimeError:
        pass
    eng = engines_dir(bogo_home).resolve()
    for _, to in net.downloads:
        r = to.resolve()
        assert eng in r.parents, f"the download was written outside the engines folder: {r}"
    assert list(tmp_path.parent.rglob(f"escaped_{tmp_path.name}*")) == []


def test_version_with_other_digits(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Doubt about the contract: "digits" read as 0 to 9. Full-width digits must be refused at once."""
    no_net(monkeypatch)
    raises(lambda: project.install_engine("３.９７"))


# ---------- 13. hostile archives ----------

def _hostile(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch,
             members: dict[str, bytes], names: list[str]) -> None:
    no_net(monkeypatch)
    Engine().install(monkeypatch)
    f = make_tar(tmp_path / "src.tar.gz", {exe_in_archive(): MARK, **members})
    try:
        project.install_engine(VER, f)
    except RuntimeError:
        pass
    eng = engines_dir(bogo_home).resolve()
    for name in names:
        for hit in tmp_path.parent.rglob(name):
            r = hit.resolve()
            assert r == eng or eng in r.parents, f"written outside the engines folder: {hit}"
    # Expected result: refused, and clean.
    assert VER not in project.engines(), "a hostile archive was accepted"
    assert_clean(bogo_home, VER)


def test_hostile_dot_dot(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    token = f"evil_{tmp_path.name}"
    members = {"../" * n + f"{token}_{n}.txt": b"evil" for n in range(1, 7)}
    members["python/../../" + f"{token}_mid.txt"] = b"evil"
    _hostile(tmp_path, bogo_home, monkeypatch, members, [f"{token}_*.txt"])


def test_hostile_absolute(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "outside" / f"abs_evil_{tmp_path.name}.txt"
    target.parent.mkdir()
    name = target.as_posix()
    members = {name: b"evil", "/" + name.lstrip("/"): b"evil"}
    _hostile(tmp_path, bogo_home, monkeypatch, members, [target.name])
    assert not target.exists()


def test_hostile_symlink(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A link that points outside, then a file written through it."""
    no_net(monkeypatch)
    Engine().install(monkeypatch)
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    f = tmp_path / "src.tar.gz"
    with tarfile.open(f, "w:gz") as tar:
        info = tarfile.TarInfo(exe_in_archive())
        info.size = len(MARK)
        tar.addfile(info, io.BytesIO(MARK))
        link = tarfile.TarInfo("python/out")
        link.type = tarfile.SYMTYPE
        link.linkname = str(outside)
        tar.addfile(link)
        evil = tarfile.TarInfo("python/out/through_link.txt")
        evil.size = 4
        tar.addfile(evil, io.BytesIO(b"evil"))
    try:
        project.install_engine(VER, f)
    except (RuntimeError, OSError):
        pass
    assert not (outside / "through_link.txt").exists()


# ---------- 14. the command ----------

def test_command_success(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch,
                         capsys: pytest.CaptureFixture[str]) -> None:
    no_net(monkeypatch)
    Engine().install(monkeypatch)
    f = good_tar(tmp_path)
    code = cli.main(["engine", "install", VER, "--from", str(f)])
    out, err = capsys.readouterr()
    assert code == 0, err
    text = (out + err).lower()
    assert "installed" in text, out
    assert exe_installed(bogo_home, VER).is_file()


def test_command_success_from_download(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch,
                                       capsys: pytest.CaptureFixture[str]) -> None:
    data = good_tar(tmp_path).read_bytes()
    a = asset(wanted(VER), data)
    Net(200, release([a]), {a["browser_download_url"]: data}).install(monkeypatch)
    Engine().install(monkeypatch)
    code = cli.main(["engine", "install", VER])
    out, err = capsys.readouterr()
    assert code == 0, err
    assert "installed" in (out + err).lower()


@pytest.mark.parametrize("case", ["missing", "bad_version", "not_tar", "wrong_version", "already"])
def test_command_failure(case: str, tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch,
                         capsys: pytest.CaptureFixture[str]) -> None:
    no_net(monkeypatch)
    eng = Engine()
    eng.install(monkeypatch)
    version = VER
    f = good_tar(tmp_path)
    if case == "missing":
        f = tmp_path / "nothing.tar.gz"
    elif case == "bad_version":
        version = "3.15.1"
    elif case == "not_tar":
        f = tmp_path / "junk.tar.gz"
        f.write_bytes(b"junk" * 100)
    elif case == "wrong_version":
        eng.answer = "3.12"
    elif case == "already":
        version = project.running_engine()
    code = cli.main(["engine", "install", version, "--from", str(f)])
    out, err = capsys.readouterr()
    assert code != 0
    assert err.strip(), "no reason on stderr"
    assert "Traceback" not in err and "Traceback" not in out
    if case != "already":
        assert_clean(bogo_home, version)


def test_command_failure_bad_status(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch,
                                    capsys: pytest.CaptureFixture[str]) -> None:
    Net(503, "Service Unavailable", {}).install(monkeypatch)
    code = cli.main(["engine", "install", VER])
    out, err = capsys.readouterr()
    assert code != 0 and err.strip()
    assert "Traceback" not in err


def test_command_failure_bad_json(tmp_path: Path, bogo_home: Path, monkeypatch: pytest.MonkeyPatch,
                                  capsys: pytest.CaptureFixture[str]) -> None:
    """Not in the contract word for word: a broken answer must still be a clean error."""
    Net(200, "<html>not json</html>", {}).install(monkeypatch)
    code = cli.main(["engine", "install", VER])
    out, err = capsys.readouterr()
    assert code != 0 and err.strip()
    assert "Traceback" not in err
    assert_clean(bogo_home, VER)


def test_no_real_python_touched() -> None:
    """Guard: the fake engine marker never equals the real engine."""
    assert Path(sys.executable).read_bytes()[:len(MARK)] != MARK
