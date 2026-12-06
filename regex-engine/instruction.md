# Regular-expression engine

Implement a regular-expression engine in **pure Python (standard library only)** in
`/app/regex_engine.py` (or a package `/app/regex_engine/`). A stub with the API is already there.

**You may not use or mention the `re` module** (or `regex`, `sre_*`, `fnmatch`, `importlib`,
`__import__`, `sys.modules`). A solution that does scores 0. Python's `re` is the specification
for behaviour, and the grader compares your engine against it on thousands of hidden patterns.

## API

```python
IGNORECASE = 2; MULTILINE = 8; DOTALL = 16      # same values as re.I / re.M / re.S
class error(Exception): ...                      # invalid pattern (like re.error)

compile(pattern: str, flags: int = 0) -> Pattern # also: match/search/fullmatch/findall helpers
Pattern.match(string, pos=0) / .search(string, pos=0) / .fullmatch(string, pos=0) -> Match | None
Pattern.findall(string, pos=0) -> list
Pattern.groups, Pattern.groupindex, Pattern.pattern, Pattern.flags
Match.group(*groups), .groups(default=None), .groupdict(default=None), .start(g=0), .end(g=0), .span(g=0)
```
Group arguments are ints or names. An unknown group raises `IndexError`; a group that did not
participate gives `None` (and span `(-1, -1)`). `compile` with a non-`str` raises `TypeError`.

## Required syntax (identical semantics to Python 3.12 `re`)

- Literals and escapes `\n \t \r \f \v \a \xhh`, escaped punctuation, `.` (not `\n` unless DOTALL).
- Classes `[...]` with ranges, negation, a leading `]` or `-`, and `\d \w \s \D \W \S` inside.
- `\d \w \s \D \W \S`, anchors `^ $ \A \Z \b \B` (`$` also matches before a final `\n`;
  with MULTILINE `^`/`$` match at line boundaries; `\B` never matches the empty string).
- Alternation `|`; capturing `( )`, non-capturing `(?: )`, named `(?P<name> )`.
- Quantifiers `* + ? {m} {m,} {,n} {m,n}` and their lazy forms (`*?` etc.).
  A `{` that does not start a valid quantifier is a literal.
- Backreferences `\1`..`\9` and `(?P=name)`. A backreference to a group that did not participate fails.
- Lookahead `(?= ) (?! )` and fixed-width lookbehind `(?<= ) (?<! )`.
- Global inline flags at the very start of the pattern: `(?i)`, `(?m)`, `(?s)` and combinations.
- Matching is leftmost, with Perl/Python priority rules for alternation, greedy and lazy
  quantifiers, and for which captures are reported. `findall` follows Python 3.7+ rules for empty matches.
- Invalid patterns raise `error` (unbalanced parentheses, nothing to repeat, bad ranges, unknown group
  names or references, `{m,n}` with m>n, variable-width lookbehind, flags not at the start, ...).

Not required: possessive quantifiers, atomic groups, conditionals, `\N`, Unicode properties,
scoped flags `(?i:...)`, `sub`/`split`. Inputs and patterns in the grader are ASCII.

## Performance

For patterns **without backreferences**, matching must not blow up: classic catastrophic patterns such
as `(a+)+$` on thousands of characters must finish in seconds (Python's own `re` cannot do this).
Patterns with backreferences only need to behave sensibly. Searching a few hundred KB of text and
`findall` returning tens of thousands of matches are also timed.

Visible sanity tests: `python -m unittest discover /app/public_tests`. The grader is far stricter.
