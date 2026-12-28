# Making a release

This page is for the owner of the project. It says how a version is built and published.
Every step that publishes something is the owner's own act.

## What a release holds

| File | Made by |
|---|---|
| `bogolang-VERSION-windows-x64.exe` | `tools/build_installer.py` on Windows |
| `bogolang-VERSION-linux-x64.run` | `tools/build_installer.py` on Linux |
| The source of binutils, as one archive | Kept from the build of `objdump` and `objcopy`, which the Linux installer carries. Their licence asks that the source is offered with them |
| `NAME.sig`, one beside each installer (since 0.2.0) | `tools/make_release.py --sign FOLDER` |
| `SHA256SUMS` | `tools/make_release.py --sign FOLDER`. It names every file of the folder, the `.sig` files included |

`bogo upgrade` and the PyPI starter read `SHA256SUMS` to find the installer of a system
and to check it. So the names of the installers must keep their exact form.

A sum guards against a file that arrived broken; it is no guard against a release that was
itself replaced. The signature is. Since 0.2.0 each installer is signed with the owner's key,
through its line of `SHA256SUMS`, and `bogo upgrade` verifies the `.sig` file before it
downloads the installer ([tools.md](tools.md#the-signature-since-020)). The starter still
checks the sum only. This signature is Bogolang's own: Windows does not read it, so Windows
still shows "unknown publisher".

## The signing key, once

Do this once, at your own keyboard, before the tree of the first signed release is frozen.
On this page `python` is the Python of the development environment, the one that holds
Bogolang: `.venv\Scripts\python.exe` on Windows, `.venv/bin/python` on Linux. With another
Python the tool stops and says so.

```
python tools/make_release.py --new-key
python tools/make_release.py --export-key FILE
```

1. `--new-key` makes the key and puts its private half in the protected store of the system.
   It prints only the public half: the KEYID and the line to write into `KEYS` in
   `bogolang/upgrade.py`. Commit that line before the tree is frozen. With `KEYS` empty, every
   signed upgrade is refused. `--new-key` refuses when a key is stored already, unless
   `--replace` is given too.
2. `--export-key FILE` writes the private key to FILE, after you type the word `export`. Keep
   that file offline, away from this PC: it has no password, so where it is kept is what
   guards it. The command refuses a FILE inside a git repository or inside a folder of
   Bogolang, and never writes over a file that exists.
3. On a new PC, or when the store is lost, `--import-key FILE` puts the offline copy back into
   the store and prints only the public half.

The three key commands refuse to run without a real keyboard: from a script, a pipe or a job
they do nothing. The private key never enters a file of the repository, a test, a record or a
message.

## The steps

1. **The version.** Set it in `bogolang/__init__.py`, in `starter/pyproject.toml` and in
   `editors/vscode/package.json` (with a line in its `CHANGELOG.md`). The pages also write the
   version by hand. `git grep -n -F "0.1.0" -- "*.md"` (with the old version) finds them; change
   the lines that name the present version, not those that speak of an older one. Check that
   `KEYS` in `bogolang/upgrade.py` holds the public half of your key.
2. **The checks.** The full suite on Windows and on Linux, one test file per process, and
   `python -m mypy --strict bogolang`.
3. **No private word.** `python tools/check_public.py WORDS_FILE`, with a words file kept
   outside the repository.
4. **The extension file.** `python tools/make_vsix.py FOLDER`, in a plain folder, on a
   machine with Node and the network. It fetches the language client and the packages it
   brings with `npm ci`, at the exact versions of `package-lock.json`, and the packing tool
   `vsce`. Then it reads the file back and checks the packages inside: each package of the lock
   file at its locked version, and no other. The repository holds no `node_modules`.
5. **The installers.** `tools/build_installer.py` on each system. `--engine` (the
   `install_only` file of python-build-standalone) and `--out` (a work folder) are required.
   Without `--iscc` on Windows, or `--makeself` on Linux, the layout is built but no installer
   file is made. On Windows the Python that runs the script needs the package `ziglang`, to
   build `bogo.exe`. On Linux `--binutils` gives the folder of the built `objdump` and
   `objcopy` with their source archive; without it they are not carried.

   ```
   python tools/build_installer.py --engine ENGINE.tar.gz --out OUT --vsix VSIX --iscc ISCC.exe
   python3 tools/build_installer.py --engine ENGINE.tar.gz --out OUT --vsix VSIX --binutils BINUTILS --makeself MAKESELF.run
   ```

   Its own proof (`tools/check_install.py`) runs on the built layout before the installer file
   is made. If the proof fails, the build stops and no installer is made.
6. **A clean machine.** Follow [check-an-installation.md](check-an-installation.md) with
   each installer.
7. **The signatures and the sums.** Put the two installers and the binutils source in one
   folder and run `python tools/make_release.py --sign FOLDER`, at the PC that holds the key.
   It warns when one of the files is missing. For each installer it writes `NAME.sig`, then
   `SHA256SUMS` over every file of the folder, the `.sig` files included. Before it ends it
   verifies each `.sig` with the keys in `KEYS` of `bogolang/upgrade.py`. When one does not
   verify, it removes what it wrote and ends with exit code 1: the public half of the key that
   signed is then not in `KEYS`. The plain run, `python tools/make_release.py FOLDER`, writes
   the sums only and says that the release is not signed.
8. **Publish.** Put every file of the folder at the address of the releases, the `.sig` files
   too. On the project's site, `deploy/push.py --release FOLDER` of the site project sends
   every file that `SHA256SUMS` names, then compares the sums the site serves with the file.
   The source goes to the public repository, with a commit, a tag and a Release. The starter
   goes to PyPI from the folder `starter`: `python -m build`, then `twine upload dist/*`. It
   holds no code of Bogolang, only the fetching of the installer.
9. **The site.** Refresh the site from the commit of the release and put it online. Then read
   `SHA256SUMS` at the address of the releases: its lines must be the ones of step 7, and each
   `.sig` file it names must be served. Then run `bogo upgrade` from the version before, on
   each system. From a signed version it must print that the signature and the sum are right;
   0.1.2 and older check the sum only.

## The address of the releases

- It is `https://bogolang.org/downloads/latest`, with no slash at the end. It stands in one
  line of two files: `RELEASES` in `bogolang/upgrade.py` and in
  `starter/bogolang_starter.py`. A test checks that the two files hold the same address and
  read a release the same way.
- The address must serve `SHA256SUMS` and every file it names, the `.sig` files included,
  over https.
- The installers carry that line. If it ever changes, build them again.

## A mirror inside a company

A company that keeps its own copy of the releases gives its address in `BOGO_RELEASES`,
for `bogo upgrade` and for `bogolang-install`. The address must start with `https://`. The one exception is an address of the PC itself (`127.0.0.1` or `localhost`), which may start with `http://`: it serves trials.
The copy must hold the `.sig` files too, or `bogo upgrade` stops.
