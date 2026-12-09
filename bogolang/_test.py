"""bogo test, the run side (DESIGN.md 40.2).  python -m bogolang._test ROOT GEN TOTALS WORD FILE

Runs the tests of one checked file, in the order they are written, and writes
"passed failed" into the file TOTALS. The command has set the environment so that nothing
is contacted: BOGO_REPLAY, BOGO_DRY, BOGO_YES, BOGO_TEST.
"""
from __future__ import annotations

import sys
import traceback
import types
from pathlib import Path

from . import _exec


def _shown(path: str, root: Path) -> str:
    try:
        return Path(path).resolve().relative_to(root).as_posix()
    except ValueError:
        return path


def _why(e: BaseException, root: Path) -> None:
    for f in _exec._own_frames(e.__traceback__):
        print(f"    {_shown(f.filename, root)}:{f.lineno}: {(f.line or '').strip()}")
    print("    " + "".join(traceback.format_exception_only(e)).strip().replace("\n", "\n    "))


def main(argv: list[str]) -> None:
    root, gen, totals, bogo = Path(argv[0]).resolve(), Path(argv[1]).resolve(), Path(argv[2]), Path(argv[4]).resolve()
    word = argv[3]
    sys.meta_path.insert(0, _exec._Finder(root, gen))
    sys.path.insert(0, str(root))
    print(_shown(str(bogo), root))
    passed = failed = 0
    module = types.ModuleType(bogo.stem)
    module.__file__ = str(bogo)
    sys.modules[bogo.stem] = module
    # a test is a method test_... of a class Test... (DESIGN.md 53.4); each runs on a new object
    tests: list[tuple[type, types.FunctionType]] = []
    try:
        exec(_exec._code(root, gen, bogo), module.__dict__)
        tests = sorted(((c, f) for cn, c in module.__dict__.items()
                        if cn.startswith("Test") and isinstance(c, type) and c.__module__ == bogo.stem
                        for n, f in vars(c).items()
                        if n.startswith("test_") and isinstance(f, types.FunctionType) and word in f"{cn}.{n}"),
                       key=lambda t: t[1].__code__.co_firstlineno)
    except (Exception, SystemExit) as e:
        failed += 1
        print("  FAILED  the file stopped before its tests could run")
        _why(e, root)
    for c, f in tests:
        label = f"{c.__name__}.{f.__name__}"
        try:
            if f.__code__.co_argcount != 1 or f.__code__.co_kwonlyargcount:
                raise TypeError("a test takes self only. Write it as: def test_name(self) -> None:")
            f(c())
        except (Exception, SystemExit) as e:
            failed += 1
            print(f"  FAILED  {label}")
            _why(e, root)
        else:
            passed += 1
            print(f"  passed  {label}")
    sys.stdout.flush()
    totals.write_text(f"{passed} {failed}", encoding="utf-8")


if __name__ == "__main__":
    from .diag import STOPPED, one_stop_per_key, stop_under_way

    one_stop_per_key()  # DESIGN.md 90.18, 1
    try:
        main(sys.argv[1:])
    except KeyboardInterrupt:  # the test that was running is not counted, and no totals are written (90.18, 2)
        stop_under_way()
        print(STOPPED, file=sys.stderr)
        sys.exit(130)
