#!/bin/bash
set -e
cat > /app/regex_engine.py <<'RXEOF'
"""Reference regex engine: parser -> instruction program -> memoized backtracking VM.

Without backreferences every (instruction, position) pair is explored at most once, so matching is
O(len(program) * len(text)) even for patterns that make backtracking engines explode."""

IGNORECASE = I = 2
MULTILINE = M = 8
DOTALL = S = 16


class error(Exception):
    pass


_WORDCH = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")
_DIGITS = frozenset("0123456789")
_SPACES = frozenset(" \t\n\r\f\v")


def _isword(c):
    return c in _WORDCH or (c > "\x7f" and c.isalnum())


def _isdigit(c):
    return c in _DIGITS or (c > "\x7f" and c.isdecimal())


def _isspace(c):
    return c in _SPACES or (c > "\x7f" and c.isspace())


_ESC_PRED = {"d": _isdigit, "w": _isword, "s": _isspace}
_SIMPLE_ESC = {"n": "\n", "t": "\t", "r": "\r", "f": "\f", "v": "\v", "a": "\a"}
_ASSERT_NODES = ("bol", "eol", "bos", "eos", "wordb", "nwordb", "look")


# ------------------------------------------------------------------ parser
class _Parser:
    def __init__(self, pat, flags):
        self.p, self.n, self.i = pat, len(pat), 0
        self.flags = flags
        self.ngroups = 0
        self.names = {}
        self.open = set()
        self.has_backref = False
        self.flag_end = 0

    def peek(self):
        return self.p[self.i] if self.i < self.n else ""

    def parse(self):
        node = self.alt()
        if self.i < self.n:
            raise error("unbalanced parenthesis at position %d" % self.i)
        return node

    def alt(self):
        branches = [self.seq()]
        while self.peek() == "|":
            self.i += 1
            branches.append(self.seq())
        return branches[0] if len(branches) == 1 else ("alt", branches)

    def seq(self):
        items = []
        while self.i < self.n and self.p[self.i] not in "|)":
            atom = self.atom()
            if atom is None:
                continue
            items.append(self.quant(atom))
        return items[0] if len(items) == 1 else ("cat", items)

    def brace(self, i):
        p, n = self.p, self.n
        j = i + 1
        if j < n and p[j] == "}":
            return None
        k = j
        while k < n and p[k].isdigit() and p[k] < "\x80":
            k += 1
        lo = p[j:k]
        j = k
        if j < n and p[j] == ",":
            j += 1
            k = j
            while k < n and p[k].isdigit() and p[k] < "\x80":
                k += 1
            hi = p[j:k]
            j = k
        else:
            hi = lo
        if j < n and p[j] == "}":
            return (int(lo) if lo else 0, int(hi) if hi else None, j + 1)
        return None

    def quant(self, atom):
        c = self.peek()
        if c == "*":
            mn, mx = 0, None
            self.i += 1
        elif c == "+":
            mn, mx = 1, None
            self.i += 1
        elif c == "?":
            mn, mx = 0, 1
            self.i += 1
        elif c == "{":
            r = self.brace(self.i)
            if r is None:
                return atom
            mn, mx, self.i = r
        else:
            return atom
        if atom[0] in _ASSERT_NODES:
            raise error("nothing to repeat")
        greedy = True
        if self.peek() == "?":
            greedy = False
            self.i += 1
        if mx is not None and mn > mx:
            raise error("min repeat greater than max repeat")
        c = self.peek()
        if c in ("*", "+", "?") or (c == "{" and self.brace(self.i)):
            raise error("multiple repeat")
        return ("rep", atom, mn, mx, greedy)

    def close(self):
        if self.i >= self.n or self.p[self.i] != ")":
            raise error("missing ), unterminated subpattern")
        self.i += 1

    def atom(self):
        c = self.p[self.i]
        self.i += 1
        if c == "(":
            return self.group()
        if c == "[":
            return self.cls()
        if c == ".":
            return ("any",)
        if c == "^":
            return ("bol",)
        if c == "$":
            return ("eol",)
        if c == "\\":
            return self.escape()
        if c in "*+?":
            raise error("nothing to repeat at position %d" % (self.i - 1))
        if c == "{":
            if self.brace(self.i - 1) is not None:
                raise error("nothing to repeat at position %d" % (self.i - 1))
        return ("lit", c)

    def name(self, term):
        j = self.p.find(term, self.i)
        if j < 0:
            raise error("missing %s, unterminated name" % term)
        nm = self.p[self.i:j]
        if not nm.isidentifier():
            raise error("bad character in group name %r" % nm)
        self.i = j + 1
        return nm

    def width(self, node):
        k = node[0]
        if k in ("lit", "any", "set"):
            return 1
        if k == "cat":
            return sum(self.width(x) for x in node[1])
        if k == "alt":
            ws = {self.width(x) for x in node[1]}
            if len(ws) != 1:
                raise error("look-behind requires fixed-width pattern")
            return ws.pop()
        if k == "group":
            return self.width(node[2])
        if k == "rep":
            if node[2] != node[3]:
                raise error("look-behind requires fixed-width pattern")
            return node[2] * self.width(node[1])
        if k == "backref":
            raise error("look-behind requires fixed-width pattern")
        return 0

    def group(self):
        p = self.p
        if p.startswith("?", self.i):
            c = p[self.i + 1] if self.i + 1 < self.n else ""
            if c == ":":
                self.i += 2
                node = self.alt()
                self.close()
                return node if node[0] != "cat" or node[1] else ("cat", [])
            if c == "P":
                d = p[self.i + 2] if self.i + 2 < self.n else ""
                if d == "<":
                    self.i += 3
                    nm = self.name(">")
                    if nm in self.names:
                        raise error("redefinition of group name %r" % nm)
                    self.ngroups += 1
                    idx = self.ngroups
                    self.names[nm] = idx
                    self.open.add(idx)
                    node = self.alt()
                    self.close()
                    self.open.discard(idx)
                    return ("group", idx, node)
                if d == "=":
                    self.i += 3
                    nm = self.name(")")
                    if nm not in self.names:
                        raise error("unknown group name %r" % nm)
                    idx = self.names[nm]
                    if idx in self.open:
                        raise error("cannot refer to an open group")
                    self.has_backref = True
                    return ("backref", idx)
                raise error("unknown extension ?P" + d)
            if c in ("=", "!"):
                self.i += 2
                node = self.alt()
                self.close()
                return ("look", True, c == "!", node, 0)
            if c == "<":
                d = p[self.i + 2] if self.i + 2 < self.n else ""
                if d in ("=", "!"):
                    self.i += 3
                    node = self.alt()
                    self.close()
                    return ("look", False, d == "!", node, self.width(node))
                raise error("unknown extension ?<" + d)
            if c in "ims":
                j = self.i + 1
                fl = 0
                while j < self.n and p[j] in "ims":
                    fl |= {"i": I, "m": M, "s": S}[p[j]]
                    j += 1
                if j < self.n and p[j] == ")":
                    if self.i - 1 != self.flag_end:
                        raise error("global flags not at the start of the expression")
                    self.flags |= fl
                    self.i = j + 1
                    self.flag_end = self.i
                    return None
                raise error("unsupported inline flag syntax")
            raise error("unknown extension ?" + c)
        self.ngroups += 1
        idx = self.ngroups
        self.open.add(idx)
        node = self.alt()
        self.close()
        self.open.discard(idx)
        return ("group", idx, node)

    def hexval(self):
        h = self.p[self.i:self.i + 2]
        if len(h) != 2 or any(x not in "0123456789abcdefABCDEF" for x in h):
            raise error("incomplete escape \\x")
        self.i += 2
        return chr(int(h, 16))

    def escape(self):
        if self.i >= self.n:
            raise error("bad escape (end of pattern)")
        c = self.p[self.i]
        self.i += 1
        if c in "dDwWsS":
            return ("set", [("esc", c)], False)
        if c == "b":
            return ("wordb",)
        if c == "B":
            return ("nwordb",)
        if c == "A":
            return ("bos",)
        if c == "Z":
            return ("eos",)
        if c in _SIMPLE_ESC:
            return ("lit", _SIMPLE_ESC[c])
        if c == "x":
            return ("lit", self.hexval())
        if c in "123456789":
            if self.peek().isdigit():
                raise error("multi-digit group references are not supported")
            idx = int(c)
            if idx > self.ngroups:
                raise error("invalid group reference %d" % idx)
            if idx in self.open:
                raise error("cannot refer to an open group")
            self.has_backref = True
            return ("backref", idx)
        if c.isalnum() and c < "\x80":
            raise error("bad escape \\%s" % c)
        return ("lit", c)

    def class_atom(self, c):
        if c != "\\":
            return ("c", c)
        if self.i >= self.n:
            raise error("bad escape (end of pattern)")
        e = self.p[self.i]
        self.i += 1
        if e in "dDwWsS":
            return ("esc", e)
        if e in _SIMPLE_ESC:
            return ("c", _SIMPLE_ESC[e])
        if e == "b":
            return ("c", "\b")
        if e == "x":
            return ("c", self.hexval())
        if e.isalnum() and e < "\x80":
            raise error("bad escape \\%s" % e)
        return ("c", e)

    def cls(self):
        neg = False
        if self.peek() == "^":
            neg = True
            self.i += 1
        items, first = [], True
        while True:
            if self.i >= self.n:
                raise error("unterminated character set")
            c = self.p[self.i]
            self.i += 1
            if c == "]" and not first:
                break
            first = False
            lo = self.class_atom(c)
            if self.peek() == "-" and self.i + 1 < self.n and self.p[self.i + 1] != "]":
                self.i += 1
                c2 = self.p[self.i]
                self.i += 1
                hi = self.class_atom(c2)
                if lo[0] != "c" or hi[0] != "c" or lo[1] > hi[1]:
                    raise error("bad character range")
                items.append(("r", lo[1], hi[1]))
            else:
                items.append(lo)
        return ("set", items, neg)


