"""The bogo command (DESIGN.md section 10)."""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import TYPE_CHECKING

import bogolang
from bogolang import project
from bogolang import diag
from bogolang.diag import BogoError, render

if TYPE_CHECKING:
    from bogolang import checker


def _say(msg: str) -> int:
    print(msg, file=sys.stderr)
    return 2


def _need_project() -> project.Project | None:
    p = project.find_project(Path.cwd())
    if p is None:
        _say("This folder is not inside a Bogolang project. Go to a project folder, or make one with: bogo new NAME")
    return p


def _build(file: Path, skip: frozenset[Path] = frozenset(), main: bool = False,
           show: bool = True) -> tuple[checker.Build, Path]:
    from bogolang import checker  # lazy: commands that do not check start fast

    entry = file.resolve()
    p = project.find_project(entry.parent)
    if p:
        root, gen, py, edition = p.root, p.root / ".bogo" / "gen", project.ensure_env(p), p.edition
    else:
        root = entry.parent
        key = hashlib.sha1(str(root).encode("utf-8")).hexdigest()[:16]
        folder = project.home() / "cache" / key
        gen, py, edition = folder / "gen", Path(sys.executable), None
        new = not folder.exists()
        folder.mkdir(parents=True, exist_ok=True)
        os.utime(folder)  # DESIGN.md 77.1: the time of the folder says when it was used last
        shutil.rmtree(folder / "mypy_cache", ignore_errors=True)  # the old layout: one cache per folder
        if new:
            _prune(folder.parent, folder)
    # the rule is handed over only when it holds: a call without it is the call of 0.2.0
    rule = {"strict_host_keys": True} if p and p.strict_host_keys else {}
    b = checker.build(entry, root, gen, python=py, project_edition=edition, lone=p is None, skip=skip, main=main, **rule)
    for d in b.diags if show else []:
        print(render(d), file=sys.stderr)
    return b, py


def _prune(top: Path, mine: Path, days: int = 30, keep: int = 200) -> None:
    """DESIGN.md 77.1: remove the folders of lone programs not used for 30 days, and keep only the
    200 used last. The folder being checked and the shared cache `mypy` always stay. A link is
    never followed nor removed. A folder that cannot be removed (a file held open) is passed over:
    a check never fails for this."""
    import time

    found: list[tuple[float, Path]] = []
    try:
        for d in top.iterdir():
            try:
                if d == mine or d.name == "mypy" or d.is_symlink() or d.is_junction() or not d.is_dir():
                    continue
                found.append((d.lstat().st_mtime, d))
            except OSError:
                continue
    except OSError:
        return
    found.sort(reverse=True)  # the last used first
    limit = time.time() - days * 24 * 3600
    for n, (used, d) in enumerate(found):
        if used < limit or n >= keep - 1:  # keep - 1: the folder being checked is one of the 200
            shutil.rmtree(d, ignore_errors=True)


_RUN_OPTIONS = ("--replay", "--save-replay", "--record", "--record-file", "--yes", "--dry")


def cmd_run(a: argparse.Namespace) -> int:
    file = Path(a.file)
    if not file.is_file():
        return _say(f"File not found: {file}")
    # DESIGN.md 67: every word after the file is for the program. An option of bogo written there
    # would not be applied, and a run meant to be on saved answers would be a live one. Refuse it.
    late = next((w for w in a.args if w.split("=")[0] in _RUN_OPTIONS), None)
    if late is not None:
        return _say(f"{late.split('=')[0]} stands after the file. There it is given to the program and bogo does not apply it.\n"
                    f"Put it before the file, for example:  bogo run --replay saved --dry {file.name}\n"
                    f"Nothing was run. To give the program this very word, write it after --")
    a.args = [*a.args, *getattr(a, "after_dashes", [])]  # the words after -- go to the program as they are
    b, py = _build(file, main=True)
    if not b.ok:
        return 1
    env = _child_env()
    if a.record or a.record_file:
        env["BOGO_RECORD"] = str(Path(a.record_file).resolve()) if a.record_file else "-"
    if a.replay:
        env["BOGO_REPLAY"] = str(Path(a.replay).resolve())
    if a.save_replay:
        env["BOGO_SAVE_REPLAY"] = str(Path(a.save_replay).resolve())
    if a.yes:
        env["BOGO_YES"] = "1"
    if a.dry:
        env["BOGO_DRY"] = "1"
    _strict_rule(env, project.find_project(file.resolve().parent))
    cmd = [str(py), *project.FLAGS, "-m", "bogolang._exec", str(b.root), str(b.gen), str(file.resolve()), *a.args]
    # DESIGN.md 89.38: Ctrl+C stops the run, which says so; this command only waits and gives its code.
    return _wait(cmd, env)


