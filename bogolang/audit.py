"""Audit rules (DESIGN.md 21.2).

The reader turns

    rule "no telnet" for d where d.role == "router":      for d, config, show in __bogo_rule__("no telnet", lambda d: (...)):
        config.has("service password-encryption")             __bogo_expect__((config.has(...)), "config.has(...)")

and, before the program runs, that loop is rebuilt into a function that is added to the
list of rules (bogolang._exec, the same way as the parallel loop). audit(devices) then
calls every rule on every device it is for.
"""
from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import clock, device, platforms
from .device import Config, Device, Output

__all__ = ["AuditRow", "AuditResult", "audit", "__bogo_rule__", "__bogo_add_rule__", "__bogo_expect__"]

_Show = Callable[[str], Output]
_Test = Callable[[Device, Config, _Show], None]


class _Rule:
    def __init__(self, name: str, where: Callable[[Device], bool] | None, test: _Test) -> None:
        self.name = name
        self.where = where
        self.test = test


_RULES: list[_Rule] = []


class _False(Exception):
    """A test of a rule gave false."""


def __bogo_rule__(name: str, where: Callable[[Device], bool] | None = None) -> Iterator[tuple[Device, Config, _Show]]:
    """Marker: `for d, config, show in __bogo_rule__(name):` is a rule. It is never run as a loop."""
    return iter(())


def __bogo_add_rule__(test: _Test, name: str, where: Callable[[Device], bool] | None = None) -> None:
    if any(r.name == name for r in _RULES):
        raise ValueError(f'There are two rules named "{name}". Each rule needs its own name.')
    _RULES.append(_Rule(name, where, test))


def __bogo_expect__(ok: bool, text: str) -> None:
    if not ok:
        raise _False(text)


class AuditRow:
    """The result of one rule on one device.

    device: the device name
    rule: the rule name
    passed: True when the rule held
    detail: the first test that was false, or the error; empty when passed"""

    __slots__ = ("device", "rule", "passed", "detail")

    def __init__(self, device: str, rule: str, passed: bool, detail: str) -> None:
        self.device = device
        self.rule = rule
        self.passed = passed
        self.detail = detail  # the first test that was false, or the error; empty when passed

    def __repr__(self) -> str:
        return f"AuditRow({self.device}, {self.rule!r}, {'passed' if self.passed else 'FAILED: ' + self.detail})"


class AuditResult:
    """What audit() gives: one AuditRow per rule and device in .rows. bool(result) is True when
    nothing failed. print() shows it as a table; table() and export() take it as it is."""

    def __init__(self, rows: list[AuditRow]) -> None:
        self.rows = rows

    @property
    def failed(self) -> list[AuditRow]:
        """The rows that did not pass, in order."""
        return [r for r in self.rows if not r.passed]

    @property
    def passed(self) -> bool:
        """True when no row failed. Also True when no rule was run."""
        return not self.failed

    def __bool__(self) -> bool:
        return self.passed

    def __str__(self) -> str:
        if not self.rows:
            return "No rule was run."
        head = ["device", "rule", "result", "detail"]
        rows = [[r.device, r.rule, "pass" if r.passed else "FAIL", r.detail] for r in self.rows]
        widths = [max(len(x[i]) for x in [head, *rows]) for i in range(4)]
        lines = ["  ".join(c.ljust(w) for c, w in zip(x, widths)).rstrip() for x in [head, *rows]]
        return "\n".join([*lines, f"{len(self.failed)} of {len(self.rows)} failed"])


def _no_show(command: str) -> Output:
    raise RuntimeError("this rule uses show(), which needs a live device. This audit was given saved configurations.")


def _one(d: Device, rules: list[_Rule], folder: str) -> list[AuditRow]:
    """Every rule that is for this device. A device that cannot be read fails all of them."""
    mine: list[tuple[_Rule, str]] = []  # the rule, and what went wrong with its where, if anything
    for r in rules:
        try:
            if r.where is None or r.where(d):
                mine.append((r, ""))
        except Exception as e:
            mine.append((r, f"its where could not be read: {type(e).__name__}: {e}"))
    try:
        platforms.need(d, "confobj", "audit()")
    except ValueError as e:  # this device's rules fail with that sentence; the other devices go on
        mine = [(r, problem or str(e)) for r, problem in mine]
    rows: list[AuditRow] = []
    if all(problem for r, problem in mine):  # also when no rule is for this device: it is not contacted
        return [AuditRow(d.name, r.name, False, problem) for r, problem in mine]
    session = None
    config: Config | None = None
    try:
        if folder:
            f = Path(folder) / f"{d.name}.cfg"
            if not f.is_file():
                raise FileNotFoundError(f"no saved configuration: {f}")
            config, show = Config(d, f.read_text(encoding="utf-8", errors="replace"), ""), _no_show
        else:
            session = device.ssh(d)
            taken = clock.now_utc().isoformat(timespec="seconds")
            config = Config(d, session.run(platforms.command(d, "inherit") or platforms.command(d, "config") or "").text, taken)
            config.inherited = platforms.command(d, "inherit") is not None
            show = session.show
        for r, problem in mine:
            if problem:
                rows.append(AuditRow(d.name, r.name, False, problem))
                continue
            try:
                r.test(d, config, show)
                rows.append(AuditRow(d.name, r.name, True, ""))
            except _False as e:
                rows.append(AuditRow(d.name, r.name, False, str(e)))
            except Exception as e:  # a test that cannot be read counts as failed and does not stop the audit
                rows.append(AuditRow(d.name, r.name, False, f"{type(e).__name__}: {e}"))
    except Exception as e:
        rows = [AuditRow(d.name, r.name, False, problem or f"the device could not be read: {type(e).__name__}: {e}")
                for r, problem in mine]
    finally:
        if session is not None:
            session.close()
    for note in (config.warnings if config is not None else []):  # DESIGN.md 30.4: said on every row
        for row in rows:
            row.detail = f"{row.detail} {note}".strip()
    return rows


def audit(devices: list[Device], configs: str = "", parallel: int = 10) -> AuditResult:
    """Run every rule on every device it is for. With configs="folder", read FOLDER/<name>.cfg
    and contact no device."""
    if isinstance(parallel, bool) or not isinstance(parallel, int) or parallel < 1:
        raise ValueError(f"parallel needs a whole number of 1 or more, not {parallel!r}")
    if configs and not os.path.isdir(configs):
        raise FileNotFoundError(f"The folder of saved configurations does not exist: {configs}")
    rules = list(_RULES)
    with ThreadPoolExecutor(max_workers=parallel) as pool:
        per_device = list(pool.map(lambda d: _one(d, rules, configs), devices))  # in the order of the list
    return AuditResult([row for rows in per_device for row in rows])
