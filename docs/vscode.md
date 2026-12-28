# Bogolang in VS Code

Bogolang carries an extension for Visual Studio Code. It shows the mistakes of a `.bogo` file
while it is written, colours the file, tidies it and runs it. Since 0.2.0 its file carries
Microsoft's client for the language server, the package `vscode-languageclient`, and the 7
packages it brings with it: 8 packages in all, under the MIT and ISC licences. It needs an
installed Bogolang. It does no checking of its own: it starts the `bogo` command of the PC.

## Put it into VS Code

```
bogo vscode [FILE]
```

An installed Bogolang carries the extension file in its folder `editors`. `bogo vscode` hands
it to VS Code. With no VS Code on the PC it says so, and names the file so that it can be
installed by hand: in VS Code, "Extensions: Install from VSIX".

When the folder `editors` holds several files `bogolang-X.Y.Z.vsix`, `bogo vscode` takes the
newest by its version number, not by the order of the names: 0.1.10 comes after 0.1.9. A
file `bogolang-*.vsix` whose name holds no such version is taken only when no file with a
version is there. With FILE given,
that file is used and the folder is not looked at.

A Bogolang run from its source carries no extension file: give the file yourself, as
`bogo vscode FILE.vsix`.

## What it gives

| It gives | How |
|---|---|
| Colours | The Python colours of VS Code, plus the Bogolang literals (`192.0.2.1`, `198.51.100.0/24`, `20Mbps`, `50ms`) and the new statements (`change on`, `wait until`, `retry`, `every`, `watch`, `alert when`, `on syslog`). Since 0.1.2 also a literal inside the `{}` of an f-string, `where` in a comprehension, and the later lines of a header written over several lines, with the limits below |
| The mistakes under the line | The check of `bogo check`, with the same help text when the mouse is on the mistake. Like `bogo check`, it does not ask for the start class: a file with no class named after it shows no mistake, and `bogo run` refuses it |
| Types under the mouse, completion, go to the definition (since 0.2.0) | From the Bogolang language server, `bogo lsp`, which the extension starts once for the window. The mistakes come from it too |
| Format | "Format Document" runs `bogo fmt` on the text |
| Run | Two commands in the command palette: "Bogolang: Run this file" and "Bogolang: Run this file on saved answers" |
| Starting pieces | Type `program`, `test` or `change` and choose the piece |
| The icon (since 0.1.1) | A `.bogo` file carries the Bogolang icon in the file list and on its tab |

The check runs when a file is opened, when it is saved, and one second after the last key.
A check takes one to two seconds, so a mistake shows two to three seconds after the typing
stops. The very first check on a PC takes longer.

"Run this file on saved answers" uses the folder `saved` beside the file, or the folder
`replay`. With neither, it asks for the folder. It runs `bogo run --replay FOLDER FILE`, so
nothing is contacted.

## Settings

| Setting | Meaning |
|---|---|
| `bogolang.command` | The `bogo` command. Give a full path when `bogo` is not on the PATH. Default `bogo` |
| `bogolang.checkDelay` | Milliseconds to wait after the last key before the check. Default 1000 |

## Limits

- With a Bogolang older than 0.2.0, or when `bogo lsp` cannot start or ends, the extension
  checks each file itself, as before, and says so once in the output panel named Bogolang. It
  does not try the server again in that window: no types, no completion, no definitions there.
- `bogolang.checkDelay` is read when the server starts: reload the window after a change.
- In a folder that VS Code does not trust ("Restricted Mode") the extension stays off: it
  would start a command on the files of that folder.
- A header that opens with `retry (`, `every (` or `watch (` and goes on over several lines
  gets no colour: that text is also the start of a plain call. The same header on one line
  gets its colours.
- A word of a statement, such as `where` or `timeout`, gets no colour when it is the first
  word of a line: after a line that ends with a backslash, or on the second line of a list.
  Bogolang reads it there; only the colours do not show it. So cut a long header inside
  brackets, not with a backslash, to keep the colours:

```bogo
hosts: list[IP] = [192.0.2.1, 192.0.2.2, 192.0.2.3]
for h in sorted(hosts,
                reverse=True) where h != 192.0.2.2 parallel 2:
    print(h)
```

  IPv6 addresses are written `ip"..."` and get the colour of a literal. Keep the two families
  in two lists to sort them: `sorted` of a list that holds both stops with a `TypeError`
  (`cannot compare IPv6 address ... with IPv4 address ...`).

```bogo
hosts6: list[IP] = [ip"2001:db8::1", ip"2001:db8::2", ip"2001:db8::3"]
for h in sorted(hosts6, reverse=True) where h != ip"2001:db8::2" parallel 2:
    print(h)
```
- The icon of a `.bogo` file is shown by the icon theme in use. The theme VS Code starts with
  (Seti) shows it. A theme that gives every unknown file its own plain icon may show that one
  in its place.
- "Run this file" closes the terminal named Bogolang of an earlier run and opens a new one.
  A program still running there, such as a listener, is stopped.
- The types under the mouse, completion and go to the definition have the limits of the
  language server, the same in every editor. [editors.md](editors.md#what-works-and-what-does-not)
  lists them. For example, a line you have changed shows no type until the next check ends.
- When the install of a project's packages did not finish, the language server shows one mistake
  on `bogo.toml` and asks for `bogo sync` in a terminal. It does not install by itself. After
  `bogo sync`, save the file to check it again. When the extension checks without the language
  server (see the first point above), each check runs `bogo check --json`, which tries the
  install again, so a check then takes much longer. Run `bogo sync` in a terminal to end it.

## For another editor

For the mistakes, the types, completion and go to the definition in another editor, use the
language server: [editors.md](editors.md) says how. The two commands the extension uses work for any editor:

```
bogo check --json --stdin FILE
bogo fmt --stdin FILE
```

- `bogo check --json` prints each mistake as one line of JSON and nothing else:
  `file`, `line`, `col`, `end_col`, `level`, `message`, `hint`, `end_line`. Lines and columns
  start at 1 and count characters; `end_col` is the last character of the mistake, on the line
  `end_line` (the line itself for a mistake on one line). The exit code is 0 with no error, 1 with
  errors, 2 when the check could not run. An error of the project file `bogo.toml` comes as a
  line too, with `file` naming `bogo.toml`, and the code 1.
- `--stdin FILE` checks the text given on the standard input as if it were the content of
  `FILE`. The file on the disk is not read and never written. The other files of the folder
  are read as usual.
- `bogo fmt --stdin FILE` prints the tidied text. On a text it cannot read, or one it cannot
  tidy safely, it prints nothing, says why on the error output and ends with code 1. It ends
  with code 2 when it could not run: a text that is not UTF-8, or `--stdin` given with a file
  or with `--check`.
- A warning comes as a line with `"level": "warning"`. It does not change the exit code.