def _wait(cmd: list[str], env: dict[str, str]) -> int:
    """Run cmd and wait for it quietly: Ctrl+C is for the child, which says so (DESIGN.md 89.38,
    90.18). A function, not SIG_IGN: an ignored signal would stay ignored in the child too."""
    import signal

    before = signal.signal(signal.SIGINT, lambda *_: None)
    code = 0
    try:
        code = subprocess.run(cmd, env=env).returncode
        return code
    finally:
        if code == 130:  # the child was stopped: this command is ending too (DESIGN.md 90.19)
            diag.stop_under_way()
        else:
            signal.signal(signal.SIGINT, before)


def cmd_pack(a: argparse.Namespace) -> int:
    """DESIGN.md 40.7: one file to share. A program with an error is not packed."""
    import re

    from bogolang import pack

    file = Path(a.file)
    if not file.is_file():
        return _say(f"File not found: {file}")
    name = a.name or file.stem
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._-]*", name) or name.endswith((".", " ")):
        return _say(f'"{name}" cannot be the name of the file. Use letters, digits, spaces, dots, - and _.')
    if a.icon and not Path(a.icon).is_file():
        return _say(f"File not found: {a.icon}")
    lacks = pack.system_lacks()
    if lacks:  # said at once, not after the check
        return _say(lacks)
    b, py = _build(file, main=True)
    if not b.ok:
        print("A program with an error is not packed.", file=sys.stderr)
        return 1
    if not pack.available(py):
        return _say("The builder of one-file programs (PyInstaller) is not in this Bogolang.\n"
                    "The installed Bogolang carries it. In another one, add it with: pip install pyinstaller")
    p = project.find_project(file.resolve().parent)
    out = (p.root if p else file.resolve().parent) / "dist"
    icon = Path(a.icon).resolve() if a.icon else Path(bogolang.__file__).resolve().parent / "data" / "icon.ico"
    print("bogo: packing. This takes a few minutes.", file=sys.stderr)
    import tempfile

    # DESIGN.md 82: gen also holds the files of other programs of the folder, and other runs may
    # write in it while this one packs. The file takes a copy of this build's files only.
    with tempfile.TemporaryDirectory(prefix="bogo-gen-", ignore_cleanup_errors=True) as tmp:
        gen = Path(tmp) / "gen"
        for f in b.files:
            to = gen / f.relative_to(b.gen)
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, to)
        rule = {"strict_host_keys": True} if p and p.strict_host_keys else {}  # as in _build
        made, said = pack.pack(py, b.root, gen, file.resolve(), p is None, out, name, icon, **rule)
    if made is None:
        return _say("The file could not be made. The builder said:\n" + said)
    print(f"{made}  ({round(made.stat().st_size / 1e6)} MB)")  # 1 MB = 10^6 bytes, as the pages count
    print("It runs on a computer with the same system, with no Bogolang and no Python there.\n"
          "It holds no login: on that computer, store one with its option --login. Its other options: --help-options\n"
          "Some antivirus products distrust programs made this way.")
    return 0


def _strict_rule(env: dict[str, str], p: project.Project | None) -> None:
    """DESIGN.md 90.45 6.5: the rule of the project reaches the run, and a variable of the shell decides nothing."""
    env.pop("BOGO_STRICT_HOST_KEYS", None)
    if p is not None and p.strict_host_keys:
        env["BOGO_STRICT_HOST_KEYS"] = "1"


def _child_env() -> dict[str, str]:
    env = dict(os.environ)
    if not sys.flags.isolated:  # an isolated Bogolang needs no such help, and would not read it (DESIGN.md 44.4)
        here = str(Path(bogolang.__file__).resolve().parent.parent)
        env["PYTHONPATH"] = os.pathsep.join(x for x in (here, env.get("PYTHONPATH")) if x)
    return env


