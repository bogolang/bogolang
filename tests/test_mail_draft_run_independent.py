"""Independent tests of `mail_draft` (step 7b of 0.4.0, DESIGN.md 91.24), second file, written from the contract before the
code existed: what the function does not do, the ways to run it, and the released `mail` against its golden.

The golden is in tests/mail_golden, captured from the unchanged `mail` and never made again. A test is named after its cases.
No socket is opened, no mail is sent.
"""
from __future__ import annotations

import errno
import importlib.util
import inspect
import json
import mimetypes
import os
import re
import smtplib
import subprocess
import sys
import textwrap
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Iterator

import pytest

import bogolang
from bogolang import device, mail as mail_mod, prelude
from conftest import in_main, make_build, show
from test_mail_draft_independent import (  # noqa: F401  (the fixtures are used by their names)
    CONTENT, EXAMPLE_1, MM11, MM13, OCTET, OFFICE, OLD, TO, TYPE, WINDOWS, alone, attached, draft, fails, look_at_encoded_words,
    raw_parts, raw_types, read, set_type, text_of, the_function, the_type)

ROOT = Path(bogolang.__file__).resolve().parents[1]
GOLDEN = Path(__file__).resolve().parent / "mail_golden"
_spec = importlib.util.spec_from_file_location("mail_golden_capture", GOLDEN / "capture.py")
assert _spec is not None and _spec.loader is not None
golden = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(golden)
TODAY: dict[str, Any] = json.loads((GOLDEN / "today.json").read_bytes())


