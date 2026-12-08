"""Independent tests of the rule "Bogolang runs on its own resources", in the source tree.

Written from the contract only, before the code was read: docs/install.md ("Bogolang runs on its
own resources", "A PC with no internet", "Another Python engine", "Removal"), docs/tools.md, and
DESIGN.md 44.4, 45.1, 45.2, 49.2. Each test names the sentence it stands on.

The premise. DESIGN.md 45.1: "A Bogolang that was started isolated starts every Python process
isolated too [...] A Bogolang installed with pip into a Python of the user is not isolated."
tools/launcher.sh starts the engine as `python3 -I -m bogolang`. So here Bogolang is started the
same way, `sys.executable -I -m bogolang`, and the Python of this source tree stands for the engine.

The scene is hostile, as in DESIGN.md 44.4 "How it is proven": a PYTHONPATH with false modules, a
PYTHONHOME and a PYTHONUSERBASE, a PYTHONSTARTUP, a user folder of packages, and false `python`,
`py` and `pip` first on the PATH. Each false thing writes a line in a file of marks when used.
Proxies and the pip index point at a listener on 127.0.0.1 that records every connection, so
"contacts nothing" is seen, and nothing can leave this machine.
"""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import in_main

REPO = Path(__file__).resolve().parents[1]
WIN = os.name == "nt"
TOKEN = "xqforeign"  # every hostile path holds it; no test name does
ENGINE = f"{sys.version_info.major}.{sys.version_info.minor}"
SLOW = 600


# ---------------------------------------------------------------- the scene


class Listener:
    """Accepts and records every TCP connection on 127.0.0.1, then closes it without an answer."""

    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(32)
        self.sock.settimeout(0.2)
        self.port: int = self.sock.getsockname()[1]
        self.hits: list[bytes] = []
        self._stop = False
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                continue
            with conn:
                conn.settimeout(1.0)
                try:
                    data = conn.recv(400)
                except OSError:
                    data = b""
                self.hits.append(data or b"(connected)")

    def close(self) -> None:
        self._stop = True
        self._thread.join(5)
        self.sock.close()


