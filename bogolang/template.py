"""Templates: text files of device lines with {name} holes (DESIGN.md 21.3).

The braces follow the rules of a change block: {{ and }} are real braces, a lone }
or an unclosed { is a mistake. A hole is a plain name, never an expression.
"""
from __future__ import annotations

import re

from .change import Insertable
from .device import Device
from .secret import Secret

__all__ = ["Template", "template"]

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_Part = tuple[bool, str]  # (is a hole, text or hole name)


def _parse(path: str, n: int, line: str) -> list[_Part]:
    parts: list[_Part] = []
    lit, k = "", 0
    while k < len(line):
        ch = line[k]
        if line.startswith(("{{", "}}"), k):
            lit, k = lit + ch, k + 2
        elif ch == "}":
            raise ValueError(f"{path}, line {n}: a single }} stands alone. Write }} twice for a real brace.")
        elif ch == "{":
            end = line.find("}", k)
            if end < 0:
                raise ValueError(f"{path}, line {n}: a {{ is not closed. Close the hole with }}, or write {{ twice for a real brace.")
            name = line[k + 1:end].strip()
            if not _NAME.fullmatch(name):
                raise ValueError(
                    f"{path}, line {n}: '{{{line[k + 1:end]}}}' is not a hole. A hole is a plain name of letters, "
                    "digits and _, such as {vlan}. Work out values in Bogolang and pass them by name. "
                    "For a real brace, as in CSS, write it twice: {{ and }}.")
            if lit:
                parts.append((False, lit))
            parts.append((True, name))
            lit, k = "", end + 1
        else:
            lit, k = lit + ch, k + 1
    if lit:
        parts.append((False, lit))
    return parts


class Template:
    """Device lines with holes, read from a file by template(path)."""

    def __init__(self, path: str, text: str) -> None:
        self.path = path
        self._lines = [_parse(path, n, line) for n, line in enumerate(text.splitlines(), 1)]
        self._holes: list[str] = list(dict.fromkeys(t for line in self._lines for hole, t in line if hole))

    @property
    def holes(self) -> list[str]:
        """The names of the holes, each once, in the order they first stand in the file."""
        return list(self._holes)

    def fill(self, d: Device, **values: Insertable) -> str:
        """The lines for device d, every hole filled. A hole takes its value from values first, then from
        d (name, ip, site, role, platform), then from d.extra. ValueError when a hole has no value or an
        empty one; TypeError for a Secret, as device text never holds a secret."""
        out: list[str] = []
        for n, line in enumerate(self._lines, 1):
            text = ""
            for hole, t in line:
                text += self._value(d, t, n, values) if hole else t
            out.append(text)
        return "\n".join(out)

    def _value(self, d: Device, name: str, n: int, values: dict[str, Insertable]) -> str:
        if name in values:
            v: object = values[name]
            if isinstance(v, Secret):
                raise TypeError(f"{self.path}, line {n}: a Secret cannot fill the hole {{{name}}}. Device text never holds a secret.")
            return str(v)
        own = {"name": d.name, "ip": str(d.ip), "site": d.site, "role": d.role, "platform": d.platform}
        found = own[name] if name in own else d.extra.get(name, "")
        if not found:  # an empty inventory cell is no value
            raise ValueError(
                f"{self.path}, line {n}: the hole {{{name}}} has no value for device {d.name}. "
                f"Give it as fill(d, {name}=...) or fill the '{name}' column of the inventory.")
        return found

    def __repr__(self) -> str:
        return f"Template({self.path!r}, holes: {', '.join(self.holes) or 'none'})"


def template(path: str) -> Template:
    """Read a template file. Mistakes in its braces or holes are found here."""
    with open(path, encoding="utf-8") as f:
        return Template(path, f.read())
