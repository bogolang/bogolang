// node --test   in editors/vscode (Node 22, no package needed: lib.js requires none)
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const lib = require("../lib");

const line = (o) => JSON.stringify({
  file: "/w/a.bogo", line: 3, col: 5, end_col: 9, level: "error", message: "m", hint: "h", ...o,
});

test("parse: one object per line, fields renamed", () => {
  const { diags, bad } = lib.parseCheckOutput(line() + "\n" + line({ level: "warning", line: 7 }) + "\n");
  assert.deepEqual(bad, []);
  assert.deepEqual(diags[0], { file: "/w/a.bogo", line: 3, col: 5, endCol: 9, endLine: 3, level: "error", message: "m", hint: "h" });
  assert.equal(diags[1].level, "warning");
  assert.equal(diags[1].line, 7);
});

test("parse: empty output is no mistake", () => {
  assert.deepEqual(lib.parseCheckOutput(""), { diags: [], bad: [] });
  assert.deepEqual(lib.parseCheckOutput("\r\n\n"), { diags: [], bad: [] });
});

test("parse: CRLF line ends", () => {
  const { diags, bad } = lib.parseCheckOutput(line() + "\r\n" + line() + "\r\n");
  assert.equal(diags.length, 2);
  assert.deepEqual(bad, []);
});

test("parse: a hint with line ends and an empty or missing hint", () => {
  assert.equal(lib.parseCheckOutput(line({ hint: "a\nb" })).diags[0].hint, "a\nb");
  assert.equal(lib.parseCheckOutput(line({ hint: "" })).diags[0].hint, "");
  const o = JSON.parse(line());
  delete o.hint;
  assert.equal(lib.parseCheckOutput(JSON.stringify(o)).diags[0].hint, "");
});

test("parse: a line that is not JSON is reported, not turned into a mistake", () => {
  const { diags, bad } = lib.parseCheckOutput("Traceback (most recent call last):\n" + line());
  assert.equal(diags.length, 1);
  assert.deepEqual(bad, ["Traceback (most recent call last):"]);
});

test("parse: JSON that breaks the contract is reported", () => {
  for (const o of [{ level: "info" }, { line: "3" }, { col: 1.5 }, { file: "" }, { message: 3 }, { end_col: null }]) {
    assert.equal(lib.parseCheckOutput(line(o)).bad.length, 1, JSON.stringify(o));
  }
  assert.equal(lib.parseCheckOutput("[1,2]").bad.length, 1);
  assert.equal(lib.parseCheckOutput("null").bad.length, 1);
  assert.equal(lib.parseCheckOutput("42").bad.length, 1);
});

test("text: message then hint", () => {
  assert.equal(lib.diagText({ message: "m", hint: "h" }), "m\nh");
  assert.equal(lib.diagText({ message: "m", hint: "" }), "m");
});

test("range: zero-based, end_col is the last character", () => {
  assert.deepEqual(lib.toRange({ line: 3, col: 5, endCol: 9 }, 10), { startLine: 2, startChar: 4, endLine: 2, endChar: 9 });
  assert.deepEqual(lib.toRange({ line: 1, col: 1, endCol: 1 }, 1), { startLine: 0, startChar: 0, endLine: 0, endChar: 1 });
});

test("parse: end_line is read, and is the line when it is not given", () => {
  const { diags } = lib.parseCheckOutput(line({ end_line: 5 }) + "\n" + line() + "\n");
  assert.equal(diags[0].endLine, 5);
  assert.equal(diags[1].endLine, 3);
});

test("range: a mistake over several lines ends on its end line", () => {
  assert.deepEqual(lib.toRange({ line: 3, col: 5, endCol: 2, endLine: 4 }, 10),
    { startLine: 2, startChar: 4, endLine: 3, endChar: 2 });
});

