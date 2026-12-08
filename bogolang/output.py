"""table() and export(): rows on the screen, in a .csv or in a .xlsx (DESIGN.md 5.4)."""
from __future__ import annotations

import csv
from collections.abc import Mapping, Sequence
from datetime import date, time
from decimal import Decimal
from pathlib import Path

from bogolang.audit import AuditResult
from bogolang.device import Row, _missing
from bogolang.secret import Secret
from bogolang.units import _Quantity

__all__ = ["table", "export"]

_PLAIN = (str, int, float, bytes, Decimal, date, time, Secret, _Quantity)
_CONTAINERS = (list, tuple, dict, set, frozenset)


def _public_data(obj: object) -> list[str]:
    """The public data attributes of an object: __slots__ of every class it inherits from, then vars()."""
    names: list[str] = []
    for cls in reversed(type(obj).__mro__):
        slots = cls.__dict__.get("__slots__", ())
        names += [slots] if isinstance(slots, str) else list(slots)
    names += list(getattr(obj, "__dict__", {}))
    seen = dict.fromkeys(n for n in names if not n.startswith("_") and n != "__dict__")
    return [n for n in seen if hasattr(obj, n) and not isinstance(getattr(obj, n), _CONTAINERS)]


def _properties(obj: object) -> list[str]:
    """Public properties of the class whose value is a single value, not a list or a dict."""
    names = dict.fromkeys(n for cls in reversed(type(obj).__mro__) for n, v in cls.__dict__.items()
                          if isinstance(v, property) and not n.startswith("_"))
    keep = []
    for n in names:
        try:
            value = getattr(obj, n)
        except Exception:
            keep.append(n)  # it fails on this row, it may not on others: the cell shows empty
            continue
        if not isinstance(value, _CONTAINERS) and not callable(value):
            keep.append(n)
    return keep


def _shape(obj: object) -> tuple[object, list[str]]:
    """What kind of row this is, and its columns. A plain value is one column named value."""
    if isinstance(obj, Row):
        return Row, obj.columns
    if isinstance(obj, Mapping):
        return Mapping, [str(k) for k in obj]
    if isinstance(obj, tuple) and hasattr(obj, "_fields"):
        return type(obj), list(obj._fields)
    if obj is None or isinstance(obj, _PLAIN):
        return "value", ["value"]
    data = _public_data(obj)
    if not data:  # IP, Net, Intf, MAC, Moment...: a value, even if it has properties
        return "value", ["value"]
    return type(obj), [*data, *(p for p in _properties(obj) if p not in data)]


def _get(obj: object, kind: object, name: str) -> object:
    if kind == "value":
        return obj
    if isinstance(obj, Row):
        return obj[name] if name in obj.columns else None
    if isinstance(obj, Mapping):
        return obj.get(name)
    try:
        return getattr(obj, name)
    except Exception:
        return None


def _grid(rows: Sequence[object] | AuditResult, columns: list[str] | None) -> tuple[list[str], list[list[object]]]:
    """The columns and the raw values of every row. Every check on the rows happens here."""
    items: list[object] = list(rows.rows) if isinstance(rows, AuditResult) else list(rows)
    if not items:
        return list(columns or []), []
    kind, cols = _shape(items[0])
    every = list(cols)
    for x in items[1:]:
        k, c = _shape(x)
        if k != kind:
            raise ValueError(f"All rows must be the same kind of thing. The first row is {_name(items[0])}, "
                             f"another is {_name(x)}.")
        every += [n for n in c if n not in every]
    # every column of every row, in the order first seen: a key that only a later row has is
    # shown too, and a row that lacks it gets an empty cell. No value is dropped unseen.
    names = cols = every
    if columns is not None:
        names = [c.lower() for c in columns] if kind is Row else list(columns)  # a Row's columns are lowercase
        unknown = [c for c, n in zip(columns, names) if n not in every]
        if unknown:
            raise ValueError(f"No row has the column '{unknown[0]}'. Columns: {', '.join(every)}.")
        cols = list(columns)  # the headings as the engineer wrote them
    return cols, [[_get(x, kind, n) for n in names] for x in items]


def _name(obj: object) -> str:
    return "a value" if _shape(obj)[0] == "value" else f"a {type(obj).__name__}"


def _text(v: object) -> str:
    if v is None:
        return ""
    if isinstance(v, Secret):
        return "***"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        s = f"{v:.3f}"
        s = s.rstrip("0").rstrip(".") if "." in s else s
        return "0" if s == "-0" else s
    s = str(v)
    return " / ".join(s.splitlines()) if "\n" in s or "\r" in s else s


def _number(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def table(rows: Sequence[object] | AuditResult, columns: list[str] | None = None) -> None:
    """Print the rows as a table: numbers on the right, text on the left. Long lines are not cut."""
    cols, grid = _grid(rows, columns)
    if not grid:
        print("(no rows)")
        return
    right = [all(_number(r[i]) for r in grid if r[i] is not None) for i in range(len(cols))]
    lines = [cols, *([_text(v) for v in r] for r in grid)]
    widths = [max(len(line[i]) for line in lines) for i in range(len(cols))]
    out = []
    for n, line in enumerate(lines):
        out.append("  ".join(c.rjust(w) if r else c.ljust(w) for c, w, r in zip(line, widths, right)).rstrip())
        if n == 0:
            out.append("  ".join("-" * w for w in widths))
    print("\n".join(out))


def export(rows: Sequence[object] | AuditResult, path: str, columns: list[str] | None = None) -> None:
    """Write the rows to a .csv (UTF-8 with a byte order mark, for Excel) or a .xlsx, by the file ending."""
    ending = Path(path).suffix.lower()
    if ending not in (".csv", ".xlsx"):
        raise ValueError(f"export writes a .csv or a .xlsx file, not '{ending or path}'.")
    cols, grid = _grid(rows, columns)
    if ending == ".csv":
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            if cols:
                w.writerow(cols)
            w.writerows([_text(v) for v in r] for r in grid)
        return
    try:
        import openpyxl  # type: ignore[import-untyped]
    except ImportError:
        raise _missing("openpyxl") from None
    Font, get_column_letter = openpyxl.styles.Font, openpyxl.utils.get_column_letter
    wb = openpyxl.Workbook()
    ws = wb.active
    if cols:
        ws.append(cols)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for r in grid:
            ws.append([v if _number(v) else (_text(v) or None) for v in r])
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{len(grid) + 1}"
        for i, name in enumerate(cols):
            width = max([len(name), *(len(_text(r[i])) for r in grid)])
            ws.column_dimensions[get_column_letter(i + 1)].width = min(width + 2, 60)
    wb.save(path)