# ------------------------------------------------------------------ compiler
(_CHAR, _CHARI, _ANY, _ANYNL, _SET, _SPLIT, _JMP, _SAVE, _BOS, _EOS, _BOL, _MBOL, _EOL, _MEOL,
 _WB, _NWB, _BREF, _LOOK, _MATCH, _CHK) = range(20)
_MAX_PROG = 400000


def _make_set(items, neg, icase):
    def raw(ch):
        for it in items:
            t = it[0]
            if t == "c":
                if ch == it[1]:
                    return True
            elif t == "r":
                if it[1] <= ch <= it[2]:
                    return True
            else:
                r = _ESC_PRED[it[1].lower()](ch)
                if it[1].isupper():
                    r = not r
                if r:
                    return True
        return False

    def pred(ch):
        m = (raw(ch) or raw(ch.lower()) or raw(ch.upper())) if icase else raw(ch)
        return m != neg

    return frozenset(chr(i) for i in range(256) if pred(chr(i))), pred


def _nullable(node):
    k = node[0]
    if k in ("lit", "any", "set"):
        return False
    if k == "cat":
        return all(_nullable(x) for x in node[1])
    if k == "alt":
        return any(_nullable(x) for x in node[1])
    if k == "group":
        return _nullable(node[2])
    if k == "rep":
        return node[2] == 0 or _nullable(node[1])
    return True


