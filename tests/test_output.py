"""table() and export() (DESIGN.md 5.4). Rows are built directly: no device is contacted."""
from __future__ import annotations

import csv
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from bogolang.audit import AuditResult, AuditRow
from bogolang.device import Device, Row
from bogolang.flow import Failure
from bogolang.logs import LogEvent
from bogolang.net import IP, Intf, Net
from bogolang.optics import OpticReading
from bogolang.output import _grid, export, table
from bogolang.reach import Moment
from bogolang.routes import Route
from bogolang.secret import Secret
from bogolang.snmp import SnmpValue
from bogolang.topology import Link, Neighbor
from bogolang.units import Rate

T = Moment(datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc))


def cols(rows: list[object]) -> list[str]:
    return _grid(rows, None)[0]


def shown(capsys: pytest.CaptureFixture[str], rows: object, columns: list[str] | None = None) -> list[str]:
    table(rows, columns)  # type: ignore[arg-type]
    return capsys.readouterr().out.splitlines()


def test_columns_of_every_real_class() -> None:
    assert cols([Row({"Port": "Gi0/1", "Status": "up"})]) == ["port", "status"]
    assert cols([{"a": 1, "b": 2}]) == ["a", "b"]
    assert cols([Link("r1", "Gi0/1", "r2", "Gi0/2")]) == ["a", "a_port", "b", "b_port"]
    assert cols([AuditRow("r1", "ntp", True, "")]) == ["device", "rule", "passed", "detail"]
    assert cols([Route(Net("10.0.0.0/8"), "S", IP("192.0.2.1"), "Gi0/1", 1, 0)]) == \
        ["net", "protocol", "next_hop", "interface", "distance", "metric"]
    assert cols([LogEvent(T, "r1", "LINK", 3, "UPDOWN", "down", "raw text")]) == \
        ["time", "device", "facility", "severity", "mnemonic", "code", "message", "raw"]
    assert cols([Neighbor("r1", Intf("Gi0/1"), "r2", "Gi0/2", "C9300", None, "cdp")]) == \
        ["device", "local_port", "name", "port", "platform", "ip", "source"]
    assert cols([SnmpValue("1.3.6.1", "counter", "5")]) == ["oid", "kind", "text", "number"]
    assert cols([OpticReading(Intf("Te1/0/1"), None, None, None, None, None, None, None, "unknown")]) == \
        ["port", "tx", "rx", "temperature", "rx_low", "rx_high", "tx_low", "tx_high", "status", "lane"]
    assert cols([Device(name="r1", ip=IP("192.0.2.1"), extra={"rack": "A"})]) == \
        ["name", "ip", "platform", "role", "site"]
    assert cols([Failure("r1", "timed out", "TimeoutError")]) == ["item", "error", "kind"]
    for plain in ("x", 1, 2.5, IP("192.0.2.1"), Net("192.0.2.0/24"), Intf("Gi0/1"), T, Rate(10, "Mbps")):
        assert cols([plain]) == ["value"]


def test_audit_result_whole(capsys: pytest.CaptureFixture[str]) -> None:
    out = shown(capsys, AuditResult([AuditRow("r1", "ntp", False, "no ntp")]))
    assert out == ["device  rule  passed  detail", "------  ----  ------  ------", "r1      ntp   no      no ntp"]


def test_alignment_and_values(capsys: pytest.CaptureFixture[str]) -> None:
    rows = [{"name": "a", "n": 5, "f": 1.5, "ok": True, "x": None},
            {"name": "longer", "n": 1234, "f": 2.0, "ok": False, "x": "two\nlines"},
            {"name": "c", "n": 7, "f": 0.12345, "ok": True}]
    assert shown(capsys, rows) == [
        "name       n      f  ok   x",
        "------  ----  -----  ---  -----------",
        "a          5    1.5  yes",
        "longer  1234      2  no   two / lines",
        "c          7  0.123  yes",
    ]


def test_snmp_number_that_fails_is_empty(capsys: pytest.CaptureFixture[str]) -> None:
    out = shown(capsys, [SnmpValue("1.1", "counter", "5"), SnmpValue("1.2", "string", "hi")])
    assert out[2].split() == ["1.1", "counter", "5", "5"]
    assert out[3].split() == ["1.2", "string", "hi"]


def test_plain_values_and_wide_lines(capsys: pytest.CaptureFixture[str]) -> None:
    long = "x" * 300
    assert shown(capsys, [IP("192.0.2.1"), long]) == ["value", "-" * 300, "192.0.2.1", long]


def test_columns_choose_and_order(capsys: pytest.CaptureFixture[str]) -> None:
    rows = [Row({"Port": "Gi0/1", "Status": "up"})]
    assert shown(capsys, rows, ["Status", "port"]) == ["Status  port", "------  -----", "up      Gi0/1"]  # headings as written
    with pytest.raises(ValueError, match="No row has the column 'speed'. Columns: port, status"):
        table(rows, ["speed"])  # the error names the columns that exist
    assert shown(capsys, [{"a": 1}, {"b": 2}], ["b"]) == ["b", "-", "", "2"]


