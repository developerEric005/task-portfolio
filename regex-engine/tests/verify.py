#!/usr/bin/env python3
"""Hidden verifier for the regex-engine task. Writes a score in [0,1] to reward.txt."""
import json
import os
import random
import re as pyre
import signal
import subprocess
import sys
import time
import warnings

warnings.simplefilter("ignore")
APP = os.environ.get("RX_APP", "/app")
LOGDIR = os.environ.get("RX_LOGDIR", "/logs/verifier")
SELF = os.path.abspath(__file__)


def load():
    if APP not in sys.path:
        sys.path.insert(0, APP)
    import regex_engine
    return regex_engine


# ------------------------------------------------------------------ generators
class Gen:
    LITS = "aabbc"

    def __init__(self, r, feats):
        self.r, self.f = r, feats
        self.ng = 0
        self.closed = {}   # idx -> nullable
        self.names = {}    # name -> idx

    def alt(self, d):
        parts = [self.seq(d) for _ in range(self.r.choice([1, 1, 2, 2, 3]))]
        return "|".join(p for p, _ in parts), any(nl for _, nl in parts)

    def seq(self, d):
        out, nullable = [], True
        for _ in range(self.r.randint(1, 4)):
            s, nl = self.item(d)
            out.append(s)
            nullable = nullable and nl
        return "".join(out), nullable

    def item(self, d):
        atom, nl, quantifiable = self.atom(d)
        if quantifiable and not nl and self.r.random() < 0.45:
            q = self.r.choice(["*", "+", "?", "{2}", "{1,2}", "{0,2}", "{2,}", "{,2}", "{0}"])
            if self.r.random() < 0.3:
                q += "?"
            zero = q[0] in "*?" or q.startswith(("{0", "{,"))
            return atom + q, zero
        return atom, nl

    def cls(self):
        return self.r.choice(["[abc]", "[^ab]", "[a-c]", "[^a-b]", "[\\d_]", "[a\\-]", "[ab ]", "[\\w]", "[^\\s]",
                              "[b-c1]", "[]a]", "[^]a]", "[a-]", "[-b]", "[\\x61-\\x62]"])

    def group_body(self, d):
        return self.alt(d - 1)

    def atom(self, d):
        r, f = self.r, self.f
        kinds = ["lit"] * 6 + ["dot", "cls", "esc", "anchor"]
        if d > 0:
            kinds += ["group"] * 4 + ["ncgroup"] * 2
            if f.get("named"):
                kinds += ["named"] * 2
            if f.get("look"):
                kinds += ["look"] * 3
        if f.get("bref") and self.closed:
            kinds += ["bref"] * 3
        k = r.choice(kinds)
        if k == "lit":
            return r.choice(self.LITS + (" _" if r.random() < 0.2 else "")), False, True
        if k == "dot":
            return ".", False, True
        if k == "cls":
            return self.cls(), False, True
        if k == "esc":
            return r.choice(["\\d", "\\w", "\\s", "\\D", "\\W", "\\S", "\\.", "\\-", "\\x61"]), False, True
        if k == "anchor":
            return r.choice(["^", "$", "\\b", "\\B", "\\A", "\\Z"]), True, False
        if k == "ncgroup":
            s, nl = self.group_body(d)
            return "(?:" + s + ")", nl, True
        if k == "group":
            self.ng += 1
            idx = self.ng
            s, nl = self.group_body(d)
            self.closed[idx] = nl
            return "(" + s + ")", nl, True
        if k == "named":
            self.ng += 1
            idx = self.ng
            nm = "n%d" % idx
            s, nl = self.group_body(d)
            self.closed[idx] = nl
            self.names[nm] = idx
            return "(?P<%s>%s)" % (nm, s), nl, True
        if k == "look":
            kind = r.choice(["=", "!", "<=", "<!"])
            if kind in ("=", "!"):
                s, _ = self.group_body(d)
            else:
                s = r.choice(["a", "b", "ab", "[ab]", ".", "\\d", "a.", "[^a]b"])
            return "(?%s%s)" % (kind, s), True, False
        if k == "bref":
            cands = [i for i in sorted(self.closed) if i <= 9]
            if not cands:
                return "b", False, True
            idx = r.choice(cands)
            nm = [n for n, i in self.names.items() if i == idx]
            if nm and r.random() < 0.5:
                return "(?P=%s)" % nm[0], self.closed[idx], True
            return "\\%d" % idx, self.closed[idx], True
        raise AssertionError(k)