def cmd_test(a: argparse.Namespace) -> int:
    """DESIGN.md 40.2. Each test file runs in its own process, and contacts nothing."""
    import tempfile
    from datetime import datetime

    if a.now:
        try:
            datetime.fromisoformat(a.now)
        except ValueError:
            return _say(f'"{a.now}" is not a time. Write it as: --now 2027-01-15T10:00:00+01:00')
    if a.file:
        files = [Path(a.file).resolve()]
        if not files[0].is_file():
            return _say(f"File not found: {a.file}")
        p = project.find_project(files[0].parent)
    else:
        p = _need_project()
        if p is None:
            return 2
        files = sorted((p.root / "tests").glob("test_*.bogo"))
        if not files:
            return _say("No test file found. Tests are files named test_*.bogo in the folder tests.")
    tests = set(files) | ({t.resolve() for t in (p.root / "tests").glob("test_*.bogo")} if p else set())
    # In a project one build checks every file. But an error found while reading stops the
    # type check of all the others. So a test file with an error is left out and the rest is
    # built again, until a build finds nothing new: only fully checked files are run.
    wrong: set[Path] = set()
    b, py = None, Path(sys.executable)
    while len(wrong & set(files)) < len(files):
        b, py = _build(next(f for f in files if f not in wrong), frozenset(wrong))
        found = {d.path.resolve() for d in b.diags if d.level == "error"}
        if found - tests:  # a test file with an error only fails itself
            # a project is checked as a whole: the file need not be one that the tests import
            return _say("No test was run: the errors above are in other files of the project.")
        if not found:
            break
        wrong |= found
    replay = (p.root / "tests" if p else files[0].parent) / "replay"
    if p is None and not replay.is_dir() and (replay.parent / "saved").is_dir():
        replay = replay.parent / "saved"  # the name the examples use (DESIGN.md 62)
    env = _child_env()
    env.update(BOGO_REPLAY=str(replay), BOGO_DRY="1", BOGO_YES="1", BOGO_TEST="1")
    for name in ("BOGO_SAVE_REPLAY", "BOGO_RECORD"):
        env.pop(name, None)
    if a.now:
        env["BOGO_NOW"] = a.now
    passed = failed = 0
    with tempfile.TemporaryDirectory() as tmp:
        totals = Path(tmp) / "totals"
        for f in files:
            if f in wrong or b is None:
                failed += 1
                print(f.relative_to(p.root).as_posix() if p else f.name)
                print("  FAILED  the file has an error and was not run")
                continue
            totals.unlink(missing_ok=True)
            code = _wait([str(py), *project.FLAGS, "-m", "bogolang._test", str(b.root), str(b.gen), str(totals), a.k or "",
                          str(f)], env)
            if code == 130:  # stopped by Ctrl+C: that process said so; no other file, no totals (DESIGN.md 90.18)
                return 130
            try:
                ok, bad = (int(x) for x in totals.read_text(encoding="utf-8").split())
            except (OSError, ValueError):
                ok, bad = 0, 1  # the run of this file ended before it could count
                print("  FAILED  the run of this file ended early")
            passed, failed = passed + ok, failed + bad
    if not passed and not failed and a.k:
        return _say(f'No test name holds "{a.k}". The names are shown as TestClass.test_name.')
    if not passed and not failed:
        return _say("No test found. A test is a method whose name starts with test_, "
                    "in a class whose name starts with Test.")
    print(f"{passed} passed, {failed} failed")
    return 1 if failed else 0


def cmd_shell(a: argparse.Namespace) -> int:
    """DESIGN.md 40.3."""
    p = project.find_project(Path.cwd())
    py = project.ensure_env(p) if p else Path(sys.executable)
    env = _child_env()
    if a.record:
        env["BOGO_RECORD"] = "-"
    if a.replay:
        env["BOGO_REPLAY"] = str(Path(a.replay).resolve())
    _strict_rule(env, p)
    # Ctrl+C stops the running line of the shell, not this command that waits for it.
    return _wait([str(py), *project.FLAGS, "-m", "bogolang.shell"], env)


def cmd_fmt(a: argparse.Namespace) -> int:
    """DESIGN.md 40.4."""
    from bogolang import fmt

    if a.stdin:  # DESIGN.md 60.4: for an editor. The tidied text goes to the output, no file is touched
        if a.files or a.check:
            return _say("--stdin NAME goes alone: no file and no --check.")
        name = Path(a.stdin)
        try:
            old = sys.stdin.buffer.read().decode("utf-8-sig")
            diag.GIVEN[name.resolve()] = old
            new = fmt.tidy(name, old)
        except UnicodeDecodeError:
            return _say("The text given is not UTF-8.")
        except BogoError as e:
            for d in e.diags:
                print(render(d), file=sys.stderr)
            return 1
        except SyntaxError as e:
            print(f"{name}:{e.lineno or 1}: this is not valid syntax: {e.msg}. The text is left as it was.", file=sys.stderr)
            return 1
        except fmt.NotSafe as e:
            print(f"{name}: left as it was: {e}.", file=sys.stderr)
            return 1
        if "\r\n" in old:
            new = new.replace("\n", "\r\n")  # the text keeps its line endings
        sys.stdout.buffer.write(new.encode("utf-8"))
        return 0
    if a.files:
        files = [Path(f) for f in a.files]
        for f in files:
            if not f.is_file():
                return _say(f"File not found: {f}")
    else:
        p = _need_project()
        if p is None:
            return 2
        files = sorted(f for f in p.root.rglob("*.bogo")
                       if not any(part.startswith(".") for part in f.relative_to(p.root).parts))
    changed = left = 0
    for f in files:
        try:
            if fmt.tidy_file(f, a.check):
                changed += 1
                print(f"{f}: would be tidied" if a.check else f"{f}: tidied")
        except BogoError as e:
            left += 1
            for d in e.diags:
                print(render(d), file=sys.stderr)
        except SyntaxError as e:
            left += 1
            print(f"{f}:{e.lineno or 1}: this is not valid syntax: {e.msg}. The file is left as it was.", file=sys.stderr)
        except fmt.NotSafe as e:
            left += 1
            print(f"{f}: left as it was: {e}.", file=sys.stderr)
    same = len(files) - changed - left
    print(f"{changed} file(s) {'would be tidied' if a.check else 'tidied'}, {same} already tidy"
          + (f", {left} left as they were" if left else ""))
    return 1 if left or (a.check and changed) else 0


