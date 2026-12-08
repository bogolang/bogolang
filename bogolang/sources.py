"""Inventory from a web API (DESIGN.md 26.7). The file sources (.csv, .xlsx, .yaml) are in device.inventory."""
from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterator

from . import device, platforms, web
from .units import Duration
from .device import Device

# a list of many devices can take a server some seconds
_TIMEOUT = Duration(30, "s")

__all__ = ["inventory_api"]

# where each Bogolang field is looked for when `fields` does not name it
_LOOK = {"name": ("name", "hostname"), "ip": ("ip", "ip_address", "address"),
         "platform": ("platform",), "site": ("site",), "role": ("role",)}


def inventory_api(url: str, token: str = "", fields: dict[str, str] | None = None,
                  verify: bool = True) -> list[Device]:
    """Read the device list from a web API that answers a JSON list of objects.

    token is the NAME of a token stored with `bogo login --api NAME`. fields maps a Bogolang field
    (name, ip, platform, site, role) to the API's name for it. Every other value goes to .extra.
    A platform Bogolang does not know does not stop the list: that device gets the platform ios and
    the API's word in .extra["api_platform"]. Check a device's platform before running commands on it.
    """
    fields = dict(fields or {})
    wrong = [k for k in fields if k not in _LOOK]
    if wrong:
        raise ValueError(f"fields: {', '.join(wrong)} is not a Bogolang field. The fields are: {', '.join(_LOOK)}.")
    headers = {"Accept": "application/json", "User-Agent": "bogolang"}
    secret = ""
    if token and not os.environ.get("BOGO_REPLAY"):
        secret = web.stored_token(token)
        headers["Authorization"] = f"Bearer {secret}"
    reply = web.request(url, None, headers, verify, _TIMEOUT, secrets=(secret,))
    unknown: list[str] = []  # the API's word of each device whose word is not known at all
    devices = device._build(url, _rows(fields, _objects(reply), unknown), ("device", "field"), named=True)
    if unknown:  # the result is kept as it was; the line says what was guessed (DESIGN.md 75.3)
        words = list(dict.fromkeys(unknown))
        named = ", ".join(words[:5]) + (" ..." if len(words) > 5 else "")
        print(f"inventory_api: {len(unknown)} device(s) have a platform word that is not known ({named}). "
              "They are taken as ios; the word is kept in api_platform.", file=sys.stderr)
    if not devices:
        raise ValueError(f"{url}: the answer has no devices.")
    return devices


def _objects(reply: web.Reply) -> list[dict[str, object]]:
    """The one list of objects in the answer: the answer itself, or the one list inside an object."""
    data = reply.data()
    if isinstance(data, dict):
        lists = [k for k, v in data.items() if isinstance(v, list) and all(isinstance(x, dict) for x in v)]
        if len(lists) > 1:
            lists = [k for k in lists if data[k]]  # an empty list beside a full one is not the device list
        if len(lists) > 1:
            raise ValueError(f"The answer of {reply.url} holds more than one list of objects: {', '.join(lists)}. "
                             "Give the address that answers the device list alone.")
        if lists:
            data = data[lists[0]]
    if isinstance(data, list) and all(isinstance(x, dict) for x in data):
        return data
    kind = ("an object with no list of objects in it (names: " + (", ".join(map(str, data)) or "none") + ")"
            if isinstance(data, dict) else "a list of plain values" if isinstance(data, list) else "one plain value")
    raise ValueError(f"The answer of {reply.url} is not a list of devices: it is {kind}.")


def _rows(fields: dict[str, str], objects: list[dict[str, object]],
          unknown: list[str]) -> Iterator[tuple[int, dict[str, str]]]:
    for n, obj in enumerate(objects, 1):
        plain = {str(k).strip().lower(): v for k, v in obj.items()}
        cells: dict[str, str] = {}
        for field, names in _LOOK.items():
            for k in [fields[field].strip().lower()] if field in fields else names:
                if k in plain:
                    cells[field] = _text(plain.pop(k)).strip()
                    break
        word = cells.get("platform", "")
        known = platforms.from_word(word)
        if word and known != word.lower():
            cells["platform"] = known or "ios"  # a word that is not known at all: the default, to be checked
            cells["api_platform"] = word
            if not known:
                unknown.append(word)
        # ponytail: an API name equal to a Bogolang field that was mapped elsewhere is dropped (the field wins)
        yield n, {**{k: _text(v) for k, v in plain.items()}, **cells}


def _text(v: object) -> str:
    if isinstance(v, (list, dict)):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    return device._text(v)
