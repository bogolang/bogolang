"""What a running Bogolang program needs from Bogolang itself."""
from __future__ import annotations

import types
import typing


class BogoTypeError(TypeError):
    """A value from code with no types is not of the type the program gave it."""


def _name(t: object) -> str:
    return getattr(t, "__name__", None) or str(t)


def _fits(value: object, expected: object) -> bool:
    if expected is None:
        return value is None
    origin = typing.get_origin(expected)
    if origin is typing.Union or isinstance(expected, types.UnionType):
        return any(_fits(value, arg) for arg in typing.get_args(expected))
    cls = origin or expected
    if not isinstance(cls, type):
        return True  # a type this check does not know how to test: let it through
    if cls is float and isinstance(value, int) and not isinstance(value, bool):
        return True  # the checker accepts an int where a float is asked, so does this
    # ponytail: only the outside of a container is tested (DESIGN.md 4.2); test items if a real case needs it
    try:
        return isinstance(value, cls)
    except TypeError:
        return True  # a protocol or a typed dict: cannot be tested this way


def _bare(value: object) -> object:
    return value._o if isinstance(value, Untyped) else value


class Untyped:
    """An object from a package with no types (DESIGN.md 15.3). It may be called and read
    from, and every result is Untyped again until a line gives it a type. The checker knows
    nothing about what is inside: a wrong name is found when the program runs."""
    __slots__ = ("_o",)
    _o: typing.Any

    def __init__(self, o: object) -> None:
        object.__setattr__(self, "_o", o)

    def __getattr__(self, name: str) -> Untyped:
        return Untyped(getattr(self._o, name))

    def __setattr__(self, name: str, value: object) -> None:
        setattr(self._o, name, _bare(value))

    def __call__(self, *args: object, **kw: object) -> Untyped:
        return Untyped(self._o(*map(_bare, args), **{k: _bare(v) for k, v in kw.items()}))

    def __getitem__(self, key: object) -> Untyped:
        return Untyped(self._o[_bare(key)])

    def __iter__(self) -> typing.Iterator[Untyped]:
        return (Untyped(x) for x in self._o)

    def __enter__(self) -> Untyped:
        return Untyped(self._o.__enter__())

    def __exit__(self, *exc: object) -> bool:
        return bool(self._o.__exit__(*exc))

    # the three below keep `if x:`, `==` and printing honest about the real value
    def __bool__(self) -> bool:
        return bool(self._o)

    def __eq__(self, other: object) -> bool:
        return bool(self._o == _bare(other))

    def __hash__(self) -> int:
        return hash(self._o)

    def __str__(self) -> str:
        return str(self._o)

    def __repr__(self) -> str:
        return f"Untyped({self._o!r})"


def enter(value: typing.Any, expected: typing.Any) -> typing.Any:
    """Test a value on the line where it enters Bogolang code (DESIGN.md 4.2)."""
    if expected is Untyped:
        return value if isinstance(value, Untyped) else Untyped(value)
    value = _bare(value)  # a result of an Untyped object gets its type here, and is tested like any other
    if not _fits(value, expected):
        raise BogoTypeError(f"expected {_name(expected)}, got {type(value).__name__}")
    return value
