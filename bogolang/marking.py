"""Marking names: DSCP values by name and back (DESIGN.md 24.3)."""
from __future__ import annotations

__all__ = ["dscp", "dscp_name"]

# CS0 comes before default, so 0 is named "default" on the way back
_NAMES: dict[str, int] = {
    **{f"CS{x}": 8 * x for x in range(8)},
    **{f"AF{x}{y}": 8 * x + 2 * y for x in range(1, 5) for y in range(1, 4)},
    "EF": 46, "VA": 44, "default": 0,
}
_BACK: dict[int, str] = {v: k for k, v in _NAMES.items()}
_LOOKUP: dict[str, int] = {**{k.upper(): v for k, v in _NAMES.items()}, "BE": 0, "VOICE-ADMIT": 44}


def dscp(name: str) -> int:
    """The DSCP value of a name: dscp("EF") gives 46. Any case."""
    try:
        return _LOOKUP[name.strip().upper()]
    except KeyError:
        raise ValueError(f"'{name}' is not a DSCP name. Names: EF, AF11 to AF43, CS0 to CS7, "
                         "default (or BE) and VA (or VOICE-ADMIT).") from None


def dscp_name(value: int) -> str:
    """The name of a DSCP value: dscp_name(46) gives "EF". A value with no name gives its number."""
    if not 0 <= value <= 63:
        raise ValueError(f"{value} is not a DSCP value. A DSCP value is from 0 to 63.")
    return _BACK.get(value, str(value))