def clean_env(**more: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("BOGO_")}
    env.update(PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", **more)
    return env


def child(body: str, cwd: Path | None = None, **more: str) -> Any:
    """Run a small Python program that has mail_draft; what it puts in `result` comes back."""
    here = cwd or Path.cwd()
    program = here / "child_program.py"
    program.write_text("import json, os, socket, sys\nfrom bogolang.prelude import mail_draft\nresult = None\n"
                       + textwrap.dedent(body) + "\nprint(json.dumps(result))\n", encoding="utf-8")
    try:
        r = subprocess.run([sys.executable, program.name], cwd=here, env=clean_env(**more), capture_output=True, text=True,
                           encoding="utf-8", timeout=120)
    finally:
        program.unlink()
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


# ---------------------------------------------------------------- the name and its signature


def test_the_built_in_name() -> None:
    """7-2 and section 8. The text is the one of section 10."""
    function = the_function()
    assert "mail_draft" in mail_mod.__all__ and "mail_draft" in prelude.__all__
    assert str(inspect.signature(function)).replace("'", "") == (
        "(to: str, subject: str, body: str, path: str, attach: list[str] | None = None) -> None")
    assert " ".join((function.__doc__ or "").split()) == (
        "Write a mail to a .eml file and send nothing. Open the file in a mail program, read it, then send it. "
        "A file already at path is replaced.")


# ---------------------------------------------------------------- what it does not do


def test_MX18_nothing_about_the_pc_or_the_user(tmp_path: Path) -> None:
    folder = tmp_path / "quixotfolder"
    folder.mkdir()
    (folder / "x.bin").write_bytes(b"\x00" * 40)
    words = {k: "zanzibarmachine" for k in ("COMPUTERNAME", "HOSTNAME")}
    words |= {k: "wolframperson" for k in ("USERNAME", "USER", "LOGNAME", "LNAME")}
    child("""
        socket.gethostname = socket.getfqdn = lambda *a: "zanzibarmachine"
        mail_draft("noc@example.com", "Débit", "Text\\n", "a.eml")
        mail_draft("noc@example.com", "Débit", "Text\\n", os.path.abspath("b.eml"), attach=[os.path.abspath("x.bin")])
    """, folder, **words)
    for name in ("a.eml", "b.eml"):
        data = (folder / name).read_bytes().lower()
        assert not [w for w in (b"zanzibar", b"wolfram", b"quixot", b"bogo") if w in data]


def test_MX37_no_connection_and_no_program() -> None:
    Path("x.bin").write_bytes(b"x")
    events = child("""
        seen = []
        sys.addaudithook(lambda event, args: seen.append(event))
        mail_draft("noc@example.com, a@example.net", "Débit", "Text", "a.eml", attach=["x.bin"])
        result = list(seen)
    """)
    assert "open" in events  # the hook does hear
    bad = ("socket.", "smtplib.", "subprocess.", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.startfile", "os.fork")
    assert [e for e in events if e.startswith(bad)] == []


def test_MX38_no_keyring(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "keyring", None)
    assert draft(TO, "D\u00e9bit", "D\u00e9bit") == EXAMPLE_1

    class Store(types.ModuleType):
        def __getattr__(self, name: str) -> Any:
            if name.startswith("__"):
                raise AttributeError(name)
            return lambda *a, **k: pytest.fail(f"keyring.{name} was called")

    monkeypatch.setitem(sys.modules, "keyring", Store("keyring"))
    assert draft(TO, "D\u00e9bit", "D\u00e9bit", "b.eml") == EXAMPLE_1


def test_MX39_no_stored_setting_is_in_the_file() -> None:
    Path("x.bin").write_bytes(b"x")
    with golden.surroundings():
        data = draft("someone@example.net", "S", "B", attach=["x.bin"])
    for field in ("password", "user", "server", "sender"):
        assert golden.SETTINGS[field].encode() not in data


def test_MX40_nothing_is_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[str] = []
    monkeypatch.setattr(mail_mod, "_send", lambda *a, **k: called.append("_send"))
    monkeypatch.setattr(smtplib, "SMTP", lambda *a, **k: called.append("SMTP"))
    monkeypatch.setattr(smtplib, "SMTP_SSL", lambda *a, **k: called.append("SMTP_SSL"))
    with golden.surroundings() as handed:
        draft()
    draft(path="b.eml")
    assert called == [] and handed == []


def test_MX41_no_row_in_the_record() -> None:
    """After each refusal: fails(), in the first file, looks at the record too."""
    draft()
    fails(OSError, MM11("none/a.eml", os.strerror(errno.ENOENT)), TO, "S", "B", "none/a.eml")
    assert device.record() == []


@pytest.mark.parametrize("env", [{}, {"BOGO_DRY": "1"}, {"BOGO_REPLAY": "."}, {"BOGO_DRY": "1", "BOGO_REPLAY": "."}, {"BOGO_TEST": "1"}],
                         ids=["live", "dry", "replay", "both", "test"])
def test_MX42_MX43_nothing_printed_and_nothing_given_back(env: dict[str, str], monkeypatch: pytest.MonkeyPatch,
                                                          capfd: pytest.CaptureFixture[str]) -> None:
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert the_function()(TO, "D\u00e9bit", "D\u00e9bit", "a.eml") is None
    assert capfd.readouterr() == ("", "")
    assert Path("a.eml").read_bytes() == EXAMPLE_1


def test_MX44_a_longer_file_is_replaced_whole() -> None:
    Path("a.eml").write_bytes(OLD * 100)
    assert draft(TO, "D\u00e9bit", "D\u00e9bit") == EXAMPLE_1


@pytest.mark.parametrize("old", [True, False])
def test_MX45_an_attachment_that_cannot_be_read(old: bool) -> None:
    Path("x.bin").write_bytes(b"x")
    if old:
        Path("a.eml").write_bytes(OLD)
    kind, text = child("""
        def hook(event, args):
            if event == "open" and str(args[0]).endswith("x.bin"):
                raise PermissionError("made-up refusal")
        sys.addaudithook(hook)
        try:
            mail_draft("noc@example.com", "S", "B", "a.eml", attach=["x.bin"])
        except Exception as e:
            result = [type(e).__name__, str(e)]
    """)
    assert (kind, text) == ("PermissionError", "made-up refusal")
    assert Path("a.eml").read_bytes() == OLD if old else not Path("a.eml").exists()


def test_MX46_one_new_file_and_no_other() -> None:
    Path("x.bin").write_bytes(b"x")
    draft(attach=["x.bin"])
    draft(attach=["x.bin"])
    assert sorted(p.name for p in Path.cwd().iterdir()) == ["a.eml", "x.bin"]


def test_MX70_the_order_of_the_openings() -> None:
    Path("one.bin").write_bytes(b"x")
    Path("two.bin").write_bytes(b"x")
    events = child("""
        mail_draft("noc@example.com", "Débit", "Débit", "first.eml", attach=["one.bin"])
        seen = []
        def hook(event, args):
            if event == "open":
                mode, flags = args[1], args[2]
                writes = any(c in mode for c in "wax+") if mode else bool((flags or 0) & (os.O_WRONLY | os.O_RDWR))
                seen.append([event, str(args[0]), writes])
            elif event.startswith(("os.", "shutil.", "tempfile.")):
                seen.append([event, "", True])
        sys.addaudithook(hook)
        mail_draft("noc@example.com", "Débit", "Débit", "./a.eml", attach=["one.bin", "two.bin"])
        result = list(seen)
    """)
    assert [e for e in events if e[0] in ("os.rename", "os.mkdir", "os.remove", "tempfile.mkstemp", "tempfile.mkdtemp")] == []
    opened = [(path, writes) for event, path, writes in events if event == "open"]
    assert [path for path, writes in opened if writes] == ["./a.eml"]
    names = [Path(path).name for path, _ in opened]
    assert names.index("one.bin") < names.index("two.bin") < names.index("a.eml")


@pytest.mark.parametrize("old", [True, False])
@pytest.mark.parametrize("error, reason", [('PermissionError(13, "made-up reason")', "made-up reason"),
                                           ('PermissionError("text alone")', "text alone")], ids=["strerror", "text"])
def test_MX71_the_path_cannot_be_opened(old: bool, error: str, reason: str) -> None:
    if old:
        Path("a.eml").write_bytes(OLD)
    kind, text, tries = child(f"""
        tries = []
        def hook(event, args):
            if event == "open" and str(args[0]).endswith("a.eml"):
                tries.append(args[1])
                raise {error}
        sys.addaudithook(hook)
        try:
            mail_draft("noc@example.com", "S", "B", "a.eml")
        except Exception as e:
            result = [type(e).__name__, str(e), tries]
    """)
    assert (kind, text) == ("OSError", MM11("a.eml", reason))
    assert len(tries) == 1 and "w" in tries[0]  # once: no second try
    assert Path("a.eml").read_bytes() == OLD if old else not Path("a.eml").exists()


@pytest.mark.skipif(WINDOWS, reason="Windows has no such limit")
@pytest.mark.parametrize("size", [6_000, 500_000])
def test_MX75_a_write_that_stops_part_way(size: int) -> None:
    Path("a.eml").write_bytes(OLD)
    kind, text = child(f"""
        import resource, signal
        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
        resource.setrlimit(resource.RLIMIT_FSIZE, (1000, resource.RLIM_INFINITY))
        try:
            mail_draft("noc@example.com", "S", "x" * {size}, "a.eml")
        except Exception as e:
            result = [type(e).__name__, str(e)]
    """)
    assert (kind, text) == ("OSError", MM13("a.eml", os.strerror(errno.EFBIG)))
    assert "Nothing was written" not in text


def test_MX76_eight_threads_each_with_its_own_path() -> None:
    def one(n: int) -> None:
        Path(f"f{n}.bin").write_bytes(str(n).encode() * 5000)
        the_function()(f"user{n}@example.com", f"S{n}", f"line {n}\n" * 500, f"d{n}.eml", attach=[f"f{n}.bin"])

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(one, range(64)))
    for n in range(64):
        message = read(Path(f"d{n}.eml").read_bytes())
        assert (message["To"], message["Subject"]) == (f"user{n}@example.com", f"S{n}")
        assert text_of(message) == f"line {n}\r\n" * 500
        assert [(a, d) for a, _, d in attached(message)] == [(f"f{n}.bin", str(n).encode() * 5000)]


# ---------------------------------------------------------------- the ways to run

LINE = 'mail_draft("noc@example.com", "D\u00e9bit", "D\u00e9bit", "a.eml")\n'


def bogo(*args: str, cwd: Path | None = None, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    env = clean_env(BOGOLANG_HOME=str(Path(os.environ["BOGOLANG_HOME"])))
    return subprocess.run([sys.executable, "-m", "bogolang", *args], cwd=cwd, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=timeout)


@pytest.fixture
def program(tmp_path: Path) -> Path:
    """The program is in one folder and the command is given in another one."""
    (tmp_path / "programs").mkdir()
    (tmp_path / "here").mkdir()
    (tmp_path / "saved").mkdir()
    file = tmp_path / "programs" / "main.bogo"
    file.write_text(in_main(LINE + 'print("done")\n'), encoding="utf-8")
    return file


@pytest.mark.parametrize("options", [[], ["--dry"], ["--replay", "../saved"], ["--dry", "--replay", "../saved"],
                                     ["--save-replay", "../kept"]], ids=["live", "dry", "replay", "both", "save"])
def test_MX47_MX48_bogo_run(options: list[str], program: Path, tmp_path: Path) -> None:
    r = bogo("run", *options, str(program), cwd=tmp_path / "here")
    assert r.returncode == 0, r.stderr
    assert (r.stdout, r.stderr) == ("done\n", "")
    assert (tmp_path / "here" / "a.eml").read_bytes() == EXAMPLE_1
    assert [p.name for p in (tmp_path / "here").iterdir()] == ["a.eml"]
    assert list((tmp_path / "saved").iterdir()) == []
    assert [p for p in (tmp_path / "kept").rglob("*") if p.is_file()] == []


def test_MX49_the_record_has_no_row(program: Path, tmp_path: Path) -> None:
    r = bogo("run", "--record-file", "../record.csv", str(program), cwd=tmp_path / "here")
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "record.csv").read_text(encoding="utf-8").splitlines() == [
        "device,command,start_local,start_utc,seconds,ok,error,said"]
    assert (tmp_path / "here" / "a.eml").read_bytes() == EXAMPLE_1


def test_MX50_bogo_test(tmp_path: Path) -> None:
    (tmp_path / "test_it.bogo").write_text(
        "edition 2027\n\n\nclass TestIt:\n    def test_the_draft(self) -> None:\n        " + LINE + "        assert True\n",
        encoding="utf-8")
    r = bogo("test", "test_it.bogo", cwd=tmp_path)
    assert r.returncode == 0 and "1 passed, 0 failed" in r.stdout, r.stdout + r.stderr
    assert (tmp_path / "a.eml").read_bytes() == EXAMPLE_1


@pytest.mark.skipif(importlib.util.find_spec("PyInstaller") is None, reason="PyInstaller is not installed here")
def test_MX51_a_packed_program(program: Path, tmp_path: Path) -> None:
    r = bogo("pack", str(program), cwd=tmp_path, timeout=900)
    assert r.returncode == 0, r.stdout + r.stderr
    (made,) = [p for p in (program.parent / "dist").iterdir() if p.is_file()]
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "BOGO"))}
    for n, options in enumerate(([], ["--dry"], ["--replay", str(tmp_path / "saved")])):
        away = tmp_path / f"away{n}"
        away.mkdir()
        r = subprocess.run([str(made), *options], cwd=away, env=env, capture_output=True, text=True, timeout=300)
        assert (r.returncode, r.stdout) == (0, "done\n"), r.stderr
        assert (away / "a.eml").read_bytes() == EXAMPLE_1
        assert [p.name for p in away.iterdir()] == ["a.eml"]


