"""bogo shell on the parser (DESIGN.md 76.18, point 6, and 76.19: a class follows the rule of a file)."""
from __future__ import annotations

from pathlib import Path

import pytest

from bogolang import shell

NAMES = {"ping"}


def test_a_class_with_a_loose_line_in_its_body_is_refused_with_the_words_of_a_file() -> None:
    assert shell.translate("class A:\n    print(1)", NAMES) is None  # still being typed
    with pytest.raises(ValueError) as e:
        shell.translate("class A:\n    print(1)\n", NAMES)
    assert str(e.value) == ("this line cannot stand in the body of a class\n"
                            "A class holds fields, methods, classes, rule and on. Put this line in a method.")


def test_the_same_class_written_rightly_is_taken() -> None:
    src = "class A:\n    x: int = 1\n\n    def m(self) -> None:\n        print(1)\n"
    assert shell.translate(src, NAMES) == src


def test_loose_lines_at_the_top_still_run() -> None:
    assert shell.translate("x = 1", NAMES) == "x = 1"
    assert shell.translate("ping 192.0.2.1", NAMES) == 'ping(IP("192.0.2.1"))'
    assert shell.translate("edition 2027", NAMES) == "edition 2027"  # no edition line in the shell, as in 0.1.0


def test_a_byte_order_mark_at_the_start_of_the_input_is_dropped(tmp_path: Path) -> None:
    # a pipe of Windows PowerShell 5.1 starts the input with one (found by the check of 2026-11-23)
    import os
    import subprocess
    import sys

    env = dict(os.environ, BOGOLANG_HOME=str(tmp_path), PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, "-m", "bogolang.shell"], input="﻿1Gbps + 500Mbps\nexit\n".encode("utf-8"),
                       capture_output=True, env=env, cwd=str(tmp_path), timeout=120)
    out = r.stdout.decode("utf-8") + r.stderr.decode("utf-8")
    assert "1.5Gbps" in out and "U+FEFF" not in out, out


def test_part5_the_shell_reads_the_braces_and_where() -> None:
    assert shell.translate('f"{20Mbps}"', NAMES) == 'f"{Rate(20, "Mbps")}"'
    assert shell.translate("[x for x in [1, 2] where x > 1]", NAMES) == "[x for x in [1, 2] if x > 1]"
    with pytest.raises(ValueError) as e:
        shell.translate("[x for x in [1, 2] parallel 2]", NAMES)
    assert str(e.value).startswith("parallel cannot stand in a comprehension\nA comprehension gives one value")
