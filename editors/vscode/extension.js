// The Bogolang extension. It starts the language server `bogo lsp` for the mistakes, the types
// under the mouse, completion and go to the definition. When the server cannot serve, it checks
// each file itself with `bogo check --json --stdin`, as the extension did before 0.2.0.
// Format and the two run commands always call bogo directly.
"use strict";

const vscode = require("vscode");
const os = require("os");
const path = require("path");
const { spawn } = require("child_process");
const { LanguageClient, CloseAction, ErrorAction, RevealOutputChannelOn } = require("vscode-languageclient/node");
const lib = require("./lib");

let output;            // the output channel "Bogolang"
let collection;        // the diagnostics of every file, when the extension checks by itself
let notFoundSaid = false;
const running = new Map();  // document uri -> the check that runs for it
const others = new Map();   // document uri -> uris of OTHER files its last check put mistakes on
let debouncer;

const state = lib.makeServerState();
let client;            // the language client, while the server is tried or runs
let server;            // the process of bogo lsp: { child, error, code, stderr }
let leaving = false;   // the window closes or the extension is turned off

/** The language client, with no pop-up of its own: what it has to say goes to the output channel. */
class QuietClient extends LanguageClient {
  error(message, data) { super.error(message, data, false); }
  warn(message, data) { super.warn(message, data, false); }
  info(message, data) { super.info(message, data, false); }
}

/** Start `bogo lsp`. Resolves with the process once it runs; rejects when it cannot start. */
function startProcess() {
  return new Promise((resolve, reject) => {
    const me = { child: null, error: null, code: null, stderr: "" };
    server = me;
    let child;
    try {
      // In the home folder, not in the folder of VS Code, which an update of VS Code must be able to remove.
      child = spawn(settings().command, ["lsp"], { cwd: os.homedir(), shell: false, windowsHide: true });
    } catch (error) {  // EINVAL for a .cmd or .bat file
      me.error = error;
      reject(error);
      return;
    }
    me.child = child;
    child.stderr.on("data", (b) => { me.stderr = (me.stderr + b.toString("utf8")).slice(-2000); });
    child.once("error", (error) => { me.error = error; reject(error); });
    child.once("spawn", () => resolve(child));
    child.once("exit", (code) => { me.code = code; });
  });
}

/** Why the server is not serving, for lib.fallbackText. Waits up to 3 s for the process to end, to read its code. */
async function whyNot() {
  const me = server;
  if (!me || !me.child) return me && me.error ? { error: me.error } : {};
  if (me.child.exitCode === null && me.child.signalCode === null && !me.error) {
    await new Promise((resolve) => {
      const t = setTimeout(resolve, 3000);
      me.child.once("exit", () => { clearTimeout(t); resolve(); });
    });
  }
  if (me.error) return { error: me.error };
  return me.child.exitCode === null ? {} : { code: me.child.exitCode, stderr: me.stderr };
}

/** The server cannot serve: say so once, then check the files the old way. Never tried again. */
async function fallBack() {
  if (leaving || state.checksHere()) return;
  const why = await whyNot();
  if (leaving) return;
  const text = state.fail(why);
  if (text === null) return;
  output.appendLine(text);
  stopServer();
  for (const doc of vscode.workspace.textDocuments) check(doc);
}

function startServer() {
  if (!state.start()) return;
  try {
    client = new QuietClient("bogolang", "Bogolang", startProcess, {
      documentSelector: [{ scheme: "file", language: "bogo" }],
      initializationOptions: lib.initOptions(settings().delay),
      outputChannel: output,
      revealOutputChannelOn: RevealOutputChannelOn.Never,
      initializationFailedHandler: () => false,
      errorHandler: {
        error: () => ({ action: ErrorAction.Shutdown, handled: true }),
        closed: () => {
          fallBack();
          return { action: CloseAction.DoNotRestart, handled: true };
        },
      },
    });
  } catch (error) {
    server = { child: null, error, code: null, stderr: "" };
    fallBack();
    return;
  }
  client.start().then(() => {
    if (!state.ready()) return;
    const info = client.initializeResult && client.initializeResult.serverInfo;
    output.appendLine(`The language server started: bogo lsp${info && info.version ? `, Bogolang ${info.version}` : ""}.`);
  }, () => fallBack());
}

