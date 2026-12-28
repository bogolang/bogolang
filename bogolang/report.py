"""Reports: a template with {name} holes filled into an .html, .docx or .pdf file, and charts (DESIGN.md 24.5).

The holes follow the rules of section 21.3: {{ and }} are real braces. python-docx and matplotlib
are imported only when a Word file or a chart is made.
"""
from __future__ import annotations

import base64
import html
import importlib.util
import mimetypes
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any

from bogolang.audit import AuditResult
from bogolang.device import _missing
from bogolang.output import _grid, _text
from bogolang.secret import Secret
from bogolang.template import _parse
from bogolang.units import _Quantity

__all__ = ["Picture", "picture", "chart", "report"]

# matplotlib's settings belong to the process: one chart or drawing at a time (DESIGN.md 91.26, 6-51)
_LOCK = threading.Lock()
_TOKEN = re.compile(r"\{\{|\}\}|\{\s*([^{}]*?)\s*\}")  # only used on text that _parse has accepted
_SOFFICE_PLACES = (
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    "/Applications/LibreOffice.app/Contents/MacOS/soffice",
    "/usr/lib/libreoffice/program/soffice",
    "/opt/libreoffice/program/soffice",
)


class Picture:
    """A picture file to put in a report."""

    __slots__ = ("path",)

    def __init__(self, path: str) -> None:
        self.path = path

    def __repr__(self) -> str:
        return f"Picture({self.path!r})"


def picture(path: str) -> Picture:
    """A picture file to put in a report() hole. FileNotFoundError when the file does not exist."""
    if not Path(path).is_file():
        raise FileNotFoundError(f"The picture {path} does not exist.")
    return Picture(path)


@contextmanager
def _turn() -> Iterator[None]:
    """Hold _LOCK. The wait is in short steps; Ctrl+C is taken during it."""
    while not _LOCK.acquire(timeout=0.2):
        pass
    try:
        yield
    finally:
        _LOCK.release()


# --- chart -----------------------------------------------------------------------------------

def _unit(q: _Quantity) -> str:
    """The unit str() would print this quantity in."""
    unit = q._SHOW[0]
    for u in q._SHOW:
        if abs(q.to(u)) >= 1:
            unit = u
    return unit


def _numbers(name: str, values: list[object]) -> tuple[list[float], str]:
    """Plain numbers for a y column, and the unit when it holds quantities.

    A column of quantities is read in the unit its largest value prints in, so that
    900 kbps and 1.2 Mbps are drawn as 0.9 and 1.2 on one Mbps axis.
    """
    quantities = [v for v in values if isinstance(v, _Quantity)]
    unit = _unit(max(quantities, key=lambda q: abs(q.value))) if quantities else ""
    out: list[float] = []
    for n, v in enumerate(values, 1):
        if isinstance(v, _Quantity) and type(v) is type(quantities[0]):
            out.append(v.to(unit))
        elif isinstance(v, (int, float, Decimal)) and not isinstance(v, bool) and not quantities:
            out.append(float(v))
        else:
            what = "no value" if v is None else f"{_text(v)!r} ({type(v).__name__})"
            raise ValueError(f"chart: column '{name}' must hold numbers, or quantities of one kind. "
                             f"Row {n} has {what}.")
    return out, unit


