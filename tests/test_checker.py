"""Checker: types on every line (DESIGN.md 4.1, 4.2), positions and messages (section 11)."""
from __future__ import annotations

from pathlib import Path

from conftest import code, in_main, make_build, show, where

from bogolang.checker import build
from bogolang.diag import render

# A plain Python module with no types: the checker must treat what it returns as unknown.
UNTYPED = code("""\
    def read_count():
        return 7

    def items():
        return [1, 2]
    """)


def test_rule1_fully_typed_program_has_no_errors(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": code("""\
        edition 2027

        class Main:
            @staticmethod
            def free_hosts(size: int, used: list[str]) -> int:
                total = size - 2
                return total - len(used)

            @staticmethod
            def main(args: list[str]) -> None:
                count: int
                count = Main.free_hosts(256, ["a", "b"])
                total = 5
                total = total + count
                print(total)
        """)})
    assert b.ok, show(b)
    assert where(b) == set()
    assert where(b, "warning") == set()


def test_folders_that_cannot_be_imported_are_left_out(tmp_path: Path) -> None:
    # two files of one name in two such folders used to stop the check with "Duplicate module"
    b = make_build(tmp_path, {
        "main.bogo": in_main("print(1)\n"),
        "old-runs/a/main.bogo": in_main("print(2)\n"),
        "2026/main.bogo": "edition 2027\ndef (:\n",
    })
    assert b.ok, show(b)
    assert not (tmp_path / "gen" / "old-runs").exists() and not (tmp_path / "gen" / "2026").exists()


def test_the_program_asked_for_is_checked_even_in_such_a_folder(tmp_path: Path) -> None:
    (tmp_path / "my-tools").mkdir()
    (tmp_path / "my-tools" / "x.bogo").write_text(in_main('n: int = "text"\n', name="X"), encoding="utf-8")
    b = build(tmp_path / "my-tools" / "x.bogo", tmp_path, tmp_path / "gen")
    assert not b.ok


def test_build_writes_generated_python_and_skips_dot_folders(tmp_path: Path) -> None:
    b = make_build(tmp_path, {
        "main.bogo": in_main("print(pkg.mod.Mod.VALUE)\n", top="import pkg.mod"),
        "pkg/mod.bogo": "edition 2027\nclass Mod:\n    VALUE: int = 4\n",
        # A hidden folder is skipped: this broken file must not be read.
        ".hidden/broken.bogo": "edition 2027\ndef (:\n",
    })
    assert b.ok, show(b)
    gen = tmp_path / "gen"
    assert (gen / "main.py").is_file()
    assert (gen / "pkg" / "mod.py").is_file()
    assert not (gen / ".hidden").exists()
    # Same lines with the edition line blanked, plus the one line the checker adds
    # since step 3 to import the built-in names.
    lines = (gen / "main.py").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 7
    assert lines[0].startswith("from bogolang.prelude import ")


def test_rule2_function_without_types_is_an_error_on_its_line(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": code("""\
        edition 2027

        class Main:
            @staticmethod
            def no_result(x: int):
                return x

            @staticmethod
            def no_input(x) -> int:
                return 1

            @staticmethod
            def fine(x: int) -> int:
                return x
        """)})
    assert not b.ok
    assert where(b) == {("main.bogo", 5), ("main.bogo", 9)}, show(b)


def test_rule3_new_value_of_another_type_is_an_error_on_that_line(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        n = 5
        n = 6
        n = "x"
        print(n)
        """)})
    assert not b.ok
    assert where(b) == {("main.bogo", 7)}, show(b)


def test_rule4_value_from_untyped_code_without_a_type_is_an_error(tmp_path: Path) -> None:
    b = make_build(tmp_path, {
        "untyped_module.py": UNTYPED,
        "main.bogo": in_main("loose = untyped_module.read_count()\n", top="import untyped_module"),
    })
    assert not b.ok
    assert ("main.bogo", 6) in where(b), show(b)
    assert ("main.bogo", 2) not in where(b), show(b)


def test_rule4_value_from_untyped_code_given_a_type_is_accepted(tmp_path: Path) -> None:
    b = make_build(tmp_path, {
        "untyped_module.py": UNTYPED,
        "main.bogo": in_main("""\
            count: int = untyped_module.read_count()
            numbers: list[int] = untyped_module.items()
            print(count + len(numbers))
            """, top="import untyped_module"),
    })
    assert b.ok, show(b)
    assert where(b) == set()


