"""Proof of DESIGN.md 87.2, guard 2: the run through the build function gives the same lines of
text as the call of before, in the same order. The corpus: every conformance case, the examples
and the blocks of code of the pages, each made as its own test makes it.

Each program is checked twice in one process: first by the call of before (the fallback, forced),
then by the new run, with the same cache. The checks run in a few processes, a batch at a time, so
no process holds many of them (BOGO_PROOF_WORKERS, 2 by default). Each worker has a Bogolang home
of its own, so they never wait for the lock of one cache. A difference is a failure: no case is
adapted to pass.

Run as a script, this file is the worker: python test_typemap_proof.py JOBS.json OUT.json
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
WORKERS = int(os.environ.get("BOGO_PROOF_WORKERS", "2"))
BATCH = 25  # programs per process: each check adds memory to a process
# The programs that get no map, each with its reason. Their lines come from the fallback.
NO_MAP = {
    "conformance/06_types/t32_relative_import.bogo":
        "the type checker stops at a blocking error (a relative import outside a package): its build "
        "function raises, so the check falls back to the call of before (DESIGN.md 87.2, guard 3)",
}


def corpus() -> dict[str, tuple[str, object]]:
    """Every program of the proof, by its name: (kind, what makes it)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_conformance import CASES, CONF
    from test_docs import blocks

    found: dict[str, tuple[str, object]] = {}
    for case in CASES:
        found["conformance/" + case.relative_to(CONF).as_posix()] = ("case", case)
    for folder in sorted(p for p in (REPO / "examples").iterdir() if p.is_dir()):
        found["examples/" + folder.name] = ("example", folder)
    for where, code in blocks(False):
        found["docs/" + where] = ("page", code)
    return found


def prepare(kind: str, what: object, work: Path) -> Path:
    """The program in a folder of its own, as its test makes it. Gives the file to check."""
    from conftest import in_main
    from test_conformance import CONF, header

    work.mkdir(parents=True)
    if kind == "case":
        assert isinstance(what, Path)
        shutil.copyfile(what, work / what.name)
        for extra in header(what).get("with", []):
            shutil.copytree(CONF / "_with" / extra, work, dirs_exist_ok=True)
        return work / what.name
    if kind == "example":
        assert isinstance(what, Path)
        shutil.copytree(what, work, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".bogo", "out", "__pycache__"))
        return work / f"{what.name}.bogo"
    assert isinstance(what, str)
    text = what if what.lstrip().startswith(("edition", '"""')) else in_main(what.rstrip("\n"), name="Page")
    (work / "page.bogo").write_text(text, encoding="utf-8", newline="\n")
    return work / "page.bogo"


def _work(jobs: list[tuple[str, str]], out: Path) -> None:
    """The worker: each file checked by the call of before, then by the new run."""
    from bogolang import checker, cli, typemap

    said: list[tuple[str, bool]] = []
    inner, build_function = checker._run_mypy, typemap.run

    def spy(*args: object) -> tuple[str, object]:
        text, maps = inner(*args)  # type: ignore[arg-type]
        said.append((text, maps is not None))
        return text, maps

    def forced(*args: object) -> None:
        raise RuntimeError("the call of before, forced by the proof")

    checker._run_mypy = spy  # type: ignore[assignment]
    results: dict[str, object] = {}
    for name, file in jobs:
        runs = []
        for run in (forced, build_function):
            said.clear()
            typemap.run = run  # type: ignore[assignment]
            cli._build(Path(file), show=False)
            runs.append(list(said))
        results[name] = runs
    out.write_text(json.dumps(results), encoding="utf-8")


def _batch(jobs: list[tuple[str, str]], home: Path, out: Path) -> dict[str, object]:
    env = {**os.environ, "PYTHONPATH": str(REPO), "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1",
           "BOGOLANG_HOME": str(home)}
    spec = out.with_suffix(".jobs.json")
    spec.write_text(json.dumps(jobs), encoding="utf-8")
    p = subprocess.Popen([sys.executable, __file__, str(spec), str(out)], env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    try:
        shown, _ = p.communicate(timeout=1200)
    except subprocess.TimeoutExpired:
        if sys.platform == "win32":  # the whole tree, not the first process only
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
        else:
            p.kill()
        p.communicate()
        raise
    if not out.is_file():
        raise RuntimeError(f"a worker of the proof failed:\n{shown}")
    found: dict[str, object] = json.loads(out.read_text(encoding="utf-8"))
    return found


@pytest.fixture(scope="session")
def results(request: pytest.FixtureRequest) -> dict[str, object]:
    chosen = [i.callspec.params["name"] for i in request.session.items
              if getattr(i, "callspec", None) is not None and "name" in i.callspec.params]
    every = corpus()
    with tempfile.TemporaryDirectory(prefix="bogo-proof-", ignore_cleanup_errors=True) as tmp:
        top = Path(tmp)
        jobs = [(name, str(prepare(*every[name], top / "p" / str(i)))) for i, name in enumerate(chosen)]
        lanes = [jobs[i::WORKERS] for i in range(WORKERS)]

        def lane(n: int) -> dict[str, object]:
            got: dict[str, object] = {}
            for k in range(0, len(lanes[n]), BATCH):
                got.update(_batch(lanes[n][k:k + BATCH], top / f"home{n}", top / f"out{n}-{k}.json"))
            return got

        found: dict[str, object] = {}
        with ThreadPoolExecutor(WORKERS) as pool:
            for got in pool.map(lane, range(WORKERS)):
                found.update(got)
        return found


@pytest.mark.parametrize("name", sorted(corpus()))
def test_the_same_lines(name: str, results: dict[str, object]) -> None:
    old, new = results[name]  # type: ignore[misc]
    assert len(old) == len(new), "the two checks did not run the type checker the same number of times"
    if not old:
        pytest.skip("a rule of Bogolang stopped the check before the type checker: nothing to compare")
    for (before, had_map), (now, has_map) in zip(old, new):
        assert now.splitlines() == before.splitlines()
        assert not had_map
        assert has_map or name in NO_MAP, "the new run gave no map"
        assert not (has_map and name in NO_MAP), "this program has a map now: take it out of NO_MAP"


if __name__ == "__main__":
    _work([tuple(j) for j in json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))], Path(sys.argv[2]))
