"""Secret: a text that must not leak (DESIGN.md 4.5). .reveal() is the only way out."""
from __future__ import annotations

__all__ = ["Secret"]


class Secret:
    """A text that must not leak, such as a password. print(), str() and f-strings show <secret>.
    It cannot be pickled or copied. .reveal() is the only way to the text."""

    __slots__ = ("_text",)

    def __init__(self, text: str) -> None:
        self._text = text

    def reveal(self) -> str:
        """The text itself. Give it only to what needs it; never print it or write it to a file."""
        return self._text

    def __str__(self) -> str:
        return "<secret>"

    def __repr__(self) -> str:
        return "<secret>"

    def __format__(self, spec: str) -> str:
        return "<secret>"

    def __reduce__(self) -> str:
        raise TypeError("a Secret cannot be pickled or copied, so it cannot be written out by accident")
