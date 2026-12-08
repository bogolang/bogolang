"""report(), chart() and picture() (DESIGN.md 24.5). Templates are built here; nothing is converted to PDF."""
from __future__ import annotations

import base64
import sys
from pathlib import Path
from typing import Any

import docx
import pytest
from docx.shared import Cm

from bogolang import report as rep
from bogolang.report import Picture, chart, picture, report
from bogolang.secret import Secret
from bogolang.units import Power, Rate

ROWS = [{"port": "Gi0/1", "rate": Rate(900, "kbps")}, {"port": "Gi0/2", "rate": Rate(1.2, "Mbps")}]
PNG = base64.b64decode(  # a 1 x 1 picture
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


@pytest.fixture
def png(tmp_path: Path) -> str:
    p = tmp_path / "dot.png"
    p.write_bytes(PNG)
    return str(p)


def _html(tmp_path: Path, text: str) -> str:
    p = tmp_path / "t.html"
    p.write_text(text, encoding="utf-8")
    return str(p)


def _word(tmp_path: Path, *paragraphs: str | list[str]) -> str:
    """A Word template. A list is one paragraph made of several runs, the second one bold."""
    d = docx.Document()
    for para in paragraphs:
        p = d.add_paragraph(style="Heading 1" if para == "{title}" else None)
        for i, run in enumerate([para] if isinstance(para, str) else para):
            p.add_run(run).bold = i == 1
    path = tmp_path / "t.docx"
    d.save(str(path))
    return str(path)


def _texts(path: str) -> list[str]:
    return [p.text for p in docx.Document(path).paragraphs]


# --- html ------------------------------------------------------------------------------------

def test_html_text_table_picture(tmp_path: Path, png: str) -> None:
    t = _html(tmp_path, "<h1>{title}</h1>\n<p>{{not a hole}} {n}</p>\n{ports}\n{pic}\n")
    out = tmp_path / "r.html"
    report(t, str(out), title="A & B <x>", n=2.5, ports=ROWS, pic=picture(png))
    text = out.read_text(encoding="utf-8")
    assert "<h1>A &amp; B &lt;x&gt;</h1>" in text
    assert "<p>{not a hole} 2.5</p>" in text
    assert "<thead><tr><th>port</th><th>rate</th></tr></thead>" in text
    assert "<td>Gi0/1</td><td>900kbps</td>" in text
    assert f'<img src="data:image/png;base64,{base64.b64encode(PNG).decode()}"' in text


def test_html_empty_rows(tmp_path: Path) -> None:
    out = tmp_path / "r.html"
    report(_html(tmp_path, "{t}"), str(out), t=[])
    assert out.read_text(encoding="utf-8") == "<p>(no rows)</p>"


# --- docx ------------------------------------------------------------------------------------

def test_docx_text_split_runs_and_style(tmp_path: Path) -> None:
    t = _word(tmp_path, "{title}", ["Site ", "{si", "te}", " is up, {{ok}}"])
    out = tmp_path / "r.docx"
    report(t, str(out), title="Weekly", site="PS1")
    d = docx.Document(str(out))
    assert [p.text for p in d.paragraphs] == ["Weekly", "Site PS1 is up, {ok}"]
    assert d.paragraphs[0].style.name == "Heading 1"
    runs = [r for r in d.paragraphs[1].runs if r.text]  # the run that held "te}" is now empty
    assert [(r.text, bool(r.bold)) for r in runs] == [("Site ", False), ("PS1", True), (" is up, {ok}", False)]


def test_docx_table_cell_and_header(tmp_path: Path) -> None:
    d = docx.Document()
    d.add_table(rows=1, cols=2).cell(0, 1).text = "Author: {who}"
    d.sections[0].header.paragraphs[0].text = "Report {when}"
    d.sections[0].footer.paragraphs[0].text = "Page {page}"
    t = tmp_path / "t.docx"
    d.save(str(t))
    out = tmp_path / "r.docx"
    report(str(t), str(out), who="NOC", when="2026-11", page="1")
    r = docx.Document(str(out))
    assert r.tables[0].cell(0, 1).text == "Author: NOC"
    assert r.sections[0].header.paragraphs[0].text == "Report 2026-11"
    assert r.sections[0].footer.paragraphs[0].text == "Page 1"


def test_docx_rows_become_a_table(tmp_path: Path) -> None:
    t = _word(tmp_path, "Before", "  {ports} ", "After")
    out = tmp_path / "r.docx"
    report(t, str(out), ports=ROWS)
    d = docx.Document(str(out))
    assert _texts(str(out)) == ["Before", "After"]
    tab = d.tables[0]
    assert [[c.text for c in row.cells] for row in tab.rows] == [["port", "rate"], ["Gi0/1", "900kbps"],
                                                                 ["Gi0/2", "1.2Mbps"]]
    assert tab.rows[0].cells[0].paragraphs[0].runs[0].bold
    assert tab.style.name == "Table Grid"
    body = list(d.element.body)  # the table stands where the paragraph was
    assert body.index(tab._tbl) == 1


def test_docx_template_default_table_style(tmp_path: Path) -> None:
    from docx.oxml.ns import qn

    d = docx.Document()
    for s in d.styles:
        if s.type == 3:
            s.element.attrib.pop(qn("w:default"), None)
    d.styles["Light Grid Accent 1"].element.set(qn("w:default"), "1")
    d.add_paragraph("{ports}")
    t = tmp_path / "t.docx"
    d.save(str(t))
    report(str(t), str(tmp_path / "r.docx"), ports=ROWS)
    assert docx.Document(str(tmp_path / "r.docx")).tables[0].style.name == "Light Grid Accent 1"


def test_docx_without_table_grid_and_empty_rows(tmp_path: Path) -> None:
    d = docx.Document()
    d.styles["Table Grid"].delete()  # as in a template made by Word that never used a table
    d.add_paragraph("{ports}")
    d.add_paragraph("{none}")
    d.save(str(tmp_path / "t.docx"))
    out = tmp_path / "r.docx"
    report(str(tmp_path / "t.docx"), str(out), ports=ROWS, none=[])
    r = docx.Document(str(out))
    assert r.tables[0]._tbl.tblPr.xml.count('w:val="single"') == 6  # its own borders
    assert _texts(str(out)) == ["(no rows)"]


def test_docx_picture(tmp_path: Path, png: str) -> None:
    t = _word(tmp_path, "{pic}")
    out = tmp_path / "r.docx"
    report(t, str(out), pic=picture(png))
    d = docx.Document(str(out))
    shapes = d.inline_shapes
    assert len(shapes) == 1 and shapes[0].width == Cm(16)
    assert _texts(str(out)) == [""]


def test_docx_table_or_picture_must_stand_alone(tmp_path: Path, png: str) -> None:
    with pytest.raises(ValueError, match="stand alone"):
        report(_word(tmp_path, "See {ports}"), str(tmp_path / "r.docx"), ports=ROWS)
    d = docx.Document()
    d.sections[0].header.paragraphs[0].text = "{pic}"
    d.save(str(tmp_path / "h.docx"))
    with pytest.raises(ValueError, match="only text goes"):
        report(str(tmp_path / "h.docx"), str(tmp_path / "r.docx"), pic=picture(png))


def test_docx_bad_brace_names_paragraph(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"paragraph 2: a single \}"):
        report(_word(tmp_path, "ok", "x } y"), str(tmp_path / "r.docx"))


# --- errors ----------------------------------------------------------------------------------

def test_missing_and_extra_values(tmp_path: Path) -> None:
    t = _html(tmp_path, "{a} {b}")
    with pytest.raises(ValueError, match=r"hole \{b\} in .*t\.html has no value"):
        report(t, str(tmp_path / "r.html"), a=1)
    with pytest.raises(ValueError, match=r"no hole \{c\}. Holes: a, b"):
        report(t, str(tmp_path / "r.html"), a=1, b=2, c=3)
    w = _word(tmp_path, "{a}")
    with pytest.raises(ValueError, match=r"\{a\} in .*t\.docx has no value"):
        report(w, str(tmp_path / "r.docx"))


def test_secret_refused(tmp_path: Path) -> None:
    with pytest.raises(TypeError, match="Secret") as e:
        report(_html(tmp_path, "{a}"), str(tmp_path / "r.html"), a=Secret("hunter2-text"))
    assert "hunter2-text" not in str(e.value)
    assert not (tmp_path / "r.html").exists()


def test_wrong_endings(tmp_path: Path) -> None:
    h, w = _html(tmp_path, "{a}"), _word(tmp_path, "{a}")
    with pytest.raises(ValueError, match=r"\.html, a \.docx or a \.pdf"):
        report(h, str(tmp_path / "r.txt"), a=1)
    with pytest.raises(ValueError, match=r"A \.docx report needs a Word template"):
        report(h, str(tmp_path / "r.docx"), a=1)
    with pytest.raises(ValueError, match=r"A \.pdf report needs a Word template"):
        report(h, str(tmp_path / "r.pdf"), a=1)
    with pytest.raises(ValueError, match=r"A \.html report needs an HTML template"):
        report(w, str(tmp_path / "r.html"), a=1)
    with pytest.raises(FileNotFoundError):
        report(str(tmp_path / "none.docx"), str(tmp_path / "r.docx"))


def test_picture_missing(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        picture(str(tmp_path / "none.png"))
    assert repr(Picture("a.png")) == "Picture('a.png')"


# --- pdf -------------------------------------------------------------------------------------

def test_pdf_uses_word_when_docx2pdf_is_there(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(rep.importlib.util, "find_spec", lambda name: object() if name == "docx2pdf" else None)
    seen: list[Any] = []

    def convert(tool: str, made: str, pdf: str) -> None:
        seen.append((tool, _texts(made), pdf))
        Path(pdf).write_bytes(b"%PDF")

    monkeypatch.setattr(rep, "_convert", convert)
    out = tmp_path / "r.pdf"
    report(_word(tmp_path, "Hello {who}"), str(out), who="NOC")
    assert seen == [("word", ["Hello NOC"], str(out))]
    assert out.read_bytes() == b"%PDF"


def test_pdf_falls_back_to_libreoffice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(rep.shutil, "which", lambda name: None)
    soffice = tmp_path / "soffice"
    soffice.write_text("")
    monkeypatch.setattr(rep, "_SOFFICE_PLACES", ("/no/such/soffice", str(soffice)))
    assert rep._pdf_tool() == str(soffice)
    monkeypatch.setattr(rep.shutil, "which", lambda name: "/usr/bin/soffice")
    assert rep._pdf_tool() == "/usr/bin/soffice"


def test_pdf_without_word_or_libreoffice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rep.importlib.util, "find_spec", lambda name: None)
    monkeypatch.setattr(rep.shutil, "which", lambda name: None)
    monkeypatch.setattr(rep, "_SOFFICE_PLACES", ())
    monkeypatch.setattr(rep, "_convert", lambda *a: pytest.fail("no converter should run"))
    with pytest.raises(RuntimeError, match=r"Microsoft Word .* or LibreOffice.*\.docx or an \.html report works"):
        report(_word(tmp_path, "{a}"), str(tmp_path / "r.pdf"), a=1)


# --- chart -----------------------------------------------------------------------------------

def test_chart_writes_png_and_fits_a_report(tmp_path: Path) -> None:
    out = tmp_path / "c.png"
    pic = chart(ROWS, "port", "rate", str(out), kind="bar", title="Ports")
    assert pic.path == str(out)
    assert out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    report(_word(tmp_path, "{g}"), str(tmp_path / "r.docx"), g=pic)
    assert "matplotlib.pyplot" not in sys.modules  # no window machinery is ever loaded


def test_chart_numbers_and_units() -> None:
    assert rep._numbers("rate", [r["rate"] for r in ROWS]) == ([0.9, 1.2], "Mbps")
    assert rep._numbers("rx", [Power(-3.5, "dBm"), Power(-20, "dBm")]) == ([-3.5, -20.0], "dBm")
    assert rep._numbers("n", [1, 2.5]) == ([1.0, 2.5], "")
    with pytest.raises(ValueError, match="Row 2 has 'x'"):
        rep._numbers("n", [1, "x"])
    with pytest.raises(ValueError, match="Row 2 has no value"):
        rep._numbers("n", [1, None])
    with pytest.raises(ValueError, match="Row 2"):
        rep._numbers("n", [Rate(1, "Mbps"), 5])


def test_chart_errors(tmp_path: Path) -> None:
    p = str(tmp_path / "c.png")
    with pytest.raises(ValueError, match="No row has the column 'speed'. Columns: port, rate"):
        chart(ROWS, "port", "speed", p)
    with pytest.raises(ValueError, match="'line' or 'bar'"):
        chart(ROWS, "port", "rate", p, kind="pie")
    with pytest.raises(ValueError, match=r"\.png"):
        chart(ROWS, "port", "rate", str(tmp_path / "c.jpg"))
    with pytest.raises(ValueError, match="no rows"):
        chart([], "port", "rate", p)


def test_chart_without_matplotlib(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "matplotlib.figure", None)
    with pytest.raises(RuntimeError, match="matplotlib is not installed"):
        chart(ROWS, "port", "rate", str(tmp_path / "c.png"))