def test_rule6_explicit_any_is_refused(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": code("""\
        edition 2027
        from typing import Any
        class Main:
            x: Any = 3
            @staticmethod
            def f(a: Any) -> int:
                return 1
        """)})
    assert not b.ok
    lines = where(b)
    assert ("main.bogo", 4) in lines, show(b)
    assert ("main.bogo", 6) in lines, show(b)


def test_rule7_types_are_checked_across_bogo_files(tmp_path: Path) -> None:
    b = make_build(tmp_path, {
        "helper.bogo": code("""\
            edition 2027

            class Helper:
                @staticmethod
                def double(n: int) -> int:
                    return n * 2
            """),
        "main.bogo": in_main("""\
            a: int = helper.Helper.double(2)
            b: int = helper.Helper.double("x")
            c: int = Helper.double("y")
            """, top="import helper\nfrom helper import Helper\n"),
    })
    assert not b.ok
    assert where(b) == {("main.bogo", 8), ("main.bogo", 9)}, show(b)


def test_rule8_error_line_is_right_after_edition_blank_lines_and_comments(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": code("""\
        # A header comment

        edition 2027

        # Some comments
        # before the code.

        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                size: int = 3

                size = "three"
        """)})
    assert where(b) == {("main.bogo", 13)}, show(b)


def test_rule8_render_shows_path_line_source_and_carets(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": code("""\
        edition 2027

        # comment
        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                size: int = 3
                size = "three"
        """)})
    errors = [d for d in b.diags if d.level == "error"]
    assert len(errors) == 1, show(b)
    out = render(errors[0])
    assert str(errors[0].path) in out
    assert Path(errors[0].path).name == "main.bogo"
    assert ":8:" in out
    assert 'size = "three"' in out
    assert any(ln.strip() and set(ln.strip()) == {"^"} for ln in out.splitlines()), out


def test_rule9_syntax_error_is_one_error_on_its_line(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": code("""\
        edition 2027

        class Main:
            x: int = 1
            def broken(:
                pass
        """)})
    assert not b.ok
    errors = [d for d in b.diags if d.level == "error"]
    assert len(errors) == 1, show(b)
    assert (Path(errors[0].path).name, errors[0].line) == ("main.bogo", 5)


def test_reader_error_comes_back_in_diags_not_raised(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": "edition 1999\nx: int = 1\n"})
    assert not b.ok
    assert ("main.bogo", 1) in where(b), show(b)


def test_rule10_no_edition_warning_keeps_build_ok(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": "class Main:\n    @staticmethod\n    def main(args: list[str]) -> None:\n"
                                           "        x: int = 1\n        print(x)\n"})
    assert b.ok, show(b)
    assert where(b) == set()
    assert where(b, "warning") == {("main.bogo", 1)}, show(b)


def test_a_program_outside_a_project_is_checked_alone_with_what_it_imports(tmp_path: Path) -> None:
    files = {
        "main.bogo": in_main("print(helper.Helper.N + tool.Tool.M)\n", top="import helper\nfrom pkg import tool\n"),
        "helper.bogo": "edition 2027\nclass Helper:\n    N: int = 1\n",
        "pkg/tool.bogo": "edition 2027\nclass Tool:\n    M: int = 2\n",
        "neighbour.bogo": "edition 2027\ndef (:\n",          # broken, and not imported
        "other/main.bogo": in_main("x: int = 'no'\n"),   # same name, wrong, not imported
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    b = build(tmp_path / "main.bogo", tmp_path, tmp_path / "gen", lone=True)
    assert b.ok, show(b)
    gen = tmp_path / "gen"
    assert (gen / "helper.py").is_file() and (gen / "pkg" / "tool.py").is_file()
    assert not (gen / "neighbour.py").exists() and not (gen / "other").exists()
    # inside a project every program is still checked
    assert not build(tmp_path / "main.bogo", tmp_path, tmp_path / "gen").ok


def test_a_fault_in_an_imported_file_is_still_found(tmp_path: Path) -> None:
    (tmp_path / "main.bogo").write_text(in_main("print(helper.Helper.N)\n", top="import helper"), encoding="utf-8")
    (tmp_path / "helper.bogo").write_text('edition 2027\nclass Helper:\n    N: int = "text"\n', encoding="utf-8")
    assert not build(tmp_path / "main.bogo", tmp_path, tmp_path / "gen", lone=True).ok


# ------------------------------------------------------------------ part 6: every place exact (DESIGN.md 76.23 C)

def _under(b: object, text: str) -> list[tuple[str, int, str]]:
    """(message, line, the text under the place) of every error and warning of a build."""
    lines = text.split("\n")
    out = []
    for d in b.diags:  # type: ignore[attr-defined]
        if "edition" in d.message:
            continue
        src = lines[d.line - 1]
        out.append((d.message, d.line, src[d.col - 1:d.end_col] if d.end_line == d.line else src[d.col - 1:] + "..."))
    return out


def test_a_place_is_exact_after_letters_outside_ascii(tmp_path: Path) -> None:
    # two, three and four bytes of UTF-8, in a text and in a name, before the mistake on the line
    body = ('a: str = "éé"; x1: Rate = 192.0.2.2\n'
            'b: str = "日本語"; x2: Rate = 192.0.2.2\n'
            'c: str = "😀"; x3: Rate = 192.0.2.2\n'
            'café: int = 1; x4: Rate = café\n'
            'd: str = "😀"; y: int = len(d) + 20Mbps\n')
    text = in_main(body)
    b = make_build(tmp_path, {"main.bogo": text})
    got = _under(b, text)
    assert [u for _, _, u in got] == ["192.0.2.2", "192.0.2.2", "192.0.2.2", "café", "20Mbps"], got


def test_a_wrong_literal_in_a_rule_a_verify_line_and_a_device_line_stands_on_itself(tmp_path: Path) -> None:
    text = code("""\
        edition 2027


        class Main:
            rule "r" for d:
                config.has(5xyz)

            @staticmethod
            def main(args: list[str]) -> None:
                d: Device = Device("a")
                change on d:
                    apply:
                        x {5Mbs}
                    rollback:
                        y
                    verify:
                        show("x").text == 5Kbs
        """)
    b = make_build(tmp_path, {"main.bogo": text})
    # 0.1.0 gave these the columns of the written helper calls, past the end of their lines
    assert _under(b, text) == [('"xyz" is not a known unit', 6, "5xyz"), ('"Mbs" is not a known unit', 13, "5Mbs"),
                               ('"Kbs" is not a known unit', 17, "5Kbs")], show(b)


def test_a_header_and_a_stop_of_the_tokenizer_stand_inside_their_line(tmp_path: Path) -> None:
    for body, want in [
        ("wait until True every 1s  # never\n", ("wait until needs a timeout", 5, "wait until True every 1s")),
        ("if True:\n        a = 1\n    b = 2\n", ("this line is indented as no line above it", 7, "            ")),
        ("x = (1,\n", ("this ( is never closed", 5, "(")),
        ('x = "abc\n', ("this text is never closed", 5, '"')),
        ("x = [1, 2)\n", ("this ) does not close the [ it meets", 5, ")")),
        ("x = 0o8\n", ("this number cannot be read", 5, "0o8")),
        ("x: int = = 1\n", ("this is not valid syntax", 5, "=")),  # DESIGN.md 87.5: no bare "invalid syntax"
    ]:
        text = in_main(body)
        b = make_build(tmp_path, {"main.bogo": text})
        assert _under(b, text)[:1] == [want], (body, show(b))


def test_a_header_of_a_statement_is_the_place_of_a_message_about_it(tmp_path: Path) -> None:
    text = in_main("d: Device = Device(\"a\")\nfor n in [1] parallel 2:\n    pass\nelse:\n    pass\nretry 2:\n"
                   "    change on d:\n        apply:\n            a\n        rollback:\n            b\n        verify:\n"
                   "            True\n")
    b = make_build(tmp_path, {"main.bogo": text})
    got = _under(b, text)
    assert ("the else block of a parallel loop is not run", 8, "else") in got, show(b)
    assert ("a change cannot be inside a retry block", 11, "change on d:") in got, show(b)


def test_no_word_of_the_type_checker_about_type_ignore_reaches_a_hint(tmp_path: Path) -> None:
    text = code("""\
        edition 2027


        class Main:
            on syslog port nosuch_on_port from [192.0.2.1] as e:
                print(e)

            @staticmethod
            def main(args: list[str]) -> None:
                pass
        """)
    b = make_build(tmp_path, {"main.bogo": text})
    assert not b.ok and not [d for d in b.diags if "type: ignore" in d.hint + d.message], show(b)
    assert ("the name nosuch_on_port is not known here", 5, "nosuch_on_port") in _under(b, text)


def test_a_place_over_lines_shows_its_first_line_to_its_end(tmp_path: Path) -> None:
    from bogolang.diag import Diag

    p = tmp_path / "x.bogo"
    p.write_text("x = (1 +\n     2)\n", encoding="utf-8")
    d = Diag(p, 1, 5, 2, "error", "m", "", 2)
    assert render(d).split("\n")[1:3] == ["    x = (1 +", "        ^^^^"]
    assert Diag(p, 1, 5, 6, "error", "m").end_line == 1
