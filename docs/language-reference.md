# The Bogolang language reference

Edition 2027. Bogolang version 0.3.0.

This page defines the Bogolang language. The other pages teach; this one states the rules.
Where another page and this one disagree, this page is right and the other is at fault.
Where this page and the `bogo` command disagree, one of the two has a fault, and it is
reported as a bug.

Each rule has a number. The programs of the folder `conformance` are tied to these numbers:
each one shows a rule at work, and one test runs them all.

## 1. What Bogolang is

1.1 Bogolang is a programming language for network and telecommunications engineers, built
on Python. A Bogolang program is written in files whose name ends in `.bogo`.

1.2 Bogolang is defined as Python 3.15 with additions and restrictions:

- **Additions:** the edition line (section 3), the literals (section 4), the statements
  (section 8) and the built-in names (section 9).
- **Restrictions:** the structure of a program (section 5) and the type rules (section 6).

1.3 Everything this page does not state is as in Python 3.15, defined by *The Python Language
Reference* of that version. A `.bogo` file is not a Python file: Python cannot read the
additions, and Bogolang refuses Python programs that break the restrictions.

1.4 A Bogolang program runs on the Python engine that Bogolang carries. Every Python
package can be imported and used (section 11).

## 2. Source text

2.1 A source file is text in UTF-8. A byte order mark at its start is accepted. Lines end
with a line feed, or with a carriage return and a line feed.

2.2 Lines, indentation, comments, names, strings, numbers and operators are those of
Python, with the additions of sections 3, 4 and 8.

2.3 A text and a comment are never read as Bogolang. Inside a string, of one line or of
several, and inside a comment, a statement word opens nothing and a literal is not read: the
text stays as it was written. This holds for the text of an f-string and of a template string
too. Their braces are not text: they hold code.

2.3.1 In the braces of an f-string or of a template string, a literal is read as anywhere an
expression may stand: `f"{20Mbps}"`, `f"up for {5min + 30s}"`, `f"{192.0.2.1 in lan}"`. This
holds in every form of them: quotes of one or three, raw (`rf"..."`), template (`t"..."`).

2.3.2 The first colon outside brackets in the braces opens the format part, as in Python.
Nothing of the format part is read, but a brace inside it, which opens an expression again.
So a MAC, which holds colons, is written in brackets there: `f"{(00:1a:2b:3c:4d:5e)}"`.
Without the brackets the colon opens the format part, and Python reads the rest as it reads
any format part. The look of a MAC (4.1.3) is not read in an f-string or a template string:
`f"{a:1:2:3:4}"` is the name `a` and its format part, as in Python. A quantity has no format
part of its own: turn it into a text first, `f"{str(20Mbps):>12}"`.

2.3.3 A literal in the braces is written as its constructor, with quotes, inside the braces.
This needs a Python engine that takes a quote of the f-string inside its braces: Python 3.12
or newer. The engine Bogolang carries is one. See 13.9 and 13.10.

2.4 A file keeps its lines: line N of a `.bogo` file is line N of what is checked and run.
Every message names the line and the column of the `.bogo` file.

## 3. The edition line

3.1 The form is the word `edition`, spaces, and the name of an edition. A comment may
follow. It is the first line of the file that is neither empty nor a comment.

```
edition 2027
```

3.2 The known editions are: `2027`. Another name is an error that lists the known ones.

3.3 An edition fixes the meaning of the language. A file with an edition line has the meaning
of that edition in every later version of Bogolang (section 12).

3.4 A file with no edition line takes the edition of its project (`bogo.toml`). With no
project it takes the newest edition and gets a warning.

## 4. Literals

A literal is a value written bare in the source. Each literal has one type.

### 4.1 Addresses

| Form | Type | Example |
|---|---|---|
| Four decimal numbers joined by dots | `IP` | `192.0.2.10` |
| The same, `/`, a prefix length | `Net` when the host part is zero, else `IfAddr` | `192.0.2.0/24`, `192.0.2.10/24` |
| Six pairs of hex digits joined by colons | `MAC` | `00:1a:2b:3c:4d:5e` |

4.1.1 Each number of an address has one to three digits, with no leading zero, and a value
of 0 to 255. The prefix length is 0 to 32; a leading zero is accepted there, so
`192.0.2.0/024` is `192.0.2.0/24`. No space stands inside the literal.

4.1.2 An address literal starts where the character before it is not a letter, a digit, an
underscore or a dot. It ends where the next character is not a letter, a digit or an
underscore, and is not a dot followed by a digit. So `1.2.3.4.5` is not a literal.

4.1.3 A value that has the form and is not valid, such as `192.0.2.256`, is an error at the
literal. So is a text that only looks like an address or a MAC, each with words of its own on
the whole text: a prefix length past 32 (`192.0.2.0/33`), a number of four digits
(`192.0.2.1000`), and four or more pairs of one or two hex digits joined by colons that are not
six pairs of two (`00:1a:2b:3c:4d:5e:6f`, `0:1a:2b:3c:4d:5e`).

### 4.2 Quantities

4.2.1 A quantity is a number followed at once by a unit: `20Mbps`, `1.5s`. The number is
digits, with an optional dot and more digits. It has no exponent and no underscore. No space
stands between the number and the unit.

4.2.2 The unit decides the type. The case of a unit counts.

| Type | Units |
|---|---|
| `Rate` | `bps`, `kbps`, `Mbps`, `Gbps` |
| `Duration` | `ms`, `s`, `min`, `h`, `d` |
| `Distance` | `m`, `km`, `ft`, `mi` |
| `Power` | `dBm`, `dBW`, `mW`, `W` |
| `Gain` | `dB`, `dBi` |
| `Frequency` | `Hz`, `kHz`, `MHz`, `GHz` |
| `Wavelength` | `nm` |
| `Size` | `B`, `kB`, `MB`, `GB`, `KiB`, `MiB`, `GiB` |
| `Percent` | `pct` |
| `Traffic` | `erl` |
| `PacketRate` | `pps` |