CHECKED = [
    ('mail_draft("a@example.com", "S", Secret("x"), "a.eml")', "mail_draft() wants a str for argument 3, got a Secret"),
    ('mail_draft("a@example.com", "S", "B", "a.eml", attach="loss.csv")', "mail_draft() wants a list[str] for attach, got a str"),
    ('mail_draft("a@example.com", "S", "B")', "mail_draft() needs a value for path"),
    ('mail_draft(["a@example.com"], "S", "B", "a.eml")', "mail_draft() wants a str for argument 1, got a list[str]"),
    ('mail_draft("a@example.com", "S", 3pct, "a.eml")', "mail_draft() wants a str for argument 3, got a Percent"),
    ('x: str = mail_draft("a@example.com", "S", "B", "a.eml")', "None cannot be put in a variable declared as str"),
]
FIRST = 'the type check refuses this line: "mail_draft" does not return a value (it only ever returns None)'


def test_MX52_the_check(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("".join(line + "\n" for line, _ in CHECKED))})
    said = [(d.line, d.level, d.message) for d in b.diags]
    for n, (_, message) in enumerate(CHECKED):
        mine = [(level, text) for line, level, text in said if line == n + 5]
        assert ("error", message) in mine, show(b)
        assert set(mine) <= {("error", message), ("error", FIRST)}, show(b)
        assert ("error", FIRST) not in mine or mine.index(("error", FIRST)) < mine.index(("error", message))
    assert {line for line, _, _ in said} == set(range(5, 5 + len(CHECKED)))