def _json_lines(found: list[diag.Diag]) -> None:
    import json

    for d in found:  # one line each; letters outside ASCII are escaped, so any console encoding carries them
        print(json.dumps(diag.as_json(d)))


def cmd_check(a: argparse.Namespace) -> int:
    try:
        return _check(a)
    except BogoError as e:  # DESIGN.md 90.46: under --json an error of bogo.toml is a mistake like any other
        if not a.json:
            raise
        _json_lines(e.diags)
        return 1


def _check(a: argparse.Namespace) -> int:
    if a.stdin:  # DESIGN.md 60.4: the text being typed in an editor, checked before it is saved
        if a.file:
            return _say("Give a file or --stdin NAME, not both.")
        file = Path(a.stdin)
        if not file.parent.is_dir():
            return _say(f"Folder not found: {file.parent}")
        try:
            diag.GIVEN[file.resolve()] = sys.stdin.buffer.read().decode("utf-8-sig")
        except UnicodeDecodeError:
            return _say("The text given is not UTF-8.")
    elif a.file:
        file = Path(a.file)
    else:
        p = _need_project()
        if p is None:
            return 2
        file = p.root / "main.bogo"
    if not a.stdin and not file.is_file():
        return _say(f"File not found: {file}")
    if a.json:
        import contextlib

        with contextlib.redirect_stdout(sys.stderr):  # nothing but the mistakes may reach the output
            b, _ = _build(file, show=False)
        _json_lines(b.diags)
        return 0 if b.ok else 1
    b, _ = _build(file)
    if not b.ok:
        return 1
    print(f"{file.name}: no errors")
    if b.untyped:  # DESIGN.md 15.3: these lines are not checked before the run, so they are listed for review
        print(f"{len(b.untyped)} Untyped object(s) to review:")
        for d in b.untyped:
            print(f"  {d.path.name}:{d.line}")
    return 0


def cmd_lsp(a: argparse.Namespace) -> int:
    """DESIGN.md 89.3: the language server, for an editor."""
    from bogolang import lsp

    return lsp.serve()


def cmd_new(a: argparse.Namespace) -> int:
    name = a.name
    if not name or Path(name).name != name or name.startswith("."):
        return _say(f'"{name}" is not a usable project name. Use a plain folder name like myproject.')
    p = project.new(Path.cwd(), name)
    print(f"Made project {p.name} in {p.root}")
    print(f"Next: cd {p.name} and bogo run main.bogo")
    return 0


def cmd_add(a: argparse.Namespace) -> int:
    p = _need_project()
    if p is None:
        return 2
    project.add(p, a.spec, Path(a.source) if a.source else None)
    print(f"Added {a.spec}")
    return 0


def cmd_remove(a: argparse.Namespace) -> int:
    p = _need_project()
    if p is None:
        return 2
    project.remove(p, a.name)
    print(f"Removed {a.name}")
    return 0


def cmd_sync(a: argparse.Namespace) -> int:
    p = _need_project()
    if p is None:
        return 2
    project.sync(p, Path(a.source) if a.source else None)
    print("The environment matches the project.")
    return 0


PING_SETTING = Path("/etc/sysctl.d/60-bogolang-ping.conf")  # written by tools/install.sh when the engineer agrees


def newest_vsix(folder: Path) -> list[Path]:
    """The extension files bogolang-X.Y.Z.vsix of a folder, the newest version last. By number,
    not by text: 0.1.10 comes after 0.1.9. A file whose name holds no such version comes first."""
    import re

    def version(f: Path) -> tuple[int, ...]:
        m = re.fullmatch(r"bogolang-(\d+)\.(\d+)\.(\d+)\.vsix", f.name)
        return tuple(int(x) for x in m.groups()) if m else (-1,)

    return sorted(folder.glob("bogolang-*.vsix"), key=lambda f: (version(f), f.name))


def cmd_vscode(a: argparse.Namespace) -> int:
    """DESIGN.md 60.4: hand the extension file an installed Bogolang carries to VS Code."""
    import shutil

    home = project.install_dir()
    found = [Path(a.file)] if a.file else newest_vsix(home / "editors") if home else []
    if not found or not found[-1].is_file():
        return _say("The extension file was not found. An installed Bogolang carries it in its folder editors. "
                    "From the source, give the file: bogo vscode FILE.vsix")
    code = shutil.which("code")
    if code is None:
        return _say("VS Code was not found on this PC (its command `code`). Install VS Code first. If it is installed, "
                    f"choose 'Extensions: Install from VSIX' in VS Code and give it this file: {found[-1]}")
    done = subprocess.run([code, "--install-extension", str(found[-1])])
    if done.returncode == 0:
        print("The Bogolang extension is in VS Code. Open a .bogo file to see it work.")
    return done.returncode