4.2.3 A number followed at once by letters that are not a unit is an error at the literal.
The number forms of Python are left to Python: `0x1F`, `0o17`, `0b101`, `2.5e3`, `3j`. So
are letters that are a word of Python, as in `1if x else 2`. Python itself warns of that
form, and the check says it as a warning (10.7).

4.2.4 A minus sign in front of a quantity belongs to the literal when no value stands before
it in the same logical line: at the start of a statement, after an operator that is not a
closing bracket, after an opening bracket, a comma, `=` or `:`, or after a word of Python that
is not a value, such as `return`. After a value (a name, a number, a text, a literal, a
closing bracket, `...`, `None`, `True` or `False`) it is a subtraction: `a - 3dB`. Comments
and line ends inside brackets are passed over when looking back, so a minus that opens a
line inside brackets is a subtraction when a value ends the line before. The sign may stand
apart from the number by spaces on the same line: `x = - 3dB` is one literal. A minus on the
line before is never taken. A word of a header of section 8 (`where`, `until`, `timeout`,
`every`, `when`, `for`, `per`, `revert_after` and the others) is no value: an expression
starts after it, so a minus there is a sign, as at the start of any expression:
`for d in links where -3dB < d.margin:`, `alert when -70dBm > rx for 1min:`. So it is after
`where` in a comprehension (8.1.5). A variable named `where` stays a variable: in
`x = where - 3dB` the minus is a subtraction.

4.2.5 A value its type does not allow, such as `0W` for a `Power`, is an error at the literal.

### 4.3 Prefixed texts

4.3.1 A prefixed text is one of five words followed at once by a quoted text on one line.
The quotes are `"` or `'`. The text holds no backslash.

| Form | Type |
|---|---|
| `ip"..."` | `IP`, or `Net` when the text holds a `/`. IPv4 and IPv6 |
| `mac"..."` | `MAC`, in any of its written forms |
| `intf"..."` | `Intf` |
| `vlan"..."` | `VlanSet` |
| `time"..."` | `ClockTime`, as `HH:MM` |

4.3.2 An IPv6 address is written only so: `ip"2001:db8::1"`. There is no bare IPv6 literal.

4.3.3 A text that is not valid for its type is an error at the literal.

### 4.4 Where a literal is read

4.4.1 A literal is read anywhere an expression of Python may stand: after `=`, inside
brackets, in a list, as an argument, in a field of a class, in the braces of an f-string or
of a template string (2.3.1).

4.4.2 A literal is checked when the file is read, before the type check and before the
program runs. A file with a wrong literal does not run.

```bogo
core: IP = 192.0.2.1
lan: Net = 192.0.2.0/24
gw: IfAddr = 192.0.2.1/24
link: Rate = 20Mbps
low: Power = -18.5dBm
v6: Net = ip"2001:db8::/32"
print(core in lan, gw.net == lan, link, low, v6.version, [1s, 250ms])
```

## 5. The structure of a program

### 5.1 The top of a file

5.1.1 The top of a file holds only: the edition line; a describing text as the first
statement; imports; classes. A comment stands anywhere.

5.1.2 Every other statement at the top of a file is an error: `code must be inside a class`.
An `on` block at the top gets the message of 8.10.3 in its place.

### 5.2 The body of a class

5.2.1 The body of a class holds only: a describing text as its first statement; `...`;
`pass`; fields, with or without a written type; methods; classes; `type` aliases; `rule`
blocks (8.9); `on` blocks (8.10).

5.2.2 Every other statement in the body of a class is an error: `this line cannot stand in
the body of a class`. The rule holds for every class, wherever it is written.

5.2.3 Inside a method, every statement of Python and every statement of section 8 is
allowed, but `on`.

### 5.3 Where a program starts

5.3.1 The start class of a file is the class at its top whose name matches the name of the
file. Only letters and digits are compared, without regard to case: `link_check.bogo`
matches `class LinkCheck`.

5.3.2 A program starts in the method `main` of the start class, written exactly so:

```
    @staticmethod
    def main(args: list[str]) -> None:
```

5.3.3 `args` holds the words given after the name of the file on the command line.

5.3.4 When a program runs, the file is read from top to bottom first: the fields of every
class get their values, the rules are registered and the listeners open. Then `main` is
called. A file that is imported is read the same way and its `main` is not called.

5.3.5 A start class with its `main` is asked only of a file that is run. A file that is
checked or imported may be a library with no start class.

```bogo
edition 2027
"""Says which hosts answer."""


class Page:
    hosts: list[IP] = [192.0.2.1, 192.0.2.10]

    @staticmethod
    def main(args: list[str]) -> None:
        for h in Page.hosts:
            print(h, tcping(h, 22))
```

### 5.4 Tests

5.4.1 A test is a method whose name starts with `test_`, in a class whose name starts with
`Test`, at the top of a file.

5.4.2 A test takes `self` only. Each test runs on a new object of its class. Tests run in
the order they are written.

5.4.3 A test contacts nothing: every built-in command that would reach the network answers
from saved answers, or fails the test.

## 6. Types

6.1 Every value has a type that is known before the program runs. The type check runs
before every run. A program with a type error does not run.

6.2 Every method states the type of each input and of its result. `self` and `cls` take no
type. `__init__` may leave out `-> None` when one of its inputs has a type.

6.3 A variable has one type. It takes the type of its first value, or the type written on
its first line: `rows: list[str] = []`. A later value of another type is an error. One case is
as in Python: a variable that holds a `float` takes an `int`.

6.4 No value may have an unknown type. The type `Any` may not be written.

6.5 A value that comes from Python code with no types gets its type on the line where it
enters, in a method: `count: int = json.loads(text)`. That line is tested when the program
runs: a value of another type stops the program there. For a container such as `list[int]`
only the container is tested, not what it holds.

