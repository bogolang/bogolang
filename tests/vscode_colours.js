// The colouring test of the grammars of editors/vscode (DESIGN.md 65.4 and 87.8).
// Started by tests/test_vscode_colours.py, which finds Node, the two packages and the Python grammar.
//
//   node vscode_colours.js SYNTAXES PYTHON_GRAMMAR [EXAMPLES]
//
// SYNTAXES: the folder of bogo.tmLanguage.json and bogo.injection.tmLanguage.json.
// PYTHON_GRAMMAR: MagicPython.tmLanguage.json of a VS Code, which our grammar includes.
// EXAMPLES: a folder whose .bogo files must give no token marked invalid.
// It needs the packages vscode-textmate and vscode-oniguruma, found as Node finds any package
// (NODE_PATH among others). It downloads nothing. It prints one line of JSON for each case, then
// one for each invalid token of an example, and ends with code 0 when all are right.
"use strict";
const fs = require("fs");
const path = require("path");
const tm = require("vscode-textmate");
const onig = require("vscode-oniguruma");

const [syn, pyGrammar, examples] = process.argv.slice(2);
const wasm = fs.readFileSync(path.join(path.dirname(require.resolve("vscode-oniguruma")), "onig.wasm")).buffer;
const files = {
  "source.bogo": path.join(syn, "bogo.tmLanguage.json"),
  "bogo.injection": path.join(syn, "bogo.injection.tmLanguage.json"),
  "source.python": pyGrammar,
};
const registry = new tm.Registry({
  onigLib: onig.loadWASM(wasm).then(() => ({
    createOnigScanner: (p) => new onig.OnigScanner(p),
    createOnigString: (s) => new onig.OnigString(s),
  })),
  loadGrammar: async (s) => (files[s] ? tm.parseRawGrammar(fs.readFileSync(files[s], "utf8"), files[s]) : null),
  getInjections: (s) => (s === "source.bogo" ? ["bogo.injection"] : undefined), // as VS Code does it
});

const ADDR = "constant.numeric.address.bogo";
const QTY = "constant.numeric.quantity.bogo";
const KW = "keyword.control.flow.bogo";
const PYKW = "keyword.control.flow.python";
const DEV = "string.unquoted.device.bogo";
const body = (...l) => ["class Main:", "    @staticmethod", "    def main(args: list[str]) -> None:", ...l.map((x) => "        " + x)];
const L = (i) => 3 + i; // the line index of the i-th line given to body