def cmd_upgrade(a: argparse.Namespace) -> int:
    """DESIGN.md 60.5, 66."""
    from bogolang import upgrade

    return upgrade.run(a.check, a.yes)


def cmd_uninstall(a: argparse.Namespace) -> int:
    """DESIGN.md 40.5: remove the Bogolang that the installer of Linux put in place."""
    import shutil

    if os.name == "nt":
        return _say('On Windows, remove Bogolang in the settings of Windows, under "Apps".')
    home = project.install_dir()
    if home is None:
        return _say("This Bogolang was not put in place by its installer. Remove it the way it was installed.")
    if not a.yes:
        print(f"Remove Bogolang from {home}?\nProjects, stored logins and the folder ~/.bogolang are left alone. [y/N] ",
              end="", flush=True)
        if _typed().lower() not in ("y", "yes"):
            return _say("Nothing was removed.")
    data = home.parent
    link = Path.home() / ".local" / "bin" / "bogo"
    if link.is_symlink() and home in link.resolve().parents:  # only a link that points to this Bogolang
        link.unlink()
    for extra in (data / "applications" / "bogolang-shell.desktop", data / "icons" / "hicolor" / "48x48" / "apps" / "bogolang.png",
                  data / "icons" / "hicolor" / "256x256" / "apps" / "bogolang.png"):
        extra.unlink(missing_ok=True)
    shutil.rmtree(home)
    print("Bogolang is removed.")
    conf = PING_SETTING
    if conf.is_file():  # the installer wrote it, with the administrator password (DESIGN.md 58.6)
        print(f"The installer opened the ping setting of this system for Bogolang. It is kept in {conf}")
        if not a.yes and sys.stdin.isatty():
            print("Remove that file too? It needs the administrator password. [y/N] ", end="", flush=True)
            if _typed().lower() in ("y", "yes") and _sudo(["rm", "-f", str(conf)]):
                print("The file is removed. The setting stays open until the next restart.")
                return 0
        print(f"To remove it: sudo rm {conf}")
    return 0


def _sudo(command: list[str]) -> bool:
    """True when sudo ran the command and it ended well. A system with no sudo is a removal that
    failed, so the line to type is printed (DESIGN.md 87.7)."""
    try:
        return subprocess.run(["sudo", *command]).returncode == 0
    except OSError:
        return False


def cmd_env(a: argparse.Namespace) -> int:
    p = project.find_project(Path.cwd())
    if p is None:
        print("Not inside a Bogolang project. Single scripts use the engine Bogolang runs on:")
        print(f"  python: {sys.executable}")
        return 0
    py = project.ensure_env(p)
    print(f"project: {p.name}")
    print(f"edition: {p.edition}")
    print(f"engine:  {p.engine}")
    print(f"python:  {py}")
    print("packages:")
    r = subprocess.run([str(py), *project.FLAGS, "-m", "pip", "list", "--format=freeze"], capture_output=True, text=True)
    for line in r.stdout.splitlines():
        print(f"  {line}")
    return 0


def cmd_engine_list(a: argparse.Namespace) -> int:
    p = project.find_project(Path.cwd())
    for version, exe in sorted(project.engines().items()):
        mark = "*" if p and p.engine == version else " "
        print(f"{mark} {version}  {exe}")
    return 0


def cmd_engine_install(a: argparse.Namespace) -> int:
    exe = project.install_engine(a.version, Path(a.source) if a.source else None)
    print(f"Engine {a.version} is installed: {exe}")
    print(f"Use it in a project with: bogo engine use {a.version}")
    print("A project on it gets its own copies of the packages of the built-in commands, from the internet\n"
          "or with: bogo sync --from FOLDER")
    return 0


def cmd_engine_use(a: argparse.Namespace) -> int:
    p = _need_project()
    if p is None:
        return 2
    project.engine_python(a.version, p.root / project.PROJECT_FILE)
    p.engine = a.version
    project.save(p)
    print(f"Project {p.name} now uses engine {a.version}. The environment is rebuilt on the next run.")
    return 0


def _typed() -> str:
    """The line typed at the keyboard. No keyboard, or its end, is an empty answer: a question is
    then answered no, as the installer does (DESIGN.md 78.3)."""
    try:
        return input().strip()
    except EOFError:
        return ""


def _ask(prompt: str, default: str = "") -> str:
    print(f"{prompt} [{default}]: " if default else f"{prompt}: ", end="", file=sys.stderr, flush=True)
    return _typed() or default