6.5.1 A package with no types is used through its name as through `from`. After `import pkg`,
`import pkg as p` or `import pkg.sub`, these lines are right: `a: str = pkg.func(...)`,
`n: int = pkg.CONST`, `f: Untyped = pkg.func`, `c: Untyped = pkg.connect(...)`,
`n: int = pkg.sub.func(...)` and `m: Untyped = pkg`. A value read from the package with no
type where it enters is refused, as in `print(pkg.func(...))`, and so is a chain such as
`b: str = pkg.connect(...).read_banner()`: the object gets its own line. See 13.17.

6.6 An object of a package with no types is declared `Untyped`. It may be called, read
from, written to, indexed, looped over and used in a `with` block. Each result gets its type
on a line of its own, by 6.5: after `t: Untyped = lib.make()`, the line `n = t.count()` is an
error, and `n: int = t.count()` is right. A result may be declared `Untyped` in its turn, to
leave it unchecked on purpose. What is done with an `Untyped` object is not checked before
the run.

6.6.1 The same holds for an `Untyped` object reached through the type of a value, not through
its name: an item of a `list[Untyped]`, a value of a `dict[str, Untyped]`, a name of an
unpacking, a result on such an item, and a container of them with no written type, such as
`both = [t, t]`. In edition 2027 such a line gets a warning, `this result has no type yet`,
with the same hint and one more line: `In the next edition this is an error.` A line that the
rule by name of 6.6 finds, as `n = t.count()` above, stays an error. See 13.6.

6.7 A value that may be `None` (a type written `T | None`) is tested before it is used as
a `T`.

6.8 The types of the literals, and every built-in type, are ordinary classes. Each can be
made while the program runs. An address type is made from one text: `IP("192.0.2.1")`,
`Net("192.0.2.0/24")`. A quantity is made from a number and the text of its unit:
`Rate(20, "Mbps")`. A wrong text then raises `ValueError`, with a message that says what is
wrong.

6.9 The check also refuses four forms of Python.

- `global` in a method. The top of a `.bogo` file holds no variables (5.1), so `global` names
  nothing. The message stands on each line that uses the name: `the name count is not known
  here`.
- A function type with `...` for its inputs, such as `Callable[..., int]`: it holds the type
  `Any` (6.4). The message is `a type that takes any value cannot be written`.
- A type written on an attribute of another object: `p.y: int = 3`. A type may be written on
  an attribute of `self` only.
- A relative import, `from . import other`, in a file checked outside a project.

## 7. Quantities and addresses: what may be done with what

7.1 A quantity of one type never becomes another type by itself.

7.2 The operations between quantities. Anything not in this table is an error before the
program runs.

| Operation | Result |
|---|---|
| `X + X`, `X - X`, for `Rate`, `Duration`, `Distance`, `Size`, `Frequency`, `Wavelength`, `Percent`, `Traffic`, `PacketRate`, `Gain` | `X` |
| `X * number`, `number * X`, `X / number`, for every quantity but `Power` | `X` |
| `-X`, for every quantity but `Power` | `X` |
| `X / X`, for every quantity but `Gain` and `Power` | `float` |
| `X < X`, `<=`, `>`, `>=` | `bool` |
| `Rate * Duration`, `Duration * Rate` | `Size` |
| `Size / Duration` | `Rate` |
| `Size / Rate` | `Duration` |
| `Power - Power` | `Gain` |
| `Power + Gain`, `Gain + Power`, `Power - Gain` | `Power` |
| `Power + Power` | An error. `combine(a, b)` adds two power levels |

7.3 `==` and `!=` are allowed between any two values. A quantity or an address is never
equal to a value of another type. Between two values of Python, `==` is as in Python.

7.3.1 When the two sides of `==`, `!=`, `in` or `not in` are of two kinds that are never
equal, the check gives a warning. The kinds are the types of the literals of section 4, each
on its own, a number and a text. So `20Mbps == 5s` gets `this is always False: a Rate is
never equal to a Duration`, with the hint `Compare two values of the same kind.` and the line
`In the next edition this is an error.` For `!=` and `not in` the words are `this is always True`. A quantity against a
plain number is such a case too: `t == 300`, with `t` a `Duration`, gets `this is always
False: a Duration is never equal to a number`. For `in`, the left side is compared with the
items of the right side: `a Duration is never in a list of Rate`. A class made from a quantity
has the kind of that quantity. The program runs, and the result does not change.

7.4 A size counts bytes and a rate counts bits: `100MB / 10s` is `80Mbps`.

7.5 Where no check runs before the line (in `bogo shell`, or on a value from an `Untyped`
object), an operation that 7.2 does not allow raises `TypeError` when the line runs.

7.6 `IP in Net` is a `bool`. An `IP` takes no arithmetic with a `float`.

```bogo
print(1Gbps + 500Mbps, 100MB / 10s, 20Mbps * 1min, 1GB / 100Mbps)
print(-18.5dBm - -21dBm, -18.5dBm + 3dB, combine(-10dBm, -10dBm))
print(20Mbps == 5s, 12.4km / 3.1km, 192.0.2.7 in 192.0.2.0/24)
```

## 8. Statements

Bogolang adds ten statements. Each has a header, which starts a line. A header may be
continued as any Python line (8.0.4).

8.0.1 A word of a statement is special only in its place in that statement. Anywhere else
it is an ordinary name: `every = 3` and `watch(x)` are plain Python. So is `watch` followed by
`and`, `or`, `if`, `is`, `in` or `not in`: `watch and ready`, `watch in seen`.

8.0.2 Inside a header, a word such as `where`, `parallel`, `timeout`, `every` or `per` is
read as part of the statement only where it stands between the end of one value and the
start of the next, outside brackets.

