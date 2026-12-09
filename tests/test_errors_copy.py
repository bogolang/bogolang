"""Every error Bogolang defines survives pickle and copy (DESIGN.md 90.49 item 1). Nothing connects."""
from __future__ import annotations

import copy
import importlib
import inspect
import pickle
import pkgutil
from collections.abc import Callable
from pathlib import Path

import pytest

import bogolang
from bogolang.change import Change, ChangeError
from bogolang.device import HostKeyError
from bogolang.diag import BogoError, Diag
from bogolang.net import IP
from bogolang.snapshot import VrfError

D = Diag(Path("x.bogo"), 3, 1, 4, "error", "a mistake", "a hint")

# a class whose own __init__ takes other arguments than Python's plain ones needs a sample here.
# A new class of that kind that is not in this table fails the guard test below: add it, and make it copy.
SAMPLES: dict[str, Callable[[], BaseException]] = {
    "bogolang.change.ChangeError": lambda: ChangeError("It failed.", "R1", True),
    "bogolang.device.HostKeyError": lambda: HostKeyError("Refused.", "R2", IP("192.0.2.1"), "unknown"),
    "bogolang.diag.BogoError": lambda: BogoError([D, D]),
    "bogolang.snapshot.VrfError": lambda: VrfError("No vrf.", "R3", "BLUE"),
}


def _errors() -> dict[str, type[BaseException]]:
    """Every class of the package that derives from BaseException, public and private, found by walking it."""
    found: dict[str, type[BaseException]] = {}
    mods = [importlib.import_module("bogolang." + m.name) for m in pkgutil.iter_modules(bogolang.__path__)
            if m.name != "__main__"]
    for mod in [bogolang, *mods]:  # a class nested in a class or a function is not walked
        for v in vars(mod).values():
            if inspect.isclass(v) and issubclass(v, BaseException) and v.__module__.startswith("bogolang"):
                found[f"{v.__module__}.{v.__qualname__}"] = v
    return found


ERRORS = _errors()


def _own_init(cls: type) -> bool:
    return any("__init__" in c.__dict__ for c in cls.__mro__ if c.__module__.startswith("bogolang"))


def _same(a: BaseException, b: BaseException) -> None:
    assert type(b) is type(a)
    assert b.args == a.args and str(b) == str(a) and repr(b) == repr(a)
    assert vars(b) == vars(a)


def _ways() -> list[tuple[str, Callable[[BaseException], BaseException]]]:
    return [("pickle", lambda e: pickle.loads(pickle.dumps(e))), ("copy", copy.copy), ("deepcopy", copy.deepcopy)]


def test_the_walk_finds_the_errors() -> None:
    assert set(SAMPLES) <= set(ERRORS) and "bogolang.acl.AclError" in ERRORS and len(ERRORS) >= 21


@pytest.mark.parametrize("name", sorted(ERRORS))
def test_every_error_survives_pickle_and_copy(name: str) -> None:
    cls = ERRORS[name]
    if name in SAMPLES:
        e = SAMPLES[name]()
    else:
        assert not _own_init(cls), f"{name} has its own __init__: give it a sample in SAMPLES"
        e = cls("Some words.")
    e.added = "an attribute a program added"  # type: ignore[attr-defined]
    for _, way in _ways():
        _same(e, way(e))


class MyChange(ChangeError):
    def __init__(self, text: str) -> None:
        super().__init__(text, "R9", False)
        self.extra = 7


class MyKey(HostKeyError):
    def __init__(self, text: str) -> None:
        super().__init__(text, "R9", IP("192.0.2.9"), "unknown")
        self.extra = 7


class MyBogo(BogoError):
    def __init__(self, text: str) -> None:
        super().__init__([Diag(Path("x.bogo"), 1, 1, 1, "error", text)])
        self.extra = 7


class MyVrf(VrfError):
    def __init__(self, text: str) -> None:
        super().__init__(text, "R9", "BLUE")
        self.extra = 7


@pytest.mark.parametrize("cls", [MyChange, MyKey, MyBogo, MyVrf])
def test_a_programs_own_subclass_with_another_signature_survives(cls: type[BaseException]) -> None:
    e = cls("own words")
    for _, way in _ways():
        _same(e, way(e))


def test_a_host_key_error_keeps_its_message() -> None:
    # an OSError sets its args in __init__, which the copy does not call
    e = HostKeyError("Refused.", "R2", IP("192.0.2.1"), "unknown")
    for _, way in _ways():
        back = way(e)
        assert str(back) == "Refused." and back.args == ("Refused.",) and back.errno is None  # type: ignore[attr-defined]


AWAY = ("This ChangeError came from another process. Its result stayed in that process; its words, device and "
        "rolled_back came with it.")


def test_a_change_error_with_its_result() -> None:
    r = Change()
    e = ChangeError("It failed.", "R1", True, change=r)
    assert copy.copy(e).change is r and copy.deepcopy(e).change is r
    back = pickle.loads(pickle.dumps(e))
    assert type(back) is ChangeError and (str(back), back.device, back.rolled_back) == ("It failed.", "R1", True)
    assert back.args == e.args and repr(back) == repr(e)
    with pytest.raises(AttributeError) as x:
        back.change
    assert str(x.value) == AWAY
    assert e.change is r  # the error that was sent keeps its result


