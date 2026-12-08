"""Reader: the edition line (DESIGN.md section 8). No type checker here, so these are fast."""
from __future__ import annotations

from pathlib import Path

import pytest

from bogolang.diag import BogoError
from bogolang.reader import EDITIONS, NEWEST, read


def _file(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "main.bogo"
    p.write_text(text, encoding="utf-8")
    return p


def test_editions_start_with_2027() -> None:
    assert EDITIONS == ("2027",)
    assert NEWEST == "2027"


def test_edition_line_becomes_blank_and_lines_keep_their_numbers(tmp_path: Path) -> None:
    src = "edition 2027\nx: int = 1\n\n# note\nprint(x)\n"
    text, edition, warnings = read(_file(tmp_path, src))
    assert edition == "2027"
    assert warnings == []
    got = text.splitlines()
    want = src.splitlines()
    assert len(got) == len(want)
    assert got[0].strip() == ""
    assert got[1:] == want[1:]


def test_edition_line_may_follow_blank_lines_and_comments(tmp_path: Path) -> None:
    src = "\n# a script\n\nedition 2027\nx: int = 1\n"
    text, edition, warnings = read(_file(tmp_path, src))
    assert edition == "2027"
    assert warnings == []
    got = text.splitlines()
    assert len(got) == len(src.splitlines())
    assert got[3].strip() == ""
    assert got[:3] == src.splitlines()[:3]
    assert got[4] == "x: int = 1"


def test_unknown_edition_is_an_error_on_its_line(tmp_path: Path) -> None:
    src = "# first a comment\nedition 1999\nx: int = 1\n"
    with pytest.raises(BogoError) as info:
        read(_file(tmp_path, src))
    diags = info.value.diags
    assert len(diags) == 1
    d = diags[0]
    assert d.level == "error"
    assert d.line == 2
    assert Path(d.path).name == "main.bogo"
    for known in EDITIONS:
        assert known in d.hint


def test_no_edition_line_with_project_edition_gives_no_warning(tmp_path: Path) -> None:
    src = "x: int = 1\nprint(x)\n"
    text, edition, warnings = read(_file(tmp_path, src), project_edition="2027")
    assert edition == "2027"
    assert warnings == []
    assert text.splitlines() == src.splitlines()


def test_no_edition_line_and_no_project_warns_on_line_1(tmp_path: Path) -> None:
    src = "x: int = 1\nprint(x)\n"
    text, edition, warnings = read(_file(tmp_path, src))
    assert edition == NEWEST
    assert text.splitlines() == src.splitlines()
    assert len(warnings) == 1
    w = warnings[0]
    assert w.level == "warning"
    assert w.line == 1
    assert Path(w.path).name == "main.bogo"
    # The contract says the warning tells the user to add `edition 2027`.
    assert "edition 2027" in w.message + " " + w.hint


def test_edition_line_in_file_wins_over_project_edition(tmp_path: Path) -> None:
    # Only one edition exists today, so the project gives a value the file must override.
    src = "edition 2027\nx: int = 1\n"
    _text, edition, warnings = read(_file(tmp_path, src), project_edition="2030")
    assert edition == "2027"
    assert warnings == []


def test_edition_as_a_name_later_in_the_file_is_left_alone(tmp_path: Path) -> None:
    src = "edition 2027\nx: int = 1\n\n\nedition = 3\nprint(edition)\n"
    text, edition, _warnings = read(_file(tmp_path, src))
    assert edition == "2027"
    got = text.splitlines()
    assert len(got) == 6
    assert got[4] == "edition = 3"
    assert got[5] == "print(edition)"


def test_edition_as_a_name_in_the_first_statement_is_not_an_edition_line(tmp_path: Path) -> None:
    src = "edition = 3\nprint(edition)\n"
    text, edition, warnings = read(_file(tmp_path, src))
    assert text.splitlines() == src.splitlines()
    assert edition == NEWEST
    # No edition line, no project: the usual warning, not an error.
    assert [w.level for w in warnings] == ["warning"]


# ------------------------------------------------------------------ part 5 (DESIGN.md 76.21)

def test_a_where_of_a_comprehension_keeps_the_columns_of_the_line() -> None:
    from bogolang.reader import source_of

    s = source_of(Path("p.bogo"), "x = [d for d in ds where d > 1]  # z\n")
    assert s.text.split("\n")[0] == "x = [d for d in ds if d > 1]  # z"
    p = s.place(1, 19)  # the if: the word where
    assert (p.line, p.col, p.end_line, p.end_col) == (1, 19, 1, 24)
    assert s.place(1, 22).col == 25 and s.place(1, 27).col == 30  # after it, three signs further
    p = s.place(1, 19, 1, 27)  # from the if to the 1 after it: the where to the 1
    assert (p.col, p.end_col) == (19, 30)


def test_a_wrong_literal_in_the_braces_of_an_f_string_is_refused_at_its_place(tmp_path: Path) -> None:
    with pytest.raises(BogoError) as e:
        read(_file(tmp_path, 'edition 2027\nx = f"a {20Mbs}"\n'))
    [d] = e.value.diags
    assert (d.line, d.col, d.end_col, d.message) == (2, 10, 14, '"Mbs" is not a known unit')


def test_parallel_in_a_comprehension_is_refused_by_the_front(tmp_path: Path) -> None:
    with pytest.raises(BogoError) as e:
        read(_file(tmp_path, "edition 2027\nx = [d for d in ds parallel 2]\n"))
    [d] = e.value.diags
    assert (d.line, d.col, d.end_col, d.message) == (2, 20, 27, "parallel cannot stand in a comprehension")
    assert d.hint.startswith("A comprehension gives one value")


def test_the_place_of_a_name_is_the_writers_map() -> None:
    from bogolang.reader import source_of

    s = source_of(Path("p.bogo"), 'x = f"{20Mbps} {y}"\n')
    p = s.place(1, s.text.index("{y}") + 1)
    assert (p.line, p.col, p.end_col) == (1, 16, 17)