8.0.3 In the forms below, capitals stand for an expression, and square brackets for a part
that may be left out. `DURATION` is an expression of type `Duration`. A part of the wrong type
is an error that names the statement and the part: `the timeout of wait until wants a
Duration, got a number with no unit`. A condition, or a test of `verify` or of a rule, that is
not true or false is one error: `the condition of wait until must be true or false, but this
one is an int`. A header with a word and no value after it is an error. After `every` of
`retry` and `wait until`, `timeout` of `wait until` and `for` of `watch`, the message names
the missing part: `retry needs a time after every`.

8.0.4 A header may run over several lines as any Python line does: inside brackets, or with a
backslash at the end of a line. It is one header, read as if it stood on one line. The first
word of a statement is special only as the first word of a logical line. No word of a
statement is special inside a text, a comment or brackets, but `where` in a comprehension
(8.1.5). A bracket may follow the first word of a header, as in `retry (3) every 5s:`.

8.0.5 A statement of this section keeps its logical line to itself. Its block starts on the
next line, never after the colon on the same line, and no `;` joins it to other code:
`retry 2: print(x)`, `wait until ready() timeout 5s; print(x)` and
`if ok: wait until ready() timeout 5s` are errors. The message names the statement, as
`retry keeps its line to itself`.

### 8.1 `for ... where ... parallel`

```
for TARGET in ITEMS [where CONDITION] [parallel NUMBER]:
    block
```

8.1.1 `where` runs the block only for the items for which `CONDITION` is true.

8.1.2 `parallel NUMBER` runs the block for up to `NUMBER` items at the same time. A variable
given a value in the block belongs to that one run. An error in one run stops that run only;
`last_failures()` gives the items that failed.

8.1.3 `break` and `return` in a parallel block are errors. `continue` skips the item.

8.1.4 A name given a value in a parallel block, and read in the same method on a line after
the loop with no new value given to it between the end of the loop and that line, gets a
warning at that reading: `"NAME" is read after the parallel loop of line N, but the value
its block gave it is not kept`. After the loop such a name is as it was before the loop, or
has no value. A value is given by an assignment, also an annotated or an augmented one, the
name of a `for` or of `with ... as`, `:=`, an import, a `def` or a `class`, `except ... as`,
a capture of `match`, and by the loop's own name. One warning is given for each such name
and loop, at its first reading. Only certain cases are warned: a list from outside that the
block adds to, a field set on an object, a reading in a `lambda` or a nested `def`, and a name
given a new value anywhere between the loop and the reading, even on one branch of an `if`,
get none. A `nonlocal` name of the block gets none: the run keeps the value of one of the
runs. `global` names nothing in a `.bogo` file, and the check refuses the name (6.9). It is a
warning in edition 2027, so a program that ran keeps running; the next edition makes it an
error (12.2, 13.4).

8.1.5 In a comprehension or a generator expression, `where CONDITION` may stand where
`if CONDITION` may, after a `for ... in ...` clause, and means the same:
`[d.name for d in devices where d.role == "core"]`. `where` is the word only when it stands
right after a value (a name, a number, a text, a literal, a closing bracket), inside the
brackets of the comprehension, after the `in` of its `for` clause at the same depth. `where`
and `if` may both stand, each more than once. Anywhere else `where` is an ordinary name:
`[x for x in where]`, `[x for x in xs if where]`.

8.1.6 `parallel` in that same place is an error: a comprehension gives one value, and its
turns cannot run at once.

8.1.7 A parallel loop has no `else`. When one follows it, the program leaves that block out
and does not run it, and the check gives a warning at the word `else`: `the else block of a
parallel loop is not run`. It is a warning in edition 2027, so a program that ran keeps doing
what it did; the next edition makes it an error (12.2).

### 8.2 `wait until`

```
wait until CONDITION timeout DURATION [every DURATION]
```

8.2.1 It is one line with no block. `CONDITION` is tested again and again, every 5 seconds
or every the time after `every`, until it is true.

8.2.2 When the timeout passes first, `BogoTimeout` is raised.

8.2.3 `timeout` is required. Without it the line is an error.

### 8.3 `retry`

```
retry NUMBER [every DURATION]:
    block
```

8.3.1 The block runs. If it raises an error it runs again, up to `NUMBER` runs in all, with
the pause of `every` between two runs. After the last run the last error is raised.

8.3.2 A `change` block (8.8) inside a `retry` block is an error.

### 8.4 `every`

```
every DURATION:
    block
```

8.4.1 The block runs, the program waits until `DURATION` has passed since the start of that
run, and the block runs again, until the program is stopped or the block uses `break`.

### 8.5 `only between`

```
only between TIME and TIME ZONE:
    block
```

8.5.1 Each `TIME` is a `ClockTime`. `ZONE` is a plain name such as `UTC`, or a quoted name
such as `"Europe/Paris"`. The short names are `UTC`, `GMT`, `WAT`, `CET`, `CAT`, `SAST` and
`EAT`. Each is a fixed offset from UTC, with no summer time. A place with summer time is
written by its name in the zone database, `Region/City`, as `"Europe/Paris"`. The zone is
checked when the program runs, not by the check: an unknown zone raises `ValueError` there,
also in a dry run.

8.5.2 The block runs when the time of day in that zone is inside the window. A window may
cross midnight. A window whose start and end are the same time is never open. Outside the
window `BogoWindowError` is raised.

8.5.3 In a dry run (`--dry`) the block is skipped outside the window, with a line that says
so, and no error.

### 8.6 `watch`

```
watch EXPRESSION every DURATION [for DURATION]
```

8.6.1 It is one line with no block. The value of `EXPRESSION` is worked out again each
period and shown, until the program is stopped or the time after `for` is over.

### 8.7 `alert when`

```
alert when CONDITION for DURATION [per KEY] [as NAME]:
    block
```

8.7.1 The block runs once when `CONDITION` has been true for `DURATION`, and once when it
is false again. `NAME` is an `Alert`, which says which of the two it is.

8.7.2 An `alert when` stands inside an `every` block. Outside one it is an error.