def chart(rows: Sequence[object], x: str, y: str, path: str, kind: str = "line", title: str = "") -> Picture:
    """Draw column y against column x as a .png and return it as a Picture for report()."""
    if kind not in ("line", "bar"):
        raise ValueError(f"chart: kind must be 'line' or 'bar', not '{kind}'.")
    if Path(path).suffix.lower() != ".png":
        raise ValueError(f"chart writes a .png file, not '{path}'.")
    _, grid = _grid(rows, [x, y])
    if not grid:
        raise ValueError("chart: there are no rows to draw.")
    xs = [v.to(_unit(v)) if isinstance(v, _Quantity) else v if isinstance(v, (int, float)) or hasattr(v, "year")
          else _text(v) for v, _ in grid]
    ys, unit = _numbers(y, [r[1] for r in grid])
    try:
        from matplotlib.backends.backend_agg import FigureCanvasAgg  # type: ignore[import-not-found,unused-ignore]
        from matplotlib.figure import Figure  # type: ignore[import-not-found,unused-ignore]
    except ImportError:
        raise _missing("matplotlib") from None
    with _turn():
        fig: Any = Figure(figsize=(8, 4.5), layout="constrained")
        FigureCanvasAgg(fig)  # the Agg canvas draws to a file only: no window ever opens
        ax = fig.add_subplot()
        if kind == "bar":
            ax.bar(xs, ys, color="#1f3864")
        else:
            ax.plot(xs, ys, color="#1f3864", marker="o", markersize=3, linewidth=1.5)
        ax.set_title(title or f"{y} by {x}")
        ax.set_xlabel(x)
        ax.set_ylabel(f"{y} ({unit})" if unit else y)
        ax.grid(True, color="#cccccc", linewidth=0.6)
        ax.set_axisbelow(True)
        if any(hasattr(v, "year") for v in xs):
            fig.autofmt_xdate()
        fig.savefig(path, dpi=120)
    return Picture(path)


# --- report ----------------------------------------------------------------------------------

def _is_svg(v: object) -> bool:
    return isinstance(v, Picture) and Path(v.path).suffix.lower() == ".svg"


def _is_rows(v: object) -> bool:
    return isinstance(v, AuditResult) or (isinstance(v, (list, tuple)) and not hasattr(v, "_fields"))


def _holes(where: str, n: int, text: str) -> list[tuple[bool, str]]:
    try:
        return _parse(where, n, text)
    except ValueError as e:
        raise ValueError(str(e).replace(f", line {n}:", f", paragraph {n}:", 1)) from None


def _check_names(template: str, used: list[str], values: dict[str, object]) -> None:
    for name in used:
        if name not in values:
            raise ValueError(f"The hole {{{name}}} in {template} has no value. Give it as report(..., {name}=...).")
    extra = [k for k in values if k not in used]
    if extra:
        raise ValueError(f"{template} has no hole {{{extra[0]}}}. Holes: {', '.join(used) or 'none'}.")


def report(template: str, path: str, **values: object) -> None:
    """Fill the template's holes and write path. Its ending (.html, .docx or .pdf) chooses the kind."""
    ending = Path(path).suffix.lower()
    if ending not in (".html", ".docx", ".pdf"):
        raise ValueError(f"report writes an .html, a .docx or a .pdf file, not '{ending or path}'.")
    for k, v in values.items():
        if isinstance(v, Secret):
            raise TypeError(f"A Secret cannot fill the hole {{{k}}}. A report never holds a secret.")
    wanted = (".html", ".htm") if ending == ".html" else (".docx",)
    if Path(template).suffix.lower() not in wanted:
        need = "an HTML template (.html)" if ending == ".html" else "a Word template (.docx)"
        raise ValueError(f"A {ending} report needs {need}, not {template}.")
    if not Path(template).is_file():
        raise FileNotFoundError(f"The template {template} does not exist.")
    if ending == ".html":
        _html(template, path, values)
    elif ending == ".docx":
        _docx(template, path, values)
    else:
        tool = "" if any(_is_svg(v) for v in values.values()) else _pdf_tool()  # with an .svg, _docx raises below
        with tempfile.TemporaryDirectory() as tmp:
            made = str(Path(tmp) / (Path(path).stem + ".docx"))
            _docx(template, made, values)
            _convert(tool, made, path)


# --- html ------------------------------------------------------------------------------------

