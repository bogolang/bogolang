"""`bogo pack` proven on a project (DESIGN.md 89.12): the project tests/pack_proof is packed once
and the packed file is run where no Python and no Bogolang can be reached.

The project adds two packages with `bogo add --from FOLDER`: tabulate (plain Python) and
markupsafe (with the compiled module markupsafe._speedups). The repository does not carry their
files and the test downloads nothing. Set BOGOLANG_PACK_WHEELS to a folder that holds the
package files of this system (`bogo.lock` names the versions). Without it the test is skipped.

One pack for the whole file: a pack takes minutes and much memory. Every run of the packed file
carries --dry. The run on saved answers carries --replay. The live run opens no session: it only
listens on 127.0.0.1, and the test sends it one syslog packet from 127.0.0.1."""

from __future__ import annotations

import importlib.util
import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parent / "pack_proof"
WHEELS = os.environ.get("BOGOLANG_PACK_WHEELS", "")
TITLE = "Uptime of the proof devices"
NOTES = "Links &lt;b&gt;&#34;A&#34; &amp; &#39;B&#39;&lt;/b&gt; are checked"  # as markupsafe escapes it
DEVICES = {"192.0.2.1", "192.0.2.2"}  # the senders the program names; 127.0.0.1 is the live one

pytestmark = [
    pytest.mark.skipif(not WHEELS or not Path(WHEELS).is_dir(),
                       reason="set BOGOLANG_PACK_WHEELS to a folder with the package files of tabulate and markupsafe"),
    pytest.mark.skipif(importlib.util.find_spec("PyInstaller") is None, reason="PyInstaller is not installed here"),
]


def bogo(args: list[str], cwd: Path) -> None:
    r = subprocess.run([sys.executable, "-m", "bogolang", *args], cwd=cwd, capture_output=True, text=True,
                       errors="replace", timeout=1800)
    assert r.returncode == 0, f"bogo {' '.join(args)}:\n{r.stdout}\n{r.stderr}"


def hidden(empty: Path) -> dict[str, str]:
    """No PYTHON* or BOGO* variable, and a PATH that holds one empty folder: no Python, no Bogolang."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "BOGO", "PACK_PROOF"))}
    env["PATH"] = str(empty)
    for name in ("python", "python3", "py", "bogo"):
        assert shutil.which(name, path=env["PATH"]) is None
    return env


@pytest.fixture(scope="module")
def packed(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, str]]:
    """The project copied, its environment made from bogo.lock and the package files, packed once.
    Then the file and the saved answers go to another folder, and the copy of the project is deleted."""
    base = tmp_path_factory.mktemp("proof")
    src = base / "project"
    shutil.copytree(PROJECT, src, ignore=shutil.ignore_patterns(".bogo", "dist", "build", "__pycache__"))
    bogo(["sync", "--from", WHEELS], src)
    bogo(["pack", "pack_proof.bogo"], src)
    made = src / "dist" / ("pack_proof.exe" if os.name == "nt" else "pack_proof")
    assert made.is_file()

    away = base / "another place"
    away.mkdir()
    there = away / made.name
    shutil.copyfile(made, there)
    there.chmod(0o755)
    shutil.copytree(src / "saved", away / "saved")
    # the program needs nothing of its project now. On Windows a scanner may still hold a folder
    # for a moment: what cannot be removed at once stays, and the packed file does not use it
    shutil.rmtree(src, ignore_errors=True)
    (base / "empty").mkdir()
    return there, hidden(base / "empty")


def test_the_packed_project_runs_on_saved_answers(packed: tuple[Path, dict[str, str]]) -> None:
    there, env = packed
    r = subprocess.run([str(there), "--replay", "saved", "--dry", "out"], cwd=there.parent, env=env,
                       capture_output=True, text=True, errors="replace", timeout=600)
    assert r.returncode == 0, r.stderr
    expected = (PROJECT / "expected.txt").read_text(encoding="utf-8").splitlines()
    assert r.stdout.splitlines() == expected, r.stderr

    assert "markupsafe escapes with: markupsafe._speedups" in r.stdout  # the compiled module is in use
    page = (there.parent / "out" / "report.html").read_text(encoding="utf-8")
    assert f"<h1>{TITLE}</h1>" in page and f'<p class="notes">{NOTES}</p>' in page
    assert 'src="data:image/png;base64,' in page
    assert (there.parent / "out" / "uptime.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    saved = [json.loads(x) for x in (PROJECT / "saved" / "listen" / "syslog.txt").read_text(encoding="utf-8").splitlines()]
    mine = sum(1 for x in saved if x["from"] in DEVICES)
    assert f"Syslog listener: {len(saved)} received, {mine} handled, {len(saved) - mine} from other senders" in r.stdout


def test_the_packed_listener_gets_one_live_packet(packed: tuple[Path, dict[str, str]]) -> None:
    there, env = packed
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    assert port > 1024
    p = subprocess.Popen([str(there), "--dry", "live"], cwd=there.parent, env=dict(env, PACK_PROOF_PORT=str(port)),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace")
    try:
        lines: queue.Queue[str] = queue.Queue()
        assert p.stdout is not None
        out = p.stdout
        reader = threading.Thread(target=lambda: [lines.put(x) for x in out], daemon=True)
        reader.start()
        first = lines.get(timeout=120)  # a packed file unpacks itself first: some seconds
        assert first.strip() == "Waiting for one syslog packet on 127.0.0.1"
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.sendto(b"<187>Jan 15 08:00:00 r9 %LINK-3-UPDOWN: Interface Gi0/1, changed state to down",
                     ("127.0.0.1", port))
        assert p.wait(timeout=120) == 0  # it ends by itself after the one packet
        reader.join(timeout=30)
        rest = []
        while not lines.empty():
            rest.append(lines.get().rstrip("\n"))
        # the sender 127.0.0.1 is no Device of the program: the device name is the one the packet carries
        assert rest == ["Live event: r9 LINK-3-UPDOWN: Interface Gi0/1, changed state to down",
                        "Live listener: 1 received, 1 handled"]
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