8.7.3 Inside a loop it needs `per KEY`, so that each item has its own memory. Without `per`
it is an error.

8.7.4 A `change` block inside the block of an alert is an error.

### 8.8 `change on`

```
change on DEVICE [revert_after DURATION] [as NAME]:
    apply:
        device lines
    rollback:
        device lines
    verify:
        tests, one per line
```

8.8.1 A change block holds the sections `apply`, `rollback` and `verify`, in this order, and
nothing else. A section header is its word and a colon on a line of its own; a comment may
follow it. A comment on a line of its own inside the block, indented no deeper than the
section headers, is refused as a line that is not a section: put the comment after a section
header instead.

8.8.2 **A change with no `rollback` section, or with an empty one, is an error.** A change
with no `apply` lines is an error. A change with no `verify` gets a warning.

8.8.3 The lines under `apply` and `rollback` are device text, not Bogolang: an address in
them stays text. `{EXPRESSION}` in such a line puts a value into the line; the expression is
Bogolang and is checked. A real brace is written twice: `{{` and `}}`.

8.8.4 Each line under `verify` is one expression that is true or false. The name `show` is
there for it: `show(COMMAND)` gives the output of a show command on the device.

8.8.5 Meaning: the `apply` lines are sent; then each test of `verify` is made; if a line is
refused by the device or a test is false, the `rollback` lines are sent and an error is
raised. Leaving configuration mode after the `apply` lines counts as one of them: when the
device refuses it, the session fails there, or the prompt after it still shows configuration
mode, the `rollback` lines are sent and an error is raised. A refusal the device prints before
the echo of a line, which cannot be tied to one line, stops the `apply` lines or the `rollback`
lines there as a refused line does; before the line that opens configuration mode it only warns. When the device does not open configuration mode, or the session fails or the program
is stopped while it is opened, no `apply` line was sent, so no `rollback` line is sent, and
nothing else is sent either: an error is raised, or the stop goes on. Configuration mode is open only when the prompt after the
line that opens it is the top of configuration mode (`NAME(config)#`); a place inside, such as
`(config-if)`, is a refusal. When a refused `end` left the device at that top, and that prompt
is the last thing read on the session, the `rollback` lines are sent without opening
configuration mode again. A stop while the change is confirmed
sends no `rollback` line: the device's timer takes the change back. When the stop came after the
confirmation was written, or the confirmation gets no answer in time, or the session failed after
it was written, the error says the device may have taken it. So does a confirmation that the
device answers with words: it counts as taken only when its answer, log messages apart, is empty
or one of the answers known to mean so. When the session fails at an `apply` line after it was
written, the error says the device may or may not have taken that line; when it was never
written, the error says it could not be sent. When the device refuses the backup read, the change
stops before any line is sent and no backup is written: a refusal is no backup (an exception of
12.2). When the device
answers the line that sets its timer with a prompt that is not the top of configuration mode, and
no refusal mark, the error says the timer may be set. A `verify` read or the backup read cut by a
stop keeps its line in the run record. An
`apply` or `rollback` line after which the prompt is no longer one of configuration mode stops
that part there, as a refused line does, and no `end` follows it. A prompt with a part in
brackets (`R1(config-if)#`, `R1(dhcp-config)#`) is one of configuration mode; only a prompt with
none (`R1#`, `R1>`, `fw1/ctx#`) is outside it. A stop during the `rollback` lines says how many of them were sent, and
nothing more is written on the session after it; a second stop before the `rollback` lines start
means none is sent. Both are said on the error output, and the stop goes on. When the `rollback`
lines do not all go in, the error says how many were sent, or that none could be; when they all
went in and leaving configuration mode after them failed or was refused, the error says that, and
`rolled_back` is true. A stop while the session of a failed change is closed writes the error's
sentence on the error output first, then goes on. With `revert_after` on IOS and IOS-XE, the time
since the line that sets the device's timer is read before every line the change would write
after it, and again after the session had to find its prompt; when less than 30 seconds of the
timer are left, nothing more is written but the one line that leaves configuration mode, no
further `rollback` line is sent, and an error is raised with `rolled_back` false. When all the
`rollback` lines were already sent and only their `configure confirm` is left, it is not sent,
and `rolled_back` is true. The time counted is the larger of the steady clock and the wall clock,
so a computer that sleeps during a change does not hide time. On IOS, IOS-XE, ASA
and NX-OS the answer to a line of a change ends at a prompt followed by a quiet of one second;
the quiet counts from the later of the last text and the first prompt after the line's echo;
what comes in that quiet belongs to the line, the channel is read once more before the wait
ends, and the last prompt is the one that counts. After that prompt, empty rows and log messages
may follow in any order. A log message, a prompt drawn again and the line drawn again do not
start the quiet again. A log message is `%NAME-DIGIT-NAME:` with only a time stamp in front: a
zone name may stand only right after a clock time. A device
session opened outside a change block is read-only.

8.8.6 In a dry run (`--dry`) the lines that would be sent are shown and nothing is sent.

8.8.7 On IOS, IOS-XE, ASA and NX-OS a refused `rollback` line does not always stop the rollback.
The indentation of the `rollback` lines says where each line belongs: to the nearest line above
it that is less indented. The device says where it is by the bracketed part of its prompt; the
name in front of it is never compared. The rules:

- A refused line with lines indented under it: those lines are not sent, and the rollback goes on.
- A refused line that is the last of its block goes on too. A refused line followed by a line at
  its own level stops the rollback, unless the refused line starts with `no` or `default`.
- A line that opens nothing, though lines are indented under it, has those lines not sent.
- After a refused or skipped line, a line at the first level is sent at the top of configuration
  mode: Bogolang sends `exit` until the prompt shows the top, each one checked and recorded, at
  most one less than the number of levels of the rollback. An `exit` written at the first level
  takes the place of the last of them; when the device already stands at the top it is not sent.