class Scene:
    def __init__(self, root: Path, listener: Listener) -> None:
        self.root = root
        self.listener = listener
        self.marks = root / "marks.txt"
        self.pypath = root / "pypath"
        self.pyhome = root / "pyhome"
        self.userbase = root / "userbase"
        self.home = root / "home"
        self.bin = root / "bin"
        self.startup = root / "startup.py"
        for d in (self.pypath, self.pyhome, self.userbase, self.home, self.bin):
            d.mkdir(parents=True)
        self.appdata = self.home / "AppData" / "Roaming"
        self.localappdata = self.home / "AppData" / "Local"
        self.config = self.home / ".config"
        for d in (self.appdata, self.localappdata, self.config):
            d.mkdir(parents=True)
        self._plant()

    def mark_code(self, name: str) -> str:
        return f"open({str(self.marks)!r}, 'a', encoding='utf-8').write({name + chr(10)!r})\n"

    def user_sites(self) -> list[Path]:
        v = sys.version_info
        if WIN:
            tail = Path(f"Python{v.major}{v.minor}") / "site-packages"
            return [self.userbase / tail, self.appdata / "Python" / tail]
        tail = Path("lib") / f"python{v.major}.{v.minor}" / "site-packages"
        return [self.userbase / tail, self.home / ".local" / tail]

    def pip_config(self) -> Path:
        return self.appdata / "pip" / "pip.ini" if WIN else self.config / "pip" / "pip.conf"

    def _plant(self) -> None:
        # PYTHONPATH: false modules that the processes of Bogolang import or start.
        for mod in ("json", "sitecustomize", "usercustomize", "typing_extensions"):
            (self.pypath / f"{mod}.py").write_text(self.mark_code(f"pypath:{mod}"), encoding="utf-8")
        for pkg in ("mypy", "black", "pip", "bogolang", "openpyxl"):
            (self.pypath / pkg).mkdir()
            (self.pypath / pkg / "__init__.py").write_text(self.mark_code(f"pypath:{pkg}"), encoding="utf-8")
        (self.pypath / "pip" / "__main__.py").write_text(self.mark_code("pypath:pip-main"), encoding="utf-8")
        self.startup.write_text(self.mark_code("startup"), encoding="utf-8")
        # The user folder of packages, both where PYTHONUSERBASE and where the usual place puts it.
        for site in self.user_sites():
            site.mkdir(parents=True)
            (site / "usercustomize.py").write_text(self.mark_code("usersite:usercustomize"), encoding="utf-8")
            (site / "zz_mark.pth").write_text("import os; " + self.mark_code("usersite:pth"), encoding="utf-8")
            (site / "tinypkg").mkdir()
            (site / "tinypkg" / "__init__.py").write_text(self.mark_code("usersite:tinypkg"), encoding="utf-8")
        # The pip settings of the user: a company index, here the listener.
        cfg = self.pip_config()
        cfg.parent.mkdir(parents=True)
        cfg.write_text(f"[global]\nindex-url = http://127.0.0.1:{self.listener.port}/simple\n"
                       "retries = 0\ntimeout = 3\n", encoding="utf-8")
        # False programs first on the PATH.
        names = ["python", "python3", f"python{ENGINE}", "py", "pip", "pip3", "pythonw"]
        if WIN:
            for n in names:
                for ext in (".bat", ".cmd"):
                    (self.bin / f"{n}{ext}").write_text(
                        f'@echo path:{n}>>"{self.marks}"\r\n@exit /b 3\r\n', encoding="utf-8")
            # A real python.exe that leaves a mark: a virtual environment with a marking .pth.
            fake = self.root / "fakevenv"
            subprocess.run([sys.executable, "-I", "-m", "venv", "--without-pip", str(fake)], check=True,
                           capture_output=True, timeout=SLOW)
            (fake / "Lib" / "site-packages" / "zz_mark.pth").write_text(
                "import os; " + self.mark_code("path:python.exe"), encoding="utf-8")
            self.fake_scripts = fake / "Scripts"
        else:
            for n in names:
                p = self.bin / n
                p.write_text(f'#!/bin/sh\necho path:{n} >> "{self.marks}"\nexit 3\n', encoding="utf-8")
                p.chmod(0o755)

    def read_marks(self) -> list[str]:
        return self.marks.read_text(encoding="utf-8").split() if self.marks.exists() else []

    def env(self, bogo_home: Path) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items()
               if not k.upper().startswith(("PYTHON", "PIP_", "VIRTUAL_ENV"))
               and k.lower() not in ("http_proxy", "https_proxy", "all_proxy", "no_proxy")}
        proxy = f"http://127.0.0.1:{self.listener.port}"
        path = [str(self.bin)]
        if WIN:
            path.append(str(self.fake_scripts))
        env.update({
            "PYTHONPATH": str(self.pypath),
            "PYTHONHOME": str(self.pyhome),
            "PYTHONSTARTUP": str(self.startup),
            "PYTHONUSERBASE": str(self.userbase),
            "PATH": os.pathsep.join(path + [env.get("PATH", "")]),
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.config),
            "HTTP_PROXY": proxy, "HTTPS_PROXY": proxy, "ALL_PROXY": proxy,
            "http_proxy": proxy, "https_proxy": proxy, "all_proxy": proxy,
            "BOGO_RELEASES": f"https://127.0.0.1:{self.listener.port}/releases",
            "BOGOLANG_HOME": str(bogo_home),
        })
        if WIN:
            env.update({"USERPROFILE": str(self.home), "APPDATA": str(self.appdata),
                        "LOCALAPPDATA": str(self.localappdata)})
        return env


@pytest.fixture(scope="module")
def scene(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Scene]:
    listener = Listener()
    try:
        yield Scene(tmp_path_factory.mktemp(TOKEN), listener)
    finally:
        listener.close()

# The tests start Bogolang isolated, as its launcher does. That needs Bogolang installed in this
# Python (pip install -e ., as the guide of the project says), not only found through PYTHONPATH.
pytestmark = pytest.mark.skipif(
    subprocess.run([sys.executable, "-I", "-c", "import bogolang"], capture_output=True).returncode != 0,
    reason="Bogolang is not installed in this Python: an isolated start cannot find it")