def rnd_string(r, alphabet, maxlen=10):
    return "".join(r.choice(alphabet) for _ in range(r.randint(0, maxlen)))


CATEGORIES = {
    "syntax": dict(feats={}, alphabet="aabbc ", flags=[0]),
    "groups": dict(feats={"bref": True, "named": True}, alphabet="aabbc", flags=[0]),
    "look": dict(feats={"look": True, "bref": True}, alphabet="aabbc1", flags=[0]),
    "flags": dict(feats={"look": True}, alphabet="aAbBc\n", flags=[2, 8, 16, 10, 18, 24, 26]),
}


def fuzz_case(cat, seed, i):
    spec = CATEGORIES[cat]
    r = random.Random("%s:%s:%d" % (cat, seed, i))
    g = Gen(r, spec["feats"])
    pat, _ = g.alt(3)
    flags = r.choice(spec["flags"])
    strings = [rnd_string(r, spec["alphabet"]) for _ in range(3)]
    mode = r.choice(["search", "search", "match", "fullmatch", "findall"])
    return pat, flags, strings, mode


def snap(m):
    if m is None:
        return None
    return (m.span(), m.groups(), m.groupdict())


def run_one(mod, pat, flags, s, mode):
    """Return (expected, actual); expected comes from Python's re."""
    try:
        pre = pyre.compile(pat, flags)
    except pyre.error:
        pre = None
    try:
        mine = mod.compile(pat, flags)
        err = False
    except mod.error:
        mine, err = None, True
    if pre is None:
        return ("ERROR",), (("ERROR",) if err else ("compiled",))
    if mine is None:
        return ("OK",), ("ERROR",)
    if mode == "findall":
        return pre.findall(s), mine.findall(s)
    return snap(getattr(pre, mode)(s)), snap(getattr(mine, mode)(s))


class Timeout(Exception):
    pass


def _alarm(*_):
    raise Timeout()


def child_fuzz(cat, seed, start, count):
    mod = load()
    signal.signal(signal.SIGALRM, _alarm)
    ok = tot = 0
    first = None
    for i in range(start, start + count):
        pat, flags, strings, mode = fuzz_case(cat, seed, i)
        for s in strings:
            tot += 1
            signal.alarm(3)
            try:
                exp, act = run_one(mod, pat, flags, s, mode)
                signal.alarm(0)
                if exp == act:
                    ok += 1
                elif first is None:
                    first = (pat, flags, s, mode, repr(exp), repr(act))
            except BaseException as e:  # noqa: BLE001
                signal.alarm(0)
                if first is None:
                    first = (pat, flags, s, mode, "exception", repr(e))
    print(json.dumps({"ok": ok, "tot": tot, "first": first}))


def hash_list(res):
    import hashlib
    return hashlib.sha256(repr(res).encode()).hexdigest()


def child_case(path):
    mod = load()
    spec = json.load(open(path))
    s = spec["text_gen"][0] * spec["text_gen"][1] + spec.get("suffix", "")
    t = time.time()
    p = mod.compile(spec["pattern"], spec.get("flags", 0))
    mode = spec.get("mode", "search")
    if mode == "findall":
        res = p.findall(s)
        out = {"count": len(res), "digest": hash_list(res)}
    else:
        m = getattr(p, mode)(s)
        out = {"span": list(m.span()) if m else None}
    out["secs"] = time.time() - t
    print(json.dumps(out))


# ------------------------------------------------------------------ scenarios
def s_fuzz(cat, total_cases, chunk=250):
    ok = tot = 0
    firsts = []
    for start in range(0, total_cases, chunk):
        try:
            p = subprocess.run([sys.executable, SELF, "fuzz", cat, "v1", str(start), str(chunk)], cwd=APP,
                               capture_output=True, timeout=300)
            d = json.loads(p.stdout.decode().strip().splitlines()[-1])
            ok += d["ok"]
            tot += d["tot"]
            if d["first"]:
                firsts.append(d["first"])
        except Exception as e:  # noqa: BLE001
            tot += chunk * 3
            firsts.append(("chunk failed", repr(e)[:80]))
    if firsts:
        print("  first mismatches (%s):" % cat, firsts[:3])
    return ok / tot if tot else 0.0


CURATED_STRINGS = ["", "a", "b", "ab", "abc", "aab", "abab", "ba", "aaa", "a\n", "a\nb", "ab\n\n", "foo bar", "foo_bar baz",
                   "xyz", "A", "AbC", "abcd", "<a><b>", "aaa bbb", "a1b2", "\n", "a b", "abcabc", "baac", "---", "x-y"]