test("range: columns count characters, VS Code counts UTF-16 units", () => {
  const text = (n) => (n === 0 ? 'x = "\u{1F600}"; y = 3dBx' : undefined);
  // bogo: the mistake 3dBx is characters 14 to 17 (from 1); the emoji before it is two units
  assert.deepEqual(lib.toRange({ line: 1, col: 14, endCol: 17 }, 1, text),
    { startLine: 0, startChar: 14, endLine: 0, endChar: 18 });
  assert.equal(lib.utf16("ééab", 3), 3);  // a letter of two bytes is one unit
  assert.equal(lib.utf16("\u{1F600}a", 1), 2);
  assert.equal(lib.utf16(undefined, 4), 4);
  assert.equal(lib.utf16("ab", 5), 5);  // past the end: as given
});

test("range: end before start becomes one character", () => {
  assert.deepEqual(lib.toRange({ line: 2, col: 8, endCol: 3 }, 5), { startLine: 1, startChar: 7, endLine: 1, endChar: 8 });
  assert.deepEqual(lib.toRange({ line: 2, col: 8, endCol: 7 }, 5), { startLine: 1, startChar: 7, endLine: 1, endChar: 8 });
});

test("range: lines outside the document are kept inside", () => {
  assert.equal(lib.toRange({ line: 99, col: 1, endCol: 2 }, 4).startLine, 3);
  assert.equal(lib.toRange({ line: 0, col: 0, endCol: 0 }, 4).startLine, 0);
  assert.equal(lib.toRange({ line: -5, col: -2, endCol: 1 }, 4).startChar, 0);
  assert.equal(lib.toRange({ line: 3, col: 1, endCol: 2 }, 0).startLine, 0);
  assert.equal(lib.toRange({ line: 500, col: 1, endCol: 2 }).startLine, 499);  // unknown length
});

test("samePath: case on Windows only", () => {
  assert.ok(lib.samePath("C:\\W\\A.bogo", "c:\\w\\a.bogo", "win32"));
  assert.ok(!lib.samePath("/w/A.bogo", "/w/a.bogo", "linux"));
  assert.ok(lib.samePath("/w/x/../a.bogo", "/w/a.bogo", "linux"));
});

test("debouncer: only the last call runs", async () => {
  const d = lib.makeDebouncer(30);
  const seen = [];
  d.run("a", () => seen.push(1));
  d.run("a", () => seen.push(2));
  d.run("b", () => seen.push(3));
  assert.ok(d.pending("a"));
  await new Promise((r) => setTimeout(r, 80));
  assert.deepEqual(seen.sort(), [2, 3]);
  assert.ok(!d.pending("a"));
});

test("debouncer: cancel and a wait per call", async () => {
  const d = lib.makeDebouncer(1000);
  const seen = [];
  d.run("a", () => seen.push("a"), 10);
  d.run("b", () => seen.push("b"), 10);
  d.cancel("b");
  await new Promise((r) => setTimeout(r, 50));
  assert.deepEqual(seen, ["a"]);
});

test("replay folder: saved first, then replay, else null", () => {
  const file = path.join("w", "p", "x.bogo");
  const has = (names) => (p) => names.includes(path.basename(p)) && path.dirname(p) === path.join("w", "p");
  assert.equal(lib.replayFolder(file, has(["saved", "replay"])), path.join("w", "p", "saved"));
  assert.equal(lib.replayFolder(file, has(["replay"])), path.join("w", "p", "replay"));
  assert.equal(lib.replayFolder(file, has([])), null);
});

test("replay folder: on the real disk", () => {
  const ex = path.join(__dirname, "..", "..", "..", "examples", "reach_hosts", "reach_hosts.bogo");
  const got = lib.replayFolder(ex);
  if (got !== null) assert.equal(path.basename(got), "saved");
  assert.equal(lib.replayFolder(path.join(__dirname, "nothing", "x.bogo")), null);
});

test("quote: only words with a space, in double quotes", () => {
  assert.equal(lib.quote("bogo"), "bogo");
  assert.equal(lib.quote("C:\\My Files\\a.bogo"), '"C:\\My Files\\a.bogo"');
});