/** Stop the client: the server gets shutdown and exit. A process still there 3 s later is killed. */
async function stopServer() {
  const c = client;
  const me = server;
  client = undefined;
  if (c) {
    try { await c.stop(2000); } catch { /* it was not running */ }
  }
  const child = me && me.child;
  if (child && child.exitCode === null && child.signalCode === null) {
    await new Promise((resolve) => {
      const t = setTimeout(() => { child.kill(); resolve(); }, 3000);
      child.once("exit", () => { clearTimeout(t); resolve(); });
    });
  }
}

function settings() {
  const c = vscode.workspace.getConfiguration("bogolang");
  return { command: c.get("command") || "bogo", delay: c.get("checkDelay", 1000) };
}

function isBogoFile(doc) {
  return doc && doc.languageId === "bogo" && doc.uri.scheme === "file";
}

function notFound() {
  if (notFoundSaid) return;
  notFoundSaid = true;
  vscode.window.showWarningMessage(
    `Bogolang was not found (command "${settings().command}"). Install Bogolang, or set bogolang.command to the bogo command.`);
}

/** Start `command args` in dir with text on stdin. Resolves {code, stdout, stderr} or {error}. */
function runBogo(args, dir, text, onChild) {
  return new Promise((resolve) => {
    let child;
    try {
      child = spawn(settings().command, args, { cwd: dir, shell: false, windowsHide: true });
    } catch (error) {
      resolve({ error });
      return;
    }
    if (onChild) onChild(child);
    const out = [];
    const err = [];
    child.stdout.on("data", (b) => out.push(b));
    child.stderr.on("data", (b) => err.push(b));
    child.on("error", (error) => resolve({ error }));
    child.on("close", (code) => resolve({
      code,
      stdout: Buffer.concat(out).toString("utf8"),
      stderr: Buffer.concat(err).toString("utf8"),
    }));
    child.stdin.on("error", () => {});  // the process may end before it reads everything
    child.stdin.end(Buffer.from(text, "utf8"));
  });
}

function severity(level) {
  return level === "warning" ? vscode.DiagnosticSeverity.Warning : vscode.DiagnosticSeverity.Error;
}

function toDiagnostic(d, lineCount, doc) {
  const text = (n) => (doc && n < doc.lineCount ? doc.lineAt(n).text : undefined);
  const r = lib.toRange(d, lineCount, text);
  const diag = new vscode.Diagnostic(
    new vscode.Range(r.startLine, r.startChar, r.endLine, r.endChar), lib.diagText(d), severity(d.level));
  diag.source = "bogolang";
  return diag;
}

function lineCountOf(file) {
  const open = vscode.workspace.textDocuments.find((t) => t.uri.scheme === "file" && lib.samePath(t.fileName, file));
  return open ? open.lineCount : Infinity;
}

async function check(doc) {
  if (!isBogoFile(doc) || !state.checksHere()) return;  // while the server runs, its mistakes are the only ones
  const key = doc.uri.toString();
  const old = running.get(key);
  if (old) old.kill();  // its output is ignored: running no longer points at it
  let me;
  const result = await runBogo(
    ["check", "--json", "--stdin", doc.fileName], path.dirname(doc.fileName), doc.getText(),
    (child) => { me = child; running.set(key, child); });
  if (me && running.get(key) !== me) return;  // a newer check took over, or the document was closed
  if (me) running.delete(key);
  if (doc.isClosed) return;

  if (result.error) {
    if (result.error.code === "ENOENT") notFound();
    else output.appendLine(`bogo check could not start: ${result.error.message}`);
    return;
  }
  const { diags, bad } = lib.parseCheckOutput(result.stdout);
  if ((result.code !== 0 && result.code !== 1) || bad.length) {
    output.appendLine(`bogo check ${doc.fileName} ended with code ${result.code}:`);
    if (result.stdout.trim()) output.appendLine(result.stdout.trimEnd());
    if (result.stderr.trim()) output.appendLine(result.stderr.trimEnd());
    return;  // nothing invented: the mistakes shown stay as they were
  }

  const mine = [];
  const byFile = new Map();
  for (const d of diags) {
    if (lib.samePath(d.file, doc.fileName)) {
      mine.push(toDiagnostic(d, doc.lineCount, doc));
    } else {
      const uri = vscode.Uri.file(d.file).toString();
      if (!byFile.has(uri)) byFile.set(uri, []);
      byFile.get(uri).push(toDiagnostic(d, lineCountOf(d.file)));
    }
  }
  collection.set(doc.uri, mine);
  // ponytail: two open files that import the same file each own its mistakes; the last check wins
  for (const uri of others.get(key) || []) {
    if (!byFile.has(uri)) collection.delete(vscode.Uri.parse(uri));
  }
  for (const [uri, list] of byFile) collection.set(vscode.Uri.parse(uri), list);
  others.set(key, new Set(byFile.keys()));
}