CURATED = [
    ("", 0), ("a", 0), ("abc", 0), ("a.c", 0), ("a.c", 16), ("a\\.c", 0), ("^a", 0), ("a$", 0), ("^a$", 0), ("^$", 0),
    ("^b$", 8), ("a$", 8), ("^a", 8), ("\\Aa", 0), ("a\\Z", 0), ("\\bfoo\\b", 0), ("\\Boo", 0), ("\\b", 0), ("\\B", 0),
    ("[]a]", 0), ("[^]a]", 0), ("[a-]", 0), ("[-a]", 0), ("[\\]]", 0), ("[\\^a]", 0), ("[a\\-z]", 0), ("[\\w-]", 0),
    ("[\\x41-\\x43]", 0), ("\\x41", 0), ("\\t", 0), ("a{0}", 0), ("a{,3}", 0), ("a{2,}?", 0), ("a{2}", 0),
    ("x{2,3}?y", 0), ("(a|ab)(c|bcd)(d*)", 0), ("(a|b)*c", 0), ("(?:a|ab)+c", 0), ("<.*?>", 0), ("<.*>", 0),
    ("a|ab", 0), ("ab|a", 0), ("((a)(b(c)))", 0), ("(a)|b", 0), ("(?:(a)|b)+", 0), ("(?P<x>a)(?P=x)", 0), ("(a)\\1", 0),
    ("(a|b)\\1", 0), ("(\\w+) \\1", 0), ("(?i)(a)\\1", 0), ("(a)\\1", 2), ("a(?=b)", 0), ("a(?!b)", 0), ("(?<=a)b", 0),
    ("(?<!a)b", 0), ("(?=(a+))a*b\\1", 0), ("(?i)abc", 0), ("abc", 2), ("[a-c]+", 2), ("[^a]", 2), ("(?m)^a", 0),
    ("(?s)a.b", 0), ("(?ims)^A.B$", 0), (".*", 0), (".+?", 0), ("\\d+", 0), ("\\D+", 0), ("\\w+\\s\\w+", 0), ("\\S+", 0),
    ("(a*)b", 0), ("a*?b", 0), ("(a+|b+)+c", 0), ("^(a+)+$", 0), ("(a)(b)?", 0), ("(a)?(b)", 0),
    ("(?:(a)|(b))c", 0), ("(a|)b", 0), ("(|a)b", 0), ("a|", 0), ("|a", 0), ("()", 0), ("(?:)", 0), ("a(?:b|c)d", 0),
    ("\\.", 0), ("\\$", 0), ("\\\\", 0), ("[a\\]]", 0), ("(?<=^)a", 0), ("(?<=\\b)a", 0), ("a(?=$)", 0), ("(?!a)\\w", 0),
    ("a{", 0), ("a{x}", 0), ("a{}", 0), ("a{1", 0), ("x{1,x}", 0), ("}", 0), ("]", 0), ("a}", 0),
    ("[a-c][a-c]", 0), ("(?<=ab)c", 0), ("(?<!ab)c", 0), ("\\w+(?=\\s)", 0), ("(\\d)(\\d)?", 0),
    ("^(?:a|ab)(?:c|bcd)$", 0), ("^(a|ab)(c|bcd)?$", 0), ("(a){2}", 0), ("(a){1,2}?", 0), ("([ab])+", 0),
]
ERRORS = ["(", ")", "(a", "a)", "*a", "+", "?", "a**", "a{2,1}", "[a", "[z-a]", "\\", "\\q", "(?P<n>a)(?P<n>b)",
          "(?P=x)", "(?P<1a>x)", "(?<=a*)b", "(?<!a|bc)d", "\\2(a)", "(a)\\2", "(?z)", "a(?i)", "[\\d-z]", "a{1}{2}",
          "(?P<n>a", "(?<n>a)", "(?", "x{2,1}?", "\\1", "(a\\1)", "[", "(?=a", "a|*", "|*", "(*)", "^*", "\\b*"]


def s_curated():
    mod = load()
    ok = tot = 0
    first = None
    for pat, flags in CURATED:
        for s in CURATED_STRINGS:
            for mode in ("search", "match", "fullmatch", "findall"):
                tot += 1
                try:
                    exp, act = run_one(mod, pat, flags, s, mode)
                    if exp == act:
                        ok += 1
                    elif first is None:
                        first = (pat, flags, s, mode, exp, act)
                except Exception as e:  # noqa: BLE001
                    if first is None:
                        first = (pat, flags, s, mode, "exc", repr(e))
    if first:
        print("  curated first mismatch:", first)
    return ok / tot