def _secret(prompt: str) -> str:
    """A hidden answer: what is typed is not shown and never printed. The end of the input, as with
    no keyboard, is an empty answer and not a traceback (DESIGN.md 78.3)."""
    import getpass

    try:
        return getpass.getpass(prompt)
    except EOFError:
        print(file=sys.stderr)  # the prompt stood with no end of line
        return ""


class _Empty(Exception):
    """An answer that a login cannot do without was empty: nothing is stored."""


def _needed(answer: str, what: str) -> str:
    if not answer:
        raise _Empty(f"Nothing stored: {what} is needed.")
    return answer


def _snmp_login(profile: str) -> int:
    from bogolang import snmp

    print(f'SNMP login "{profile}", kept in the protected store of this computer.', file=sys.stderr)
    version = _ask("Version (2c or 3)", "3")
    if version == "2c":
        settings = {"version": "2c", "community": _needed(_secret("Community: "), "the community")}
    else:
        settings = {"version": version, "user": _needed(_ask("User name"), "the user name")}
        settings["auth"] = _ask(f"Authentication ({', '.join(snmp.AUTH)})", "sha").lower()
        if settings["auth"] != "none":
            settings["auth_password"] = _needed(_secret("Authentication password: "), "the authentication password")
        no_auth = settings["auth"] == "none"
        settings["priv"] = _ask(f"Privacy ({', '.join(snmp.PRIV)})", "none" if no_auth else "aes").lower()
        if settings["priv"] != "none":
            settings["priv_password"] = _needed(_secret("Privacy password: "), "the privacy password")
    snmp.store_snmp_login(profile, settings)
    print(f'Stored. Devices use it when their inventory line has snmp = {profile}'
          + (", or no snmp column." if profile == "default" else "."))
    return 0


def _mail_login() -> int:
    from bogolang import mail

    print("Mail settings, kept in the protected store of this computer.", file=sys.stderr)
    s = {"server": _needed(_ask("Mail server"), "the mail server")}
    s["security"] = _ask(f"Security ({', '.join(mail.SECURITY)})", "starttls").lower()
    s["port"] = _ask("Port", {"ssl": "465", "none": "25"}.get(s["security"], "587"))
    s["user"] = _ask("User name (leave empty if the server asks for no login)")
    s["password"] = _needed(_secret("Password: "), "the password of that user") if s["user"] else ""
    s["sender"] = _needed(_ask("Sender address"), "the sender address")
    mail.store_mail_login(s)
    print("Stored. mail(...) sends through this server.")
    return 0


def cmd_login(a: argparse.Namespace) -> int:
    try:
        return _login(a)
    except _Empty as e:  # no keyboard, or an empty answer: nothing half made is stored
        return _say(str(e))


def _login(a: argparse.Namespace) -> int:
    from bogolang import device

    if a.mail:
        return _mail_login()
    if a.snmp:
        return _snmp_login(a.profile)
    if a.webhook:
        from bogolang import web

        web._hook(a.profile)  # a name that cannot be used is refused before the address is asked
        print(f'Webhook "{a.profile}", kept in the protected store of this computer.', file=sys.stderr)
        web.store_webhook(a.profile, _needed(_secret("Address of the webhook (not shown): "), "the address"))
        print(f'Stored. A program posts to it with webhook("{a.profile}", "text").')
        return 0
    if a.api:
        from bogolang import web

        web._name(a.profile)  # a name that cannot be used is refused before the token is asked
        print(f'Token "{a.profile}", kept in the protected store of this computer.', file=sys.stderr)
        web.store_token(a.profile, _needed(_secret("Token or API key: "), "the token"))
        print(f'Stored. A program uses it with token="{a.profile}".')
        return 0
    from bogolang.secret import Secret

    print(f'Login "{a.profile}", kept in the protected store of this computer.')
    print("User name: ", end="", flush=True)
    user = _needed(_typed(), "the user name")  # refused before a password is asked
    password = _needed(_secret("Password: "), "the password")
    enable = _secret("Enable secret (leave empty if there is none): ")
    device.store_login(a.profile, user, Secret(password), Secret(enable) if enable else None)
    print(f'Stored. Devices use it when their inventory line has login = {a.profile}'
          + (", or no login column." if a.profile == "default" else "."))
    return 0


def cmd_logout(a: argparse.Namespace) -> int:
    from bogolang import device, snmp

    if a.webhook:
        from bogolang import web

        web.forget_webhook(a.profile)
        print(f'The webhook "{a.profile}" is removed from this computer.')
        return 0
    if a.api:
        from bogolang import web

        web.forget_token(a.profile)
        print(f'The token "{a.profile}" is removed from this computer.')
        return 0
    if a.mail:
        from bogolang import mail

        mail.forget_mail_login()
        print("The mail settings are removed from this computer.")
        return 0
    if a.snmp:
        snmp.forget_snmp_login(a.profile)
        print(f'SNMP login "{a.profile}" is removed from this computer.')
        return 0
    device.forget_login(a.profile)
    print(f'Login "{a.profile}" is removed from this computer.')
    return 0


