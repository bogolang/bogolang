# Bogolang: guide for contributors

Bogolang is a programming language for network and telecommunications engineers, built on
Python. It is a language, not a framework: `docs/language-reference.md` defines it in numbered
rules, and the folder `conformance` holds the programs that test those rules (`DESIGN.md` 68).
It stays built on Python, by the owner's decision. It is Python 3.15 with what the job needs added: addresses, subnets, interfaces and units as real
types, and built-in commands for reach, devices, changes, planning, telecom maths, reports
and listeners. The Python engine stays inside, so every Python package keeps working.

Read first: `README.md` (what it is), `docs/README.md` (the pages), `DESIGN.md` (every
decision, with its date and its trial; read the last sections before working), and
`docs/decisions.md` (the first plan, kept as history).

## What must never change

- **Bogolang is for every engineer, on any network.** No company name, hostname, real
  address or private tool in the code, the tests, the examples or the documents. Examples use
  the ranges kept for documents: 192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24, 2001:db8::/32.
  A value that depends on where the engineer is (time zone, latitude, rain rate) is given by
  the engineer or has a neutral default that is stated. A test may use a private range
  (10/8, 172.16/12, 192.168/16), since several test what a private range is and none can
  contact one; the pages and the examples use the ranges kept for documents, but where a
  private range is itself the subject.
- **Tests and trials contact this machine only (127.0.0.1).** Never a real device, never a
  real mail, never a change on real equipment. Use `--replay` with saved answers and `--dry`.
  `tests/conftest.py` enforces it for ping and trace. A trial that opens a session always
  carries `--replay`: a PC may hold a stored login, and a run without it would really connect.
- **No secret in any file.** No password, community, key or token in code, tests, saved
  answers, documents or messages. Logins live in the protected store of the system.
- **Device access is read-only by default.** A change needs a `change` block, and a change
  without a rollback is refused by the check.
- **The access-list tests never guess** (`acl.py`, `junosacl.py`). When the answer is not
  certain they raise `AclError`.
- **Only Python's public interfaces.** Never its internals, never a fork or a patch of
  Python. The engine ships inside the installer, private and unmodified.
- **Bogolang runs on its own resources.** An installed Bogolang uses nothing of a Python the
  PC already has; `tools/check_install.py` is the proof. Never ask the user to install a
  compiler or a tool.
- **An upgrade must not break a script that worked** (editions, warnings before removal).
- **Reuse existing tools** (Black for `fmt`, PyInstaller for `pack`, mypy for the check).
  Do not write them again.

## The language in short

- No compilation: a `.bogo` file is checked, then run, each time.
- Class based, as Java (`DESIGN.md` 56 is the exact rule). The top of a file holds only
  imports and classes. A program starts in `@staticmethod def main(args: list[str]) -> None`
  of the class named after the file. Tests are `test_` methods of `Test` classes. `bogo shell`
  keeps loose lines.
- Types are required on every line where a value enters. The check is mypy in strict mode
  plus Bogolang's own rules (`checker.py`).
- Built-in commands are functions with brackets. New statement words are special only in
  their own place.

## How to work on it

- A change to the design goes into `DESIGN.md` first, dated. The code follows.
- Risky parts get independent tests, written from the written contract before reading the
  code. They have found real faults every time.
- A text that holds backslashes is written with an editor or a script file, never through a
  shell heredoc.
- Writing style of every document and message: simple English, short sentences, no long
  dash. Say what was observed and what was inferred.
- Update the pages in `docs` when a behaviour changes. `docs/reference.md` is made by
  `tools/make_reference.py` and must be made again when a built-in name or its text changes.
  A block of code in a page that opens with the word bogo is checked by `tests/test_docs.py`.

## Development

- Environment: Python 3.15. `python -m venv .venv`, then
  `pip install -r tools/versions.txt pytest -e .` (PyYAML has no ready build for 3.15 on every
  system; build it as plain Python if needed).
- Tests: `python -m pytest`. 114 test files. About 12 800 tests when last counted, more
  since, of which 7 107 are the generated cases of one file. On a machine short of memory run
  one test file per process: the whole suite in one process needs more than 4 GiB. A test file that checks many programs must stay small.
- The independent tests of the own resources (`tests/test_own_resources_independent.py`) start
  Bogolang isolated, as its launcher does. They need Bogolang installed in the Python that runs
  them (`pip install -e .`), and skip otherwise.
- Type check: `python -m mypy --strict bogolang` must stay clean (62 source files).
- Run the suite on Windows and on Linux before calling a step done.
- Not proven on real equipment, each said in `docs/not-proven.md`: `optics`, `mail` to a real
  server, a PDF report, RESTCONF, the serial console, Ctrl+C during a change, Junos on real
  hardware, and the NX-OS readers on an Ethernet switch of the family. AireOS is proven
  read-only. NX-OS is proven for sessions, the backup and a change, on a Fibre Channel switch.
  The jump host, the device timer (`revert_after`, one IOS-XE release) and a change on ASA
  (one release, no timer) are proven.