- After a refused line that goes on, the next line of its block is sent only when the prompt
  shows the place of the line it belongs to; otherwise the rollback stops.
- An `exit`, or a line that starts with `exit-`, written as the last line of its block and after
  which the device stands one place further out, is a plain line.
- The rollback stops when a prompt does not fit what the indentation says: a refused line after
  which the prompt is neither the one before it nor the top; a taken line that ran in a place
  further out; a line after a refused or skipped line that belongs to an outer place; an `exit`
  that does not bring the device to the top; a line with no command (empty, or starting with `!`)
  that is refused or moves the device; a prompt that is not known. Once a line in a place is
  followed by lines at its own level, the first refused line after it stops the rollback.
- A tab in the indentation, a line with no line above it to belong to, or uneven indentation make
  the whole rollback run as before: it stops at its first refused line.

The error says how many `rollback` lines went in, how many the device refused (naming the first)
and how many were not sent. `rolled_back` is true only when every `rollback` line was taken and no
stop came. After a refused or skipped line no `configure confirm` is sent: the device's own timer
brings back its configuration of before the change. A replay reads no prompt, and its rollback
goes as before. On Junos a refused `rollback` line stops the rollback: the draft is emptied and
nothing is committed. On Junos a session lost or a stop while a `commit` is sent may have made it:
the error, or the sentence written for a stop, says so. A stop while Bogolang leaves configuration
mode on Junos writes the sentence of the ending the change had reached, once, then goes on.

8.8.8 `bogo check` gives warnings, never errors, for the `rollback` lines of a change: a line that
opens a place with nothing indented under it and a line at its own level after it, unless that
line also opens a place or starts with `no` or `default` (a first-level line opens a place when it
starts as `interface`, `router`, `vlan` and the like; a line below another line only when it
starts with `address-family` or `class`); a tab in the indentation, or uneven indentation, at the
first line of each. A line that starts to the left of the first line of its section is an
error of the check. A line that a placeholder fills with several lines is not seen by the check.

8.8.9 `as NAME` stands last in the header and names the result of the change, a `Change`. NAME is
one plain name. Each of these is an error, the first that holds: no plain name after `as`, or a
name followed by a sign, a number or a text (`as needs one plain name`); a name followed by more
words (`as comes last in change on`); the name `show` (`show is the name a verify line reads the
device with`); a name that starts with `__bogo_` (`a name that starts with __bogo_ belongs to
Bogolang`); NAME written in the device expression or in the time after `revert_after`, at any
depth of brackets and in the braces of an f-string, but after a dot or as the name of a keyword
argument, written after `(` or `,` inside round brackets and followed by `=` (`the name after as is
also used in this header`). A lambda parameter or a comprehension variable of that name there is
refused too, but a lambda parameter with a default, which has the form of a keyword argument. A change with `as` inside `retry`, `alert when` or
`on` is refused as any change is.

8.8.10 NAME is bound before the device expression is read, and stays bound after the block, as a
name a `with` binds. While the `apply` and `rollback` sections are read its `state` is `new`; in a
`verify` line it is `applied`, with the lines made so far. When the device expression or the
checks of the header fail, NAME is `not made` with the error's words in `why`, and its `device` is
`None` only when the device expression itself failed; the error goes on as without `as`. A failed
change still raises `ChangeError`, and in `except ChangeError as e:` around it `e.change is NAME`.
A stop raises no `ChangeError`: read NAME in a `finally`. `state` is one of `new`, `dry`,
`applied`, `done`, `rolled back`, `not rolled back`, `not made`, `not confirmed`, `in doubt`;
`timer` one of `none`, `runs`, `confirmed`, `unsure`.

8.8.11 `NAME.lines` gives the rows of the change, each a `ChangeLine` with `section`, `text`,
`state`, `kind`, `answer`, `said`, `why`, `own`, `prompt`, `start` and `lasted`. A `Change` and a
`ChangeLine` are read-only, and each read of `lines`, `applied` or `warnings` gives a new list.
`refused` is one text, the `apply` line the device refused, or "". `warnings` holds the program's
own lines the device took with a warning, so `not NAME.warnings` can be a `verify` line.
`ChangeError.change` gives the same result, whether or not the header has `as`; on a `ChangeError`
no change block raised, reading it is an error. A copy of a `ChangeError` holds the same result; a
`ChangeError` sent to another process (with `pickle`) keeps its words, `device` and `rolled_back`,
and reading its `change` there is an error that says the result stayed behind.

8.8.12 In a dry run NAME is `dry`, and its `lines` are the lines the dry run shows, each `not
sent`. In a replay the lines are taken with no answer and no prompt, and the reads give their saved
answers.

### 8.9 `rule`

```
rule "NAME" for DEVICE_NAME [where CONDITION]:
    tests, one per line
```

8.9.1 Each line of the block is one expression that is true or false, on one line. A rule
holds no blocks. A rule with no test is an error.

8.9.2 In a test, `DEVICE_NAME` is the device, `config` its configuration and `show` its show
commands. `audit(...)` runs the rules and gives what failed.

8.9.3 A rule stands in the body of a class or in a method.

### 8.10 `on`

```
on KIND [port NUMBER] [address IP] from SENDERS [matching TEXT] [as NAME]:
    block
```

8.10.1 `KIND` is `syslog`, `trap` or `netflow`. The block runs for each event received from
one of `SENDERS`. `NAME` is the event: a `SyslogEvent`, a `Trap` or a `Flow`.

8.10.2 `matching` keeps the events that hold `TEXT` (syslog), or whose OID is `TEXT` or lies
under it (trap): `1.3.6.1.6.3.1.1.5` keeps `1.3.6.1.6.3.1.1.5.3`, not `1.3.6.1.6.3.1.1.50`.
`on netflow` takes no `matching`: it is an error.

8.10.3 An `on` block stands in the body of a class only. Anywhere else it is an error. Its
listener opens when the class is read, before `main` (5.3.4).