// Each case: n (its name), src (the lines), at (a text on the LAST line, or [line, text]),
// nth (which occurrence of that text on its line, 0 by default), has or not (a piece of a scope).
const ON = ["class L:", '    on syslog port 5514 address 192.0.2.1 from routers matching "UPDOWN" as e:'];
const cases = [
  // edition
  { n: "edition line", src: ["edition 2027"], at: "edition", has: "keyword.control.edition.bogo" },
  { n: "edition year", src: ["edition 2027"], at: "2027", has: "constant.numeric.edition.bogo" },
  // literals at the start of a statement and after =
  { n: "ipv4 after =", src: body("gw: IP = 192.0.2.1"), at: "192.0.2.1", has: ADDR },
  { n: "prefix after =", src: body("net: Network = 198.51.100.0/24"), at: "198.51.100.0/24", has: ADDR },
  { n: "ipv4 with host bits", src: body("a = 203.0.113.5/24"), at: "203.0.113.5/24", has: ADDR },
  { n: "ipv4 top of line", src: ["192.0.2.1"], at: "192.0.2.1", has: ADDR },
  { n: "rate", src: body("speed: Rate = 20Mbps"), at: "20Mbps", has: QTY },
  { n: "rate unit part", src: body("speed: Rate = 20Mbps"), at: "Mbps", has: "keyword.other.unit.bogo" },
  // inside brackets (the injection)
  { n: "ipv4 in call", src: body("ping(192.0.2.1, timeout=1s)"), at: "192.0.2.1", has: ADDR },
  { n: "duration in call kwarg", src: body("ping(192.0.2.1, timeout=1s)"), at: "1s", has: QTY },
  { n: "prefix in list", src: body("nets = [198.51.100.0/24, 203.0.113.0/25]"), at: "203.0.113.0/25", has: ADDR },
  { n: "nested call", src: body("print(len(scan(198.51.100.0/28, ports=[22])))"), at: "198.51.100.0/28", has: ADDR },
  { n: "dict value", src: body('limits = {"a": 5Mbps, "b": 2.5Gbps}'), at: "2.5Gbps", has: QTY },
  { n: "multi-line call", src: body("x = f(", "    192.0.2.9,", ")"), at: [4, "192.0.2.9"], has: ADDR },
  { n: "in def default", src: ["class A:", "    def f(self, t: Duration = 30s) -> None:"], at: "30s", has: QTY },
  // f-string (87.8: the literals inside the braces are coloured; the text and the format part are not)
  { n: "fstring field: marked", src: body('print(f"{192.0.2.1}")'), at: "192.0.2.1", has: ADDR },
  { n: "fstring field: durations", src: body('s = f"up for {5min + 30s} at {20Mbps}"'), at: "30s", has: QTY },
  { n: "fstring field: rate", src: body('s = f"up for {5min + 30s} at {20Mbps}"'), at: "20Mbps", has: QTY },
  { n: "fstring field: raw f-string", src: body('s = rf"{198.51.100.0/24}"'), at: "198.51.100.0/24", has: ADDR },
  { n: "fstring field: triple quotes", src: body("s = f'''{3dB}'''"), at: "3dB", has: QTY },
  { n: "fstring field: mac in brackets", src: body('s = f"{(00:1a:2b:3c:4d:5e)}"'), at: "00:1a:2b:3c:4d:5e", has: "constant.numeric.mac.bogo" },
  { n: "fstring text: address stays text", src: body('s = f"host 192.0.2.1 down for 5min {h}"'), at: "192.0.2.1", not: ADDR },
  { n: "fstring text: duration stays text", src: body('s = f"host 192.0.2.1 down for 5min {h}"'), at: "5min", not: QTY },
  { n: "fstring format: 5d stays a format", src: body('s = f"{n:5d}"'), at: "5d", not: QTY },
  { n: "fstring format: 5s stays a format", src: body('s = f"{name:5s}"'), at: "5s", not: QTY },
  { n: "fstring format: 12 stays a format", src: body('s = f"{x:>12}"'), at: "12", not: QTY },
  { n: "fstring field: text inside stays text", src: body("s = f\"{d['192.0.2.1']}\""), at: "192.0.2.1", not: ADDR },
  { n: "fstring field: where of a comprehension", src: body('s = f"{[d for d in ds where d.up]}"'), at: "where", has: KW },
  // string, comment
  { n: "address in string", src: body('s = "192.0.2.1"'), at: "192.0.2.1", not: ADDR },
  { n: "address in string in call", src: body('ping("192.0.2.1")'), at: "192.0.2.1", not: ADDR },
  { n: "address in comment", src: body("x = 1  # 192.0.2.1 and 5ms"), at: "192.0.2.1", not: ADDR },
  { n: "unit in comment", src: body("x = 1  # 192.0.2.1 and 5ms"), at: "5ms", not: QTY },
  { n: "address in docstring", src: ['"""Reach 192.0.2.1', 'every 5min: 10ms"""'], at: "10ms", not: QTY },
  { n: "statement word in docstring", src: ['"""Reach 192.0.2.1', 'every 5min: 10ms"""'], at: "every", not: KW },
  { n: "where in docstring", src: ['"""Pick d where d.up', 'and x where y"""'], at: "where", not: KW },
  { n: "where in comment", src: body("x = 1  # d where d.up"), at: "where", not: KW },
  // floats and versions
  { n: "float stays a number", src: body("x = 3.14"), at: "3.14", not: ADDR },
  { n: "float is python number", src: body("x = 3.14"), at: "3.14", has: "constant.numeric" },
  { n: "float in call", src: body("f(1.5)"), at: "1.5", not: ADDR },
  { n: "version in string", src: body('v = "1.2.3"'), at: "1.2.3", not: ADDR },
  { n: "bare three parts", src: body("v = 1.2.3"), at: "1.2.3", not: ADDR },
  { n: "two-digit parts", src: body("a = 203.0.113.10"), at: "203.0.113.10", has: ADDR },
  { n: "plain int", src: body("n = 42"), at: "42", not: QTY },
  { n: "name with digits", src: body("x5s = 1"), at: "x5s", not: QTY },
  // each family of unit
  ...["100bps", "64kbps", "1Gbps", "50ms", "2min", "3h", "1d", "12km", "300m", "10ft", "2mi", "5GHz", "800MHz",
    "1550nm", "1500B", "2GiB", "10MB", "5pct", "3erl", "1000pps", "3dB", "24dBi", "-3dBm", "20dBW", "100mW", "2W"]
    .map((u) => ({ n: "unit " + u, src: body(`v = f(${u})`), at: u.replace("-", ""), has: QTY })),
  { n: "unknown unit not marked", src: body("v = 5xyz"), at: "5xyz", not: QTY },
  // MAC and prefixed literals, IPv6
  { n: "mac", src: body("m = 00:1a:2b:3c:4d:5e"), at: "00:1a:2b:3c:4d:5e", has: "constant.numeric.mac.bogo" },
  { n: "ipv6 prefixed", src: body('a = ip"2001:db8::1"'), at: '"2001:db8::1"', has: "constant.other.literal.ip.bogo" },
  { n: "ipv6 prefix in call", src: body('route(ip"2001:db8::/32")'), at: '"2001:db8::/32"', has: "constant.other.literal.ip.bogo" },
  { n: "ip prefix word", src: body('a = ip"2001:db8::1"'), at: "ip", has: "storage.type.literal.bogo" },
  { n: "intf prefixed", src: body('p = intf"Gi1/0/24"'), at: '"Gi1/0/24"', has: "constant.other.literal.intf.bogo" },
  { n: "time prefixed", src: body('t = time"02:00"'), at: '"02:00"', has: "constant.other.literal.time.bogo" },
  { n: "bare ipv6 is not a literal", src: body("x = 1  # 2001:db8::1"), at: "2001", not: ADDR },
  // statements
  { n: "wait", src: body("wait until up(d) timeout 2min every 5s"), at: "wait", has: KW },
  { n: "until", src: body("wait until up(d) timeout 2min every 5s"), at: "until", has: KW },
  { n: "timeout", src: body("wait until up(d) timeout 2min every 5s"), at: "timeout", has: KW },
  { n: "wait every", src: body("wait until up(d) timeout 2min every 5s"), at: "every", has: KW },
  { n: "wait duration", src: body("wait until up(d) timeout 2min every 5s"), at: "2min", has: QTY },
  { n: "timeout kwarg inside call stays", src: body("wait until up(d, timeout=1s) timeout 2min"), at: "timeout", not: KW },
  { n: "retry", src: body("retry 3 every 5s:"), at: "retry", has: KW },
  { n: "retry every", src: body("retry 3 every 5s:"), at: "every", has: KW },
  { n: "retry without every", src: body("retry 3:"), at: "retry", has: KW },
  { n: "every block", src: body("every 5min:"), at: "every", has: KW },
  { n: "every as a name", src: body("every = 3"), at: "every", not: KW },
  { n: "every in a call", src: body("print(every)"), at: "every", not: KW },
  { n: "every as attribute", src: body("x = cfg.every"), at: "every", not: KW },
  { n: "retry as a name", src: body("retry = 0"), at: "retry", not: KW },
  { n: "only", src: body('only between time"02:00" and time"04:00" UTC:'), at: "only", has: KW },
  { n: "between", src: body('only between time"02:00" and time"04:00" UTC:'), at: "between", has: KW },
  { n: "zone", src: body('only between time"02:00" and time"04:00" UTC:'), at: "UTC", has: "constant.other.timezone.bogo" },
  { n: "watch", src: body("watch ping(h) every 1s for 5min"), at: "watch", has: KW },
  { n: "watch every", src: body("watch ping(h) every 1s for 5min"), at: "every", has: KW },
  { n: "watch for", src: body("watch ping(h) every 1s for 5min"), at: "for", has: "keyword" },
  { n: "watch as a name", src: body("watch = 3"), at: "watch", not: KW },
  { n: "watch call", src: body("watch(x)"), at: "watch", not: KW },
  { n: "alert", src: body("alert when r.loss > 5pct for 3min per d as a:"), at: "alert", has: KW },
  { n: "alert when", src: body("alert when r.loss > 5pct for 3min per d as a:"), at: "when", has: KW },
  { n: "alert per", src: body("alert when r.loss > 5pct for 3min per d as a:"), at: "per", has: KW },
  { n: "alert pct", src: body("alert when r.loss > 5pct for 3min per d as a:"), at: "5pct", has: QTY },
  { n: "alert as a name", src: body("alert = 1"), at: "alert", not: KW },
  { n: "on", src: ON, at: "on", has: KW },
  { n: "on kind", src: ON, at: "syslog", has: "support.type.event.bogo" },
  { n: "on port", src: ON, at: "port", has: KW },
  { n: "on address", src: ON, at: "address", has: KW },
  { n: "on address literal", src: ON, at: "192.0.2.1", has: ADDR },
  { n: "on from", src: ON, at: "from", has: KW },
  { n: "on matching", src: ON, at: "matching", has: KW },
  { n: "on trap", src: ["class L:", "    on trap from [192.0.2.1] as t:"], at: "trap", has: "support.type.event.bogo" },
  { n: "on syslog tcp", src: ["class L:", "    on syslog tcp port 6514 from [192.0.2.1] as e:"], at: "tcp", has: KW },
  { n: "on syslog tcp port", src: ["class L:", "    on syslog tcp port 6514 from [192.0.2.1] as e:"], at: "port", has: KW },
  { n: "tcp as a name", src: body("tcp = 3"), at: "tcp", not: KW },
  { n: "on netflow list", src: ["class L:", "    on netflow from [192.0.2.1] as f:"], at: "192.0.2.1", has: ADDR },
  { n: "on as a name", src: body("on = True"), at: "on", not: KW },
  { n: "for where", src: body("for d in devices where d.up parallel 4:"), at: "where", has: KW },
  { n: "for parallel", src: body("for d in devices where d.up parallel 4:"), at: "parallel", has: KW },
  { n: "plain for untouched", src: body("for d in devices:"), at: "for", has: PYKW },
  { n: "where as a name", src: body("where = 1"), at: "where", not: KW },
  { n: "rule", src: ['    rule "no telnet" for d where d.role == "edge":'], at: "rule", has: KW },
  { n: "rule where", src: ['    rule "no telnet" for d where d.role == "edge":'], at: "where", has: KW },
  // change block
  ...(() => {
    const ch = body(
      "change on d revert_after 5min:",
      "    apply:",
      "        interface {port}",
      "         ip address 192.0.2.1 255.255.255.0",
      "         description {name} {{x}}",
      "    rollback:",
      "        default interface {port}",
      "    verify:",
      '        "up" in show("ip int brief")',
      "done = 192.0.2.7");
    return [
      { n: "change", src: ch, at: [L(0), "change"], has: KW },
      { n: "change on", src: ch, at: [L(0), "on"], has: KW },
      { n: "revert_after", src: ch, at: [L(0), "revert_after"], has: KW },
      { n: "revert duration", src: ch, at: [L(0), "5min"], has: QTY },
      { n: "apply", src: ch, at: [L(1), "apply"], has: KW },
      { n: "device text", src: ch, at: [L(2), "interface"], has: DEV },
      { n: "address in device text stays text", src: ch, at: [L(3), "192.0.2.1"], not: ADDR },
      { n: "embedded expression", src: ch, at: [L(2), "port"], has: "meta.embedded.expression.bogo" },
      { n: "double brace", src: ch, at: [L(4), "{{"], has: "constant.character.escape.bogo" },
      { n: "rollback", src: ch, at: [L(5), "rollback"], has: KW },
      { n: "rollback text", src: ch, at: [L(6), "default"], has: DEV },
      { n: "verify", src: ch, at: [L(7), "verify"], has: KW },
      { n: "verify line is code", src: ch, at: [L(8), '"up"'], not: DEV },
      { n: "after change block", src: ch, at: [L(9), "192.0.2.7"], has: ADDR },
      { n: "after change block not text", src: ch, at: [L(9), "done"], not: DEV },
    ];
  })(),
  { n: "line after alert is free", src: body("alert when x for 3min as a:", "    y = 192.0.2.3"), at: "192.0.2.3", has: ADDR },
  { n: "line after watch is free", src: body("watch ping(h) every 1s for 5min", "y = f(192.0.2.4)"), at: "192.0.2.4", has: ADDR },
  { n: "comprehension stays python", src: body("ok = [d for d in ds if d.up]"), at: "in", has: PYKW },
  { n: "comprehension address", src: body("ok = [p for p in ping_all([192.0.2.1, 192.0.2.2])]"), at: "192.0.2.2", has: ADDR },
  { n: "change as a name", src: body("change = 1"), at: "change", not: KW },
  { n: "python keeps its colours", src: body("return None"), at: "return", has: PYKW },
  { n: "class name", src: ["class Main:"], at: "Main", has: "entity.name.type.class.python" },

  // 87.8: where in a comprehension, and where that is a name
  { n: "where in a comprehension", src: body("ok = [d for d in ds where d.up]"), at: "where", has: KW },
  { n: "where in a generator after if", src: body("n = sum(1 for x in xs if x.up where x.fast)"), at: "where", has: KW },
  { n: "where in a set comprehension", src: body("s = {d.name for d in ds where d.up}"), at: "where", has: KW },
  { n: "limit: where that opens a line", src: body("ok = [", "    d for d in ds", "    where d.up", "]"), at: [L(2), "where"], not: KW },
  { n: "where as the name looped over", src: body("y = [x for x in where]"), at: "where", not: KW },
  { n: "where as a name after if", src: body("z = [x for x in xs if where]"), at: "where", not: KW },
  { n: "where as a name after if, and more", src: body("z = [x for x in xs if where and y]"), at: "where", not: KW },
  { n: "where as a name after not", src: body("z = [x for x in xs if not where]"), at: "where", not: KW },
  { n: "where as a name in arithmetic", src: body("r = where - 3dB"), at: "where", not: KW },
  { n: "where imported", src: ["from m import where"], at: "where", not: KW },
  { n: "where as a lambda parameter", src: body("f = lambda where: where + 1"), at: "where", not: KW },
  { n: "where returned", src: body("return where"), at: "where", not: KW },
  { n: "for where as the loop name", src: body("for where in xs:"), at: "where", not: KW },
  { n: "for over a name where", src: body("for x in where:"), at: "where", not: KW },
  { n: "for parallel as the loop name", src: body("for parallel in xs:"), at: "parallel", not: KW },
  // 87.8: the word in of a for line keeps the kind Python gives it
  { n: "in of a for where line", src: body("for d in devices where d.up parallel 4:"), at: "in", has: PYKW },
  { n: "in of a plain for line", src: body("for d in devices:"), at: "in", has: PYKW },
  { n: "in of a for over a tuple", src: body("for (a, b) in pairs:"), at: "in", has: PYKW },
  { n: "second in is a test", src: body("for d in ds where d in up:"), at: "in", nth: 1, not: PYKW },
  { n: "in of a for line with where as the target", src: body("for where in xs:"), at: "in", has: PYKW },
  // 87.8: a header that opens with a value keeps its colours on its later lines
  ...(() => {
    const f = body("for d in pick(devices,", '        role="edge") where d.up parallel 4:', "    x = 192.0.2.5");
    const r = body("retry count(", "        tries) every 5s:", "    x = 1");
    const e = body("every max(5s,", "        t):", "    x = 1");
    const w = body("watch ping(", "        h) every 1s for 5min", "x = 1");
    const a = body("alert when (r.loss >", "        5pct) for 3min per h as a:", "    x = 1");
    return [
      { n: "for over lines: where", src: f, at: [L(1), "where"], has: KW },
      { n: "for over lines: parallel", src: f, at: [L(1), "parallel"], has: KW },
      { n: "for over lines: in", src: f, at: [L(0), "in"], has: PYKW },
      { n: "for over lines: the body is free", src: f, at: [L(2), "192.0.2.5"], has: ADDR },
      { n: "retry over lines: retry", src: r, at: [L(0), "retry"], has: KW },
      { n: "retry over lines: every", src: r, at: [L(1), "every"], has: KW },
      { n: "every over lines", src: e, at: [L(0), "every"], has: KW },
      { n: "every over lines: the duration", src: e, at: [L(0), "5s"], has: QTY },
      { n: "watch over lines: watch", src: w, at: [L(0), "watch"], has: KW },
      { n: "watch over lines: every", src: w, at: [L(1), "every"], has: KW },
      { n: "watch over lines: for", src: w, at: [L(1), "for"], has: KW },
      { n: "watch over lines: the next line is free", src: w, at: [L(2), "x"], not: KW },
      { n: "alert over lines: for", src: a, at: [L(1), "for"], has: KW },
      { n: "alert over lines: per", src: a, at: [L(1), "per"], has: KW },
    ];
  })(),
  // 87.8: a header that opens with a bracket is the same text as a call
  { n: "retry ( on one line", src: body("retry (3) every 5s:"), at: "retry", has: KW },
  { n: "every ( on one line", src: body("every (5min):"), at: "every", has: KW },
  { n: "every ( with no colon is a call", src: body("every (x)"), at: "every", not: KW },
  { n: "retry ( with no colon is a call", src: body("retry (x)"), at: "retry", not: KW },
  { n: "watch ( with no every is a call", src: body("watch (x)"), at: "watch", not: KW },
  { n: "watch minus a value", src: body("y = 1", "watch - 1"), at: "watch", not: KW },
  { n: "watch and a name", src: body("ok = 1", "watch and ready"), at: "watch", not: KW },
  { n: "limit: a word that opens a line after a backslash", src: body("wait until ready(d) \\", "        timeout 2min every 5s"), at: [L(1), "timeout"], not: KW },
  { n: "limit: retry ( over lines", src: body("retry (3", "        ) every 5s:"), at: [L(0), "retry"], not: KW },
];

