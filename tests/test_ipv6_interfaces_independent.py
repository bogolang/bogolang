"""Independent tests of step 1d-b of 0.4.0: the list of IPv6 interfaces, read in a snapshot only (DESIGN.md 91.10
section 4.2, with V17 to V22, D44, D54 to D56, U14 to U17 of section 8, cases X131 to X137 and X184 of section 11,
planted faults PF60 to PF63, PF94, PF95, PF111 of section 12), with the amendment V19a (D77: [up/down] is read).

Written from the contract only, by a worker who never read the code of step 1d-b. The builder may not edit this
file: a disagreement goes to the orchestrator with both readings. The readings taken where the contract can be
read two ways are listed in the notes of the test writer, kept outside the repository, and marked READING here.

The reader is private and its only user is snapshot() (4.2 head), so every case is read through snapshot(d) of an
iosxe device under --replay: the lab answers of R1 (tests/ipv6_lab/R1 with tests/routes6_golden/lab/R1, 91.10
section 14) with the IPv4 and IPv6 interface lists of the case (tests/pair2_golden/p2_answers.py). A list read
gives the column ipv6_address; a list not read gives its reason in s.ipv6_unread, families (4,) and M35.

Two kinds of test:
- STAYS (names start with test_stays_): the IPv4 list as 0.3.0 read it (4.2 "The IPv4 list is read and refused as
  in 1a, unchanged"), against tests/pair2_golden/today.json, captured at 9371b88. They pass today.
- NEW: moved at the merge, 2026-12-14 (ruling B4, reversible by the owner), unchanged, to
  tests/test_snapshot_ipv6_independent.py: they read the list through snapshot(), which step 1f-a builds, and
  the commit of 1d-b must pass alone. The planted faults below are caught there, but PF60 also here.

Planted faults and the tests that catch them:
- PF60 (ipv6_address present and empty when not read): test_stays_not_read_has_no_column, test_X134_*, test_X135_*.
- PF61 (the merge by text where Intf reads both): test_X133_*.
- PF62 (an interface in one list only read as a row): test_X134_*.
- PF63 (unassigned kept as an address): test_X131_*, test_X132_*.
- PF94 (an address line taken without its interface): test_X135_u14[address first], [unassigned first].
- PF95 (a global address before the link-local one read): test_X135_u14[global first].
- PF111 (V19 reading a state pair not seen in a saved answer, [down/down] among them): test_X135_u14[down/down]
  and the other refused pairs; with V19a, [up/down] is read: test_V19a_*. (2026-12-15, V19b, ruled by the
  orchestrator, reversible by the owner: [down/down] is read too; test_X135_u14[u14 down/down] now checks it is
  read.)

Nothing is contacted: saved answers under BOGO_REPLAY, and the live transport replaced by a function that fails.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS / "pair2_golden"))

import p2_answers as A  # noqa: E402
import p2_help as H  # noqa: E402
from bogolang.snapshot import snapshot  # noqa: E402

@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    r = tmp_path / "answers"
    H.setup(r, monkeypatch)
    return r


def take(root: Path, name: str, monkeypatch: pytest.MonkeyPatch,
         change: dict[str, str | None] | None = None) -> tuple[object, Path]:
    folder = H.place(root, name, monkeypatch, change)
    s = snapshot(H.dev(name), vrfs=list(A.SETS[name]["vrfs"]))
    return s, folder


# ==================================================================================================
# STAYS: the IPv4 list as 0.3.0 read it (4.2 "The IPv4 list is read and refused as in 1a, unchanged")
# ==================================================================================================

@pytest.mark.parametrize("case", sorted(A.READER))
def test_stays_the_ipv4_list(root: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    # every reader case: the IPv4 rows, their order and values, as at 9371b88; a refused IPv4 list fails as in 0.3.0
    name = f"reader {case}"
    folder = H.place(root, name, monkeypatch)
    g = H.gold(name, root)
    if "raises" in g:
        with pytest.raises(Exception) as e:
            snapshot(H.dev(name))
        assert [type(e.value).__name__, str(e.value)] == g["raises"]
        assert H.record() == g["record"]  # G10: nothing IPv6 sent after a failed IPv4 part
        return
    s = snapshot(H.dev(name))
    assert H.without(H.rows(s.interfaces), "ipv6_address") == g["result"]["interfaces"]
    assert H.record()[:len(g["record"])] == g["record"]
    assert folder.exists()


def test_stays_not_read_has_no_column(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 4.2 "IPv6 not read" (D35) [PF60]: row.ipv6_address raises today's Row error, never "" that would read as "no
    # address" (F-B15: Row["x"] of a missing column is KeyError "this table has no column 'x'. Columns: ...")
    s, _ = take(root, "reader u6 refused", monkeypatch)
    r = s.interfaces[0]  # type: ignore[attr-defined]
    cols = ", ".join(r.columns)
    with pytest.raises(KeyError) as e:
        r["ipv6_address"]
    assert e.value.args[0] == f"this table has no column 'ipv6_address'. Columns: {cols}."
    with pytest.raises(AttributeError) as e2:
        r.ipv6_address
    assert str(e2.value) == f"this table has no column 'ipv6_address'. Columns: {cols}."
