// The pure logic of the extension: no require("vscode") and no package, so plain node can test it.
"use strict";

const fs = require("fs");
const path = require("path");

const LEVELS = new Set(["error", "warning"]);

/**
 * Read the output of `bogo check --json`: one JSON object per line.
 * Returns { diags, bad }: bad holds every line that is not a mistake as the contract says.
 * The caller trusts the diags only when bad is empty.
 */
function parseCheckOutput(stdout) {
  const diags = [];
  const bad = [];
  for (const raw of String(stdout).split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) continue;
    let o;
    try {
      o = JSON.parse(line);
    } catch {
      bad.push(raw);
      continue;
    }
    const ok = o && typeof o === "object" && typeof o.file === "string" && o.file
      && Number.isInteger(o.line) && Number.isInteger(o.col) && Number.isInteger(o.end_col)
      && LEVELS.has(o.level) && typeof o.message === "string";
    if (!ok) {
      bad.push(raw);
      continue;
    }
    diags.push({
      file: o.file,
      line: o.line,
      col: o.col,
      endCol: o.end_col,
      endLine: Number.isInteger(o.end_line) ? o.end_line : o.line,
      level: o.level,
      message: o.message,
      hint: typeof o.hint === "string" ? o.hint : "",
    });
  }
  return { diags, bad };
}

/** The text shown under the line: the message, then the hint on the next line when there is one. */
function diagText(d) {
  return d.hint ? `${d.message}\n${d.hint}` : d.message;
}

/**
 * A column of bogo (it counts characters) as VS Code counts it: in units of UTF-16, where a letter
 * beyond the basic plane, such as an emoji, is two. text is that line of the document, or undefined.
 */
function utf16(text, col) {
  if (typeof text !== "string") return col;
  let units = 0;
  let chars = 0;
  for (const ch of text) {
    if (chars >= col) break;
    units += ch.length;
    chars += 1;
  }
  return units + Math.max(0, col - chars);
}

/**
 * A zero-based range for one mistake. end_col is the LAST character (1-based), on end_line, so
 * endChar = end_col. lineCount: lines of the document (Infinity when unknown). A line outside the
 * document goes to its last line; an end before the start becomes one character. lineText(n) gives
 * the text of zero-based line n, to count the columns as VS Code does; undefined when unknown.
 */
function toRange(d, lineCount = Infinity, lineText = () => undefined) {
  const last = Math.max(0, (Number.isFinite(lineCount) ? lineCount : Infinity) - 1);
  const startLine = Math.min(Math.max(0, (d.line | 0) - 1), last);
  const endLine = Math.min(Math.max(startLine, ((d.endLine || d.line) | 0) - 1), last);
  const startChar = utf16(lineText(startLine), Math.max(0, (d.col | 0) - 1));
  let endChar = utf16(lineText(endLine), Math.max(0, d.endCol | 0));
  if (endLine === startLine && endChar <= startChar) endChar = startChar + 1;
  return { startLine, startChar, endLine, endChar };
}

/** Same file? Windows paths are compared without case. */
function samePath(a, b, platform = process.platform) {
  const na = path.resolve(a);
  const nb = path.resolve(b);
  return platform === "win32" ? na.toLowerCase() === nb.toLowerCase() : na === nb;
}

/** A debouncer by key: run(key, fn[, wait]) runs fn after wait (default ms), unless run again with that key first. */
function makeDebouncer(ms) {
  const timers = new Map();
  return {
    run(key, fn, wait = ms) {
      clearTimeout(timers.get(key));
      timers.set(key, setTimeout(() => {
        timers.delete(key);
        fn();
      }, wait));
    },
    cancel(key) {
      clearTimeout(timers.get(key));
      timers.delete(key);
    },
    pending(key) {
      return timers.has(key);
    },
  };
}

function isDir(p) {
  try {
    return fs.statSync(p).isDirectory();
  } catch {
    return false;
  }
}

/** The folder of saved answers for --replay: `saved` next to the file, else `replay`, else null (ask). */
function replayFolder(file, exists = isDir) {
  const dir = path.dirname(file);
  for (const name of ["saved", "replay"]) {
    const p = path.join(dir, name);
    if (exists(p)) return p;
  }
  return null;
}

/** Double quotes around a word that holds a space; the same for PowerShell, cmd and bash. */
function quote(s) {
  return /[\s]/.test(s) ? `"${s}"` : s;
}

/**
 * The line typed in the terminal. PowerShell runs a quoted command only after `&`.
 * shell: the path of the terminal's shell (vscode.env.shell), may be empty.
 */
function commandLine(command, args, shell = "") {
  const head = quote(command);
  const ps = /(pwsh|powershell)(\.exe)?$/i.test(String(shell).trim());
  return [(ps && head.startsWith('"') ? "& " : "") + head, ...args.map(quote)].join(" ");
}

/** The words after `bogo` that run a file. The options stand BEFORE the file: bogo gives every
 *  word after the file to the program, so `run FILE --replay X` would be a live run. */
function runArgs(file, replay) {
  return replay ? ["run", "--replay", replay, file] : ["run", file];
}

/** The initializationOptions of the language server: the delay of the check, when it is a number of 0 or more. */
function initOptions(delay) {
  return typeof delay === "number" && Number.isFinite(delay) && delay >= 0 ? { checkDelay: delay } : {};
}

/**
 * The one line said when `bogo lsp` cannot serve. why: { error } when the command could not start
 * (error.code from Node: ENOENT, EINVAL...), or { code, stderr } when it ended, or {} when unknown.
 */
function fallbackText(why = {}) {
  let reason;
  const err = why.error;
  if (err && err.code === "ENOENT") {
    reason = "the bogo command was not found";
  } else if (err && err.code === "EINVAL") {
    reason = "the bogo command is a .cmd or .bat file, which cannot be started directly";
  } else if (err) {
    reason = `it could not start (${err.message || err.code || err})`;
  } else if (why.code === 2 && /invalid choice/i.test(String(why.stderr || ""))) {
    reason = "this Bogolang has no language server: it is older than 0.2.0";
  } else if (Number.isInteger(why.code)) {
    reason = `it ended with code ${why.code}`;
  } else {
    reason = "it ended";
  }
  return `The language server (bogo lsp) is not used: ${reason}. `
    + "The extension checks each file itself, as before. Types under the mouse, completion and go to the definition are off.";
}

/**
 * Who puts the mistakes on the files: the server, or the check of the extension. The server is
 * tried once; after a failure the extension checks by itself and never tries the server again,
 * so there is no loop and never two sets of marks. fail() gives the line to say, the first time only.
 */
function makeServerState() {
  let mode = "none";  // none, starting, server, check
  return {
    get mode() { return mode; },
    start() {
      if (mode !== "none") return false;
      mode = "starting";
      return true;
    },
    ready() {
      if (mode === "starting") mode = "server";
      return mode === "server";
    },
    fail(why) {
      if (mode === "check") return null;
      mode = "check";
      return fallbackText(why);
    },
    checksHere() { return mode === "check"; },
  };
}

module.exports = {
  parseCheckOutput, diagText, toRange, utf16, samePath, makeDebouncer, replayFolder, quote, commandLine, runArgs,
  initOptions, fallbackText, makeServerState,
};
