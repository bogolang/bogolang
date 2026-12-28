# Bogolang for VS Code

This extension helps you write Bogolang programs (`.bogo` files) in VS Code.

It needs an installed Bogolang, 0.2.0 or later for everything below. The
extension does not check or run anything by itself: it calls the `bogo`
command. For the mistakes, the types under the mouse, completion and go to the
definition, it starts the Bogolang language server, `bogo lsp`, once for the
window.

## What it gives

- **Colours.** The Python colours of VS Code, plus the Bogolang marks: the
  `edition` line, addresses such as `192.0.2.1` and `198.51.100.0/24`, MAC
  addresses, numbers with a unit such as `20Mbps`, `50ms` or `-3dBm`, the
  prefixed texts `ip"2001:db8::1"`, `intf"Gi1/0/24"`, `vlan"10,20"`, `mac"..."`
  and `time"02:00"`, and the new statements (`wait until`, `retry`, `every`,
  `only between`, `watch`, `alert when`, `on syslog`, `on trap`, `on netflow`,
  `rule`, `for ... where ... parallel`, `change on` with `apply`, `rollback`
  and `verify`). The marks work inside the brackets of a call too:
  `ping(192.0.2.1, timeout=1s)`, inside the `{}` of an f-string, and on the
  word `where` of a list made with `for`: `[d for d in ds where d.up]`.
- **Mistakes under the line.** The file is checked when you open it, when you
  save it, and one second after you stop typing. Each mistake shows at its
  place, with its help text. A mistake in another `.bogo` file that this file
  imports shows in that file.
- **Types under the mouse.** Rest the mouse on a name to see its type, on a
  built-in name or a literal such as `5s` to see what it is, on a statement
  word such as `retry` to see its form.
- **Completion.** The names of the file, the built-in names, and after a dot
  the members of the value before it, when the last good check knows its type.
- **Go to the definition** (F12) of a name of your program and, with Bogolang
  0.3.0 or later, of a name of a Python package.
- **Format.** `Format Document` runs `bogo fmt`.
- **Run.** Two commands in the command palette:
  - `Bogolang: Run this file` saves the file and runs `bogo run FILE` in a
    terminal named Bogolang.
  - `Bogolang: Run this file on saved answers` runs
    `bogo run --replay FOLDER FILE`. The folder is `saved` next to the file,
    else `replay` next to it. If neither exists, you pick a folder.
- **Starting pieces.** Type `program`, `test` or `change` for a program class
  with its `main`, a `Test` class, or a `change` block with its rollback.

## With an older Bogolang

If `bogo lsp` cannot start or ends at once (a Bogolang older than 0.2.0, a
`bogo` that is a `.cmd` file, a wrong path), the extension says so once in the
output panel named Bogolang, with the reason. It then checks each file itself
with `bogo check`, as version 0.1 of the extension did: the mistakes still
show, but there are no types under the mouse, no completion and no go to the
definition. It does not try the server again until the window is reloaded.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `bogolang.command` | `bogo` | The `bogo` command. Give a full path when `bogo` is not on the PATH. It can be set for your user only, never by the settings of a folder. |
| `bogolang.checkDelay` | `1000` | Milliseconds to wait after the last key before the check runs. The server reads it when it starts: reload the window after a change. |

If the `bogo` command cannot be found, the extension says so once.

The output panel named Bogolang shows when the server started, and what the
server or the check had to say when something went wrong. If the check fails
in an unusual way, the extension changes nothing under the lines.

When the window closes, the extension stops the server.

The extension stays off in a folder that VS Code does not trust (Restricted
Mode), since it starts the `bogo` command on the files of the folder.

## What the colours do not show

- A header that starts with `retry (`, `every (` or `watch (` and goes on over
  several lines is not marked: that text is also the start of a plain call.
  The same header on one line is marked. A header that starts with a value,
  such as `retry count(...` or `for d in pick(...`, keeps its marks on all
  its lines.
- A word inside a statement, such as `where` or `timeout`, is not marked when
  it is the first word of a line: on the second line of a list, or after a
  line that ends with `\`. Bogolang reads it there.
- An IPv6 address is marked only in its written form `ip"2001:db8::1"`. That
  is the only form Bogolang reads.
- The lines under `apply:` and `rollback:` show as text: they are sent to the
  device as they are. What stands in `{}` there is shown as code.

## For the people who build the extension

- The list of units in `syntaxes/bogo.tmLanguage.json` (the rule `quantity`)
  is made from the dict `UNITS` of `bogolang/units.py`. **When a unit is
  added to Bogolang, make the list again**, longest first:

  ```
  python -c "from bogolang.units import UNITS; print('|'.join(sorted(UNITS, key=lambda u: (-len(u), u))))"
  ```

- The colours are tested by `tests/test_vscode_colours.py` of the
  repository, through the colouring engine of VS Code. It needs Node, the
  Node packages `vscode-textmate` and `vscode-oniguruma` (give their folder
  `node_modules` in `BOGOLANG_NODE_MODULES`) and an installed VS Code. It
  downloads nothing and is skipped when one of them is missing.
- `lib.js` holds the logic that does not need VS Code: also the choice
  between the server and the extension's own check. Its tests run with
  `node --test` in this folder (Node 22, no package to install).
- `extension.js` is the part that talks to VS Code. It uses Microsoft's
  client package `vscode-languageclient`, at the exact version of
  `package.json` and `package-lock.json`.
- There is no build step. The repository holds no `node_modules`.
  `tools/make_vsix.py` installs the client into its own working copy with
  `npm ci --omit=dev`, then packs the file with `vsce`, then reads the file
  back and lists the packages inside. To change the version of the client,
  make `package-lock.json` again in a copy of this folder with
  `npm install --package-lock-only`, never here.