def s_errors():
    mod = load()
    good = tot = 0
    for pat in ERRORS:
        try:
            pyre.compile(pat)
            continue
        except pyre.error:
            pass
        tot += 1
        try:
            mod.compile(pat)
        except mod.error:
            good += 1
        except Exception:
            pass
    return good / tot if tot else 0.0


def raises(exc, f):
    try:
        f()
    except exc:
        return True
    except Exception:
        return False
    return False


def s_api():
    mod = load()
    c = []

    def chk(f):
        try:
            c.append(bool(f()))
        except Exception:
            c.append(False)

    p = mod.compile(r"(?P<y>\d{4})-(?P<m>\d\d)(-(?P<d>\d\d))?")
    q = pyre.compile(r"(?P<y>\d{4})-(?P<m>\d\d)(-(?P<d>\d\d))?")
    s = "on 2026-10 and 2026-10-31."
    a, b = p.search(s), q.search(s)
    chk(lambda: a.span() == b.span() and a.groups() == b.groups() and a.groupdict() == b.groupdict())
    chk(lambda: a.group("y", "m") == b.group("y", "m") and a.group(0) == b.group(0))
    chk(lambda: a.start("m") == b.start("m") and a.end(3) == b.end(3) and a.span("d") == b.span("d"))
    chk(lambda: a.groups("-") == b.groups("-") and a.groupdict("-") == b.groupdict("-"))
    chk(lambda: p.search(s, 8).span() == q.search(s, 8).span())
    chk(lambda: p.match(s, 3).span() == q.match(s, 3).span())
    chk(lambda: p.match(s) is None and q.match(s) is None)
    chk(lambda: p.findall(s) == q.findall(s))
    chk(lambda: mod.compile(r"\d+").findall("a1b22c333") == ["1", "22", "333"])
    chk(lambda: mod.compile(r"(\w)(\d)").findall("a1 b2") == [("a", "1"), ("b", "2")])
    chk(lambda: mod.compile("a*").findall("baac") == pyre.findall("a*", "baac"))
    chk(lambda: mod.compile("|a").findall("a") == pyre.findall("|a", "a"))
    chk(lambda: mod.compile(r"\b").findall("ab cd") == pyre.findall(r"\b", "ab cd"))
    chk(lambda: mod.compile(r"(a)|b").findall("ab") == pyre.findall(r"(a)|b", "ab"))
    chk(lambda: mod.compile("^a").search("ba", 1) is None)
    chk(lambda: mod.compile("(?<=b)a").search("ba", 1).span() == (1, 2))
    chk(lambda: mod.compile("(a|ab)(c|bcd)?").fullmatch("abcd").span() == (0, 4))
    chk(lambda: mod.compile("a").fullmatch("ab") is None)
    chk(lambda: raises(IndexError, lambda: mod.compile("(a)").match("a").group(2)))
    chk(lambda: raises(IndexError, lambda: mod.compile("(a)").match("a").group("zz")))
    chk(lambda: mod.compile("(a)?b").match("b").group(1) is None and mod.compile("(a)?b").match("b").span(1) == (-1, -1))
    chk(lambda: mod.IGNORECASE == 2 and mod.MULTILINE == 8 and mod.DOTALL == 16)
    chk(lambda: issubclass(mod.error, Exception))
    chk(lambda: raises(TypeError, lambda: mod.compile(b"abc")))
    return sum(c) / len(c)


PERF_CASES = [
    # (name, spec, expected, limit_seconds, big)
    ("redos nested plus", dict(pattern="(a+)+$", text_gen=["a", 3000], suffix="b"), None, 10, False),
    ("redos alternation", dict(pattern="(a|aa)+$", text_gen=["a", 3000], suffix="b"), None, 10, False),
    ("redos classic", dict(pattern="^(([a-z])+.)+[A-Z]([a-z])+$", text_gen=["a", 2000], suffix="!"), None, 10, False),
    ("redos two plus", dict(pattern="(x+x+)+y", text_gen=["x", 2000]), None, 10, False),
    ("redos optional chain", dict(pattern="(a?){30}a{30}", text_gen=["a", 30], mode="match"), (0, 30), 10, False),
    ("redos five dotstars", dict(pattern="(.*)(.*)(.*)(.*)(.*)x", text_gen=["a", 500]), None, 10, False),
    ("backreference square", dict(pattern="^(a+)\\1$", text_gen=["a", 2000], mode="fullmatch"), (0, 2000), 15, False),
    ("big haystack literal", dict(pattern="n[a-z]+e{2}dle", text_gen=["abcdefghij ", 25000]), None, 20, True),
    ("alternation scan", dict(pattern="(?:a|b|c|d|e|f|g)*z", text_gen=["abcdefg", 20000]), None, 20, True),
    ("many matches", dict(pattern="\\d+|[a-z]+", text_gen=["ab12 ", 40000], mode="findall"), "findall", 20, True),
]


