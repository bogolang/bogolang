"""The start of a packed program (DESIGN.md 40.7): what runs inside a file made by `bogo pack`.

The file holds the engine, Bogolang, the packages, and the program in two folders: `root` (the
program's own files) and `gen` (their generated Python). This
module reads the options that go first, then runs the program as `bogo run` does.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

USAGE = """Options go first, then what the program itself takes.
  --dry              show what each change block would send; send none of it
  --replay FOLDER    answer from saved device outputs; connect to nothing
  --save-replay FOLDER   save each device output for a later --replay
  --record           show every command sent to a device, at the end
  --record-file FILE     write that record to a CSV file
  --yes              answer yes to every confirm()
  --login [PROFILE]  store a device login on this computer, then stop
  --logout [PROFILE] remove a stored device login, then stop
  --about            say what this file holds, then stop
  --help-options     list these options, then stop
A login is kept in the protected store of this computer. It is never inside this file."""


# the packages of the built-in commands (project.RUNTIME), by the name they are imported under,
# then those a program may add for one command (a serial console, a YAML inventory, text templates)
NEEDED = ("netmiko", "paramiko", "keyring", "pysnmp", "openpyxl", "docx", "matplotlib", "dns", "dpkt", "rich")
OPTIONAL = ("serial", "yaml", "ntc_templates")


def about() -> int:
    """What this file holds. 1 when a package of the built-in commands is missing or does not load."""
    import importlib
    import platform

    import bogolang

    print(f"Made with Bogolang {bogolang.__version__}, on Python {platform.python_version()}, for {platform.system()}.")
    bad = 0
    for name in NEEDED + OPTIONAL:
        try:
            importlib.import_module(name)
            print(f"  {name}: inside")
        except Exception as e:  # any failure to load is the answer, whatever its kind
            if name in NEEDED:
                bad = 1
                print(f"  {name}: MISSING ({type(e).__name__}: {e})")
            else:
                print(f"  {name}: not inside (only needed by a program that uses it)")
    return bad


def main(entry: str, strict_host_keys: bool = False) -> None:
    """entry: the program, as a path inside the folder `root`. strict_host_keys: the program was
    packed from a project with that rule; every session it opens checks host keys (DESIGN.md 90.45 6.7)."""
    from bogolang import diag

    diag.one_stop_per_key()  # DESIGN.md 90.18, 1: before the imports of the run, which take time
    base = Path(getattr(sys, "_MEIPASS", ""))  # where a packed program finds what it carries
    args = sys.argv[1:]
    if args[:1] in (["--login"], ["--logout"]):
        from bogolang import cli

        sys.exit(cli.main([args[0][2:], *args[1:]]))
    if args[:1] == ["--help-options"]:
        print(USAGE)
        sys.exit(0)
    if args[:1] == ["--about"]:
        sys.exit(about())
    flags = {"--dry": ("BOGO_DRY", "1"), "--yes": ("BOGO_YES", "1"), "--record": ("BOGO_RECORD", "-")}
    paths = {"--replay": "BOGO_REPLAY", "--save-replay": "BOGO_SAVE_REPLAY", "--record-file": "BOGO_RECORD"}
    while args:  # the safety options go first, as with bogo run; the first other word ends them
        if args[0] in flags:
            name, value = flags[args.pop(0)]
            os.environ[name] = value
        elif args[0] in paths:
            if len(args) < 2:
                print(f"{args[0]} needs a path after it.", file=sys.stderr)
                sys.exit(2)
            os.environ[paths[args[0]]] = str(Path(args[1]).resolve())
            del args[:2]
        else:
            break
    # as bogo run does (DESIGN.md 67, 78.4): a safety option after the first word of the program
    # would not be applied, and a run meant to be on saved answers would be a live one. Refuse it.
    cut = args.index("--") if "--" in args else len(args)
    late = next((w for w in args[:cut] if w.split("=")[0] in (*flags, *paths)), None)
    if late is not None:
        print(f"{late.split('=')[0]} stands after the first word for the program. There it is given to the "
              "program and is not applied.\nPut the options first, for example:  "
              f"{Path(sys.argv[0]).name} --replay saved --dry WORDS\n"
              "Nothing was run. To give the program this very word, write it after --", file=sys.stderr)
        sys.exit(2)
    del args[cut:cut + 1]  # the words after -- go to the program as they are
    os.environ.pop("BOGO_STRICT_HOST_KEYS", None)  # a variable of the shell decides nothing
    if strict_host_keys:
        os.environ["BOGO_STRICT_HOST_KEYS"] = "1"
    try:
        from bogolang import _exec
    except KeyboardInterrupt:  # stopped before the run began: the same end as a run (89.38)
        diag.stop_under_way()
        print(diag.STOPPED, file=sys.stderr)
        sys.exit(130)
    _exec.main([str(base / "root"), str(base / "gen"), str(base / "root" / entry), *args])