def test_missing_cell_is_empty(capsys: pytest.CaptureFixture[str]) -> None:
    assert shown(capsys, [{"a": "x", "b": "y"}, {"a": "z"}]) == ["a  b", "-  -", "x  y", "z"]


def test_every_key_of_every_row_is_shown(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    # a key that only a later row has is not dropped: every key, in the order first seen
    rows = [{"a": 1}, {"b": 2, "a": 3}, {"c": "x"}]
    assert shown(capsys, rows) == ["a  b  c", "-  -  -", "1", "3  2", "      x"]
    p = tmp_path / "out.csv"
    export(rows, str(p))  # export gives the same columns as table
    with open(p, encoding="utf-8-sig", newline="") as f:
        assert list(csv.reader(f)) == [["a", "b", "c"], ["1", "", ""], ["3", "2", ""], ["", "", "x"]]
    # the same for Rows read from two answers with different columns
    assert cols([Row({"Port": "Gi0/1"}), Row({"Port": "Gi0/2", "Speed": "1000"})]) == ["port", "speed"]
    # plain values of different types are one kind: one column named value
    assert shown(capsys, [1, "a", Rate(1, "Mbps")]) == ["value", "-----", "1", "a", "1Mbps"]


def test_empty(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert shown(capsys, []) == ["(no rows)"]
    assert shown(capsys, AuditResult([])) == ["(no rows)"]
    export([], str(tmp_path / "a.csv"))
    assert (tmp_path / "a.csv").read_bytes() == b""  # nothing to write, not even the byte order mark
    export([], str(tmp_path / "b.csv"), ["x", "y"])
    assert (tmp_path / "b.csv").read_bytes() == b"\xef\xbb\xbfx,y\r\n"


def test_mixed_kinds_refused() -> None:
    with pytest.raises(ValueError, match="same kind of thing. The first row is a Route, another is a dict"):
        table([Route(Net("10.0.0.0/8"), "C"), {"a": 1}])
    with pytest.raises(ValueError, match="same kind"):
        table([IP("192.0.2.1"), {"a": 1}])


def test_bad_ending(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"\.csv or a \.xlsx"):
        export([1], str(tmp_path / "a.txt"))


def test_csv_read_back(tmp_path: Path) -> None:
    p = tmp_path / "out.csv"
    export([{"site": 'Garoua, "north" é', "n": 3, "f": 0.5}], str(p))
    assert p.read_bytes().startswith(b"\xef\xbb\xbf")
    with open(p, encoding="utf-8-sig", newline="") as f:
        assert list(csv.reader(f)) == [["site", "n", "f"], ['Garoua, "north" é', "3", "0.5"]]


def test_xlsx_read_back(tmp_path: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    p = tmp_path / "out.xlsx"
    export([Route(Net("10.0.0.0/8"), "S", IP("192.0.2.1"), "Gi0/1", 1, 20),
            Route(Net("192.0.2.0/24"), "C", None, "Gi0/2", 0, 0)], str(p))
    ws = openpyxl.load_workbook(p).active
    assert [c.value for c in ws[1]] == ["net", "protocol", "next_hop", "interface", "distance", "metric"]
    assert all(c.font.bold for c in ws[1])
    assert [c.value for c in ws[2]] == ["10.0.0.0/8", "S", "192.0.2.1", "Gi0/1", 1, 20]
    assert ws["C3"].value is None and isinstance(ws["E2"].value, int)
    assert ws.freeze_panes == "A2"
    assert ws.auto_filter.ref == "A1:F3"
    assert ws.column_dimensions["A"].width == 14


def test_xlsx_width_capped(tmp_path: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    p = tmp_path / "w.xlsx"
    export(["y" * 200], str(p))
    assert openpyxl.load_workbook(p).active.column_dimensions["A"].width == 60


def test_xlsx_missing_openpyxl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "openpyxl", None)
    with pytest.raises(RuntimeError, match="The package openpyxl is not installed. Run bogo sync"):
        export([1], str(tmp_path / "a.xlsx"))


def test_secret_never_shown(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    rows = [{"user": "admin", "password": Secret("hunter2")}]
    out = "\n".join(shown(capsys, rows))
    assert "hunter2" not in out and "***" in out
    assert "hunter2" not in "\n".join(shown(capsys, [Secret("hunter2")]))
    export(rows, str(tmp_path / "s.csv"))
    assert b"hunter2" not in (tmp_path / "s.csv").read_bytes()
    pytest.importorskip("openpyxl")
    export(rows, str(tmp_path / "s.xlsx"))
    import zipfile
    with zipfile.ZipFile(tmp_path / "s.xlsx") as z:
        data = b"".join(z.read(n) for n in z.namelist())
    assert b"hunter2" not in data and b"***" in data
