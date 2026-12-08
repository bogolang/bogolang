"""The proof of DESIGN.md 44.4: an installed Bogolang runs on its own resources.

    python tools/check_install.py INSTALL_FOLDER [--fake FILE.exe]

On Windows, FILE.exe is the false program that tools/build_installer.py builds beside the
installer (false-program.exe): an installed Bogolang carries no compiler to make one.

It sets a hostile scene around an installed Bogolang, the kind a PC with its own Python can
give: a PYTHONPATH with a false `json` and a false `bogolang`, a PYTHONHOME, a PYTHONSTARTUP,
a user folder of packages, and a false `python`, `pip` and `py` first on the PATH. Each false
thing writes a mark when it is used. Then it runs, checks and tests a program, in
and outside a project, and starts the shell. It fails if a mark appears, or if any module or
library that was loaded comes from a place that is neither Bogolang's folder, the program's
folder, nor the system.

It contacts nothing. It leaves ~/.bogolang alone (BOGOLANG_HOME points into a temporary folder).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PROBE = r'''"""Writes down where everything this process loaded came from."""
import json
import os
import site
import sys


def _libraries() -> list[str]:
    if os.name != "nt":
        with open("/proc/self/maps", encoding="utf-8") as f:
            return sorted({line.split()[-1] for line in f if line.split()[-1].startswith("/")})
    import ctypes
    from ctypes import wintypes

    psapi = ctypes.WinDLL("psapi")
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    me = kernel.GetCurrentProcess()
    handles = (wintypes.HMODULE * 4096)()
    needed = wintypes.DWORD()
    psapi.EnumProcessModules(wintypes.HANDLE(me), handles, ctypes.sizeof(handles), ctypes.byref(needed))
    found: list[str] = []
    for i in range(needed.value // ctypes.sizeof(wintypes.HMODULE)):
        name = ctypes.create_unicode_buffer(32768)
        if psapi.GetModuleFileNameExW(wintypes.HANDLE(me), wintypes.HMODULE(handles[i]), name, 32768):
            found.append(name.value)
    return sorted(found)


def report(name: str) -> None:
    out = {
        "name": name,
        "executable": sys.executable,
        "isolated": bool(sys.flags.isolated),
        "user_site": bool(site.ENABLE_USER_SITE),
        "path": list(sys.path),
        "modules": sorted({str(f) for m in list(sys.modules.values()) if (f := getattr(m, "__file__", None))}),
        "libraries": _libraries(),
        "steering": sorted(k for k in os.environ if k.upper().startswith("PYTHON") and k != "PYTHONNOUSERSITE"),
    }
    with open(os.path.join(os.environ["BOGO_PROBE"], f"{name}-{os.getpid()}.json"), "w", encoding="utf-8") as f:
        json.dump(out, f)
'''

PROGRAM = '''import json

import probe


class CLASS:
    @staticmethod
    def main(args: list[str]) -> None:
        x: dict[str, int] = {"x": 2}
        print(json.dumps(x))
        probe.report("NAME")
'''

TEST = '''import probe


class TestOne:
    def test_one(self) -> None:
        probe.report("NAME")
        assert 1 + 1 == 2
'''

MARK_PY = 'import os\nwith open(os.environ["BOGO_MARK"], "a") as f:\n    f.write("WHAT\\n")\n'

def main() -> int:
    args = sys.argv[1:]
    fake = None
    if "--fake" in args:
        at = args.index("--fake")
        fake = Path(args[at + 1]).resolve() if at + 1 < len(args) else None
        del args[at:at + 2]
    if len(args) != 1 or args[0].startswith("--"):
        print(__doc__)
        return 2
    install = Path(args[0]).resolve()
    win = os.name == "nt"
    bogo = install / "bin" / ("bogo.exe" if win else "bogo")
    engine = next((install / "engine").iterdir())
    python = engine / "python.exe" if win else engine / "bin" / "python3"
    if not bogo.is_file() or not python.is_file():
        print(f"not an installed Bogolang: {install}")
        return 2

    with tempfile.TemporaryDirectory(prefix="bogo check ", ignore_cleanup_errors=True) as tmp:  # a space in the path, on purpose
        t = Path(tmp).resolve()
        hostile, fakebin, probes, home, work = t / "hostile", t / "fakebin", t / "probes", t / "home", t / "work"
        for d in (hostile / "bogolang", fakebin, probes, home, work, t / "userbase"):
            d.mkdir(parents=True)
        mark = t / "mark.txt"
        (hostile / "json.py").write_text(MARK_PY.replace("WHAT", "the false json of PYTHONPATH was imported"), encoding="utf-8")
        (hostile / "bogolang" / "__init__.py").write_text(
            MARK_PY.replace("WHAT", "the false bogolang of PYTHONPATH was imported"), encoding="utf-8")
        (hostile / "sitecustomize.py").write_text(
            MARK_PY.replace("WHAT", "the sitecustomize of PYTHONPATH was run"), encoding="utf-8")
        (hostile / "startup.py").write_text(MARK_PY.replace("WHAT", "PYTHONSTARTUP was run"), encoding="utf-8")
        version = engine.name
        usersite = (t / "userbase" / f"Python{version.replace('.', '')}" / "site-packages" if win
                    else t / "userbase" / "lib" / f"python{version}" / "site-packages")
        usersite.mkdir(parents=True)
        (usersite / "mark.pth").write_text(
            'import os; open(os.environ["BOGO_MARK"], "a").write("the user folder of packages was read\\n")\n',
            encoding="utf-8")

        names = ("python", "python3", "pip", "py")
        if win:
            if fake is None or not fake.is_file():
                print("on Windows, give the false program: --fake FOLDER\\false-program.exe (tools/build_installer.py makes it)")
                return 2
            (fakebin / "python.exe").write_bytes(fake.read_bytes())
            for n in names[1:]:
                (fakebin / f"{n}.exe").write_bytes((fakebin / "python.exe").read_bytes())
        else:
            for n in names:
                f = fakebin / n
                f.write_text('#!/bin/sh\necho "a false program on the PATH was started: $0" >> "$BOGO_MARK"\nexit 97\n')
                f.chmod(0o755)

        env = dict(os.environ)
        env.update(PYTHONPATH=str(hostile), PYTHONHOME=str(hostile), PYTHONSTARTUP=str(hostile / "startup.py"),
                   PYTHONUSERBASE=str(t / "userbase"), BOGO_MARK=str(mark), BOGO_PROBE=str(probes),
                   BOGOLANG_HOME=str(home), PATH=str(fakebin) + os.pathsep + env.get("PATH", ""))
        env.pop("PYTHONNOUSERSITE", None)

        problems: list[str] = []

        def run(what: str, cmd: list[str], cwd: Path, stdin: str | None = None, want: int = 0) -> None:
            r = subprocess.run([str(bogo), *cmd], cwd=cwd, env=env, input=stdin, capture_output=True, text=True,
                               errors="replace", timeout=7200)
            print(f"  {what}: exit {r.returncode}")
            if r.returncode != want:
                problems.append(f"{what}: exit {r.returncode}, expected {want}\n{(r.stdout + r.stderr)[-1500:]}")

        # a single program, outside any project
        lone = work / "lone"
        lone.mkdir()
        (lone / "probe.py").write_text(PROBE, encoding="utf-8")
        (lone / "p.bogo").write_text(PROGRAM.replace("NAME", "lone-run").replace("CLASS", "P"), encoding="utf-8")
        run("check, single program", ["check", "p.bogo"], lone)
        run("run, single program", ["run", "p.bogo"], lone)
        run("the short form, single program", ["p.bogo"], lone)
        run("shell", ["shell"], lone, stdin='import probe\nprobe.report("lone-shell")\nexit\n')

        # a project, with its own environment
        run("new project", ["new", "demo"], work)
        demo = work / "demo"
        if demo.is_dir():
            (demo / "probe.py").write_text(PROBE, encoding="utf-8")
            (demo / "q.bogo").write_text(PROGRAM.replace("NAME", "project-run").replace("CLASS", "Q"), encoding="utf-8")
            (demo / "tests").mkdir(exist_ok=True)
            (demo / "tests" / "test_q.bogo").write_text(TEST.replace("NAME", "project-test"), encoding="utf-8")
            run("run, in a project", ["run", "q.bogo"], demo)
            run("test, in a project", ["test"], demo)
            run("shell, in a project", ["shell"], demo, stdin='import probe\nprobe.report("project-shell")\nexit\n')
            run("fmt --check", ["fmt", "--check"], demo, want=0)

        # ------------------------------------------------------------ the verdict
        if mark.exists():
            problems.append("marks were written:\n    " + mark.read_text(encoding="utf-8").replace("\n", "\n    "))

        def allowed(p: str) -> bool:
            q = Path(p).resolve()
            own = (install, work, home)
            if any(q == d or d in q.parents for d in own):
                return True
            low = str(q).lower()
            if win:
                root = os.environ.get("SystemRoot", r"C:\Windows").lower()
                # the antivirus of Windows puts a library of its own into every process
                guard = os.environ.get("ProgramData", r"C:\ProgramData").lower() + "\\microsoft\\windows defender\\"
                return low.startswith((root + "\\", guard))
            return low.startswith(("/lib", "/usr/lib", "/lib64", "/usr/lib64", "/etc/", "/usr/share/zoneinfo",
                                   "/usr/lib/locale")) or low in ("[vdso]", "[heap]", "[stack]")

        expected = {"lone-run", "lone-shell", "project-run", "project-test", "project-shell"}
        seen: set[str] = set()
        for f in sorted(probes.glob("*.json")):
            d = json.loads(f.read_text(encoding="utf-8"))
            seen.add(d["name"])
            if not d["isolated"]:
                problems.append(f'{d["name"]}: the process was not isolated')
            if d["user_site"]:
                problems.append(f'{d["name"]}: the user folder of packages was enabled')
            if d["steering"]:
                problems.append(f'{d["name"]}: settings that steer Python were still there: {d["steering"]}')
            loaded = {Path(p).name.lower() for p in d["libraries"]}
            for kind in ("path", "modules", "libraries"):
                for p in d[kind]:
                    # a module of a package with compiled parts names itself without its folder; its full
                    # path is among the libraries
                    if kind == "modules" and not Path(p).is_absolute() and Path(p).name.lower() in loaded:
                        continue
                    if p and not allowed(p):
                        problems.append(f'{d["name"]}: {kind}: from outside: {p}')
            if not allowed(d["executable"]):
                problems.append(f'{d["name"]}: ran on {d["executable"]}')
            print(f'  report {d["name"]}: {len(d["modules"])} modules, {len(d["libraries"])} libraries, '
                  f'{len(d["path"])} path entries')
        for name in sorted(expected - seen):
            problems.append(f"{name}: no report was written, so nothing is proven for it")

    if problems:
        print(f"\nFAILED: {len(problems)} problems")
        for p in dict.fromkeys(problems):
            print("- " + p)
        return 1
    print("\nPASSED: nothing from outside was used.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