def test_a_change_error_with_no_result_still_says_so_after_pickle() -> None:
    back = pickle.loads(pickle.dumps(ChangeError("It failed.", "R1", True)))
    with pytest.raises(AttributeError, match="^This ChangeError was not raised by a change block"):
        back.change


def test_a_subclass_own_change_text_survives_pickle() -> None:
    e = MyChange("own")
    e.change = "a text of its own"  # type: ignore[assignment]
    assert pickle.loads(pickle.dumps(e)).change == "a text of its own"


# str, repr and args of the four, as they were at 186a778 before 90.49 (captured there)
HEAD = {
    "ChangeError": (lambda: ChangeError("It failed.", "R1", True), "It failed.", "ChangeError('It failed.')",
                    ("It failed.",)),
    "ChangeError+change": (lambda: ChangeError("It failed.", "R1", True, change=Change()), "It failed.",
                           "ChangeError('It failed.')", ("It failed.",)),
    "HostKeyError": (lambda: HostKeyError("Refused.", "R2", IP("192.0.2.1"), "unknown"), "Refused.",
                     "HostKeyError('Refused.')", ("Refused.",)),
    "BogoError": (lambda: BogoError([D, D]), "a mistake; a mistake", "BogoError('a mistake; a mistake')",
                  ("a mistake; a mistake",)),
    "VrfError": (lambda: VrfError("No vrf.", "R3", "BLUE"), "No vrf.", "VrfError('No vrf.')", ("No vrf.",)),
}


@pytest.mark.parametrize("key", sorted(HEAD))
def test_words_are_as_before(key: str) -> None:
    make, s, r, a = HEAD[key]
    e = make()
    assert (str(e), repr(e), e.args) == (s, r, a)


# The review of 90.49 (finding 1): a program's own subclass copies as it did at 186a778.
class SlotChange(ChangeError):
    __slots__ = ("s",)

    def __init__(self, text: str) -> None:
        super().__init__(text, "R9", False)
        self.s = 5


class SlotVrf(VrfError):
    __slots__ = ("s",)

    def __init__(self, sentence: str, device: str, vrf: str) -> None:
        super().__init__(sentence, device, vrf)
        self.s = 5


@pytest.mark.parametrize("make", [lambda: SlotChange("own words"), lambda: SlotVrf("own words", "R9", "BLUE")])
def test_a_subclass_with_slots_keeps_them(make: Callable[[], BaseException]) -> None:
    for _, way in _ways():
        assert way(make()).s == 5  # type: ignore[attr-defined]


class OwnState(ChangeError):
    def __init__(self, text: str) -> None:
        super().__init__(text, "R9", False)

    def __setstate__(self, state: dict[str, object]) -> None:
        self.__dict__.update(state)
        self.restored = True


def test_a_subclass_own_setstate_is_called() -> None:
    for _, way in _ways():
        assert getattr(way(OwnState("own words")), "restored", False) is True


class ErrnoKey(HostKeyError):
    def __init__(self, *a: object) -> None:
        OSError.__init__(self, *a)
        self.device, self.address, self.case = "R9", None, "unknown"  # type: ignore[assignment]


def test_a_host_key_subclass_with_errno_keeps_it() -> None:
    import errno
    e = ErrnoKey(errno.ECONNREFUSED, "refused")
    for _, way in _ways():
        back = way(e)
        assert (str(back), back.errno, back.strerror) == (f"[Errno {errno.ECONNREFUSED}] refused",  # type: ignore[attr-defined]
                                                          errno.ECONNREFUSED, "refused")


class Job:
    def __init__(self) -> None:
        self.errors: list[BaseException] = []


@pytest.mark.parametrize("make", [lambda: BogoError([]), lambda: ChangeError("It failed.", "R1", True),
                                  lambda: MyChange("own")])
def test_a_cycle_holds_under_deepcopy(make: Callable[[], BaseException]) -> None:
    e = make()
    j = Job()
    j.errors.append(e)
    e.job = j  # type: ignore[attr-defined]
    back = copy.deepcopy(e)
    assert back.job.errors[0] is back and back.job is not j  # type: ignore[attr-defined]


# finding 2: a program's own `_away` is not Bogolang's mark
class OwnAway(ChangeError):
    def __init__(self, text: str, change: Change | None = None) -> None:
        super().__init__(text, "R9", False, change=change)
        self._away = "my own value"


def test_a_subclass_own_away_is_its_own() -> None:
    back = pickle.loads(pickle.dumps(OwnAway("own", Change())))
    assert back._away == "my own value"
    with pytest.raises(AttributeError) as x:
        back.change
    assert str(x.value) == AWAY
    with pytest.raises(AttributeError, match="^This ChangeError was not raised by a change block"):
        OwnAway("own").change