## Code layout

In `bogolang`:

- Reading and checking: `lexer.py` (the tokens: Python's tokenizer and the joiner of literals),
  `tree.py` and `parser.py` (the tree of a file, with the mistakes of what Bogolang owns),
  `writer.py` (the Python text of a tree, and the map back to the source), `reader.py` (stage 1:
  the thin front on the parser that the check, `bogo fmt` and the tests call), `checker.py`
  (stages 1 to 3, mypy underneath), `diag.py` (the one error format),
  `_exec.py` and `runtime.py` (the run), `prelude.py` (the names every program gets).
- Types: `net.py`, `units.py`.
- Reach: `reach.py`, `icmp.py` (the one place that sends ping and trace probes), `checks.py`
  (the service checks), `capture.py`.
- Devices: `device.py`, `snmp.py`, `snapshot.py`, `secret.py`, `change.py`, `platforms.py`
  (the one table of what works on which platform), `junos.py`, `junosxml.py`.
- Configurations and planning: `confobj.py`, `audit.py`, `template.py`, `routes.py`,
  `acl.py`, `junosacl.py`, `logs.py`, `topology.py`.
- Telecom: `telecom.py`, `radio.py`, `optics.py`, `marking.py`.
- Output: `output.py` (table, export), `report.py` (report, chart), `mail.py`.
- Other systems: `web.py` (the one place that talks HTTP: read-only, never sends a token to
  another host; `webhook` is its one sender), `meraki.py`, `restconf.py`, `sources.py`.
- Watching and listening: `flow.py` (run side of the new statements), `watch.py`,
  `listen.py`, `traps.py`, `netflow.py`.
- The command: `cli.py`, `project.py` (projects, environments, engines), `_test.py`
  (`bogo test`), `shell.py`, `fmt.py`, `pack.py` and `packed.py`, `docs.py` (`bogo doc`),
  `upgrade.py` (`bogo upgrade`, with the check of the signature), `lsp.py` (`bogo lsp`, the
  language server, and its worker that runs the checks), `clock.py` (the one place the time
  is read), `__main__.py` (`python -m bogolang`).
- `data`: the files the package carries (`oui.tsv`, the makers by MAC prefix, and the icons).

Elsewhere:

- `tools`: the installer build (`build_installer.py`, `installer.iss`, `install.sh`,
  `launcher.c`, `launcher.sh`, `versions.txt`), `check_install.py`, `make_reference.py`,
  `make_vsix.py` (the VS Code extension file), `make_release.py` (the sums and the signatures
  of a release, and the owner's key commands), `check_public.py` (no private word in a tracked
  file), `make_icon.py` (the icon files).
- `editors/vscode`: the VS Code extension, plain JavaScript. Its file carries one client
  package, `vscode-languageclient`, with the 7 packages it brings (exact versions,
  `package-lock.json`); the repository holds no `node_modules` (`DESIGN.md` 89.9, 89.26).
- `starter`: the small package for PyPI that fetches and runs the installer.
- `examples`: thirteen programs; the eight that would use the network have saved answers.
- `docs`: the pages; `docs/language-reference.md` defines the language and must be corrected
  with any change of behaviour.
- `tests/oracle_reader.py`, `oracle_statements.py`, `oracle_fmt.py`, `oracle_shell.py`: the
  front as it was just before the parser, that is 0.1.0 with the corrections of `DESIGN.md` 74,
  kept unchanged but for their imports, for the proofs of the parser to compare against. They
  are not installed.
- `tests/test_lexer_proof.py`, `test_parser_proof.py`, `test_writer_proof.py`,
  `test_front_proof.py`: the proofs of the parser against the oracles. A difference passes only
  by an entry of their table `ALLOWED`, which cites the section of `DESIGN.md` that allows it.
- `tests/test_py315_syntax.py`: the syntax of Python 3.15 compared in full with what Bogolang
  reads. `tests/test_pack_independent.py` and `tests/test_own_resources_independent.py`: the
  independent tests of `bogo pack` and of the own resources.
- `tests/junos_real`: answers of a virtual Junos switch, read by the Junos tests.
- `conformance`: the programs that test the numbered rules of the reference, run by
  `tests/test_conformance.py`: 350 cases, and in `conformance/_with` the files some cases ask
  for (3 helper programs among them). A failing case is a fault of the reference or of the code. It is never adapted to pass.
- `proof`: the first proof tests of 2026, kept as a record.

## Publishing

The name on PyPI and on GitHub, the releases and the VS Code Marketplace belong to the
owner of the project. Never register, upload or publish anything.
