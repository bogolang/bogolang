# Contributing to Bogolang

Bogolang is an early version, for trial. Reports of problems, reports of trials on real
equipment, and changes are welcome. Everyone who takes part follows the
[code of conduct](CODE_OF_CONDUCT.md).

A security problem is not reported here. See [SECURITY.md](SECURITY.md).

## Report a problem

Look first in the [issue tracker](https://github.com/bogolang/bogolang/issues). If your
problem is not there, open a new issue. Give:

- what `bogo version` prints;
- your system, such as Windows 11 or Ubuntu 24.04;
- the smallest program that shows the problem;
- what you expected, and what you got, with the whole message;
- for a device, its platform and its software release.

**Read what you attach before you send it.** Issues are public. A saved output holds what
your device answered: addresses, host names, user names, sometimes passwords or keys.
Remove them, or put example values in their place, such as addresses in 192.0.2.0/24.

## Report a trial on real equipment

Most tests of Bogolang run on saved answers. The page
[docs/not-proven.md](docs/not-proven.md) says what was tried on real equipment and what was
not. If you tried something, open an issue, also when it worked. Say which command you ran,
on which platform and release, and how you checked the result.

## Propose a change

1. Open an issue first, and say what you want to change and why. Wait until the change is
   agreed there before you write it.
2. Make the change in your own copy of the repository (a fork), with a test that fails
   without it. Change the pages in `docs` too when a behaviour changes.
3. Run the checks below.
4. Open a pull request that names the issue. Keep it to one subject.

A pull request may be refused, also when its code is good.

## Set up and run the checks

You need Python 3.15. In the folder of the repository, on Windows, in PowerShell:

```
py -3.15 -m venv .venv
.venv\Scripts\Activate.ps1
$env:PYYAML_FORCE_LIBYAML = "0"
python -m pip install -r tools/versions.txt pytest -e .
```

On Linux:

```
python3.15 -m venv .venv
. .venv/bin/activate
PYYAML_FORCE_LIBYAML=0 python -m pip install -r tools/versions.txt pytest -e .
```

With `PYYAML_FORCE_LIBYAML` at 0, the package PyYAML is built without a C compiler.

Then, on both:

```
python -m mypy --strict bogolang
python -m pytest tests/test_conformance.py
python -m pytest
```

- The first command checks the types. It must find no issue.
- The second one runs the programs of [conformance](conformance/README.md), which test the
  rules of the language.
- The last one runs every test. It is long, and it needs more than 4 GiB of memory. On a
  smaller machine, run one test file at a time: `python -m pytest tests/test_acl.py`. Say in
  the pull request which files you ran, and on which system.

The tests contact your own machine only (127.0.0.1). Use example addresses in tests and
pages: 192.0.2.x, 198.51.100.x, 203.0.113.x and 2001:db8::/32.

The page `docs/reference.md` is made by a tool. After a change to a built-in name or its text,
make it again with `python tools/make_reference.py`.

## Licence

Bogolang is under the [MIT licence](LICENSE). By sending a contribution, you agree that it is
published under the same licence, and you confirm that you have the right to send it.
