"""Projects, engines, environments and packages (DESIGN.md section 9)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import bogolang
from bogolang.diag import BogoError, Diag

PROJECT_FILE = "bogo.toml"
# what Bogolang's own built-in commands need. Put in every project environment.
# paramiko 4 and later refuse the old key exchange that many devices in service still need.
# dnspython: dns_check; dpkt: capture files; rich: the drawing of watch (the same bounds as pyproject.toml).
RUNTIME = ["netmiko>=4.3", "paramiko>=3.5.1,<4", "keyring>=24", "pysnmp>=7", "openpyxl>=3.1", "python-docx>=1.1",
           "matplotlib>=3.8", "dnspython>=2.6", "dpkt>=1.9.8", "rich>=13"] + (["tzdata"] if os.name == "nt" else [])
LOCK_FILE = "bogo.lock"
# DESIGN.md 44.4: a Bogolang that was started isolated starts every Python process isolated too,
# so that no setting and no package of a Python the PC already has can reach it
FLAGS = ["-I"] if sys.flags.isolated else []


@dataclass
class Project:
    root: Path
    name: str
    edition: str
    engine: str
    packages: dict[str, str] = field(default_factory=dict)
    strict_host_keys: bool = False  # DESIGN.md 90.45 section 6


def _fail(path: Path, message: str, hint: str = "", line: int = 1) -> BogoError:
    return BogoError([Diag(path, line, 1, 1, "error", message, hint)])


def _line_of(text: str, key: str) -> int:
    for n, row in enumerate(text.splitlines(), 1):
        if row.strip().startswith(key):
            return n
    return 1


def home() -> Path:
    """Bogolang's own folder: BOGOLANG_HOME, or ~/.bogolang."""
    return Path(os.environ.get("BOGOLANG_HOME") or Path.home() / ".bogolang")


def running_engine() -> str:
    return f"{sys.version_info.major}.{sys.version_info.minor}"


def install_dir() -> Path | None:
    """The folder the installer made (DESIGN.md 40.5). None for a Bogolang installed another way."""
    d = Path(sys.base_prefix).parent.parent
    return d if (d / "bin" / ("bogo.exe" if os.name == "nt" else "bogo")).is_file() else None


def own_resources() -> None:
    """DESIGN.md 44.4, for the installed Bogolang: drop what steers a Python from outside, for this
    process and for all it starts (pip, the type checker and the compiler start Pythons of their own)."""
    if sys.flags.isolated:
        for name in [n for n in os.environ if n.upper().startswith("PYTHON") or n == "__PYVENV_LAUNCHER__"]:
            del os.environ[name]
        os.environ["PYTHONNOUSERSITE"] = "1"


# ---------------------------------------------------------------- bogo.toml

def find_project(start: Path) -> Project | None:
    """Walk up from start to the first folder that holds bogo.toml."""
    start = start.resolve()
    for folder in (start, *start.parents):
        if (folder / PROJECT_FILE).is_file():
            return load(folder)
    return None


def load(root: Path) -> Project:
    from bogolang.reader import EDITIONS

    path = root / PROJECT_FILE
    try:
        text = path.read_text(encoding="utf-8")
        data = tomllib.loads(text)
    except OSError:
        raise _fail(path, "cannot read the project file", "Check that bogo.toml exists and can be opened.")
    except tomllib.TOMLDecodeError as e:
        m = re.search(r"line (\d+)", str(e))  # e.lineno exists only from Python 3.14
        raise _fail(path, "bogo.toml is not valid: " + str(e).split(" (at ")[0],
                    'Each line must look like name = "value".', int(m.group(1)) if m else 1)
    proj = data.get("project")
    if not isinstance(proj, dict):
        raise _fail(path, "bogo.toml has no [project] section",
                    'Add [project] with name, edition and engine, for example:\n'
                    '[project]\nname = "myproject"\nedition = "2027"\nengine = "3.15"')
    for key in ("name", "edition", "engine"):
        if not isinstance(proj.get(key), str) or not proj[key]:
            raise _fail(path, f'[project] has no "{key}"',
                        f'Add a line like {key} = "..." under [project].', _line_of(text, "[project]"))
    if proj["edition"] not in EDITIONS:
        raise _fail(path, f'unknown edition "{proj["edition"]}"',
                    "Known editions: " + ", ".join(EDITIONS) + ".", _line_of(text, "edition"))
    strict = proj.get("strict_host_keys", False)
    if not isinstance(strict, bool):
        raise _fail(path, "strict_host_keys must be true or false", "Write strict_host_keys = true, or remove the line.",
                    _line_of(text, "strict_host_keys"))
    packages = data.get("packages", {})
    if not isinstance(packages, dict) or not all(isinstance(v, str) for v in packages.values()):
        raise _fail(path, "[packages] must list name = \"version\" lines",
                    'For example: netmiko = ">=4". Use "*" for any version.', _line_of(text, "[packages]"))
    return Project(root, proj["name"], proj["edition"], proj["engine"], dict(packages), strict)