def test_MX52_a_good_program_passes(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main(LINE + 'mail_draft("a@example.com", "S", "B", "b.eml", attach=["x.csv"])\n')})
    assert b.ok and not b.diags, show(b)


OWN_FUNCTION = """\
edition 2027


class Main:
    @staticmethod
    def mail_draft(text: str) -> str:
        return "my own " + text

    @staticmethod
    def main(args: list[str]) -> None:
        print(Main.mail_draft("function"))
"""
OWN_CLASS = """\
edition 2027


class mail_draft:
    @staticmethod
    def word() -> str:
        return "my own class"


class Main:
    @staticmethod
    def main(args: list[str]) -> None:
        print(mail_draft.word())
"""


@pytest.mark.parametrize("text, words", [(OWN_FUNCTION, "my own function\n"), (OWN_CLASS, "my own class\n")], ids=["function", "class"])
def test_MX53_a_file_with_its_own_meaning(text: str, words: str, tmp_path: Path) -> None:
    (tmp_path / "main.bogo").write_text(text, encoding="utf-8")
    r = bogo("run", "main.bogo", cwd=tmp_path)
    assert (r.returncode, r.stdout, r.stderr) == (0, words, "")


def test_MX76_a_parallel_loop(tmp_path: Path) -> None:
    (tmp_path / "main.bogo").write_text(in_main("""\
        for n in range(24) parallel 8:
            mail_draft(f"user{n}@example.com", f"S{n}", f"line {n}\\n" * 300, f"d{n}.eml")
        """), encoding="utf-8")
    r = bogo("run", "main.bogo", cwd=tmp_path)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    for n in range(24):
        message = read((tmp_path / f"d{n}.eml").read_bytes())
        assert (message["To"], message["Subject"]) == (f"user{n}@example.com", f"S{n}")
        assert text_of(message) == f"line {n}\r\n" * 300


