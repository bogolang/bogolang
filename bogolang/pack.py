"""`bogo pack` (DESIGN.md 40.7): one file to share, made with PyInstaller. Bogolang writes no bundler.

The program is already checked. Here its files are gathered
and PyInstaller is run on a start script of three lines (see packed.py for what runs inside).
"""
from __future__ import annotations

import ast
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from bogolang.project import FLAGS, install_dir

# What a packed program never needs: it cannot check or compile other programs (DESIGN.md 40.7).
LEFT_OUT = ("mypy", "mypyc", "black", "blib2to3", "setuptools", "pip", "PyInstaller", "pytest", "_pytest")
_SKIP_FOLDERS = ("dist", "build", "tests", "__pycache__", "node_modules")


def tools_path() -> str:
    """The PATH for the builder: the folder of tools that the installed Bogolang carries comes
    first (DESIGN.md 53.7: objdump and objcopy on Linux), then the PATH of the engineer."""
    here = install_dir()
    carried = [str(here / "tools")] if here is not None and (here / "tools").is_dir() else []
    return os.pathsep.join(carried + [os.environ.get("PATH", "")])


def system_lacks() -> str:
    """Empty when the builder has what it needs. Otherwise what to do, in words.

    On Linux PyInstaller starts the tools objdump and objcopy of GNU binutils. The installed
    Bogolang carries both (DESIGN.md 53.7, 54.2). A Bogolang installed another way takes them
    from the system."""
    if sys.platform.startswith("linux"):
        missing = [n for n in ("objdump", "objcopy") if shutil.which(n, path=tools_path()) is None]
        if missing:
            return (f"bogo pack needs the tool{'s' if len(missing) > 1 else ''} {' and '.join(missing)} on Linux, "
                    "and this Bogolang does not carry them.\n"
                    "The installed Bogolang does. With this one, install the package binutils once:\n"
                    "    Ubuntu, Debian:  sudo apt install binutils\n"
                    "    Red Hat family:  sudo dnf install binutils")
    return ""


def available(py: Path) -> bool:
    r = subprocess.run([str(py), *FLAGS, "-c", "import PyInstaller"], capture_output=True)
    return r.returncode == 0


def _own_files(root: Path, entry: Path, lone: bool) -> list[Path]:
    """The program's own .bogo and .py files. A project: all of them, outside the folders that
    hold no program (those with a dot first, dist, build, tests). A single file: it and the files beside it."""
    if lone:
        return sorted(f for f in root.iterdir() if f.is_file() and f.suffix in (".bogo", ".py"))
    found = []
    for folder, names, files in os.walk(root):
        names[:] = [n for n in names if not n.startswith(".") and n not in _SKIP_FOLDERS]
        found += [Path(folder) / f for f in files if f.endswith((".bogo", ".py"))]
    return sorted(found)


def _imports(files: list[Path]) -> set[str]:
    """Every module these Python files import. PyInstaller reads the start script only, and the
    program travels as data, so its imports must be named to it."""
    names: set[str] = set()
    for f in files:
        try:
            tree = ast.parse(f.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, ValueError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names.add(node.module)
    return names


def pack(py: Path, root: Path, gen: Path, entry: Path, lone: bool, out: Path, name: str,
         icon: Path | None, strict_host_keys: bool = False) -> tuple[Path | None, str]:
    """Make the file. Returns (the file, "") or (None, what PyInstaller said).
    strict_host_keys: the rule of the project travels in the start script (DESIGN.md 90.45 6.7)."""
    with tempfile.TemporaryDirectory(prefix="bogopack", ignore_cleanup_errors=True) as tmp:
        t = Path(tmp)
        own = _own_files(root, entry, lone)
        for f in own:  # the sources travel too: an error message shows the line of the program
            to = t / "root" / f.relative_to(root)
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(f, to)
        shutil.copytree(gen, t / "gen", ignore=shutil.ignore_patterns("__pycache__"))
        rel = entry.relative_to(root).as_posix()
        rule = ", True" if strict_host_keys else ""
        (t / "start.py").write_text(f"from bogolang import packed\n\npacked.main({rel!r}{rule})\n", encoding="utf-8")
        local = {f.relative_to(root).with_suffix("").as_posix().replace("/", ".") for f in own}
        wanted = sorted(n for n in _imports([f for f in (t / "gen").rglob("*.py")] + [f for f in own if f.suffix == ".py"])
                        if n not in local and n.split(".")[0] not in ("bogolang", "__future__") + LEFT_OUT)
        # made in the temporary folder, then moved in place: a stop leaves no half-made file (DESIGN.md 90.18)
        cmd = [str(py), *FLAGS, "-m", "PyInstaller", "--onefile", "--noconfirm", "--log-level", "WARN", "--name", name,
               "--distpath", str(t / "dist"), "--workpath", str(t / "work"), "--specpath", str(t / "work"),
               "--collect-submodules", "bogolang", "--collect-data", "bogolang",
               # where Bogolang itself is: a Bogolang run from its source folder is not found without it
               "--paths", str(Path(__file__).resolve().parent.parent)]
        for folder in ("root", "gen"):
            cmd += ["--add-data", f"{t / folder}{os.pathsep}{folder}"]
        for n in wanted:
            cmd += ["--hidden-import", n]
        for n in LEFT_OUT:
            cmd += ["--exclude-module", n]
        if icon is not None and sys.platform in ("win32", "darwin"):
            cmd += ["--icon", str(icon)]
        cmd.append(str(t / "start.py"))
        r = subprocess.run(cmd, cwd=t, capture_output=True, text=True, errors="replace",
                           env=dict(os.environ, PATH=tools_path()))
        file = name + (".exe" if os.name == "nt" else "")
        if r.returncode != 0 or not (t / "dist" / file).is_file():
            return None, (r.stdout + r.stderr)[-3000:]
        out.mkdir(parents=True, exist_ok=True)
        made, part = out / file, out / (file + ".part")
        try:  # the temporary folder may be on another disk: copy beside, then replace in one step
            shutil.copy2(t / "dist" / file, part)
            os.replace(part, made)
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        return made, ""