def cmd_doc(a: argparse.Namespace) -> int:
    """bogo doc [NAME]: the reference of one built-in name, or the list of the names (DESIGN.md 60.3)."""
    import difflib

    from . import docs

    if not a.name:
        print("The built-in names. bogo doc NAME shows one.")
        print(textwrap.fill(", ".join(docs.names()), 100))
        return 0
    try:
        print(docs.entry(a.name), end="")
    except KeyError:
        near = difflib.get_close_matches(a.name, docs.names(), 3, 0.5) or [n for n in docs.names() if a.name.lower() in n.lower()][:5]
        return _say(f"{a.name} is not a built-in name." + (f" Did you mean: {', '.join(near)}?" if near else " bogo doc lists them."))
    return 0


def cmd_version(a: argparse.Namespace) -> int:
    p = project.find_project(Path.cwd())
    engine = p.engine if p else project.running_engine()
    print(f"Bogolang {bogolang.__version__}, engine Python {engine}")
    return 0


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="bogo", description="Bogolang, a language for network engineers.",
                                 epilog="bogo FILE.bogo [WORDS] is the short form of bogo run FILE.bogo [WORDS].")
    sub = ap.add_subparsers(dest="command", required=True, metavar="COMMAND")

    s = sub.add_parser("new", help="make a project")
    s.add_argument("name")
    s.set_defaults(func=cmd_new)

    s = sub.add_parser("run", help="check and run a file", description="Options go before FILE.")
    s.add_argument("--record", action="store_true",
                   help="at the end, show every command sent to a device, every reach command and every alert")
    s.add_argument("--record-file", metavar="FILE", help="write that record to a CSV file instead")
    s.add_argument("--replay", metavar="FOLDER",
                   help="answer devices, reach, web and listeners from saved answers; contact nothing")
    s.add_argument("--save-replay", metavar="FOLDER", help="run for real and save each answer for a later --replay")
    s.add_argument("--yes", action="store_true", help="answer yes to every confirm()")
    s.add_argument("--dry", action="store_true", help="show what each change block would send; send none of it")
    s.add_argument("file")
    s.add_argument("args", nargs=argparse.REMAINDER)
    s.set_defaults(func=cmd_run)

    s = sub.add_parser("pack", help="make one file to share: the program with all it needs")
    s.add_argument("--name", metavar="NAME", help="the name of the file (default: the name of FILE)")
    s.add_argument("--icon", metavar="FILE", help="your own icon for the file (Windows: an .ico file)")
    s.add_argument("file")
    s.set_defaults(func=cmd_pack)

    s = sub.add_parser("check", help="check a file without running it")
    s.add_argument("file", nargs="?")
    s.add_argument("--json", action="store_true", help="print each mistake as one line of JSON, for an editor")
    s.add_argument("--stdin", metavar="NAME", help="check the text given on the standard input as if it were the file NAME")
    s.set_defaults(func=cmd_check)

    s = sub.add_parser("lsp", help="the language server for an editor: it speaks LSP on the standard input and output")
    s.set_defaults(func=cmd_lsp)

    s = sub.add_parser("vscode", help="put the Bogolang extension into VS Code")
    s.add_argument("file", nargs="?", help="the extension file, when this Bogolang is not an installed one")
    s.set_defaults(func=cmd_vscode)

    s = sub.add_parser("test", help="run the tests; nothing is contacted")
    s.add_argument("-k", metavar="WORD", help="run only the tests whose name holds WORD")
    s.add_argument("--now", metavar="TIME", help="give every test this time, such as 2027-01-15T10:00:00+01:00")
    s.add_argument("file", nargs="?")
    s.set_defaults(func=cmd_test)

    s = sub.add_parser("shell", help="interactive prompt with the built-in commands")
    s.add_argument("--record", action="store_true",
                   help="at the end, show every command sent to a device, every reach command and every alert")
    s.add_argument("--replay", metavar="FOLDER",
                   help="answer devices, reach, web and listeners from saved answers; contact nothing")
    s.set_defaults(func=cmd_shell)

    s = sub.add_parser("fmt", help="tidy the layout of .bogo files")
    s.add_argument("--check", action="store_true", help="change nothing; list the files that would change")
    s.add_argument("files", nargs="*")
    s.add_argument("--stdin", metavar="NAME", help="tidy the text given on the standard input and print it; NAME is its file")
    s.set_defaults(func=cmd_fmt)

    s = sub.add_parser("add", help="add a package to the project")
    s.add_argument("spec")
    s.add_argument("--from", dest="source", metavar="FOLDER", help="install offline from this folder")
    s.set_defaults(func=cmd_add)

    s = sub.add_parser("remove", help="remove a package from the project")
    s.add_argument("name")
    s.set_defaults(func=cmd_remove)

    s = sub.add_parser("sync", help="rebuild the environment from bogo.lock")
    s.add_argument("--from", dest="source", metavar="FOLDER", help="install offline from this folder")
    s.set_defaults(func=cmd_sync)

    sub.add_parser("env", help="show the project environment").set_defaults(func=cmd_env)

    s = sub.add_parser("upgrade",
                       help="fetch the newest Bogolang, check its signature and its sum, and install it")
    s.add_argument("--check", action="store_true", help="only say whether a newer version is published")
    s.add_argument("--yes", action="store_true", help="do not ask; on Windows the installer then runs with no question")
    s.set_defaults(func=cmd_upgrade)

    s = sub.add_parser("uninstall", help="remove Bogolang from this machine (Linux; on Windows use the settings)")
    s.add_argument("--yes", action="store_true", help="do not ask")
    s.set_defaults(func=cmd_uninstall)

    s = sub.add_parser("engine", help="list, add or choose Python engines")
    esub = s.add_subparsers(dest="action", required=True, metavar="ACTION")
    esub.add_parser("list", help="list installed engines").set_defaults(func=cmd_engine_list)
    u = esub.add_parser("install", help="add an engine, from the internet or from a file")
    u.add_argument("version")
    u.add_argument("--from", dest="source", metavar="FILE", help="take the engine from this file, for a PC with no internet")
    u.set_defaults(func=cmd_engine_install)
    u = esub.add_parser("use", help="use an engine for this project")
    u.add_argument("version")
    u.set_defaults(func=cmd_engine_use)

    s = sub.add_parser("login", help="store a device login on this computer")
    s.add_argument("--snmp", action="store_true", help="store an SNMP login (community or SNMPv3 user) instead")
    s.add_argument("--mail", action="store_true", help="store the mail server settings for mail() instead")
    s.add_argument("--api", action="store_true", help="store a token or an API key under the name PROFILE instead")
    s.add_argument("--webhook", action="store_true", help="store the address of a webhook under the name PROFILE instead")
    s.add_argument("profile", nargs="?", default="default")
    s.set_defaults(func=cmd_login)

    s = sub.add_parser("logout", help="remove a stored device login")
    s.add_argument("--snmp", action="store_true", help="remove a stored SNMP login instead")
    s.add_argument("--mail", action="store_true", help="remove the stored mail settings instead")
    s.add_argument("--api", action="store_true", help="remove the stored token of the name PROFILE instead")
    s.add_argument("--webhook", action="store_true", help="remove the stored webhook of the name PROFILE instead")
    s.add_argument("profile", nargs="?", default="default")
    s.set_defaults(func=cmd_logout)

    s = sub.add_parser("doc", help="show the reference of a built-in name")
    s.add_argument("name", nargs="?")
    s.set_defaults(func=cmd_doc)

    sub.add_parser("version", help="show the Bogolang version").set_defaults(func=cmd_version)
    return ap