# ---------------------------------------------------------------- `mail` as before


@pytest.fixture
def files(tmp_path: Path) -> Iterator[None]:
    """The files and the types that the golden was made with."""
    with golden.in_a_folder(str(tmp_path)):
        yield


def of_030(name: str) -> bytes:
    return (GOLDEN / f"{name}.eml").read_bytes()


def of_today(name: str) -> bytes:
    """The same mail with the code of the day. Its texts and its record row are those of 0.3.0."""
    data, texts = golden.run(*golden.MAILS[name])
    assert texts == TODAY[name]
    assert data is not None
    return bytes(data)


@pytest.mark.parametrize("name", ["plain", "accents", "long_body", "empty", "pdf", "name_accents"])
def test_MX54_the_same_mail(name: str, files: None) -> None:
    data = of_today(name)
    assert data == of_030(name)
    look_at_encoded_words(data)


def with_crlf(data: bytes) -> bytes:
    return re.sub(rb"(?<!\r)\n", b"\r\n", data)


@pytest.mark.parametrize("name, old, count", [("messages", b"message/rfc822", 4), ("multipart", b"multipart/related", 1)])
def test_MX55_an_attached_mail_in_mail(name: str, old: bytes, count: int, files: None) -> None:
    before = of_030(name)
    line = b"Content-Type: " + old + b"\r\n"
    assert before.count(line) == count and with_crlf(before) != before
    data = of_today(name)
    assert data == with_crlf(before.replace(line, b"Content-Type: application/octet-stream\r\n"))
    look_at_encoded_words(data)
    assert [(n, d) for n, _, d in attached(read(data))] == [(n, golden.FILES[n]) for n in golden.MAILS[name][3]]