class _Compiler:
    def __init__(self, parser):
        self.prog = []
        self.icase = bool(parser.flags & I)
        self.multi = bool(parser.flags & M)
        self.dotall = bool(parser.flags & S)
        self.backref = parser.has_backref
        self.nslots = 2 * (parser.ngroups + 1)

    def compile(self, tree):
        self.emit(tree)
        self.prog.append((_MATCH,))
        return self.prog, self.nslots

    def emit(self, node):
        prog = self.prog
        if len(prog) > _MAX_PROG:
            raise error("pattern too large")
        k = node[0]
        if k == "lit":
            ch = node[1]
            if self.icase and ch.lower() != ch.upper():
                prog.append((_CHARI, ch.lower()))
            else:
                prog.append((_CHAR, ch))
        elif k == "any":
            prog.append((_ANYNL,) if self.dotall else (_ANY,))
        elif k == "set":
            tbl, pred = _make_set(node[1], node[2], self.icase)
            prog.append((_SET, tbl, pred))
        elif k == "cat":
            for x in node[1]:
                self.emit(x)
        elif k == "alt":
            jumps = []
            branches = node[1]
            for i, b in enumerate(branches):
                if i < len(branches) - 1:
                    sp = len(prog)
                    prog.append(None)
                    self.emit(b)
                    jumps.append(len(prog))
                    prog.append(None)
                    prog[sp] = (_SPLIT, sp + 1, len(prog))
                else:
                    self.emit(b)
            for j in jumps:
                prog[j] = (_JMP, len(prog))
        elif k == "group":
            prog.append((_SAVE, 2 * node[1]))
            self.emit(node[2])
            prog.append((_SAVE, 2 * node[1] + 1))
        elif k == "rep":
            self.emit_rep(node)
        elif k == "bol":
            prog.append((_MBOL,) if self.multi else (_BOL,))
        elif k == "eol":
            prog.append((_MEOL,) if self.multi else (_EOL,))
        elif k == "bos":
            prog.append((_BOS,))
        elif k == "eos":
            prog.append((_EOS,))
        elif k == "wordb":
            prog.append((_WB,))
        elif k == "nwordb":
            prog.append((_NWB,))
        elif k == "backref":
            prog.append((_BREF, node[1], self.icase))
        elif k == "look":
            i = len(prog)
            prog.append(None)
            self.emit(node[3])
            prog.append((_MATCH,))
            prog[i] = (_LOOK, node[1], node[2], i + 1, node[4], len(prog))
        else:
            raise error("internal: unknown node " + k)

    def emit_rep(self, node):
        prog = self.prog
        _, sub, mn, mx, greedy = node
        for _ in range(mn):
            self.emit(sub)
        if mx is None:
            guard = self.backref and _nullable(sub)
            l1 = len(prog)
            prog.append(None)
            slot = None
            if guard:
                slot = self.nslots
                self.nslots += 1
                prog.append((_SAVE, slot))
            self.emit(sub)
            chk = None
            if guard:
                chk = len(prog)
                prog.append(None)
            prog.append((_JMP, l1))
            end = len(prog)
            prog[l1] = (_SPLIT, l1 + 1, end) if greedy else (_SPLIT, end, l1 + 1)
            if guard:
                prog[chk] = (_CHK, slot, end)
        else:
            splits = []
            for _ in range(mx - mn):
                splits.append(len(prog))
                prog.append(None)
                self.emit(sub)
            end = len(prog)
            for sp in splits:
                prog[sp] = (_SPLIT, sp + 1, end) if greedy else (_SPLIT, end, sp + 1)