8.10.4 A `change` block inside an `on` block is an error.

```bogo
edition 2027


class Page:
    devices: list[Device] = [Device(name="core-sw1", ip=192.0.2.1, platform="iosxe")]

    rule "no telnet on the vty lines" for d where d.role != "server":
        not config.has("transport input telnet")

    on syslog port 5514 from devices matching "UPDOWN" as e:
        print(e.received, e.device, e.message)

    @staticmethod
    def main(args: list[str]) -> None:
        for d in Page.devices where d.platform == "iosxe" parallel 4:
            print(d.name)
        wait until tcping(192.0.2.1, 22) timeout 2min every 10s
        retry 3 every 5s:
            print(ping(192.0.2.1, count=2))
        only between time"22:00" and time"04:00" UTC:
            change on Page.devices[0]:
                apply:
                    vlan 30
                     name users-{len(args)}
                rollback:
                    no vlan 30
                verify:
                    "30" in show("vlan brief").text
        every 1min:
            for d in Page.devices:
                r: PingResult = ping(d.ip, count=4)
                alert when r.loss > 5pct for 3min per d.name as a:
                    print(d.name, "raised" if a.raised else "cleared")
```

## 9. Built-in names

9.1 Every `.bogo` file has the built-in names with no import. They are listed, each with
its signature and its meaning, in [reference.md](reference.md), which is made from the code.
`bogo doc NAME` prints one entry.

9.2 A file may give a built-in name a meaning of its own, as it may with a built-in of
Python. Inside that file its own meaning wins.

9.3 One case is not allowed: a file that defines, at its top, its own class with the name of
the type of a literal, such as `Net` or `Power`, cannot also write that literal. A class of
that name inside another class does not hide the type.

## 10. Checking and running

10.1 A program is never compiled ahead. Each time, it is read (sections 3, 4, 8), checked
(sections 5, 6, 7), then run. The three stages are in this order, and a stage with an error
stops the next.

10.2 `bogo check FILE` does the first two stages. Its exit code is 0 with no error, 1 with
errors, 2 when the check could not be made.

10.3 An error names the file, the line, the column, what is wrong, and where it helps, what
to write. A warning does not stop the run. Its place is exact: it runs from the first to the
last character of what the message is about, which may be a literal, an expression, or a
header from its word to its colon; it never stands on another line than the mistake and never
runs past the end of a line. Columns count characters. The terminal shows the first line of the
place with marks under it, to the end of that line when the place goes on. The marks under a
line of a run-time error stand under the same characters. One exception: the two messages of
the structure of a file on a line of Python, `code must be inside a class` (5.1.2) and `this
line cannot stand in the body of a class` (5.2.2), stand on the first word of the line only,
such as `x` of `x = 1` or `print` of `print("hi")`.

10.4 A file is checked together with the `.bogo` files it imports.

10.4.1 An import of a package that is not installed is an error at the line of the import.
An import inside a `try` that catches `ImportError` is left to the program.

10.5 `bogo run [OPTIONS] FILE [WORDS]` checks and runs. The options of `bogo` stand before
the file. Every word after the file is given to the program (5.3.3).

10.6 A word after the file that is an option of `bogo`, such as `--replay` or `--dry`, is
refused and nothing runs: there it would not be applied, and a run meant to use saved
answers would be a live one. The program gets such a word when it stands after `--`. The
`--` itself is not given to the program.

10.7 A line that Python itself warns of, such as `x = 1if ok else 2`, passes the check with a
warning at that line: `Python warns about this line: invalid decimal literal`, with the hint
`The line works today. A later Python may refuse it.` The warning stands on the line without
its indentation, since Python names no column. The run does not say it again.