def _key(name: str) -> str:
    return name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else json.dumps(name)


def save(p: Project) -> None:
    out = ["[project]"]
    out += [f"{k} = {json.dumps(v, ensure_ascii=False)}" for k, v in
            (("name", p.name), ("edition", p.edition), ("engine", p.engine))]
    out += ["strict_host_keys = true"] if p.strict_host_keys else []
    out += ["", "[packages]"]
    out += [f"{_key(k)} = {json.dumps(v, ensure_ascii=False)}" for k, v in sorted(p.packages.items())]
    (p.root / PROJECT_FILE).write_text("\n".join(out) + "\n", encoding="utf-8")


STARTER = '''edition 2027


class Main:
    @staticmethod
    def main(args: list[str]) -> None:
        greeting: str = "Hello from {name}"
        print(greeting)
'''


def new(parent: Path, name: str) -> Project:
    """Create parent/name with bogo.toml, main.bogo and tests/."""
    from bogolang.reader import NEWEST

    root = parent / name
    if root.exists():
        raise FileExistsError(f"{root} already exists. Pick another name or remove that folder.")
    (root / "tests").mkdir(parents=True)
    p = Project(root, name, NEWEST, running_engine(), {})
    save(p)
    (root / "main.bogo").write_text(STARTER.format(name=name), encoding="utf-8")
    return p


# ---------------------------------------------------------------- engines

def engines() -> dict[str, Path]:
    """Installed engines: "major.minor" -> python executable."""
    found = {running_engine(): Path(sys.executable)}
    folder = home() / "engines"
    if folder.is_dir():
        for d in sorted(folder.iterdir()):
            for exe in (d / "python.exe", d / "bin" / "python3"):
                if exe.is_file():
                    found.setdefault(d.name, exe)
                    break
    return found


# where the engines come from: the same project as the engine of the installer (DESIGN.md 40.6)
ENGINE_SOURCE = "https://api.github.com/repos/astral-sh/python-build-standalone/releases/latest"


def _engine_system() -> str:
    """The name python-build-standalone gives to this system."""
    import platform

    if platform.machine().lower() not in ("amd64", "x86_64"):
        raise RuntimeError("Engines can be installed on 64-bit x86 machines only for now.")
    if os.name == "nt":
        return "x86_64-pc-windows-msvc"
    if sys.platform.startswith("linux") and platform.libc_ver()[0] == "glibc":
        return "x86_64-unknown-linux-gnu"
    raise RuntimeError("Engines can be installed on Windows, and on a Linux built on the GNU C library, only for now.")