# ------------------------------------------------------------------ matching
class Match:
    def __init__(self, pattern, string, caps):
        self.re = pattern
        self.string = string
        self._caps = caps

    def _idx(self, g):
        if isinstance(g, int):
            if 0 <= g <= self.re.groups:
                return g
        elif g in self.re.groupindex:
            return self.re.groupindex[g]
        raise IndexError("no such group")

    def span(self, g=0):
        i = self._idx(g)
        a, b = self._caps[2 * i], self._caps[2 * i + 1]
        return (a, b) if a >= 0 and b >= 0 else (-1, -1)

    def start(self, g=0):
        return self.span(g)[0]

    def end(self, g=0):
        return self.span(g)[1]

    def _one(self, g):
        a, b = self.span(g)
        return None if a < 0 else self.string[a:b]

    def group(self, *args):
        if not args:
            return self._one(0)
        if len(args) == 1:
            return self._one(args[0])
        return tuple(self._one(g) for g in args)

    def groups(self, default=None):
        return tuple(default if self._one(i) is None else self._one(i) for i in range(1, self.re.groups + 1))

    def groupdict(self, default=None):
        return {k: (default if self._one(v) is None else self._one(v)) for k, v in self.re.groupindex.items()}


class Pattern:
    def __init__(self, pattern, flags=0):
        if not isinstance(pattern, str):
            raise TypeError("pattern must be a str")
        parser = _Parser(pattern, flags)
        tree = parser.parse()
        self.pattern = pattern
        self.flags = parser.flags
        self.groups = parser.ngroups
        self.groupindex = dict(parser.names)
        self._backref = parser.has_backref
        self._prog, self._nslots = _Compiler(parser).compile(tree)

    def _run(self, s, pc, pos, caps, must_end, vis, lc, forbid=None):
        prog = self._prog
        n = len(s)
        np1 = n + 1
        stack = []
        push = stack.append
        pop = stack.pop
        while True:
            while True:
                if vis is not None:
                    key = pc * np1 + pos
                    if key in vis:
                        break
                    vis.add(key)
                ins = prog[pc]
                op = ins[0]
                if op == _CHAR:
                    if pos < n and s[pos] == ins[1]:
                        pc += 1
                        pos += 1
                        continue
                    break
                if op == _SPLIT:
                    push((0, ins[2], pos))
                    pc = ins[1]
                    continue
                if op == _SAVE:
                    slot = ins[1]
                    push((1, slot, caps[slot]))
                    caps[slot] = pos
                    pc += 1
                    continue
                if op == _JMP:
                    pc = ins[1]
                    continue
                if op == _SET:
                    if pos < n:
                        ch = s[pos]
                        if (ch in ins[1]) if ch < "\u0100" else ins[2](ch):
                            pc += 1
                            pos += 1
                            continue
                    break
                if op == _ANY:
                    if pos < n and s[pos] != "\n":
                        pc += 1
                        pos += 1
                        continue
                    break
                if op == _ANYNL:
                    if pos < n:
                        pc += 1
                        pos += 1
                        continue
                    break
                if op == _CHARI:
                    if pos < n and s[pos].lower() == ins[1]:
                        pc += 1
                        pos += 1
                        continue
                    break
                if op == _MATCH:
                    if (must_end is None or pos == must_end) and not (
                            forbid is not None and pos == forbid and caps[0] == forbid):
                        caps[1] = pos
                        return True
                    break
                if op == _BOL:
                    ok = pos == 0
                elif op == _MBOL:
                    ok = pos == 0 or s[pos - 1] == "\n"
                elif op == _EOL:
                    ok = pos == n or (pos == n - 1 and s[pos] == "\n")
                elif op == _MEOL:
                    ok = pos == n or s[pos] == "\n"
                elif op == _BOS:
                    ok = pos == 0
                elif op == _EOS:
                    ok = pos == n
                elif op == _WB or op == _NWB:
                    a = pos > 0 and _isword(s[pos - 1])
                    b = pos < n and _isword(s[pos])
                    ok = (a != b) if op == _WB else (a == b and n > 0)
                elif op == _CHK:
                    pc = ins[2] if caps[ins[1]] == pos else pc + 1
                    continue
                elif op == _BREF:
                    a, b = caps[2 * ins[1]], caps[2 * ins[1] + 1]
                    if a < 0 or b < a:
                        break
                    L = b - a
                    seg = s[pos:pos + L]
                    ok = (seg.lower() == s[a:b].lower()) if ins[2] else (seg == s[a:b])
                    if ok and len(seg) == L:
                        pos += L
                        pc += 1
                        continue
                    break
                elif op == _LOOK:
                    _, ahead, neg, body, width, nxt = ins
                    st = pos if ahead else pos - width
                    res = None
                    if st >= 0:
                        ck = (pc, pos)
                        if lc is not None and ck in lc:
                            res = lc[ck]
                        else:
                            c2 = [-1] * len(caps) if lc is not None else list(caps)
                            if self._run(s, body, st, c2, None if ahead else pos,
                                         set() if lc is not None else None, lc):
                                res = c2
                            if lc is not None:
                                lc[ck] = res
                    matched = res is not None
                    if matched == neg:
                        break
                    if matched:
                        for slot in range(2, len(caps)):
                            v = res[slot]
                            if v != -1 and v != caps[slot]:
                                push((1, slot, caps[slot]))
                                caps[slot] = v
                    pc = nxt
                    continue
                else:
                    raise error("internal: bad opcode")
                if ok:
                    pc += 1
                    continue
                break
            while True:
                if not stack:
                    return False
                e = pop()
                if e[0] == 1:
                    caps[e[1]] = e[2]
                else:
                    pc, pos = e[1], e[2]
                    break

    def _exec(self, s, start, mode, forbid=None):
        n = len(s)
        start = max(0, min(start, n))
        must_end = n if mode == 2 else None
        caps = [-1] * self._nslots
        vis = None if self._backref else set()
        lc = None if self._backref else {}
        stop = n if mode == 1 else start
        pos = start
        while pos <= stop:
            caps[0] = pos
            if self._run(s, 0, pos, caps, must_end, vis, lc, forbid):
                return Match(self, s, caps[:2 * (self.groups + 1)])
            pos += 1
        return None

    def match(self, string, pos=0):
        return self._exec(string, pos, 0)

    def search(self, string, pos=0):
        return self._exec(string, pos, 1)

    def fullmatch(self, string, pos=0):
        return self._exec(string, pos, 2)

    def finditer(self, string, pos=0):
        pos = max(0, min(pos, len(string)))
        forbid = None
        while pos <= len(string):
            m = self._exec(string, pos, 1, forbid)
            if m is None:
                return
            yield m
            pos = m.end()
            forbid = pos if m.end() == m.start() else None

    def findall(self, string, pos=0):
        out = []
        for m in self.finditer(string, pos):
            if self.groups == 0:
                out.append(m.group())
            elif self.groups == 1:
                out.append(m.group(1) or "")
            else:
                out.append(tuple(g or "" for g in m.groups()))
        return out


def compile(pattern, flags=0):
    return Pattern(pattern, flags)


def match(pattern, string, flags=0):
    return compile(pattern, flags).match(string)


def search(pattern, string, flags=0):
    return compile(pattern, flags).search(string)


def fullmatch(pattern, string, flags=0):
    return compile(pattern, flags).fullmatch(string)


def findall(pattern, string, flags=0):
    return compile(pattern, flags).findall(string)
RXEOF