10.8 In a project whose `bogo.toml` holds `strict_host_keys = true` under `[project]`, a call
of the built-in `ssh` whose `strict` is the literal `False`, written `strict=False` or as the
third argument, is an error at that argument: `this project checks host keys (strict_host_keys
= true in bogo.toml), so strict=False is refused`, with the hint `Remove strict=False: every
session of this project checks host keys.` `strict=True`, a call with no `strict`, and a value
that is not the literal, such as `strict=flag`, pass the check. A call where the name `ssh`
has a meaning of its own (9.2) is not touched by this rule: the name is bound at the top of the
file (a class, an import), or in the function that holds the call or a function around it (an
argument, an assignment, an import, `with ... as`, `for`, `except ... as`, a `match` capture, an
inner `def` or `class`). A method named `ssh`, or a name bound in another function, does not
count. An import of the built-in itself, such as `from bogolang.device import ssh`, is the
built-in: the rule applies. When such a project runs, every
session that `ssh` opens checks host keys, whatever `strict` says, and so does every built-in
command that opens its own session and every `change` block on a `Device`
([devices.md](devices.md#host-keys)). Outside such a project nothing changes.

## 11. What is Python as it is

11.1 Inside a method: every expression and statement of Python 3.15.

11.2 Classes, with the limits of 5.2: inheritance, properties, static and class methods,
data classes, generics.

11.3 The standard library and every Python package, imported as they are. A package with
types is used with no more. A package with no types is used by 6.5 and 6.6.

11.4 A plain `.py` file beside a program can be imported. The rules of sections 5 and 6
hold for `.bogo` files only.

11.5 The types of Bogolang are ordinary Python objects, so a Python package can receive
them. `.to_python()` on an `IP` or a `Net` gives the object of Python's `ipaddress` module.

## 12. Editions and what is promised

12.1 A program that states an edition and passes the check keeps its meaning in every later
version of Bogolang.

12.2 A change that would alter what such a program does, or remove something it uses, comes
only in a new edition. The edition before it warns first. Six exceptions are written for
safety. A `change` block that went on without a backup it could fall back on now stops before
any line is sent, as when the device refuses the backup read (8.8.5). The device stays as it
was. On the platforms `ios`, `iosxe`, `nxos` and `junos`, a routing table that the device did not
prove to be the table of the vrf asked is an error, `VrfError`, not an empty table. On `nxos`,
`routes(d, vrf="all")` is refused with `VrfError` before anything is sent: its answer mixes the
routes of every vrf in one table, and a lookup in it could answer with a route of another vrf.
On `asa`, each `banner` line is one line, as the ASA writes it, and is searched like any other line.
Before, the lines after a banner line could be taken as banner text. They were then hidden from
`find`, `has`, `section`, `interfaces`, `hostname`, the device name that `load_config` gives, and the
audit rules. A rule that checks that a line is absent could pass on a configuration that holds that
line. A routing table read by `routes` or `snapshot` that Bogolang cannot read whole is an error,
`ValueError`, not a table that lacks routes. A log message inside the answer is left out of the
table, with a warning.
On `ios` and `iosxe`, an extended list line whose protocol is the number `0`, or a number written
another way than plain digits from 1 to 255, stops the access-list test with `AclError` when its
addresses match the question or cannot be read. Before, it was passed over for a `tcp`, `udp` or
`icmp` question, and a deny line could be skipped. A list built by hand with `Acl(...)` and no
platform is read the same way.

12.3 A new version may add built-in names, units and statements to an edition, as long as
no program that passed the check before changes its meaning. A file's own names win over new
built-in names (9.2).

12.4 The Python engine inside Bogolang may move to a newer Python. What 1.3 leaves to
Python then follows that version of Python, within what Python itself keeps compatible.

## 13. Limits of version 0.3.0

These are limits of the present version, not rules of the language. They are stated so that
nobody has to find them. Four limits of 0.1.0 were lifted in 0.1.1, and their numbers are not
given again: a header of section 8 on one line only (once 13.2, now 8.0.4), a minus that opens
a line inside brackets read as a sign (once 13.7, now 4.2.4), a literal inside the `{}` of an
f-string not read (once 13.1, now 2.3.1), and `where` read in the header of a `for` only (once
13.3, now 8.1.5).

13.4 A name read after a parallel loop that gave it a value gets a warning (8.1.4). In 0.1.0
the check said nothing of it. In edition 2027 it stays a warning, so that a program that
passed the check keeps passing (12.1). The next edition makes it an error.

13.5 Some messages are not yet in Bogolang's words:

- A message of the type check that no test of Bogolang foresaw is said after `the type check
  refuses this line:`, in the words of the type checker underneath, with the names of the
  types as Bogolang writes them.
- Two words of the type checker are left in messages: `Sized`, as in `len() wants a Sized for
  argument 1, got an int`, and `SupportsIndex`, in the messages of an index.
- A mistake of Python's syntax inside a line of Python is said in the words of Python's
  parser, after `this is not valid syntax:`, as `this is not valid syntax: invalid syntax.
  Perhaps you forgot a comma?`. When Python says only `invalid syntax`, the message is `this
  is not valid syntax`. A number, a space and a unit (`a unit is written right after its
  number: 5s, not 5 s`), a statement of section 8 that shares its line (8.0.5) and an edition
  line that is not the first have words of their own. Two shapes keep Python's words: a
  statement of section 8 that shares its line when its header runs over several lines, and a
  number whose unit stands on the next line inside brackets.

13.6 Rule 6.6 finds an `Untyped` object by its name, as an error. Rule 6.6.1 finds one by
its type, as a warning in edition 2027. Left over:

- A name that gets a value on two lines, as in the two branches of an `if`, is reported at
  the first line only.
- A value given to an attribute, as `self.first = things[0]`, is not looked at by 6.6.1.
- When the check finds an error by name, it stops there, and the warnings by type come at
  the next check.

13.8 There is no literal for an IPv6 interface address: `ip"2001:db8::1/64"` is refused as a
subnet whose host part is not zero. While the program runs, `IfAddr("2001:db8::1/64")` makes
one.

13.9 A literal in the braces of an f-string (2.3.3) needs a Python engine of version 3.12 or
newer, which takes a quote of the f-string inside its braces. A project set to an older
engine (`bogo engine use`) keeps the limit of 0.1.0 there: put the value in a variable first.

13.10 Where Python keeps the text of the expression in the braces, it keeps the text of the
written Python, not the text the engineer wrote. With `=` after the expression,
`f"{20Mbps=}"` shows `Rate(20, "Mbps")=Rate(20000000.0, "bps")`. In a template string,
`t"{20Mbps}"`, the expression of the interpolation is `Rate(20, "Mbps")`.

13.11 A number of Python's own forms with nothing after its prefix, such as `0x` or `0o`, and
a number followed by a letter of Python's number forms, such as `0xg` or `1e`, are read as a
number and a unit: `"x" is not a known unit`.

13.12 A line that ends with a backslash at the end of the file gets Python's words:
`this is not valid syntax: unexpected EOF in multi-line statement`.

13.13 When a run-time error is about the whole of its line, the terminal shows the line with no
marks under it, as Python does.

13.14 In `bogo shell` an edition line is not read: `edition 2027` there stops with Python's
`SyntaxError`.

13.15 The type checker does not know the parts of a template string: reading
`t"{20Mbps}".interpolations[0].expression` in a program is refused as `the type of this value
is unknown`, also on a line that writes its type.

13.16 A class made from a quantity, such as `class Uplink(Rate)`, is never equal to a value of
the quantity it is made from: `Uplink(20, "Mbps") == 20Mbps` is `False`, while `<` between the
two works. The check gives no warning there (7.3.1). Making the two equal would change what
`==` gives, so it can come only with a new edition. A side whose type is a choice of two
kinds, such as `Rate | Duration`, gets no warning either.

13.17 A part of a package with no types, taken with `from pkg import sub`, is not a module
for the check: `n: int = sub.func()` is refused as `the type of this value is unknown`. Write
`from pkg.sub import func`, or `import pkg.sub`, in its place (6.5.1).