function forget(doc) {
  const key = doc.uri.toString();
  debouncer.cancel(key);
  const child = running.get(key);
  running.delete(key);
  if (child) child.kill();
  collection.delete(doc.uri);
  for (const uri of others.get(key) || []) collection.delete(vscode.Uri.parse(uri));
  others.delete(key);
}

async function format(doc) {
  if (!isBogoFile(doc)) return [];
  const result = await runBogo(["fmt", "--stdin", doc.fileName], path.dirname(doc.fileName), doc.getText());
  if (result.error) {
    if (result.error.code === "ENOENT") notFound();
    else vscode.window.showWarningMessage(`bogo fmt could not start: ${result.error.message}`);
    return [];
  }
  if (result.code !== 0) {
    vscode.window.showWarningMessage(result.stderr.trim() || `bogo fmt ended with code ${result.code}.`);
    return [];
  }
  if (result.stdout === doc.getText()) return [];
  const whole = new vscode.Range(doc.positionAt(0), doc.positionAt(doc.getText().length));
  return [vscode.TextEdit.replace(whole, result.stdout)];
}

/** The file of the active editor, saved. Null when there is no .bogo file on disk. */
async function activeFile() {
  const ed = vscode.window.activeTextEditor;
  if (!ed || !isBogoFile(ed.document)) {
    vscode.window.showWarningMessage("Open a .bogo file that is saved on the disk first.");
    return null;
  }
  if (ed.document.isDirty && !(await ed.document.save())) return null;
  return ed.document.fileName;
}

function runInTerminal(args, file) {
  // A new terminal each time, in the folder of the file, so relative paths of the program work.
  for (const t of vscode.window.terminals) if (t.name === "Bogolang") t.dispose();
  const term = vscode.window.createTerminal({ name: "Bogolang", cwd: path.dirname(file) });
  term.show();
  term.sendText(lib.commandLine(settings().command, args, vscode.env.shell));
}

async function run() {
  const file = await activeFile();
  if (file) runInTerminal(lib.runArgs(file, null), file);
}

async function runReplay() {
  const file = await activeFile();
  if (!file) return;
  let folder = lib.replayFolder(file);
  if (!folder) {
    const pick = await vscode.window.showOpenDialog({
      canSelectFolders: true, canSelectFiles: false, canSelectMany: false,
      defaultUri: vscode.Uri.file(path.dirname(file)),
      openLabel: "Use these saved answers",
      title: "No folder saved or replay next to the file. Pick the folder of saved answers.",
    });
    if (!pick || !pick.length) return;
    folder = pick[0].fsPath;
  }
  runInTerminal(lib.runArgs(file, folder), file);
}

function activate(context) {
  output = vscode.window.createOutputChannel("Bogolang");
  collection = vscode.languages.createDiagnosticCollection("bogolang");
  debouncer = lib.makeDebouncer(1000);

  const later = (doc) => {
    if (isBogoFile(doc) && state.checksHere()) debouncer.run(doc.uri.toString(), () => check(doc), settings().delay);
  };

  context.subscriptions.push(
    output,
    collection,
    vscode.workspace.onDidOpenTextDocument((doc) => check(doc)),
    vscode.workspace.onDidSaveTextDocument((doc) => {
      if (!isBogoFile(doc)) return;
      debouncer.cancel(doc.uri.toString());
      check(doc);
    }),
    vscode.workspace.onDidChangeTextDocument((e) => { if (e.contentChanges.length) later(e.document); }),
    vscode.workspace.onDidCloseTextDocument((doc) => forget(doc)),
    vscode.languages.registerDocumentFormattingEditProvider({ language: "bogo", scheme: "file" }, { provideDocumentFormattingEdits: format }),
    vscode.commands.registerCommand("bogolang.run", run),
    vscode.commands.registerCommand("bogolang.runReplay", runReplay),
    { dispose: () => { for (const c of running.values()) c.kill(); running.clear(); } },
  );
  startServer();
}

function deactivate() {
  leaving = true;
  return stopServer();
}

module.exports = { activate, deactivate };
