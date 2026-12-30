# The Bogolang language reference

Edition 2027. Bogolang version 0.4.0.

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
When the check already has an error at a place of a line, it looks at the text there: the longest
run of hex digits, `:` and `.` that holds the place or touches it, with a `/N` after it if there is
one. When that text is a valid IPv6 address or IPv6 network, the message of the error is `this is
not valid syntax. If this is an IPv6 address, write it in quotes after ip, for example
ip"2001:db8::1".` That holds for an error of the syntax and for an error of a unit or a MAC address
found in the same text: `x = fe80::20c:29ff:fe9c:1` and `x = 2001:db8:1a::1` get this message, not
the message of a unit. Text that is not a valid IPv6 address or network keeps its own message, as
`d = {1:2:3}`, `10:30:00` and `192.0.2.1:80:1`. A valid program gets no message: `a[1:2:3]` is a
slice and `aa:bb:cc:dd:ee:ff` a MAC address. This message is given by the check only (`bogo
check`, and so `bogo run`, `bogo test` and the editor); `bogo fmt` keeps its own message for the
same text.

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
there for it: `show(COMMAND)` gives the output of a show command on the device. In a change over
NETCONF there is no `show`: the check refuses it where it knows the target, and the run refuses it
everywhere.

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
sends no `rollback` line: the device's timer takes the change back, unless the device had already taken the confirmation. When the stop came after the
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
stop keeps its line in the run record; on `junos`, a `verify` read that still waits for the answer
of the read before it was not sent, and has none. An
`apply` or `rollback` line after which the prompt is no longer one of configuration mode stops
that part there, as a refused line does, and no `end` follows it. A prompt with a part in
brackets (`R1(config-if)#`, `R1(dhcp-config)#`) is one of configuration mode; only a prompt with none (`R1#`, `R1>`, `fw1/ctx#`) is outside it. A stop during the `rollback` lines says how many of them were sent, and
nothing more is written on the session after it; a second stop before the `rollback` lines start
means none is sent. A stop before the first `apply` line was sent sends no `rollback` line, and a timer that was already set runs on. A
block with no `verify` section follows the same rules. When the `rollback` lines were about to start because of a failure, one stop is enough to cut them, and the error says that none was sent. Both are said on the error output, and the stop goes on. When the `rollback`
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
so a computer that sleeps during a change does not hide time.
On `junos` every change has a timer. The time since the sending of `commit confirmed` is read
before the confirming commit and after its answer, before the first `rollback` line and
before their commit. After the last `rollback` line the device is asked what would change;
when it shows no difference, nothing is committed and an error is raised. When a read of
`verify` got no answer, that answer is read first, for up to 30 seconds; when it does not
come, no `rollback` line and no `commit` is sent. A confirming commit answered after the
timer's time is an error that says the change may be confirmed.
DEVICE is a `Device` or an open session of `ssh`. On `junos` it may also be an open session of
`netconf`, over IPv4 or IPv6, and the rules of `junos` above hold. There each line is one request. A
line that starts with `insert` or `annotate` is refused before anything is sent. When the device shows
that the `apply` lines change nothing, no commit is sent, and `NAME` is `done` when the tests are true.
After an ending that leaves the change to the device's timer the session is closed.
On IOS, IOS-XE, ASA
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
Bogolang`); NAME written in the device expression or in the time after `revert_after`, inside any
number of nested brackets and in the braces of an f-string, but after a dot or as the name of a keyword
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
on syslog tcp port NUMBER [address IP] from SENDERS [matching TEXT] [as NAME]:
    block
```

8.10.1 `KIND` is `syslog`, `trap` or `netflow`. The block runs for each event received from
one of `SENDERS`. `NAME` is the event: a `SyslogEvent`, a `Trap` or a `Flow`. `netflow` hears
NetFlow version 5 and 9, IPFIX and sFlow version 5 (8.10.7).

8.10.2 `matching` keeps the events that hold `TEXT` (syslog), or whose OID is `TEXT` or lies
under it (trap): `1.3.6.1.6.3.1.1.5` keeps `1.3.6.1.6.3.1.1.5.3`, not `1.3.6.1.6.3.1.1.50`.
`on netflow` takes no `matching`: it is an error.

8.10.3 An `on` block stands in the body of a class only. Anywhere else it is an error. Its
listener opens when the class is read, before `main` (5.3.4).