test("command line: PowerShell needs & before a quoted command", () => {
  const args = ["run", "C:\\My Files\\a.bogo", "--replay", "C:\\My Files\\saved"];
  const tail = ' run "C:\\My Files\\a.bogo" --replay "C:\\My Files\\saved"';
  assert.equal(lib.commandLine("bogo", args, "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"), "bogo" + tail);
  assert.equal(lib.commandLine("C:\\Program Files\\Bogolang\\bogo.exe", args, "C:\\Program Files\\PowerShell\\7\\pwsh.exe"),
    '& "C:\\Program Files\\Bogolang\\bogo.exe"' + tail);
  assert.equal(lib.commandLine("C:\\Program Files\\Bogolang\\bogo.exe", args, "C:\\Windows\\System32\\cmd.exe"),
    '"C:\\Program Files\\Bogolang\\bogo.exe"' + tail);
  assert.equal(lib.commandLine("/opt/bogo lang/bogo", ["run", "/home/u/a b.bogo"], "/bin/bash"),
    '"/opt/bogo lang/bogo" run "/home/u/a b.bogo"');
  assert.equal(lib.commandLine("bogo", ["run", "a.bogo"], ""), "bogo run a.bogo");
});

test("server: the delay is passed when it is a number of 0 or more", () => {
  assert.deepEqual(lib.initOptions(1000), { checkDelay: 1000 });
  assert.deepEqual(lib.initOptions(0), { checkDelay: 0 });
  for (const bad of [undefined, null, -1, "500", NaN, Infinity]) assert.deepEqual(lib.initOptions(bad), {}, String(bad));
});

test("server: the line said names the reason in simple words", () => {
  const says = (why, part) => assert.ok(lib.fallbackText(why).includes(part), lib.fallbackText(why));
  says({ error: Object.assign(new Error("spawn bogo ENOENT"), { code: "ENOENT" }) }, "the bogo command was not found");
  says({ error: Object.assign(new Error("spawn EINVAL"), { code: "EINVAL" }) }, ".cmd or .bat");
  says({ error: Object.assign(new Error("spawn EACCES"), { code: "EACCES" }) }, "spawn EACCES");
  says({ code: 2, stderr: "usage: bogo ...\nbogo: error: argument command: invalid choice: 'lsp' (choose from ...)\n" },
    "older than 0.2.0");
  says({ code: 2, stderr: "something else" }, "ended with code 2");
  says({ code: 1, stderr: "" }, "ended with code 1");
  says({}, "it ended");
  for (const why of [{}, { code: 1 }]) {
    const t = lib.fallbackText(why);
    assert.ok(t.includes("checks each file itself") && !t.includes("—") && !t.includes("\n"));
  }
});

test("server: tried once, the fall back is said once, never two checkers", () => {
  const s = lib.makeServerState();
  assert.equal(s.mode, "none");
  assert.ok(!s.checksHere());
  assert.ok(s.start());
  assert.ok(!s.start());          // no second server
  assert.ok(!s.checksHere());     // while it starts, no check of the extension
  assert.ok(s.ready());
  assert.equal(s.mode, "server");
  assert.ok(!s.checksHere());
  const first = s.fail({ code: 1 });
  assert.match(first, /ended with code 1/);
  assert.equal(s.fail({ code: 1 }), null);  // said once only
  assert.equal(s.fail({}), null);
  assert.ok(s.checksHere());
  assert.ok(!s.start());          // never tried again: no loop
  assert.ok(!s.ready());          // a late start answer does not take the files back
  assert.equal(s.mode, "check");
});

test("server: a start that fails falls back at once", () => {
  const s = lib.makeServerState();
  s.start();
  assert.match(s.fail({ error: { code: "ENOENT" } }), /not found/);
  assert.ok(s.checksHere() && !s.ready());
});

test("a run on saved answers puts --replay before the file", () => {
  assert.deepEqual(lib.runArgs("a.bogo", "saved"), ["run", "--replay", "saved", "a.bogo"]);
  assert.deepEqual(lib.runArgs("a.bogo", null), ["run", "a.bogo"]);
  assert.ok(lib.runArgs("a.bogo", "saved").indexOf("--replay") < lib.runArgs("a.bogo", "saved").indexOf("a.bogo"));
});