def bogo(scene: Scene, bogo_home: Path, *args: str, cwd: Path, stdin: str | None = None,
         env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """`bogo ARGS` as the launcher starts it: the engine by its full path, isolated."""
    return subprocess.run([sys.executable, "-I", "-m", "bogolang", *args], cwd=cwd,
                          env=env or scene.env(bogo_home), input=stdin if stdin is not None else "",
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=SLOW)


def out(r: subprocess.CompletedProcess[str]) -> str:
    return f"exit {r.returncode}\n--- stdout\n{r.stdout}\n--- stderr\n{r.stderr}"


class Clean:
    """No mark written and no connection made between start and check."""

    def __init__(self, scene: Scene) -> None:
        self.scene = scene
        self.marks = len(scene.read_marks())
        self.hits = len(scene.listener.hits)

    def check(self, r: subprocess.CompletedProcess[str] | None = None) -> None:
        marks = self.scene.read_marks()[self.marks:]
        hits = self.scene.listener.hits[self.hits:]
        where = out(r) if r is not None else ""
        assert not marks, f"a foreign Python resource was used: {marks}\n{where}"
        assert not hits, f"something was contacted: {hits}\n{where}"


def norm(p: str | Path) -> str:
    return os.path.normcase(os.path.realpath(str(p)))


def under(p: str, roots: list[str]) -> bool:
    n = norm(p)
    return any(n == r or n.startswith(r.rstrip(os.sep) + os.sep) for r in roots)


# ---------------------------------------------------------------- programs

PROBE_TOP = "import importlib.util\nimport json\nimport os\nimport sys\nimport helper\n"
PROBE_BODY = """\
files: list[str] = []
for m in list(sys.modules.values()):
    f: object = getattr(m, "__file__", None)
    if isinstance(f, str):
        files.append(f)
spec_o = importlib.util.find_spec("openpyxl")
spec_t = importlib.util.find_spec("tinypkg")
spec_c = importlib.util.find_spec("cycler")
facts: dict[str, object] = {}
facts["isolated"] = sys.flags.isolated
facts["ignore_environment"] = sys.flags.ignore_environment
facts["no_user_site"] = sys.flags.no_user_site
facts["prefix"] = sys.prefix
facts["base_prefix"] = sys.base_prefix
facts["path"] = list(sys.path)
facts["files"] = files
facts["env"] = {k: v for k, v in os.environ.items() if k.upper().startswith("PYTHON")}
facts["openpyxl"] = "" if spec_o is None or spec_o.origin is None else spec_o.origin
facts["tinypkg"] = "" if spec_t is None or spec_t.origin is None else spec_t.origin
facts["cycler"] = "" if spec_c is None or spec_c.origin is None else spec_c.origin
facts["helper"] = helper.WORD
print("PROBE " + json.dumps(facts))
"""
HELPER = 'WORD: str = "beside"\n'


def probe_program() -> str:
    return in_main(PROBE_BODY, top=PROBE_TOP)


def read_probe(r: subprocess.CompletedProcess[str]) -> dict[str, object]:
    for line in r.stdout.splitlines():
        if line.startswith("PROBE "):
            got: dict[str, object] = json.loads(line[6:])
            return got
    raise AssertionError("the program printed no PROBE line\n" + out(r))


def assert_own(facts: dict[str, object], roots: list[str]) -> None:
    """install.md: the engine runs in isolated mode, ignores PYTHONPATH, PYTHONHOME, PYTHONSTARTUP
    and the user's packages. DESIGN.md 45.1: it drops every setting whose name begins with PYTHON."""
    assert facts["isolated"] == 1, facts["isolated"]
    assert facts["ignore_environment"] == 1
    assert facts["no_user_site"] == 1
    env = facts["env"]
    assert isinstance(env, dict)
    foreign_env = {k: v for k, v in env.items() if TOKEN in str(v)}
    assert not foreign_env, f"the user's PYTHON settings reached the program: {foreign_env}"
    paths = facts["path"]
    files = facts["files"]
    assert isinstance(paths, list) and isinstance(files, list)
    assert not [p for p in paths if TOKEN in str(p)], paths
    assert not [f for f in files if TOKEN in str(f)], "a module was loaded from the hostile scene"
    outside = [f for f in files if not under(str(f), roots)]
    assert not outside, f"modules loaded from outside Bogolang, the program and the engine: {outside[:10]}"
    assert TOKEN not in str(facts["tinypkg"]), "the user's folder of packages was seen: " + str(facts["tinypkg"])
    assert facts["helper"] == "beside"


def engine_roots() -> list[str]:
    return [norm(REPO), norm(sys.prefix), norm(sys.base_prefix)]


def write_wheel(folder: Path, name: str, version: str, body: str) -> Path:
    """A small pure-Python wheel, made by hand."""
    folder.mkdir(parents=True, exist_ok=True)
    dist = f"{name}-{version}.dist-info"
    files = {
        f"{name}/__init__.py": body.encode(),
        f"{name}/py.typed": b"",
        f"{dist}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n".encode(),
        f"{dist}/WHEEL": b"Wheel-Version: 1.0\nGenerator: by-hand\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    record = []
    for n, data in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        record.append(f"{n},sha256={digest},{len(data)}")
    record.append(f"{dist}/RECORD,,")
    files[f"{dist}/RECORD"] = ("\n".join(record) + "\n").encode()
    whl = folder / f"{name}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(whl, "w") as z:
        for n, data in files.items():
            z.writestr(n, data)
    return whl


# ---------------------------------------------------------------- the scene itself


def test_the_scene_catches_a_python_that_is_not_isolated(scene: Scene, tmp_path: Path) -> None:
    """A check of this test file, not of Bogolang: without isolation each false thing marks."""
    env = scene.env(tmp_path / "home")
    before = len(scene.read_marks())
    plain = dict(env)
    plain.pop("PYTHONHOME")
    subprocess.run([sys.executable, "-c", "import json"], env=plain, capture_output=True, timeout=60)
    found = shutil.which("python", path=env["PATH"])
    assert found is not None and TOKEN in found, found
    subprocess.run([found, "-c", "pass"], env=env, capture_output=True, timeout=60,
                   shell=found.lower().endswith((".bat", ".cmd")))
    marks = scene.read_marks()[before:]
    assert any(m.startswith("pypath:") for m in marks), marks
    assert any(m.startswith("path:") for m in marks), marks
    # PYTHONHOME pointing at an empty folder stops a Python that is not isolated.
    r = subprocess.run([sys.executable, "-c", "pass"], env=env, capture_output=True, timeout=60)
    assert r.returncode != 0
    # ...and the same Python started isolated is not disturbed by any of it.
    before = len(scene.read_marks())
    r = subprocess.run([sys.executable, "-I", "-c", "import json"], env=env, capture_output=True, timeout=60)
    assert r.returncode == 0 and scene.read_marks()[before:] == []


# ---------------------------------------------------------------- a lone program


@pytest.fixture
def lone(tmp_path: Path) -> Path:
    d = tmp_path / "work"
    d.mkdir()
    (d / "main.bogo").write_text(probe_program(), encoding="utf-8")
    (d / "helper.py").write_text(HELPER, encoding="utf-8")
    return d


def test_version_names_the_running_engine(scene: Scene, tmp_path: Path) -> None:
    """install.md: `bogo` starts the engine by its full path, never `python` on the PATH.
    tools.md: `bogo version` prints the version of Bogolang and of the engine."""
    c = Clean(scene)
    r = bogo(scene, tmp_path / "home", "version", cwd=tmp_path)
    assert r.returncode == 0, out(r)
    assert re.search(rf"Bogolang \S+, engine Python {re.escape(ENGINE)}\b", r.stdout), out(r)
    c.check(r)


def test_check_runs_its_own_type_checker(scene: Scene, lone: Path, tmp_path: Path) -> None:
    """install.md: every process Bogolang starts (the check...) runs isolated; a false `mypy`
    on PYTHONPATH is never imported. The check still works: it finds a real mistake."""
    c = Clean(scene)
    r = bogo(scene, tmp_path / "home", "check", "main.bogo", cwd=lone)
    assert r.returncode == 0, out(r)
    assert "no errors" in r.stdout, out(r)
    (lone / "bad.bogo").write_text(in_main('n: int = "one"\nprint(n)\n', name="Bad"), encoding="utf-8")
    r = bogo(scene, tmp_path / "home", "check", "bad.bogo", cwd=lone)
    assert r.returncode == 1, out(r)
    c.check(r)


def test_run_of_a_lone_program_is_isolated(scene: Scene, lone: Path, tmp_path: Path) -> None:
    """install.md "Bogolang runs on its own resources", items 1 and 2; DESIGN.md 44.4: "Every
    module [...] loaded must come from the folder of Bogolang or from the system"; and "The plain
    .py files beside a program stay importable"."""
    home = tmp_path / "home"
    c = Clean(scene)
    r = bogo(scene, home, "run", "main.bogo", cwd=lone)
    assert r.returncode == 0, out(r)
    assert_own(read_probe(r), engine_roots() + [norm(lone), norm(home)])
    c.check(r)


def test_short_form_is_isolated_too(scene: Scene, lone: Path, tmp_path: Path) -> None:
    """tools.md: `bogo FILE.bogo` is the short form of `bogo run FILE.bogo`."""
    home = tmp_path / "home"
    c = Clean(scene)
    r = bogo(scene, home, "main.bogo", cwd=lone)
    assert r.returncode == 0, out(r)
    assert_own(read_probe(r), engine_roots() + [norm(lone), norm(home)])
    c.check(r)


TEST_FILE = f"""\
edition 2027
import os
import sys


class TestOwn:
    def test_isolated(self) -> None:
        assert sys.flags.isolated == 1

    def test_no_foreign_setting(self) -> None:
        for key, value in os.environ.items():
            assert not (key.upper().startswith("PYTHON") and "{TOKEN}" in value), key

    def test_no_user_packages(self) -> None:
        assert "{TOKEN}" not in " ".join(sys.path)
"""


def test_bogo_test_runs_isolated(scene: Scene, tmp_path: Path) -> None:
    """install.md: every process Bogolang starts (the tests) runs isolated. tools.md: each test
    file runs in a process of its own; exit code 0 when all pass."""
    d = tmp_path / "work"
    d.mkdir()
    (d / "test_own.bogo").write_text(TEST_FILE, encoding="utf-8")
    c = Clean(scene)
    r = bogo(scene, tmp_path / "home", "test", "test_own.bogo", cwd=d)
    assert r.returncode == 0, out(r)
    c.check(r)


SHELL_LINES = "import sys\nprint('ISO', sys.flags.isolated)\nimport helper\nprint('HELPER', helper.WORD)\nexit\n"


def test_shell_is_isolated_and_sees_the_folder(scene: Scene, lone: Path, tmp_path: Path) -> None:
    """install.md: the shell runs isolated, PYTHONSTARTUP is ignored. DESIGN.md 45.2: the shell
    adds the folder of the engineer (the current folder outside a project) to its search path."""
    c = Clean(scene)
    r = bogo(scene, tmp_path / "home", "shell", cwd=lone, stdin=SHELL_LINES)
    assert "ISO 1" in r.stdout, out(r)
    assert "HELPER beside" in r.stdout, out(r)
    c.check(r)


def test_fmt_uses_its_own_formatter(scene: Scene, tmp_path: Path) -> None:
    """install.md: Black is carried inside the engine; a false `black` on PYTHONPATH is never
    used. tools.md: `--check` lists the files that would change, exit code 1."""
    d = tmp_path / "work"
    d.mkdir()
    f = d / "main.bogo"
    f.write_text(in_main("n: int = 1+2\nprint(n)\n"), encoding="utf-8")
    c = Clean(scene)
    r = bogo(scene, tmp_path / "home", "fmt", "--check", "main.bogo", cwd=d)
    assert r.returncode == 1, out(r)
    assert "would be tidied" in r.stdout, out(r)
    c.check(r)


def test_engine_list_shows_no_python_of_the_pc(scene: Scene, tmp_path: Path) -> None:
    """install.md: Bogolang does not use the Python of the PC; engines are its own and those in
    ~/.bogolang/engines. With an empty home, only the running engine can be listed."""
    c = Clean(scene)
    r = bogo(scene, tmp_path / "home", "engine", "list", cwd=tmp_path)
    assert r.returncode == 0, out(r)
    versions = set(re.findall(r"\b3\.\d+\b", r.stdout))
    assert versions <= {ENGINE}, out(r)
    assert TOKEN not in r.stdout + r.stderr, out(r)
    c.check(r)


# ---------------------------------------------------------------- engines


def fake_engine_tar(tmp_path: Path, version: str) -> Path:
    """An engine file that holds a real engine of another version: it starts THIS Python."""
    tar = tmp_path / f"cpython-{version}.1+20991231-fake-install_only_stripped.tar.gz"
    with tarfile.open(tar, "w:gz") as t:
        def add(name: str, data: bytes, mode: int = 0o644) -> None:
            import io
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = mode
            t.addfile(info, io.BytesIO(data))
        if WIN:
            add("python/python.exe", Path(sys.executable).read_bytes(), 0o755)
            add("python/pyvenv.cfg", f"home = {sys.base_prefix}\n".encode())
        else:
            add("python/bin/python3", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n'.encode(), 0o755)
    return tar


@pytest.mark.skipif(not (WIN or sys.platform.startswith("linux")), reason="engines exist for Windows and Linux only")
def test_engine_from_file_is_started_isolated_and_refused(scene: Scene, tmp_path: Path) -> None:
    """install.md "Another Python engine": `--from FILE` contacts nothing and prints the sum;
    the engine is started once and asked its version; another version is refused and nothing is
    placed. With "every process Bogolang starts" isolated, that start marks nothing."""
    home = tmp_path / "home"
    f = fake_engine_tar(tmp_path, "3.97")
    c = Clean(scene)
    r = bogo(scene, home, "engine", "install", "3.97", "--from", str(f), cwd=tmp_path)
    assert r.returncode != 0, out(r)
    assert hashlib.sha256(f.read_bytes()).hexdigest() in (r.stdout + r.stderr).lower(), out(r)
    assert ENGINE in r.stderr + r.stdout, "the engine was not started and asked its version\n" + out(r)
    assert not (home / "engines" / "3.97").exists(), out(r)
    c.check(r)


# ---------------------------------------------------------------- a project


class Project:
    def __init__(self, scene: Scene, root: Path) -> None:
        self.scene = scene
        self.home = root / "home"
        self.dir = root / "proj"
        c = Clean(scene)
        self.new = bogo(scene, self.home, "new", "proj", cwd=root)
        self.new_marks = scene.read_marks()[c.marks:]
        self.new_hits = scene.listener.hits[c.hits:]
        if self.new.returncode == 0:
            (self.dir / "main.bogo").write_text(probe_program(), encoding="utf-8")
            (self.dir / "helper.py").write_text(HELPER, encoding="utf-8")
            (self.dir / "tests").mkdir(exist_ok=True)
            (self.dir / "tests" / "test_own.bogo").write_text(TEST_FILE, encoding="utf-8")

    def run(self, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
        return bogo(self.scene, self.home, *args, cwd=self.dir, stdin=stdin)

    def roots(self) -> list[str]:
        return engine_roots() + [norm(self.dir), norm(self.home)]


@pytest.fixture(scope="module")
def project(scene: Scene, tmp_path_factory: pytest.TempPathFactory) -> Project:
    """One project for the module: making an environment is slow."""
    return Project(scene, tmp_path_factory.mktemp("projects"))


def test_new_project_downloads_nothing(project: Project) -> None:
    """install.md "A PC with no internet": a new project downloads nothing. tools.md: so a new
    project downloads nothing."""
    assert project.new.returncode == 0, out(project.new)
    assert (project.dir / "bogo.toml").is_file()
    assert not project.new_marks, project.new_marks
    assert not project.new_hits, project.new_hits


def test_project_env_is_made_from_the_engine(project: Project) -> None:
    """install.md: a project environment is made from the engine of Bogolang and sees its packages
    only. tools.md: it sees the packages of Bogolang itself. Isolation holds in a project too."""
    assert project.new.returncode == 0, out(project.new)
    c = Clean(project.scene)
    r = project.run("run", "main.bogo")
    assert r.returncode == 0, out(r)
    facts = read_probe(r)
    assert norm(str(facts["base_prefix"])) == norm(sys.base_prefix), facts["base_prefix"]
    assert under(str(facts["prefix"]), [norm(project.dir)]), "the program does not run in the project environment"
    assert_own(facts, project.roots())
    paths = facts["path"]
    assert isinstance(paths, list)
    outside = [p for p in paths if p and not under(str(p), project.roots())]
    assert not outside, f"the environment sees folders outside Bogolang and the project: {outside}"
    assert facts["openpyxl"], "a package that Bogolang carries is not seen in the project"
    assert facts["tinypkg"] == "", "a package the project did not add is seen: " + str(facts["tinypkg"])
    c.check(r)


def site_packages(project: Project) -> list[Path]:
    return [p for p in (project.dir / ".bogo").rglob("site-packages") if p.is_dir()]


def test_project_env_holds_only_what_the_project_adds(project: Project) -> None:
    """install.md: "Its environment sees the packages that Bogolang carries, and holds only what
    the project adds." No carried package is copied into a new project on the same engine."""
    assert project.new.returncode == 0, out(project.new)
    sites = site_packages(project)
    assert sites, "no site-packages folder in .bogo"
    held = {d.name.split("-")[0].lower() for s in sites for d in s.glob("*.dist-info")}
    carried = {"mypy", "black", "netmiko", "paramiko", "openpyxl", "matplotlib", "pyinstaller", "keyring"}
    assert not held & carried, f"the new environment holds copies of carried packages: {sorted(held)}"


def test_project_tests_run_isolated(project: Project) -> None:
    """install.md: every process Bogolang starts (the tests) runs isolated."""
    assert project.new.returncode == 0, out(project.new)
    c = Clean(project.scene)
    r = project.run("test")
    assert r.returncode == 0, out(r)
    c.check(r)


def test_project_check_and_fmt(project: Project) -> None:
    """install.md: the check runs isolated; tools.md: `bogo check` with no file checks main.bogo."""
    assert project.new.returncode == 0, out(project.new)
    c = Clean(project.scene)
    r = project.run("check")
    assert r.returncode == 0, out(r)
    r = project.run("fmt", "--check")
    assert r.returncode in (0, 1), out(r)
    c.check(r)


def test_project_shell_sees_the_project(project: Project) -> None:
    """tools.md: inside a project the shell uses the packages of the project. DESIGN.md 45.2: it
    adds the project folder to its search path."""
    assert project.new.returncode == 0, out(project.new)
    c = Clean(project.scene)
    r = project.run("shell", stdin=SHELL_LINES)
    assert "ISO 1" in r.stdout, out(r)
    assert "HELPER beside" in r.stdout, out(r)
    c.check(r)


def test_project_env_command(project: Project) -> None:
    """tools.md: `bogo env` shows the project, its engine and the Python of its environment.
    That Python is the project's, not one found on the PATH."""
    assert project.new.returncode == 0, out(project.new)
    c = Clean(project.scene)
    r = project.run("env")
    assert r.returncode == 0, out(r)
    assert TOKEN not in r.stdout, out(r)
    assert ENGINE in r.stdout, out(r)
    c.check(r)


def test_zz_add_keeps_pip_settings_then_from_folder_contacts_nothing(project: Project, tmp_path: Path) -> None:
    """Runs last: it changes the shared project.

    1. install.md table: "The pip settings of the user, if any" are taken, "so a company package
       index or proxy keeps working for `bogo add`". The user's pip.ini/pip.conf names the
       listener as index: `bogo add` must ask it.
    2. install.md: `bogo add NAME --from FOLDER` installs from package files in a folder; tools.md:
       "with no internet". The same pip settings stay in place: nothing may be asked.
    3. DESIGN.md 45.1: a version the project added comes first, before the carried one.
    4. install.md / tools.md: `bogo sync --from FOLDER` makes the environment again, offline.
    5. tools.md: `bogo add` writes the package in bogo.toml and bogo.lock.
    """
    assert project.new.returncode == 0, out(project.new)
    scene = project.scene
    wheels = tmp_path / "wheels"
    write_wheel(wheels, "tinypkg", "1.0", 'WORD: str = "tiny"\n')
    write_wheel(wheels, "cycler", "99.0", 'WORD: str = "the project copy"\n')

    hits = len(scene.listener.hits)
    r = project.run("add", "tinypkg")
    asked = scene.listener.hits[hits:]
    assert asked, "the pip settings of the user were not used: the company index was never asked\n" + out(r)
    assert r.returncode != 0, out(r)

    c = Clean(scene)
    r = project.run("add", "tinypkg", "--from", str(wheels))
    assert r.returncode == 0, out(r)
    r2 = project.run("add", "cycler==99.0", "--from", str(wheels))
    assert r2.returncode == 0, out(r2)
    c.check(r2)
    toml = (project.dir / "bogo.toml").read_text(encoding="utf-8")
    lock = (project.dir / "bogo.lock").read_text(encoding="utf-8")
    assert "tinypkg" in toml and "tinypkg" in lock, toml + lock

    r = project.run("run", "main.bogo")
    assert r.returncode == 0, out(r)
    facts = read_probe(r)
    assert under(str(facts["tinypkg"]), [norm(project.dir)]), facts["tinypkg"]
    assert under(str(facts["cycler"]), [norm(project.dir)]), f"the carried cycler came first: {facts['cycler']}"
    c.check(r)

    c = Clean(scene)
    r = project.run("sync", "--from", str(wheels))
    assert r.returncode == 0, out(r)
    r = project.run("run", "main.bogo")
    assert r.returncode == 0, out(r)
    facts = read_probe(r)
    assert under(str(facts["tinypkg"]), [norm(project.dir)]), facts["tinypkg"]
    assert_own(facts, project.roots())
    c.check(r)


# ---------------------------------------------------------------- upgrade and uninstall


@pytest.mark.parametrize("host", [
    "192.0.2.1",
])
def test_upgrade_check_refuses_a_releases_address_without_https(scene: Scene, tmp_path: Path, host: str) -> None:
    """tools.md `bogo upgrade` and releasing.md "A mirror inside a company": "The address must
    start with `https://`." Refused before any contact. The proxies point at the listener, so a
    non-local address that is not refused is still caught on this machine."""
    port = scene.listener.port
    env = scene.env(tmp_path / "home")
    env["BOGO_RELEASES"] = f"http://{host}:{port}/releases"
    c = Clean(scene)
    r = bogo(scene, tmp_path / "home", "upgrade", "--check", cwd=tmp_path, env=env)
    assert r.returncode != 0, out(r)
    assert "https://" in r.stdout + r.stderr, out(r)
    c.check(r)


def test_upgrade_of_a_source_tree_says_so(scene: Scene, tmp_path: Path) -> None:
    """tools.md `bogo upgrade`: "It works for a Bogolang put in place by its installer. Installed
    another way, it says so." This source tree is installed another way. No installer is started
    (the false programs on the PATH would mark), and nothing outside 127.0.0.1 can be reached."""
    before = len(scene.read_marks())
    r = bogo(scene, tmp_path / "home", "upgrade", cwd=tmp_path, stdin="n\n")
    assert r.returncode != 0, out(r)
    assert "install" in (r.stdout + r.stderr).lower(), out(r)
    assert scene.read_marks()[before:] == [], out(r)


@pytest.mark.skipif(not WIN and (Path(sys.base_prefix).parent.parent / "bin" / "bogo").exists(),
                    reason="this Python is the engine of an installed Bogolang: only the answer no would protect it")
def test_uninstall_of_a_source_tree_removes_nothing(scene: Scene, tmp_path: Path) -> None:
    """install.md "Removal": on Windows `bogo uninstall` says to remove Bogolang in "Apps"; on
    Linux it asks first and does nothing on no. tools.md: it removes a Bogolang put in place by
    the Linux installer. Answered no, and in a source tree, nothing is removed."""
    keep = [REPO / "bogolang" / "__init__.py", Path(sys.executable), REPO / "pyproject.toml"]
    c = Clean(scene)
    r = bogo(scene, tmp_path / "home", "uninstall", cwd=tmp_path, stdin="n\n")
    for p in keep:
        assert p.exists(), f"{p} is gone\n{out(r)}"
    if WIN:
        assert "Apps" in r.stdout + r.stderr, out(r)
    c.check(r)