function tokenize(g, lines) {
  let stack = tm.INITIAL;
  return lines.map((line) => {
    const r = g.tokenizeLine(line, stack);
    stack = r.ruleStack;
    return r.tokens;
  });
}

function nthIndex(line, text, nth) {
  let at = -1;
  for (let i = 0; i <= nth; i++) {
    at = line.indexOf(text, at + 1);
    if (at < 0) return -1;
  }
  return at;
}

registry.loadGrammar("source.bogo").then((g) => {
  let failed = 0;
  for (const c of cases) {
    const [li, text] = Array.isArray(c.at) ? c.at : [c.src.length - 1, c.at];
    const line = c.src[li];
    const start = nthIndex(line, text, c.nth || 0);
    let ok = false;
    let seen = [];
    if (start >= 0) {
      const toks = tokenize(g, c.src)[li].filter((t) => t.startIndex < start + text.length && t.endIndex > start);
      seen = toks.map((t) => [line.slice(t.startIndex, t.endIndex), t.scopes.slice(1).join(" ")]);
      ok = toks.length > 0 && (c.has ? toks.every((t) => t.scopes.join(" ").includes(c.has))
                                     : toks.every((t) => !t.scopes.join(" ").includes(c.not)));
    }
    if (!ok) failed++;
    console.log(JSON.stringify({ case: c.n, ok, want: c.has ? "has " + c.has : "not " + c.not, seen }));
  }
  if (examples) {
    for (const f of fs.readdirSync(examples, { recursive: true }).filter((f) => f.endsWith(".bogo"))) {
      let stack = tm.INITIAL;
      fs.readFileSync(path.join(examples, f), "utf8").split(/\r?\n/).forEach((l, i) => {
        const r = g.tokenizeLine(l, stack);
        stack = r.ruleStack;
        for (const t of r.tokens.filter((t) => t.scopes.some((s) => s.startsWith("invalid")))) {
          failed++;
          console.log(JSON.stringify({ invalid: `${f}:${i + 1}`, text: l.slice(t.startIndex, t.endIndex) }));
        }
      });
    }
  }
  console.log(JSON.stringify({ cases: cases.length, failed }));
  process.exit(failed ? 1 : 0);
});