@pytest.mark.parametrize("name", ["dry", "replay", "dry_and_replay"])
def test_MX56_the_printed_text(name: str, files: None) -> None:
    data, texts = golden.run(*golden.TEXTS[name])
    assert data is None and texts == TODAY[name]


@pytest.mark.parametrize("name", ["literal_v4", "address_accent", "subject_tab"])
def test_MX57_what_mail_takes(name: str, files: None) -> None:
    assert of_today(name) == of_030(name)


@pytest.mark.parametrize("name", ["no_address", "bad_address", "missing", "missing_dry", "no_settings", "damaged", "failed_send"])
def test_MX58_the_refusals_of_mail(name: str, files: None) -> None:
    data, texts = golden.run(*golden.TEXTS[name])
    assert data is None and texts == TODAY[name]


def test_MX59_the_signature_of_mail() -> None:
    assert str(inspect.signature(mail_mod.mail)).replace("'", "") == (
        "(to: str, subject: str, body: str, attach: list[str] | None = None) -> None")


def test_MX60_the_older_tests_of_mail() -> None:
    """That no line of tests/test_mail.py is changed is seen in the difference of the commit, not here."""
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(GOLDEN.parent / "test_mail.py")],
                       cwd=ROOT, env=clean_env(), capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr


def test_MX93_the_office_files_in_mail(files: None) -> None:
    data = of_today("office")
    whole = iter(f"Content-Type: {OFFICE[k]}\r\n".encode() for k in ("docx", "xlsx", "pptx"))
    broken = rb"Content-Type: application/=\?utf-8\?q\?[^\r]*\r\n(?: =\?utf-8\?q\?[^\r]*\r\n)+"
    expected, count = re.subn(broken, lambda m: next(whole), of_030("office"))
    assert count == 3
    assert data == expected
    look_at_encoded_words(data)


# ---------------------------------------------------------------- the type of an attachment, in both functions


def made(which: str, names: list[str]) -> bytes:
    """One mail of `which` with these attachments, as bytes."""
    if which == "mail_draft":
        return draft(attach=names)
    data, texts = golden.run("someone@example.com", "S", "B", names)
    assert data is not None, texts["error"]
    look_at_encoded_words(data)
    return bytes(data)


both = pytest.mark.parametrize("which", ["mail_draft", "mail"])


def typed(which: str, kinds: list[str], set_type: Callable[[str, str], None], content: bytes = CONTENT) -> bytes:
    """One attachment for each type, each with an ending of its own, in one mail. The bytes come back."""
    names = []
    for n, kind in enumerate(kinds):
        set_type(kind, f".mx{n}")
        Path(f"f.mx{n}").write_bytes(content)
        names.append(f"f.mx{n}")
    data = made(which, names)
    assert raw_types(data) == [the_type(k) for k in kinds]
    assert [(n, d) for n, _, d in attached(read(data))] == [(n, content) for n in names]
    return data


ODD = ["message/partial", "Message/RFC822", "multipart/related", "weird", "a/b/c", "application/", "text/x y",
       "text/html; charset=x", " message/rfc822", "text/plain\n", "/plain", "multipart/mixed; boundary=B"]


@both
@pytest.mark.parametrize("kind", ODD, ids=ascii)
def test_MX67_MX68_a_type_that_is_not_taken(which: str, kind: str, set_type: Callable[[str, str], None]) -> None:
    assert raw_types(typed(which, [kind], set_type)) == [OCTET]


def test_MX68_nothing_else_moves_for_two_strokes(files: None) -> None:
    data, texts = golden.run("someone@example.com", "S", "B", ["in.mxslash"])
    line = b"Content-Type: a/b/c\r\n"
    assert texts == TODAY["slashes"] and of_030("slashes").count(line) == 1
    assert data == of_030("slashes").replace(line, b"Content-Type: application/octet-stream\r\n")


@both
@pytest.mark.parametrize("kind", ["text/x-made-up", "application/x-message"])
@pytest.mark.parametrize("ending", [".mxa", ".eml"])
def test_MX69_a_type_that_is_kept(which: str, kind: str, ending: str, set_type: Callable[[str, str], None]) -> None:
    set_type(kind, ending)
    Path("x" + ending).write_bytes(CONTENT)
    data = made(which, ["x" + ending])
    assert raw_types(data) == [kind] and attached(read(data)) == [("x" + ending, kind, CONTENT)]