8.10.4 A `change` block inside an `on` block is an error.

8.10.5 Without `address` a listener hears IPv4 and IPv6. With an IPv4 `address` (also `0.0.0.0`)
it hears IPv4 only; with an IPv6 `address` (also `::`) IPv6 only. A link-local `address` is a
`ValueError` when the listener starts, and so is an `address` with a zone, even under `--replay`.
An `address` in the mapped form is its IPv4 address. An IPv4 sender is always an IPv4 `IP`, never
`::ffff:a.b.c.d`, and a link-local sender is its address without a zone. A `from` entry or a
device address with a zone is a `ValueError` when the listener starts. `0.0.0.0/0` is every IPv4
sender; `::/0` is every IPv6 sender.

8.10.6 `on syslog tcp` hears syslog over TCP. The word `tcp` is special only right after `syslog`.
With `tcp`, `port` is required, since makers send syslog over TCP to different ports: a header
without it is an error, `on syslog tcp needs a port`. `on trap tcp` and `on netflow tcp` are errors
(`on trap takes no tcp`). A peer that `from` does not accept is closed at once. Each connection is
cut into messages as RFC 6587 says, frame by frame: a frame that starts with a digit is octet
counting (a length, a space, the message), one that starts with `<` ends at a line feed; an empty
line between such messages is skipped. A frame of
another form, a length of more than 5 digits or above 65 535, a message longer than 65 535 bytes,
or a message that has started and not ended within 30 seconds ends its connection. A UDP and a TCP
listener may use the same port number. Under `--replay` a TCP listener reads
`listen/syslog-tcp.txt`. In a message of the RFC 5424 form with no Cisco code, `.code` and
`.mnemonic` hold its message id; a message id of `-`, or one with a character that is not
printable ASCII, leaves them empty; a longer one than RFC 5424 allows is kept. This holds for UDP too.

8.10.7 `on netflow` also hears sFlow version 5, on the same port: the first bytes of a datagram tell
which it is. Each flow sample whose sampled header holds an IPv4 or IPv6 packet is one `Flow`: one
sampled packet, with `.packets` 1, `.bytes` the length of the IP packet its header states (the
frame length of the sample when that header says 0), `.tos` the whole byte of the sampled header,
and `.start`, `.end` and `.next_hop` `None`. The first raw header record of a sample that holds an IP
packet gives the `Flow`. Counter samples, frames that are neither IPv4 nor IPv6, an IP header cut
short inside an Ethernet frame, and records of other kinds give nothing and count nothing; a
datagram with a length or count that does not fit, or a sampled header that cannot be read, counts
1 in `.unreadable`. `.in_if` and `.out_if` are 0 when the sample gives no single interface number.
`.exporter` is the sender of the datagram, not the agent address written inside it.
`.sampling_rate` is N when the exporter took one packet in N (sFlow, and the header of NetFlow
version 5), and 0 when it did not say. Bogolang does not multiply: to estimate the traffic, a script
multiplies `.bytes` and `.packets` by `.sampling_rate`. A flow saved with no `sampling_rate` is read
with 0.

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