def _file_before(words: list[str]) -> bool:
    """Whether the words of bogo run before a -- hold the file: a word that is no option and no
    value of an option."""
    i = 0
    while i < len(words):
        if words[i] in ("--replay", "--save-replay", "--record-file"):
            i += 2
        elif words[i].startswith("-"):
            i += 1
        else:
            return True
    return False


def main(argv: list[str] | None = None) -> int:
    diag.one_stop_per_key()  # DESIGN.md 90.18, 1: the second signal of one key press must not cut the line
    project.own_resources()
    args = sys.argv[1:] if argv is None else list(argv)
    if args and args[0].lower().endswith(".bogo"):  # bogo FILE.bogo, as python file.py (DESIGN.md 53.3)
        args.insert(0, "run")
    # bogo run FILE words -- words: what follows the first -- is for the program, whatever it is
    # (DESIGN.md 67). It is set aside here: the reader of options drops a -- in some places.
    after: list[str] = []
    if args[:1] == ["run"] and "--" in args:
        cut = args.index("--")
        if not _file_before(args[1:cut]):
            return _say("-- stands before the file. Write: bogo run [OPTIONS] FILE [WORDS]. "
                        "A -- is needed only after the file, before words for the program that look like options.")
        args, after = args[:cut], args[cut + 1:]
    a = _parser().parse_args(args)
    a.after_dashes = after
    try:
        return int(a.func(a))
    except BogoError as e:
        for d in e.diags:
            print(render(d), file=sys.stderr)
        return 1
    except (RuntimeError, ValueError) as e:
        return _say(str(e))
    except OSError as e:
        return _say(str(e) if e.args and not e.filename else f"{e.strerror}: {e.filename}")
    except KeyboardInterrupt:  # a stop, not an error, for every command (DESIGN.md 90.18, 2)
        diag.stop_under_way()
        print(diag.STOPPED, file=sys.stderr)
        return 130