def _sha256(file: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(file, "rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def install_engine(version: str, file: Path | None = None) -> Path:
    """DESIGN.md 40.6: place engine `version` (like 3.15) in Bogolang's folder, from the internet or
    from `file`. A download is checked against its published sum before anything is unpacked."""
    import tarfile
    import tempfile

    from bogolang import web

    if not re.fullmatch(r"[0-9]+\.[0-9]+", version):
        raise RuntimeError(f'"{version}" is not an engine version. Write it like 3.15.')
    if version in engines():
        raise RuntimeError(f"Engine {version} is already installed. See: bogo engine list")
    folder = home() / "engines"
    if (folder / version).exists():
        # not listed as an engine, so it is something else or a broken rest. It is the engineer's to judge.
        raise RuntimeError(f"The folder {folder / version} exists but holds no engine. Remove it, then try again.")
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="incoming-", dir=folder) as tmp:
        if file is None:
            system = _engine_system()
            status, text, _ = web._fetch(ENGINE_SOURCE, {"User-Agent": "bogolang", "Accept": "application/vnd.github+json"},
                                         True, 30.0)
            if status != 200:
                raise RuntimeError(f"The list of engines could not be read (the server answered {status}). "
                                   "Try later, or bring the file by hand: bogo engine install VERSION --from FILE")
            try:
                listed = json.loads(text)["assets"]
                assets = [a for a in listed if isinstance(a, dict) and isinstance(a.get("name"), str)]
            except (ValueError, KeyError, TypeError):
                raise RuntimeError("The list of engines that the server sent could not be understood. "
                                   "Nothing was installed.") from None
            end = f"-{system}-install_only_stripped.tar.gz"
            mine = [a for a in assets if a["name"].startswith(f"cpython-{version}.") and a["name"].endswith(end)]
            if not mine:
                found = sorted({m.group(1) for a in assets if a["name"].endswith(end)
                                and (m := re.match(r"cpython-([0-9]+\.[0-9]+)\.", a["name"]))},
                               key=lambda v: [int(x) for x in v.split(".")])
                raise RuntimeError(f"No engine {version} is published for this system. Published: {', '.join(found) or 'none'}.")
            asset = mine[0]
            digest, address = str(asset.get("digest") or ""), asset.get("browser_download_url")
            if not digest.startswith("sha256:") or not isinstance(address, str):
                raise RuntimeError("The published sum of this engine could not be read, so it cannot be checked. "
                                   "Nothing was installed.")
            file = Path(tmp) / "engine.tar.gz"  # a name of our own: the published name is text from the network
            print(f"Downloading {asset['name']} ({int(asset.get('size', 0)) // 2**20} MB)", file=sys.stderr)
            web.download(address, file)
            if _sha256(file) != digest[7:].lower():
                raise RuntimeError("The file that arrived does not match its published sum. Nothing was installed.")
        else:
            if not file.is_file():
                raise RuntimeError(f"File not found: {file}")
            # no published sum can be read without the internet: show ours, for the engineer to compare
            print(f"SHA-256 of {file.name}: {_sha256(file)}\nCompare it with the sum published where the file came from.",
                  file=sys.stderr)
        try:
            with tarfile.open(file) as tar:
                # an engine holds one folder, python, and nothing else. Refuse anything that points
                # elsewhere before a single file is written, on every system the same way.
                for member in tar.getmembers():
                    parts = member.name.replace("\\", "/").split("/")
                    if parts[0] != "python" or ".." in parts or member.name.startswith(("/", "\\")):
                        raise RuntimeError("This file is not an engine that Bogolang can use: it holds "
                                           f"an entry outside its folder python ({member.name}).")
                tar.extractall(Path(tmp) / "x", filter="tar")
        except (tarfile.TarError, OSError) as e:
            raise RuntimeError(f"This file is not an engine that Bogolang can use: {e}") from None
        top = Path(tmp) / "x" / "python"
        exe = top / "python.exe" if os.name == "nt" else top / "bin" / "python3"
        r = subprocess.run([str(exe), "-I", "-c", "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')"],
                           capture_output=True, text=True) if exe.is_file() else None
        if r is None or r.returncode != 0:
            raise RuntimeError("This file is not an engine that Bogolang can use on this machine: it does not start.")
        if r.stdout.strip() != version:
            raise RuntimeError(f"This file holds engine {r.stdout.strip()}, not {version}. Nothing was installed.")
        shutil.move(str(top), folder / version)
    return engines()[version]


def engine_python(version: str, where: Path | None = None) -> Path:
    found = engines()
    if version not in found:
        raise _fail(where or Path(PROJECT_FILE), f"engine {version} is not installed",
                    "Installed engines: " + ", ".join(sorted(found)) + ". Use one of them with: bogo engine use VERSION")
    return found[version]


# ---------------------------------------------------------------- environment

def env_dir(p: Project) -> Path:
    return p.root / ".bogo" / "env"


def env_python(p: Project) -> Path:
    if os.name == "nt":
        return env_dir(p) / "Scripts" / "python.exe"
    return env_dir(p) / "bin" / "python"


def _env_engine(p: Project) -> str | None:
    """The "major.minor" the environment was made with, from its pyvenv.cfg."""
    try:
        cfg = (env_dir(p) / "pyvenv.cfg").read_text(encoding="utf-8")
    except OSError:
        return None
    m = re.search(r"^version(?:_info)?\s*=\s*(\d+)\.(\d+)", cfg, re.M)
    return f"{m.group(1)}.{m.group(2)}" if m else None


def _share(p: Project) -> None:
    """Let the environment see Bogolang and the packages beside it (DESIGN.md 40.5): one .pth file,
    read after the environment's own packages, so a version the project holds itself comes first."""
    import sysconfig

    here = str(Path(__file__).resolve().parent.parent)
    text = "".join(f"{d}\n" for d in dict.fromkeys([here, sysconfig.get_path("purelib"), sysconfig.get_path("platlib")]))
    if os.name == "nt":
        site = env_dir(p) / "Lib" / "site-packages"
    else:
        site = env_dir(p) / "lib" / f"python{p.engine}" / "site-packages"
    pth = site / "bogolang.pth"
    try:
        if pth.read_text(encoding="utf-8") == text:
            return
    except OSError:
        pass
    site.mkdir(parents=True, exist_ok=True)
    pth.write_text(text, encoding="utf-8", newline="\n")


def ensure_env(p: Project) -> Path:
    """The environment's python. Made (with the packages) when missing or made by another engine."""
    py = env_python(p)
    if py.is_file() and _env_engine(p) == p.engine and not unfinished(p).exists():
        _share(p)  # Bogolang may have moved or been upgraded since
        return py
    return sync(p)


def _run(p: Project, cmd: list[str], what: str, hint: str) -> subprocess.CompletedProcess[str]:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        detail = (r.stderr or r.stdout or "").strip().splitlines()
        hint = (detail[-1] + "\n" if detail else "") + hint
        raise _fail(p.root / PROJECT_FILE, what, hint)
    return r


def _pip(p: Project, py: Path, args: list[str], source: Path | None, what: str, more: str = "") -> None:
    offline = ["--no-index", "--find-links", str(source)] if source else []
    _run(p, [str(py), *FLAGS, "-m", "pip", *args, *offline], what,
         "Check the package name and version, and the network. For an offline install use --from FOLDER." + more)


def _write_lock(p: Project, py: Path) -> None:
    # --local: what the project added. The packages of the built-in commands are fixed by the release.
    r = _run(p, [str(py), *FLAGS, "-m", "pip", "freeze", "--local"], "could not list the installed packages",
             "Run bogo sync to rebuild the environment.")
    head = f"# Bogolang {bogolang.__version__}: the packages this project added, at exact versions\n"
    (p.root / LOCK_FILE).write_text(head + r.stdout, encoding="utf-8")


def unfinished(p: Project) -> Path:
    """Present while a sync has not ended: the environment is then not used (DESIGN.md 90.47)."""
    return p.root / ".bogo" / "env-unfinished"


def sync(p: Project, source: Path | None = None) -> Path:
    """Delete and remake the environment, then install what bogo.lock (or bogo.toml) lists."""
    try:
        unfinished(p).parent.mkdir(parents=True, exist_ok=True)
        unfinished(p).write_text("bogo sync has not ended: the next command makes the environment again\n",
                                 encoding="utf-8")
    except OSError as e:
        raise _fail(p.root / PROJECT_FILE, "could not make the project environment",
                    f"{e}\nCheck that the folder .bogo of the project can be written.") from e
    shutil.rmtree(env_dir(p), ignore_errors=True)
    _run(p, [str(engine_python(p.engine, p.root / PROJECT_FILE)), *FLAGS, "-m", "venv", str(env_dir(p))],
         "could not make the project environment", "Check that the engine works: bogo engine list")
    py = env_python(p)
    _share(p)
    try:
        # on the engine Bogolang runs on, the environment sees these packages already: no download.
        # Another engine needs its own copies: compiled packages fit one engine only.
        if RUNTIME and p.engine != running_engine():
            _pip(p, py, ["install", *RUNTIME], source, "could not install what the built-in commands need")
    except BogoError as e:
        # not fatal: a program that opens no device session runs without them
        print("warning: the device commands (ssh, show) will not work in this project yet.\n"
              f"    {e.diags[0].hint.splitlines()[0]}\n"
              "    Run bogo sync when the network is back, or bogo sync --from FOLDER.", file=sys.stderr)
    lock = p.root / LOCK_FILE
    if lock.is_file():
        if lock.read_text(encoding="utf-8").strip():
            _pip(p, py, ["install", "-r", str(lock)], source, "could not install the packages in bogo.lock",
                 " Correct the line in bogo.lock, then run the command again.")
    elif p.packages:
        specs = [k + ("" if v in ("", "*") else v) for k, v in sorted(p.packages.items())]
        _pip(p, py, ["install", *specs], source, "could not install the packages in bogo.toml",
             " Correct the line in bogo.toml, then run the command again.")
        _write_lock(p, py)
    unfinished(p).unlink(missing_ok=True)  # last; never in a finally: a stop must leave it
    return py


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def add(p: Project, spec: str, source: Path | None = None) -> None:
    """Install spec (like requests or requests>=2) and record it."""
    m = re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", spec)
    if not m:
        raise _fail(p.root / PROJECT_FILE, f'"{spec}" is not a package name',
                    "Write it like requests or requests>=2.")
    py = ensure_env(p)
    _pip(p, py, ["install", spec], source, f"could not install {spec}")
    for k in [k for k in p.packages if _norm(k) == _norm(m.group())]:
        del p.packages[k]
    p.packages[m.group()] = spec[m.end():].strip() or "*"
    save(p)
    _write_lock(p, py)


def remove(p: Project, name: str) -> None:
    """Uninstall name and drop it from bogo.toml."""
    keys = [k for k in p.packages if _norm(k) == _norm(name)]
    if not keys:
        listed = ", ".join(sorted(p.packages)) or "none"
        raise _fail(p.root / PROJECT_FILE, f"{name} is not in bogo.toml", f"Packages in this project: {listed}.")
    py = ensure_env(p)
    _pip(p, py, ["uninstall", "-y", keys[0]], None, f"could not remove {keys[0]}")
    del p.packages[keys[0]]
    save(p)
    _write_lock(p, py)