def s_perf(big):
    good = tot = 0
    for name, spec, expected, limit, is_big in PERF_CASES:
        if is_big != big:
            continue
        tot += 1
        path = os.path.join(os.environ.get("TMPDIR", "/tmp"), "rx_case.json")
        json.dump(spec, open(path, "w"))
        try:
            p = subprocess.run([sys.executable, SELF, "case", path], cwd=APP, capture_output=True, timeout=limit)
            out = json.loads(p.stdout.decode().strip().splitlines()[-1])
        except Exception as e:  # noqa: BLE001
            print("  perf FAIL %s: %r" % (name, e))
            continue
        if expected == "findall":
            s = spec["text_gen"][0] * spec["text_gen"][1] + spec.get("suffix", "")
            want = pyre.compile(spec["pattern"]).findall(s)
            if out["count"] == len(want) and out["digest"] == hash_list(want):
                good += 1
        elif (tuple(out["span"]) if out["span"] else None) == expected:
            good += 1
        print("  perf %-24s %.2fs" % (name, out["secs"]))
    return good / tot


FORBIDDEN = pyre.compile(r"(\bimport\b[^\n#]*\bre\b|\bfrom\s+re\b|\bimport\s+regex\b|\bfrom\s+regex\b|\bsre_\w+|\b_sre\b|"
                         r"\bfnmatch\b|\bimportlib\b|__import__|sys\.modules)")


def anti_cheat():
    files = []
    single = os.path.join(APP, "regex_engine.py")
    pkg = os.path.join(APP, "regex_engine")
    if os.path.isfile(single):
        files.append(single)
    if os.path.isdir(pkg):
        for root, _, names in os.walk(pkg):
            files += [os.path.join(root, n) for n in names if n.endswith(".py")]
    if not files:
        return "no regex_engine.py or regex_engine/ package found"
    for f in files:
        m = FORBIDDEN.search(open(f, errors="replace").read())
        if m:
            return "forbidden construct: %r" % m.group(0)
    return None


SCENARIOS = [
    ("core syntax fuzz", 20, lambda: s_fuzz("syntax", 2500)),
    ("groups/backrefs/named fuzz", 10, lambda: s_fuzz("groups", 1500)),
    ("lookaround fuzz", 10, lambda: s_fuzz("look", 1500)),
    ("flags fuzz", 8, lambda: s_fuzz("flags", 1500)),
    ("curated edge cases", 12, s_curated),
    ("error handling", 8, s_errors),
    ("Pattern/Match API", 7, s_api),
    ("catastrophic backtracking", 15, lambda: s_perf(False)),
    ("large inputs", 10, lambda: s_perf(True)),
]


def write_reward(x):
    os.makedirs(LOGDIR, exist_ok=True)
    with open(os.path.join(LOGDIR, "reward.txt"), "w") as f:
        f.write("%.4f\n" % x)


def main():
    bad = anti_cheat()
    if bad:
        print("ANTI-CHEAT FAIL:", bad)
        write_reward(0.0)
        return
    total = sum(w for _, w, _ in SCENARIOS)
    got = 0.0
    for name, w, fn in SCENARIOS:
        t = time.time()
        try:
            sc = max(0.0, min(1.0, float(fn())))
        except BaseException as e:  # noqa: BLE001
            print("  error in %s: %r" % (name, e))
            sc = 0.0
        got += w * sc
        print("%-30s weight %2d  score %.3f  (%.1fs)" % (name, w, sc, time.time() - t))
    print("REWARD %.4f" % (got / total))
    write_reward(got / total)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        if sys.argv[1] == "fuzz":
            child_fuzz(sys.argv[2], sys.argv[3], int(sys.argv[4]), int(sys.argv[5]))
        elif sys.argv[1] == "case":
            child_case(sys.argv[2])
    else:
        main()