def _html_value(v: object) -> str:
    if isinstance(v, Picture):
        kind = mimetypes.guess_type(v.path)[0] or "image/png"
        data = base64.b64encode(Path(v.path).read_bytes()).decode("ascii")
        return f'<img src="data:{kind};base64,{data}" alt="{html.escape(Path(v.path).name)}">'
    if not _is_rows(v):
        return html.escape(_text(v))
    cols, grid = _grid(v, None)  # type: ignore[arg-type]
    if not grid:
        return "<p>(no rows)</p>"
    head = "".join(f"<th>{html.escape(c)}</th>" for c in cols)
    body = "".join("<tr>" + "".join(f"<td>{html.escape(_text(c))}</td>" for c in r) + "</tr>" for r in grid)
    return f"<table>\n<thead><tr>{head}</tr></thead>\n<tbody>{body}</tbody>\n</table>"


def _html(template: str, path: str, values: dict[str, object]) -> None:
    lines = Path(template).read_text(encoding="utf-8").splitlines(keepends=True)
    parsed = [_parse(template, n, line) for n, line in enumerate(lines, 1)]
    _check_names(template, list(dict.fromkeys(t for p in parsed for hole, t in p if hole)), values)
    out = "".join(_html_value(values[t]) if hole else t for p in parsed for hole, t in p)
    Path(path).write_text(out, encoding="utf-8")


# --- docx ------------------------------------------------------------------------------------

def _paragraphs(doc: Any) -> list[tuple[Any, bool]]:
    """Every paragraph with holes possible: (paragraph, may hold a table or picture). Each once."""
    found: dict[int, tuple[Any, bool]] = {}

    def tables(ts: Any) -> None:
        for t in ts:
            for row in t.rows:
                for cell in row.cells:
                    for p in cell.paragraphs:
                        found.setdefault(id(p._p), (p, False))
                    tables(cell.tables)

    for p in doc.paragraphs:
        found.setdefault(id(p._p), (p, True))
    tables(doc.tables)
    for s in doc.sections:
        for hf in (s.header, s.footer, s.first_page_header, s.first_page_footer, s.even_page_header,
                   s.even_page_footer):
            if not hf.is_linked_to_previous:  # reading a linked one would add it to the file
                for p in hf.paragraphs:
                    found.setdefault(id(p._p), (p, False))
                tables(hf.tables)
    return list(found.values())


def _fill_runs(p: Any, values: dict[str, object]) -> None:
    """Replace the holes of a paragraph whose holes may be split across runs by Word.

    Each character keeps its own run; a hole's value goes into the run where its { stands,
    so the text keeps the style of the place where the hole began.
    """
    runs = p.runs
    owner = [i for i, r in enumerate(runs) for _ in r.text]
    text = "".join(r.text for r in runs)
    new = [""] * len(runs)
    pos = 0
    for m in _TOKEN.finditer(text):
        for k in range(pos, m.start()):
            new[owner[k]] += text[k]
        new[owner[m.start()]] += _text(values[m.group(1)]) if m.group(1) else m.group(0)[0]
        pos = m.end()
    for k in range(pos, len(text)):
        new[owner[k]] += text[k]
    for r, t in zip(runs, new):
        if r.text != t:
            r.text = t


def _word_table(doc: Any, p: Any, rows: object) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    cols, grid = _grid(rows, None)  # type: ignore[arg-type]
    if not grid:
        for r in p.runs[1:]:
            r._r.getparent().remove(r._r)
        p.runs[0].text = "(no rows)"
        return
    style = next((s for s in doc.styles if s.type == 3 and s.element.get(qn("w:default")) == "1"), None)
    if style is not None and style.name in ("Normal Table", "Table Normal"):
        style = None  # Word's plain default: no borders at all
    names = {s.name for s in doc.styles}
    t = doc.add_table(rows=len(grid) + 1, cols=len(cols))
    if style is not None:
        t.style = style
    elif "Table Grid" in names:
        t.style = doc.styles["Table Grid"]
    else:  # a template made by Word lacks Table Grid until it is used: draw its borders
        borders = OxmlElement("w:tblBorders")
        for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
            b = OxmlElement(f"w:{side}")
            for k, val in (("val", "single"), ("sz", "4"), ("space", "0"), ("color", "auto")):
                b.set(qn(f"w:{k}"), val)
            borders.append(b)
        t._tbl.tblPr.append(borders)
    for i, c in enumerate(cols):
        t.cell(0, i).paragraphs[0].add_run(c).bold = True
    for r, row in enumerate(grid, 1):
        for i, v in enumerate(row):
            t.cell(r, i).text = _text(v)
    p._p.addprevious(t._tbl)
    p._p.getparent().remove(p._p)