The `verify` line above looks for a piece of text: `30` is found in `300` too. The exact test
of a VLAN is in [changes.md](changes.md#the-block).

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
only in a new edition. The edition before it warns first. Some exceptions are written for
safety, and some for the reading of IPv6 that version 0.4.0 adds, which the owner of the project
decided. Two correct the mails that `mail` writes. One corrects how `topology`
and `neighbors` match device names. Each is listed below. A `change` block that went on without a backup it could fall back on now stops before
any line is sent, as when the device refuses the backup read (8.8.5). The device stays as it
was.
On `junos`, the `rollback` lines of a failed `change` block are not sent, or not committed,
when by the clock of the computer less than 30 seconds of the device's own timer are left, or
none: the device goes back by itself. Before, they were sent, and `rollback 1` could then
load the change again. The time counts from the sending of `commit confirmed`, for the
confirming commit too, and is the larger of the steady clock and the wall clock. It counted
from the answer, by the steady clock. So a slow commit with a short `revert_after` is now not
confirmed. A confirming commit that is answered after the timer's time is an error that says
the change may be confirmed; it was called done. The line `rollback 0` under `rollback` is
refused before anything is sent: it is the configuration with the change in it, so its commit
would keep the change. A rollback that changes nothing is an error, and is not committed: its
commit could keep the change too. After a read in `verify` that got no answer, Bogolang first
reads that answer, for up to 30 seconds. When it does not come, nothing more is committed and
the device's timer takes the change back.
On `junos`, after a `change` block that failed and that the device's own timer takes back, a new
`change` block of the same program on the same device is an error until that time and two minutes
more have passed, counted from the moment the failed change left the device. Before, its commit
could keep the change that had failed.
On `junos`, a `change` block that fails before its first `apply` line no longer sends
`rollback 0`. Before that line the draft may be the work of somebody else, and Bogolang
never empties a draft that is not its own. Before, an answer that was lost while Bogolang
looked for such a draft was followed by `rollback 0`.
On the platforms `ios`, `iosxe`, `nxos` and `junos`, a routing table that the device did not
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
On `junos`, a term of a family inet filter with `protocol 0`, or `protocol hop-by-hop`, the
name of number 0, stops the access-list test with
`AclError` when its addresses match the question. Before, it was read as another protocol and
passed over for a `tcp`, `udp` or `icmp` question, so a term that discards could be skipped.
A snapshot whose list of interfaces or list of neighbours Bogolang cannot read whole is an error,
`ValueError`, that says what was wrong, not a snapshot that lacks an interface
or a neighbour. On `nxos` an unnumbered interface, printed on two lines with the lending interface in
brackets under it, is now a row with an empty address and its lender in a new column `unnumbered`,
so a snapshot of such a switch no longer leaves it out; an `unnumbered` line in any other form fails the snapshot, the line
named. The column `unnumbered` is only in a list that holds such a row, and then on every row of it,
so a list with no unnumbered interface has the columns it had before. An empty interface answer on
`nxos`, `asa` or `aireos` is an error; it was an empty list. A log message inside an interface
answer on `nxos`, `asa` or `aireos` is taken out with a warning; it was an error. `neighbors(d)` gives no neighbour from an answer it reads only in part, with one line on
standard error. A CDP neighbour that lists an IPv6 address before its IPv4 one now has its IPv4
address; on `nxos` the address of a CDP neighbour is the first IPv4 address of `Mgmt address(es)`,
where it could be an IPv6 address before. An NX-OS LLDP entry with no system name, `not advertised`
or a name of more than one word still gives no neighbour. On `aireos`, an interface answer
whose own count (`Number of Interfaces`) differs from the rows read is an error; it was the rows
read. On `junos`, `neighbors(d)` is an error when an LLDP entry names neither a system name nor a
chassis id, where it gave no neighbour from that entry, in silence; `topology` puts the device in
`.failed`. A `--replay` file that holds `\r\r\n` or `\n\r` is read with the line ends a live session
gives, so the blank lines those made are gone, and a line number in a message can move.
On `ios` and `iosxe`, `routes(d)` and `routes(d, vrf=...)` give one table of both families, the
IPv6 routes after the IPv4 ones. So every IOS-XE device, even one with no IPv6 configured, gives
at least one more row, `L ff00::/8 receives the traffic itself, Null0`: `len()` is one more and a
loop prints one more line. A program that gives all the route subnets of such a table to
`summarize`, `next_free` or `free_nets` gets a `ValueError` (two families), and one that sorts the
next hops gets a `TypeError`; `routes(d).ipv4` gives the rows it had before. The call sends one
command more, `show ipv6 route`. When its answer cannot be read whole, the IPv4 table is given as
before, with one line on standard error, and a refusal by the device makes the run-record row of
that command `ok` false. An IPv6 `lookup` or `lookup_all` on a table not read for IPv6 is a
`ValueError`; it was `None` and `[]`. That is so on every platform: a table read from an `nxos`
or `asa` device holds the IPv4 routes only and is not read for IPv6, and so is the table of a
snapshot that did not read IPv6. Nothing more is sent to those devices. On `nxos` and `asa` a network line that no
via line follows makes `routes(d)` and `snapshot(d)` an error that names the line; the route was
lost before (on `asa`, a table read before with such a route missing is now refused). A table built by
hand, also from the routes of a read table, and a table saved with `pickle` before, answer as
before. A route whose via line says `receive` prints `receives the traffic itself`, and its
interface stays `Null0` where the device says so. A `--replay` folder of an `ios` or `iosxe`
device saved before has no saved IPv6 answer: it gives the same IPv4 table with the warning line,
so `bogo test` can pass where a live run meets the two families; save the answers again with
`--save-replay`.
`tcping` of a host name tries each address of the name in turn, each with the full timeout, up to
the first that opens: the run record has one line per address tried, and a host that is down
waits one timeout per address. Under `--replay` it tries only the addresses that have a saved
answer, so a folder saved before answers as before. `trace` is still declared to give a
`list[Hop]`, so every program that passed the check before passes it as before; when the program
runs, the list is a `Trace`, a list of `Hop` with one more field, `host`, which a program reads with
`Trace.of(t).host` or after `isinstance(t, Trace)`. `Trace` is a new built-in name.
`ping` and `ping_all` with a `source` of the other family than the host are refused with a
`ValueError` before anything is sent; for a host name they ping the first address of the source's
family. A `--replay` folder saved before holds the answer of the first address of a name only: when
that address is not of the source's family, the run finds no saved answer; save the answers again
with `--save-replay`. SNMP to a device with an IPv6 address goes over IPv6, and an address with a zone is
refused. A listener with no `address` hears IPv4 and IPv6 (8.10.5); its IPv4 senders are
seen as before. An IPv6 entry of a `from` list is heard: no warning, and a list of IPv6 entries only
runs. A `from` entry or a device address with a zone, and a link-local `address`, are a
`ValueError` when the listener starts (an IPv6 `address` was refused before). A bare IPv6 address in a program gets the message of 4.3.2.
A syslog message of the RFC 5424 form with no Cisco code now has its message id in `.code` and
`.mnemonic` (8.10.6), where both were empty.
A version 3 trap from a device of `from` with a stored version 3 login of SHA-1, with AES-128 or no
privacy, now reaches the block once it verifies, where it was counted in `.unreadable`. Any other
version 3 trap now counts in `.not_from`: one of a sender with no such login, and, from a device with a
stored version 3 login, one that does not verify. A version 3 inform, or a version 3 packet from a device
with a stored version 3 login that cannot be read, still counts in `.unreadable`.
`on netflow` reads sFlow version 5 datagrams (8.10.7), which it counted as unreadable before, so its
counts and the events of its block can change. A `Flow` has one more field, `sampling_rate`, the last
one: a table of flows (`table()`, `export()`, a report) shows one more column, at the end.
On `junos`, `routes(d)` holds the routes of the table `inet6.0` of the same answer after the IPv4
ones: at least two more rows on a device with no IPv6 configured, with the cost of mixed families
told above for `ios`; `routes(d).ipv4` gives the rows it had before. An IPv6 `lookup` that was an
error now answers. A `--replay` folder saved before holds that answer, so it gives the IPv6 rows too.
`routes(d, vrf=...)` of a routing instance that its IPv4 table proves sends one command more, `show
route active-path table NAME.inet6.0 | display xml`, with its run-record row; a folder saved before
has no answer for it and gives the IPv4 table with one warning line. A routing instance with no
IPv6 table (the answer holds no table and no error) gives its IPv4 rows, `families` `(4, 6)` and no
warning. When the IPv6 part cannot be read, the IPv4 table is given as before with one warning line.
Under `--save-replay`, two routing-instance names that share their saved files (a name that differs
only by case or by signs) gave one warning line; they now give two, one for the file of
`NAME.inet.0` and one for the file of `NAME.inet6.0`.
A `Neighbor` has one more field, `addresses`, the last one: `==` compares it too, and
`dataclasses.fields`, `astuple` and `asdict` give eight items, not seven. A `Neighbor` built with
seven arguments, and one saved with `pickle` before, has `addresses` `()`. No `ip` that was an IPv4
address changes. Where `ip` was `None`, it can now be a global IPv6 address, when the neighbour
announces no IPv4 address at all; on CDP an IPv4 address outside the block read for the address
(`Management address(es)` on `ios`, `iosxe` and `aireos`, `Interface address(es)` on `nxos`) is in
`addresses` only, and `ip` stays `None`. On `ios` and `iosxe` an LLDP answer with a line `Age: N
seconds` (seen on IOS-XE 26.02.1) could not be read and gave no LLDP neighbour, with one line on the
error output; that line is now passed over, so the answer gives its neighbours. On
`junos`, `ip` was the first management address whatever its family: an entry that gives an IPv6
address first and then an IPv4 one now has the IPv4 one, and an entry with link-local addresses
only now has `None`. A neighbour's IPv6 address with a zone keeps no zone in `addresses`.
`topology` and `neighbors` took two devices whose names are equal up to the first dot for one. They
are two now, unless one name is the beginning of the other up to a dot, or the address of the list
shows that they are one. So a device can stand twice; for a device of the list, one line on standard
error can say that two may be one. Two entries of the list with a short and a full name and two
addresses are two devices, unless a neighbour announces for one of them the address of the other.
A `Topology` has one more field, `addresses`, the last one, and a new method, `draw`. A `Topology`
built with three arguments, and one saved with `pickle` before, has `addresses` `{}`. A class of the
program made from `Topology` with a method, a value or a property `addresses` needs another name for
it: the field can take its place, or the object cannot be made. A value that the class sets after the
constructor of `Topology` stays. A class of the program made from `Topology` that has its own `draw`
keeps it when it takes and gives the same types; one of another form is refused by the check, and
needs another name. A `Topology` has two more methods, `tree` and `read`. A class of the program made
from `Topology` that has its own `tree` or `read` keeps it when it takes and gives the same types. One
of another form is refused by the check, and needs another name. An `.svg` picture in a Word or PDF
report, which was an error of the Word package, is a `ValueError`; so is a PNG file wrongly named
`.svg`, which worked in a Word report.
An `InterfaceConfig` has three more fields, `ipv6_addresses`, `ipv6_link_local` and `ipv6_other`;
one saved with `pickle` before has `[]`, `None` and `[]`. Its `mode` is `routed` for an interface
with IPv6 lines only (`ipv6 enable`, or `ipv6 address ...` with a value that is not an IPv4
address), where it was empty, and a Junos unit
with a `family inet6 address` whose address is an IPv6 one and no `family ethernet-switching` is
`routed` too. A table of `InterfaceConfig` objects (`table`, `export`) has one more column,
`ipv6_link_local`, after the columns it had, which keep their order.
A `Snapshot` has two more attributes, `families` and `ipv6_unread`. On `ios` and `iosxe`
`snapshot(d)` sends two commands more, `show ipv6 route` and `show ipv6 interface brief`, and one
more per VRF, each with its run-record row; on `junos` it sends one more per VRF only. When it reads
IPv6, `s.routes`, `s.vrf_routes` and `routes(s)` hold the IPv6 routes after the IPv4 ones, with the
cost of mixed families told above, and the interface rows have one more column, `ipv6_address`, the
last one. On `ios`, `iosxe` and `junos` the neighbour rows have one more column, `mgmt_addresses`,
the last one, also when the IPv6 side was not read (then with the IPv4 addresses only);
`mgmt_address` does not change. When the IPv6 side cannot be read whole, the
snapshot holds the IPv4 side as before, with one line on standard error; a `--replay` folder saved
before for `ios` or `iosxe` gives that line, and so does one for `junos` with VRFs. So does a device
with an interface in a state that `show ipv6 interface brief` was not yet seen to print (Bogolang
reads `[up/up]`, `[up/down]`, `[down/down]` and `[administratively down/down]`): its snapshot keeps no IPv6 side
and prints the warning line. When the IPv6 side was not read and closing the session then fails,
that error is added to the reason and is not raised; it was raised before. Under `--save-replay`,
two VRF names that share their saved files (names that differ only by case or by signs) gave one
warning line; a snapshot that reads their IPv6 tables gives two, one for the file of the IPv4 table
and one for the file of the IPv6 table. A Junos snapshot
with no VRF reads IPv6 from the answers it already read, also from a folder saved before. Such a
snapshot is saved as a file of version 3, which the version before cannot load. On `nxos`, `asa` and
`aireos` nothing changes: `families` is `None` and the file is as before. A file saved before loads
with `families` `None` and saves back to the same bytes; a `Snapshot` saved with `pickle` before has
`families` `None` and `ipv6_unread` `""`. `routes(s)` gives the families of the snapshot and its
reason: on a snapshot that read IPv6 an IPv6 `lookup` answers; on one that did not, the error gives
`s.ipv6_unread`, and on one with `families` `None` it says that the snapshot holds no IPv6 part (saved
by an earlier version, or built by a program), or on `nxos`, `asa` and `aireos` that the platform's
IPv4 table only is read.
`compare` has a section `IPv6`, and is true, when one
snapshot read IPv6 and the other did not: that happens once, at the first compare of a file saved
before with a new snapshot of a device that answers IPv6. When both read IPv6, the IPv6 routes are
compared, and a changed interface line names the IPv6 addresses after each state:
`~ Gi1: 192.0.2.1 up/up ipv6 FE80::1, now 192.0.2.1 up/up ipv6 none`. Otherwise the IPv6 routes of
both sides are left out, also those a program put in a snapshot; only two snapshots with no
`families` (as the version before makes them) still compare every route, as before. A
`SnapshotDiff` has two more attributes, `ipv6_not_read_before` and `ipv6_not_read_after`. Two files
saved before compare as before.
A VRF with IPv6 only is read on `ios`, `iosxe` and `junos`. `vrfs(d)` lists it (on `ios` and
`iosxe` a VRF whose protocols are `ipv6` alone, on `junos` an instance whose only table is
`NAME.inet6.0`), so the list can be longer. `routes(d, vrf=X)` of such a VRF gives a table of
IPv6 rows where it raised `VrfError`, or, when that IPv6 table cannot be read whole, an empty table
with `families` `(4,)` and one warning line. A name that `vrfs(d)` lists and that then fails its
proof is a `VrfError` like any other. On `ios` and `iosxe`, when the device answers `% IP routing
table vrf X does not exist`, a VRF that does not exist, has no address family, or is written in
other letters costs a second command and a second run-record row (`show ipv6 route vrf X`) before
the `VrfError`, and one more saved file under `--save-replay`, where the warning on shared saved
files can now be printed for the IPv6 file too; the names `default`, `global` and `all` keep one
command. On `junos`, an instance whose IPv4 answer holds no table and no error costs a second
command the same way; an error answer, another table, and the names `master`, `default` and
`global` do not. The words of the `VrfError` change on `ios`, `iosxe` and `junos`: the hint about
`vrfs(d)` names "an IPv4 or an IPv6 table", in every such `VrfError`, and a last sentence says
what the IPv6 answer was; `nxos` keeps its words. A snapshot can hold a VRF table with IPv6 rows
only. A `--replay` folder saved before, of a device that holds a VRF with IPv6 only, can now fail:
`snapshot(d, vrfs=vrfs(d))`, and a loop that reads every name of `vrfs(d)` with `routes(d,
vrf=...)`, now meet that VRF. When no answer for it was saved, the error is a `RuntimeError`,
`Replay mode has no saved output for '...'. The file needed is ...`, where the command is the
VRF's IPv4 command; when its IPv4 answer was saved, it is a `VrfError` whose last sentence says
that there is no saved answer for the IPv6 command and names the file needed. Save the answers of
that device again with `--save-replay`, or name the VRFs to read instead of `vrfs(d)`.
`mail` attaches a file whose type starts with `message/` or `multipart/`, such as a `.eml`, or whose
type is not a valid one, as a plain file, `application/octet-stream`. Before, the first two were
written in a form that the mail standard does not allow, and a reader could lose the content. `mail`
writes the type of an attachment whole on one line, also a long one such as that of a `.docx`, and as
`application/octet-stream` when it is longer than 984 characters. Before, a part of a long type was
written in an encoded form that the mail standard does not allow there.
On `ios`, `iosxe`, `nxos` and `asa`, a `change` block that is stopped before its first `apply`
line was sent does not send its `rollback` lines. Nothing was changed, and those lines could
remove what was there before. A device's timer that was already set is left to run. A block
with no `verify` section that is stopped once an `apply` line was sent sends its `rollback`
lines, as a block with one does. Before, a stop between two steps of Bogolang could send the
lines in the first case, and leave the change on the device with no word in the second. After
a stop Bogolang closes the session with no `end` and no `exit`.

12.3 A new version may add built-in names, units and statements to an edition, as long as
no program that passed the check before changes its meaning. A file's own names win over new
built-in names (9.2).

12.4 The Python engine inside Bogolang may move to a newer Python. What 1.3 leaves to
Python then follows that version of Python, within what Python itself keeps compatible.

## 13. Limits of version 0.4.0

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
