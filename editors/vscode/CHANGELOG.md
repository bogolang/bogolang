# Changes

## 0.4.0

- Colours: the word `tcp` of `on syslog tcp port N` is marked.
- The extension now has the version number of the Bogolang that carries it. There was no version 0.3.0 of the extension: Bogolang 0.3.0 carried 0.2.0. It still works with Bogolang 0.2.0 or later.

## 0.2.0

- The extension starts the Bogolang language server, `bogo lsp`, once for the window. The mistakes now come from it. It also shows the type of a name under the mouse, completes names (also after a dot), and goes to the definition of a name. It needs Bogolang 0.2.0 or later.
- With an older Bogolang, or when `bogo lsp` cannot start, the extension checks each file itself as before, and says so once in the output panel named Bogolang.
- The setting `bogolang.checkDelay` is handed to the server when it starts.
- When the window closes, the server is stopped and leaves no process.
- The extension file now carries Microsoft's client package `vscode-languageclient` 9.0.1 and the seven small packages it needs. The repository still holds none.

## 0.1.2

- Colours: an address or a unit inside the `{}` of an f-string is marked, the word `where` of a list made with `for` is marked, and a header that starts with a value (`for`, `retry`, `every`, `watch`) keeps its marks on all its lines. A loop name `where` or `parallel` (`for where in xs:`) is no longer marked as a word of Bogolang, and the `in` of a `for` line keeps the colour Python gives it.

## 0.1.1

- A `.bogo` file carries the Bogolang icon in the file list and on its tab, when the icon theme in use has no icon of its own for it. The extension carries the icon too.
- A mistake is now shown at its exact line and column, since Bogolang 0.1.1 reads a file with its own parser.

## 0.1.0

The first version, for trial.

- Colours for `.bogo` files: the Python colours plus the Bogolang literals and statements, also inside brackets.
- Mistakes under the line, from `bogo check`, on open, on save and after a pause in the typing.
- Format with `bogo fmt`.
- Two commands: run the file, and run it on saved answers (`--replay`).
- Three starting pieces: a program, a `Test` class, a `change` block.