def _alone(parts: list[tuple[bool, str]]) -> str:
    """The hole name when a paragraph holds only that hole (and spaces), else ''."""
    kept = [(h, t) for h, t in parts if h or t.strip()]
    return kept[0][1] if len(kept) == 1 and kept[0][0] else ""


def _docx(template: str, path: str, values: dict[str, object]) -> None:
    try:
        import docx  # type: ignore[import-not-found,unused-ignore]
        from docx.shared import Cm
    except ImportError:
        raise _missing("python-docx") from None
    doc: Any = docx.Document(template)
    found = _paragraphs(doc)
    plan: list[tuple[Any, bool, list[tuple[bool, str]]]] = []
    for n, (p, block) in enumerate(found, 1):
        text = "".join(r.text for r in p.runs)
        if "{" in text or "}" in text:
            plan.append((p, block, _holes(template, n, text)))
    _check_names(template, list(dict.fromkeys(t for _, _, parts in plan for hole, t in parts if hole)), values)
    for p, block, parts in plan:
        alone = _alone(parts)
        for hole, name in parts:
            v = values.get(name) if hole else None
            if not (_is_rows(v) or isinstance(v, Picture)):
                continue
            what = "a picture" if isinstance(v, Picture) else "a table"
            if not block:
                raise ValueError(f"The hole {{{name}}} in {template} is in a table, a header or a footer, "
                                 f"where only text goes. {what.capitalize()} needs a paragraph of the page.")
            if alone != name:
                raise ValueError(f"The hole {{{name}}} in {template} becomes {what}, so it must stand alone "
                                 "in its paragraph.")
    for p, _, parts in plan:
        v = values.get(_alone(parts))
        if _is_rows(v):
            _word_table(doc, p, v)
        elif isinstance(v, Picture):
            if _is_svg(v):  # here, so that every error of the template and of the holes comes first (DESIGN.md 91.26, 6-46)
                raise ValueError(f"The picture {v.path} is an .svg file, and a Word report cannot hold one. "
                                 "Draw it as .png.")
            for r in p.runs:
                r._r.getparent().remove(r._r)
            p.add_run().add_picture(v.path, width=Cm(16))
        else:
            _fill_runs(p, values)
    doc.save(path)


# --- pdf -------------------------------------------------------------------------------------

def _pdf_tool() -> str:
    """'word' when docx2pdf can drive Microsoft Word, else the path of LibreOffice's soffice."""
    if sys.platform == "win32" and importlib.util.find_spec("docx2pdf") is not None:
        return "word"
    soffice = shutil.which("soffice") or next((p for p in _SOFFICE_PLACES if Path(p).is_file()), None)
    if soffice:
        return soffice
    raise RuntimeError("A PDF report needs Microsoft Word (with the docx2pdf package) or LibreOffice on this "
                       "machine, and neither was found. A .docx or an .html report works without them.")


def _convert(tool: str, docx_path: str, pdf_path: str) -> None:
    """Not covered by the tests: it needs Word or LibreOffice."""
    if tool == "word":
        from docx2pdf import convert  # type: ignore[import-not-found,unused-ignore]

        convert(docx_path, pdf_path)
        return
    out = Path(docx_path).parent
    done = subprocess.run([tool, "--headless", "--convert-to", "pdf", "--outdir", str(out), docx_path],
                          capture_output=True, text=True, timeout=300)
    made = out / (Path(docx_path).stem + ".pdf")
    if done.returncode != 0 or not made.is_file():
        raise RuntimeError(f"LibreOffice could not make the PDF: {(done.stderr or done.stdout).strip()}")
    shutil.move(str(made), pdf_path)
