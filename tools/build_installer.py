"""Build the installer of Bogolang for the system this runs on (DESIGN.md 40.5, 44.4, 53, 54).

    python tools/build_installer.py --engine ENGINE.tar.gz --out FOLDER
        [--wheels FOLDER]     take the packages from this folder, not from the internet
        [--winlibs FOLDER]    Windows: reuse the C library files built before (they take about 20 minutes)
        [--binutils FOLDER]   Linux: the folder with objdump and objcopy built in one piece, the licence
                              file COPYING3 and the source archive binutils-*.tar.* they were built from
        [--iscc ISCC.exe]     Windows: the compiler of Inno Setup. Without it the folder is laid out and
                              the script for Inno Setup is written, and the installer itself is not made
        [--makeself FILE]     Linux: makeself-VERSION.run. Without it the folder is laid out only
        [--vsix FILE]         the VS Code extension file made by tools/make_vsix.py, carried in the
                              folder editors. Without it the installation has no extension file
        [--no-check]          do not run tools/check_install.py on the result

ENGINE.tar.gz is an "install_only" file of python-build-standalone for this system. Check its
SHA-256 sum before you give it here.

Nothing of a compiler goes into the installer (DESIGN.md 53.3). On Windows the command bogo.exe
is still built here from tools/launcher.c, with Zig: so the Python that runs this script must
have the package ziglang. It is a tool of the build machine only.

It makes, in FOLDER:
    stage/Bogolang/                the installed layout, as it will be on the engineer's machine
    winlibs/                       Windows: C library files of Zig, kept for the next build. Not carried.
    false-program.exe              Windows: for tools/check_install.py --fake
    bogolang-VERSION-windows-x64.exe   or   bogolang-VERSION-linux-x64.run
    binutils-*.tar.*               Linux: the source of the two carried tools, to publish beside the installer
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
WIN = os.name == "nt"

# The false program of the proof on Windows (check_install.py). It uses the system directly and no
# C library, so it is built in a second.
FAKE_C = r'''#include <windows.h>
void start(void) {
    char mark[4096];
    DWORD n = GetEnvironmentVariableA("BOGO_MARK", mark, sizeof mark), done;
    if (n > 0 && n < sizeof mark) {
        HANDLE f = CreateFileA(mark, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_ALWAYS, 0, NULL);
        if (f != INVALID_HANDLE_VALUE) {
            const char text[] = "a false program on the PATH was started\n";
            WriteFile(f, text, sizeof text - 1, &done, NULL);
            CloseHandle(f);
        }
    }
    ExitProcess(97);
}
'''

SAMPLE_C = '''#include <stdio.h>
#include <math.h>
__declspec(dllexport) double f(double x) { printf("%f", x); return sqrt(x); }
'''


def say(text: str) -> None:
    print(f"build: {text}", flush=True)


def run(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", **kw)  # type: ignore[call-overload]
    if r.returncode:
        sys.exit(f"build: this step failed: {' '.join(cmd[:6])} ...\n{(r.stdout + r.stderr)[-3000:]}")
    return r  # type: ignore[no-any-return]


def version() -> str:
    m = re.search(r'^__version__\s*=\s*"([^"]+)"', (REPO / "bogolang" / "__init__.py").read_text(encoding="utf-8"), re.M)
    if not m:
        sys.exit("build: the version of Bogolang was not found in bogolang/__init__.py")
    return m.group(1)


def build_winlibs(python: Path, out: Path) -> None:
    """Let Zig build the C library of Windows once, and collect the files it hands to its linker."""
    say("building the C library of Windows with Zig. This takes about 20 minutes, once per version of Zig.")
    with tempfile.TemporaryDirectory(prefix="bogowinlibs", ignore_cleanup_errors=True) as tmp:
        t = Path(tmp)
        (t / "t.c").write_text(SAMPLE_C, encoding="utf-8")
        env = dict(os.environ, ZIG_GLOBAL_CACHE_DIR=str(t / "cache"), ZIG_LOCAL_CACHE_DIR=str(t / "cache"),
                   ZIG_VERBOSE_LINK="1")
        r = run([str(python), "-I", "-m", "ziglang", "cc", "-target", "x86_64-windows-gnu", "-shared", "-O2",
                 "-o", str(t / "t.dll"), str(t / "t.c")], cwd=t, env=env)
        found = [Path(w) for w in (r.stdout + r.stderr).split()
                 if w.lower().endswith((".lib", ".obj")) and Path(w).is_absolute() and Path(w).name != "t.obj"
                 and (t / "cache") in Path(w).parents]
        if len(found) < 10:
            sys.exit("build: Zig did not show the libraries it links. Its output was:\n" + (r.stdout + r.stderr)[-2000:])
        out.mkdir(parents=True, exist_ok=True)
        for f in found:
            shutil.copy(f, out / f.name)
    say(f"{len(found)} library files, {round(sum(f.stat().st_size for f in out.iterdir()) / 1e6)} MB, in {out}")


def licences(stage: Path, site: Path, engine: Path, binutils: Path | None) -> None:
    """LICENSES/: the licence of every part carried, and one list of them."""
    out = stage / "LICENSES"
    out.mkdir()
    shutil.copy(REPO / "LICENSE", out / "Bogolang.txt")
    for name in ("LICENSE.txt", "LICENSE"):
        if (engine / name).is_file():
            shutil.copy(engine / name, out / "Python-engine.txt")
    rows: list[str] = []
    for info in sorted(site.glob("*.dist-info"), key=lambda p: p.name.lower()):
        meta = (info / "METADATA").read_text(encoding="utf-8", errors="replace") if (info / "METADATA").is_file() else ""
        head = meta.split("\n\n", 1)[0]

        def field(key: str) -> str:
            m = re.search(rf"^{key}: (.+)$", head, re.M)
            return m.group(1).strip() if m else ""

        name, ver = field("Name"), field("Version")
        lic = field("License-Expression") or field("License").splitlines()[0] if (field("License-Expression") or field("License")) else ""
        if not lic or len(lic) > 80:
            classes = re.findall(r"^Classifier: License :: (?:OSI Approved :: )?(.+)$", head, re.M)
            lic = "; ".join(classes) or "NOT STATED: read the licence file"
        files = [f for f in info.rglob("*") if f.is_file() and re.match(r"(?i)(licen[sc]e|copying|notice|authors)", f.name)]
        for f in files:
            shutil.copy(f, out / f"{name}-{f.name}{'' if f.suffix else '.txt'}")
        rows.append(f"{name}\t{ver}\t{lic}\t{len(files)} licence file(s)")
    tools = ""
    if WIN:
        import importlib.util

        spec = importlib.util.find_spec("ziglang")
        zig = Path(spec.origin).parent if spec is not None and spec.origin else Path("no-zig")
        for f in (zig / "LICENSE", zig / "lib" / "libc" / "mingw" / "COPYING"):
            if f.is_file():
                shutil.copy(f, out / f"Zig-{f.parent.name}-{f.name}.txt")
        tools = ("Windows only: the command bogo.exe is built with Zig (MIT) and may hold small parts of the "
                 "import libraries of MinGW-w64 and of the LLVM compiler support library. See the Zig-* files.\n")
    elif binutils is not None:
        shutil.copy(binutils / "COPYING3", out / "GNU-binutils-COPYING3.txt")
        source = next(binutils.glob("binutils-*.tar.*")).name
        tools = ("Linux only: the folder tools holds objdump and objcopy of GNU binutils, for bogo pack. They are "
                 "under the GNU General Public License, version 3 or later (GNU-binutils-COPYING3.txt), carried "
                 f"unchanged and started as separate programs. Their source is the file {source}, published "
                 "beside this installer; ask whoever gave you this installer for it if you did not get it.\n")
        if (binutils / "musl-COPYRIGHT").is_file():  # the C library inside the two tools
            shutil.copy(binutils / "musl-COPYRIGHT", out / "musl-COPYRIGHT.txt")
            tools += "The two tools hold the C library musl inside them (MIT licence, musl-COPYRIGHT.txt).\n"
    (out / "INDEX.txt").write_text(
        "What this Bogolang carries, and under which licence. The licence texts are the other files of this folder.\n\n"
        "Bogolang itself\tMIT\tBogolang.txt\n"
        "The Python engine (python-build-standalone) and the libraries built into it\tPython-engine.txt\n"
        + tools +
        "PyInstaller, the builder behind bogo pack, is under the GPL, version 2 or later, with an exception "
        "for the programs it packs. It is carried unchanged. Its source: https://github.com/pyinstaller/pyinstaller "
        "(the release of the version listed below).\n\n"
        "package\tversion\tlicence, as the package states it\tfiles\n" + "\n".join(rows) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="Build the installer of Bogolang for this system.")
    ap.add_argument("--engine", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--wheels")
    ap.add_argument("--winlibs")
    ap.add_argument("--binutils")
    ap.add_argument("--iscc")
    ap.add_argument("--makeself")
    ap.add_argument("--vsix", help="the VS Code extension file made by tools/make_vsix.py; carried in the folder editors")
    ap.add_argument("--no-check", action="store_true")
    a = ap.parse_args()

    ver = version()
    binutils = Path(a.binutils).resolve() if a.binutils else None
    if WIN:
        import importlib.util

        if importlib.util.find_spec("ziglang") is None:
            sys.exit("build: the Python that runs this script needs the package ziglang, to build bogo.exe.\n"
                     "It is a tool of the build machine only and does not go into the installer.")
    elif binutils is None:
        say("no --binutils given: this Bogolang will not carry objdump and objcopy, and bogo pack will ask the system for them")
    elif not all((binutils / n).is_file() for n in ("objdump", "objcopy", "COPYING3")) or not list(binutils.glob("binutils-*.tar.*")):
        sys.exit("build: --binutils must hold objdump, objcopy, COPYING3 and the source archive binutils-*.tar.*")
    out = Path(a.out).resolve()
    stage = out / "stage" / "Bogolang"
    shutil.rmtree(out / "stage", ignore_errors=True)
    stage.mkdir(parents=True)

    # ---- the engine
    say(f"Bogolang {ver}: unpacking the engine")
    with tempfile.TemporaryDirectory(prefix="bogoengine", dir=out) as tmp:
        with tarfile.open(a.engine) as tar:
            tar.extractall(tmp, filter="tar")
        top = Path(tmp) / "python"
        if not top.is_dir():
            sys.exit("build: this is not an install_only file of python-build-standalone: no folder python inside")
        python0 = top / "python.exe" if WIN else top / "bin" / "python3"
        minor = run([str(python0), "-I", "-c", "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')"]).stdout.strip()
        (stage / "engine").mkdir()
        shutil.move(str(top), stage / "engine" / minor)
    engine = stage / "engine" / minor
    python = engine / "python.exe" if WIN else engine / "bin" / "python3"
    site = engine / "Lib" / "site-packages" if WIN else engine / "lib" / f"python{minor}" / "site-packages"

    # ---- the packages, at the versions that were tested together, then Bogolang itself
    say("installing the packages")
    pip = [str(python), "-I", "-m", "pip", "install", "--disable-pip-version-check", "--no-warn-script-location",
           "--no-cache-dir", "--no-compile"]
    source = ["--no-index", "--find-links", str(Path(a.wheels).resolve())] if a.wheels else []
    # PyYAML has no ready build for a new engine at first. With this setting its source builds as plain
    # Python, with no C compiler (DESIGN.md 54.1). Where a ready build exists, pip takes that and the setting does nothing.
    run([*pip, *source, "-r", str(TOOLS / "versions.txt")], env=dict(os.environ, PYYAML_FORCE_LIBYAML="0"))
    run([str(python), "-I", "-c", "import yaml, netmiko"])
    with tempfile.TemporaryDirectory(prefix="bogosrc") as tmp:  # a clean copy: no build folder is left in the source
        src = Path(tmp) / "src"
        shutil.copytree(REPO, src, ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__", ".mypy_cache",
                                                                 ".pytest_cache", "proof", "build", "*.egg-info"))
        run([*pip, *source, "--no-deps", str(src)])
    for junk in list(engine.rglob("__pycache__")):
        shutil.rmtree(junk, ignore_errors=True)

    # ---- Windows: the command, built with the Zig of the build machine. Nothing of Zig is carried.
    (stage / "bin").mkdir()
    if WIN:
        kept = Path(a.winlibs).resolve() if a.winlibs else out / "winlibs"
        if not (kept / "libmingw32.lib").is_file():
            build_winlibs(Path(sys.executable), kept)
        say("compiling bogo.exe")
        with tempfile.TemporaryDirectory(prefix="bogolauncher", ignore_cleanup_errors=True) as tmp:
            t = Path(tmp)
            shutil.copy(REPO / "bogolang" / "data" / "icon.ico", t / "icon.ico")
            (t / "icon.rc").write_text('1 ICON "icon.ico"\n', encoding="utf-8")
            shutil.copy(TOOLS / "launcher.c", t / "launcher.c")
            zig = [sys.executable, "-m", "ziglang", "cc", "-target", "x86_64-windows-gnu"]
            env = dict(os.environ, ZIG_GLOBAL_CACHE_DIR=str(t / "cache"), ZIG_LOCAL_CACHE_DIR=str(t / "cache"))
            # in two steps (DESIGN.md 46): the headers come with the compile step, the ready libraries
            # with the link step. The launcher uses no C library and has an entry of its own, so the
            # start code of a program, which winlibs lacks, is not needed.
            run([*zig, "-O2", f'-DENGINE=L"{minor}"', "-c", "launcher.c", "-o", "launcher.obj"], cwd=t, env=env)
            libs = [str(f) for f in sorted(kept.iterdir()) if f.name != "dllcrt2.obj"]
            run([*zig, "-nostdlib", "-s", "-Wl,-e,bogo_start", "-Wl,--subsystem,console", "launcher.obj", "icon.rc", *libs,
                 "-o", str(stage / "bin" / "bogo.exe")], cwd=t, env=env)
            # the false program of the proof: the installed Bogolang has no compiler to build it
            (t / "fake.c").write_text(FAKE_C, encoding="utf-8")
            run([*zig, "-O1", "-c", "fake.c", "-o", "fake.obj"], cwd=t, env=env)
            run([*zig, "-nostdlib", "-Wl,-e,start", "fake.obj", str(kept / "kernel32.lib"), str(kept / "compiler_rt.lib"),
                 "-o", str(out / "false-program.exe")], cwd=t, env=env)
    else:
        text = (TOOLS / "launcher.sh").read_text(encoding="utf-8").replace("@ENGINE@", minor)
        (stage / "bin" / "bogo").write_text(text, encoding="utf-8", newline="\n")
        (stage / "bin" / "bogo").chmod(0o755)
        if binutils is not None:  # DESIGN.md 53.7: what bogo pack needs on Linux
            (stage / "tools").mkdir()
            for n in ("objdump", "objcopy"):
                shutil.copy(binutils / n, stage / "tools" / n)
                (stage / "tools" / n).chmod(0o755)
            for f in binutils.glob("binutils-*.tar.*"):
                shutil.copy(f, out / f.name)

    for name in ("examples", "docs"):  # DESIGN.md 60.2, 60.3: carried for the engineer to read and run
        if (REPO / name).is_dir():
            shutil.copytree(REPO / name, stage / name, ignore=shutil.ignore_patterns(".bogo", "out", "__pycache__", ".gitignore"))

    if a.vsix:  # DESIGN.md 60.4: `bogo vscode` hands this file to VS Code
        (stage / "editors").mkdir()
        shutil.copy(a.vsix, stage / "editors" / Path(a.vsix).name)

    licences(stage, site, engine, binutils)
    # DESIGN.md 89.30: each file and each link counted once by its own size, no link followed.
    sizes = {(s.st_dev, s.st_ino): s.st_size
             for s in (f.lstat() for f in stage.rglob("*")) if not stat.S_ISDIR(s.st_mode)}
    say(f"the layout is ready: {stage} ({sum(sizes.values()) / 1e6:.1f} MB of files, 1 MB = 10^6 bytes)")

    if not a.no_check:
        say("running the proof that it uses nothing from outside (tools/check_install.py)")
        fake = ["--fake", str(out / "false-program.exe")] if WIN else []
        r = subprocess.run([sys.executable, str(TOOLS / "check_install.py"), str(stage), *fake])
        if r.returncode:
            sys.exit("build: the proof failed. No installer was made.")
        for junk in list(engine.rglob("__pycache__")):
            shutil.rmtree(junk, ignore_errors=True)

    # ---- the installer itself
    if WIN:
        iss = out / "bogolang.iss"
        text = (TOOLS / "installer.iss").read_text(encoding="utf-8")
        for key, value in (("VERSION", ver), ("OUT", str(out)), ("STAGE", str(stage)),
                           ("ICON", str(REPO / "bogolang" / "data" / "icon.ico"))):
            text = text.replace(f"@{key}@", value)
        iss.write_text(text, encoding="utf-8-sig")
        if not a.iscc:
            say(f"no --iscc given: the script for Inno Setup is written ({iss}) and the installer is not made")
            return 0
        say("making the installer with Inno Setup")
        run([a.iscc, "/Q", str(iss)])
        made = out / f"bogolang-{ver}-windows-x64.exe"
    else:
        if not a.makeself:
            say("no --makeself given: the installer is not made")
            return 0
        say("making the installer with makeself")
        with tempfile.TemporaryDirectory(prefix="bogomakeself") as tmp:
            run(["sh", str(Path(a.makeself).resolve()), "--target", str(Path(tmp) / "makeself"), "--noexec", "--quiet"])
            payload = out / "stage"
            text = (TOOLS / "install.sh").read_text(encoding="utf-8").replace("@ENGINE@", minor).replace("@VERSION@", ver)
            (payload / "install.sh").write_text(text, encoding="utf-8", newline="\n")
            (payload / "install.sh").chmod(0o755)
            made = out / f"bogolang-{ver}-linux-x64.run"
            run([str(Path(tmp) / "makeself" / "makeself.sh"), "--xz", "--quiet", str(payload), str(made),
                 f"Bogolang {ver}", "./install.sh"])
    say(f"made: {made} ({round(made.stat().st_size / 1e6)} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
