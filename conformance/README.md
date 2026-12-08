# The conformance set

These small programs define what Bogolang must do. Each one is tied to a numbered rule of
[the language reference](../docs/language-reference.md) and says what must happen: it passes
the check, it is refused at a given line, it prints a given text, or it stops with a given
error.

The cases were written from the reference alone, before anyone looked at how `bogo` behaves.

## The rule of this folder

A case that fails shows a fault in the reference or in the implementation. It is never
adapted to make it pass. A fault is reported, and decided by a person.

When the fault is in the reference, the reference is corrected and the case is written again
to state the corrected rule.

Until it is decided, the case stays as it is and gets a line `# open: A` (the implementation
is wrong) or `# open: B` (the reference is wrong or unclear). The runner then expects it to
fail. The day it passes, the runner fails, so the line is taken away.

## Layout

- One folder per section of the reference: `03_edition`, `04_literals` and so on. One `.bogo`
  file per case.
- `_with/NAME` holds files that a case asks for with `# with: NAME`: a `bogo.toml`, a `.bogo`
  file to import, a plain `.py` file. They are not cases.
- Saved answers for `--replay` are in a folder `saved`: one that `_with/NAME` brings, or else
  one beside the cases.

## The format of a case

The first lines are comments. The reference allows comments before the edition line (3.1).
The header ends at the first empty line or the first line that is not a comment. The runner
fails on a header line it cannot read (`unreadable` in `tests/test_conformance.py`), so a slip
in a header is never passed over.

```
# rule: 4.2.3
# says: letters after a number that are not a unit are an error at the literal
# expect: error 10
edition 2027


class UnknownUnit:
    @staticmethod
    def main(args: list[str]) -> None:
        speed = 20Mbs
        print(speed)
```

| Line | Meaning |
|---|---|
| `# rule: 4.2.3, 4.2.4` | The rules the case shows. |
| `# says: ...` | The case in plain words, on one line. |
| `# expect: ok` | `bogo check` finds no error. |
| `# expect: error LINE "TEXT"` | The check fails, and one error is at that line with a message (or its hint) that holds TEXT. TEXT is given only where the reference gives the words. LINE may be `FILE.bogo:LINE` for a file the case imports, or left out where the reference does not say where. May be written several times. |
| `# expect: only` | The errors above are the only ones. |
| `# expect: warning LINE "TEXT"` | The check gives that warning. |
| `# expect: no warning` | The check gives no warning. |
| `# expect: output` then `# \| text` lines | The program is run and prints exactly those lines. |
| `# expect: raises NAME` | The run stops with an error named NAME. With no NAME, the run must stop with an error. |
| `# expect: prints "TEXT"` | The run prints a line holding TEXT. `not prints "TEXT"` says it must not. |
| `# expect: test ok` | `bogo test FILE` passes. `test fails` says it must fail. |
| `# args: one two` | Words given to the program after the file. |
| `# with: NAME` | Copy the files of `_with/NAME` beside the case. |
| `# run: no-dry` | Run without `--dry`. |
| `# open: A` or `# open: B` | A known disagreement, see above. |

A case that is run has its class named after its file (5.3.1). Every check and run happens in
a new temporary folder.

A run is always `bogo run --replay FOLDER --dry FILE WORDS`, with the options before the file.
FOLDER is a folder `saved` (see Layout), or an empty folder. So a case contacts nothing.
Only programs that need no network are run.

The runner also checks the exit code of `bogo check`: 0 with no error, 1 with errors (10.2).
The third code of 10.2, 2 when the check could not be made, has no case: `bogo check` gives it
for a file or a folder that is not there, a missing project, `--stdin` used wrongly, or a
fault of the system met during the check. The runner always hands it a file that is there,
and no text of a case brings the others about. It is tested in `tests/test_cli.py`
(`test_check_missing_file` and `test_check_exit_2_when_the_check_could_not_be_made`).
With an error expected, the program is not run unless a `prints` line asks for it, and then
the run must fail.

## How to run it

```
python -m pytest tests/test_conformance.py
```

The cases are checked four at a time. `BOGO_CONFORMANCE_WORKERS=2` uses fewer processes on a
computer short of memory. The same file also checks that every case has its header, that every rule a case cites exists
in the reference, and that every rule of sections 3 to 8 has at least one case.

Use example addresses only: 192.0.2.x, 198.51.100.x, 203.0.113.x and 2001:db8::/32. A device
that a run really reaches stands at 127.0.0.1.