@both
@pytest.mark.parametrize("kind", ["=?utf-8?q?a=00?=/x", "text/=?utf-8?q?a=00?=", "text/a\x00b", "text/\u00e9", "t\u00e9xt/plain"], ids=ascii)
def test_MX87_an_encoded_word_in_a_type(which: str, kind: str, set_type: Callable[[str, str], None]) -> None:
    data = typed(which, [kind], set_type)
    assert raw_types(data) == [OCTET] and b"\x00" not in data


@both
def test_MX88_the_office_types_whole_on_one_line(which: str, set_type: Callable[[str, str], None]) -> None:
    data = typed(which, list(OFFICE.values()), set_type)
    lines = [f"Content-Type: {k}" for k in OFFICE.values()]
    assert [len(line) for line in lines] == [85, 79, 87]
    for line, part in zip(lines, raw_parts(data)):
        assert part.startswith(line.encode() + b"\r\n")


@both
def test_MX89_every_type_of_the_pc(which: str, set_type: Callable[[str, str], None]) -> None:
    kinds = sorted({*mimetypes.types_map.values(), *mimetypes.common_types.values()})
    assert len(kinds) > 50
    typed(which, kinds, set_type, b"x")


SIGNS = "!#$%&'*+-.^_`{|}~"
SIZES = (62, 63, 64, 65, 127, 255, 984)


@both
@pytest.mark.parametrize("fill", ["y", SIGNS, SIGNS + "aZ9"], ids=["letters", "signs", "all"])
def test_MX90_long_types(which: str, fill: str, set_type: Callable[[str, str], None]) -> None:
    kinds = [("application/" + fill * 984)[:size] for size in SIZES]
    data = typed(which, kinds, set_type)
    assert b"\r\nContent-Type: " not in raw_parts(data)[-1] and raw_parts(data)[-1].startswith(b"Content-Type: " + kinds[-1].encode())
    assert max(len(line) for line in data.split(b"\r\n")) == 998


@both
def test_MX91_types_that_are_too_long(which: str, set_type: Callable[[str, str], None]) -> None:
    data = typed(which, ["application/" + "y" * (size - 12) for size in (985, 5000)], set_type)
    assert raw_types(data) == [OCTET] * 2 and max(len(line) for line in data.split(b"\r\n")) <= 998


@both
def test_MX92_encoded_words_stand_in_the_subject_only(which: str, set_type: Callable[[str, str], None]) -> None:
    """draft() and made() look at every file of the two test files; here all in one mail."""
    set_type(OFFICE["docx"], ".docx")
    names = ["relev\u00e9 " * 9 + "x.docx", "\u65e5\u672c.docx", "plain.docx"]
    for name in names:
        Path(name).write_bytes(CONTENT)
    to = ", ".join(f"user{n}@example.com" for n in range(40))
    subject = "D\u00e9bit du mois " * 20
    if which == "mail_draft":
        data = draft(to, subject, "D\u00e9bit", attach=names)
    else:
        found, texts = golden.run(to, subject, "D\u00e9bit", names)
        assert found is not None, texts["error"]
        data = bytes(found)
        look_at_encoded_words(data)
    assert b"\r\nSubject: =?utf-8?" in data
    assert raw_types(data) == [OFFICE["docx"]] * 3
    assert TYPE.fullmatch(OFFICE["docx"])


@both
def test_MX92_a_long_subject_keeps_its_lines_beside_a_long_type(which: str, set_type: Callable[[str, str], None]) -> None:
    """The longer line of 7-32 is for Content-Type alone: 76 in a draft, 78 in `mail`, as in 0.3.0 (planted fault MF48)."""
    set_type(OFFICE["docx"], ".docx")
    Path("x.docx").write_bytes(b"x")
    data = made(which, ["x.docx"]) if which == "mail_draft" else golden.run("someone@example.com", "word " * 60 + "end", "B", ["x.docx"])[0]
    assert data is not None
    limit = 76 if which == "mail_draft" else 78
    assert [n for n in data.split(b"\r\n") if len(n) > limit] == [f"Content-Type: {OFFICE['docx']}".encode()]
