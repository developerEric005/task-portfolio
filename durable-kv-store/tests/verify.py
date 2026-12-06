#!/usr/bin/env python3

import bisect
import hashlib
import os
import random
import re
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time

APP = os.environ.get("KV_APP", "/app")
LOGDIR = os.environ.get("KV_LOGDIR", "/logs/verifier")
SELF = os.path.abspath(__file__)
MIB = 1 << 20



def key_of(n):
    return (b"\x00\xff" + n.to_bytes(3, "big")) if n % 7 == 0 else (b"key-%05d" % n)


def make_op(seed, i, pool):
    r = random.Random("%s:%d" % (seed, i))

    def k():
        return key_of(r.randrange(pool))

    def v():
        return r.randbytes(r.choice([0, 1, 5, 20, 100, 300]))

    t = r.random()
    if t < 0.60:
        return ("put", k(), v())
    if t < 0.75:
        return ("del", k())
    subs = []
    for _ in range(r.randint(2, 5)):
        subs.append(("put", k(), v()) if r.random() < 0.7 else ("delete", k()))
    return ("batch", subs)


def apply_model(m, op):
    if op[0] == "put":
        m[op[1]] = op[2]
    elif op[0] == "del":
        m.pop(op[1], None)
    else:
        for s in op[1]:
            if s[0] == "put":
                m[s[1]] = s[2]
            else:
                m.pop(s[1], None)


def run_op(store, op):
    if op[0] == "put":
        store.put(op[1], op[2])
    elif op[0] == "del":
        store.delete(op[1])
    else:
        store.write_batch(list(op[1]))


def load_kv():
    if APP not in sys.path:
        sys.path.insert(0, APP)
    import kvstore
    return kvstore



def child_run(d, seed, pool, ack, compact_every):
    kvstore = load_kv()
    s = kvstore.KVStore(d)
    fd = os.open(ack, os.O_WRONLY | os.O_CREAT | os.O_APPEND)
    i = 0
    while True:
        run_op(s, make_op(seed, i, pool))
        i += 1
        os.write(fd, b"%d\n" % i)
        if compact_every and i % compact_every == 0:
            s.compact()


def child_lockprobe(d):
    kvstore = load_kv()
    try:
        s = kvstore.KVStore(d)
    except kvstore.LockedError:
        sys.exit(7)
    s.close()
    sys.exit(0)


def child_hold(d, ready):
    kvstore = load_kv()
    s = kvstore.KVStore(d)
    open(ready, "w").write("1")
    time.sleep(600)


def big_val(i):
    return hashlib.sha256(b"v%d" % i).digest() * 32768  # exactly 1 MiB


def child_mem(d):
    resource.setrlimit(resource.RLIMIT_DATA, (256 * MIB, 256 * MIB))
    kvstore = load_kv()
    n = 400
    s = kvstore.KVStore(d)
    for b in range(0, n, 4):
        s.write_batch([("put", b"big-%04d" % i, big_val(i)) for i in range(b, b + 4)])
    s.close()
    s = kvstore.KVStore(d)
    r = random.Random(5)
    for _ in range(40):
        i = r.randrange(n)
        assert s.get(b"big-%04d" % i) == big_val(i)
    cnt = total = 0
    for k, v in s.scan():
        assert v == big_val(int(k[4:]))
        cnt += 1
        total += len(v)
    assert cnt == n and total == n * MIB and len(s) == n
    s.close()



TMPROOT = tempfile.mkdtemp(prefix="kvverify-")


def tmpdb():
    return os.path.join(tempfile.mkdtemp(dir=TMPROOT), "db")


def tmpdir():
    return tempfile.mkdtemp(dir=TMPROOT)


def raises(exc, fn, *a):
    try:
        fn(*a)
    except exc:
        return True
    except Exception:
        return False
    return False


class Checks:
  

    def __init__(self):
        self.res = []

    def add(self, fn):
        try:
            self.res.append(bool(fn()))
        except Exception:
            self.res.append(False)

    def score(self):
        return sum(self.res) / len(self.res) if self.res else 0.0


def fraction(checks):
    res = []
    for f in checks:
        try:
            res.append(bool(f()))
        except Exception:
            res.append(False)
    return sum(res) / len(res) if res else 0.0


def same_state(store, model):
    items = list(store.scan())
    return items == sorted(model.items()) and len(store) == len(model)


def tier(t, full, half):
    return 1.0 if t <= full else (0.5 if t <= half else 0.0)



def s_basic():
    kvs = load_kv()
    d = tmpdb()
    s = kvs.KVStore(d)
    c = Checks()
    c.add(lambda: s.get(b"x") is None)
    s.put(b"x", b"1")
    c.add(lambda: s.get(b"x") == b"1")
    s.put(b"x", b"2")
    c.add(lambda: s.get(b"x") == b"2")
    c.add(lambda: s.delete(b"x") is True)
    c.add(lambda: s.get(b"x") is None)
    c.add(lambda: s.delete(b"x") is False)
    s.put(b"e", b"")
    c.add(lambda: s.get(b"e") == b"")
    s.put(b"", b"empty-key")
    c.add(lambda: s.get(b"") == b"empty-key")
    blob = os.urandom(MIB)
    s.put(b"blob", blob)
    c.add(lambda: s.get(b"blob") == blob)
    bin_k = bytes(range(256))
    s.put(bin_k, bin_k[::-1])
    c.add(lambda: s.get(bin_k) == bin_k[::-1])
    c.add(lambda: len(s) == 4)
    c.add(lambda: raises(TypeError, s.put, "str", b"v"))
    c.add(lambda: raises(TypeError, s.put, b"k", "str"))
    c.add(lambda: raises(TypeError, s.get, "str"))
    s.close()
    s.close()
    c.add(lambda: raises(ValueError, s.get, b"x"))
    c.add(lambda: raises(ValueError, s.put, b"x", b"y"))
    s2 = kvs.KVStore(d)
    c.add(lambda: s2.get(b"blob") == blob and s2.get(b"e") == b"" and s2.get(b"") == b"empty-key")
    c.add(lambda: len(s2) == 4)
    s2.close()
    with kvs.KVStore(d) as s3:
        c.add(lambda: s3.get(bin_k) == bin_k[::-1])
    return c.score()


def s_scan():
    kvs = load_kv()
    s = kvs.KVStore(tmpdb())
    keys = [b"", b"a", b"aa", b"ab", b"b", b"ba", b"c", b"\x00", b"\xff", b"\xff\xff", b"a\x00"]
    for k in keys:
        s.put(k, b"v" + k)
    allk = sorted(keys)
    c = Checks()
    c.add(lambda: [k for k, _ in s.scan()] == allk)
    c.add(lambda: all(v == b"v" + k for k, v in s.scan()))
    c.add(lambda: [k for k, _ in s.scan(b"a", b"b")] == [k for k in allk if b"a" <= k < b"b"])
    c.add(lambda: [k for k, _ in s.scan(start=b"aa")] == [k for k in allk if k >= b"aa"])
    c.add(lambda: [k for k, _ in s.scan(end=b"b")] == [k for k in allk if k < b"b"])
    c.add(lambda: [k for k, _ in s.scan(limit=3)] == allk[:3])
    c.add(lambda: list(s.scan(limit=0)) == [])
    c.add(lambda: list(s.scan(b"b", b"b")) == [] and list(s.scan(b"c", b"a")) == [])
    c.add(lambda: [k for k, _ in s.scan(b"ac", b"bz")] == [k for k in allk if b"ac" <= k < b"bz"])
    c.add(lambda: all(isinstance(k, bytes) and isinstance(v, bytes) for k, v in s.scan()))
    # randomized ranges against a model
    r = random.Random(11)
    model = {}
    big = kvs.KVStore(tmpdb())
    pending = []
    for i in range(2000):
        k = r.randbytes(r.randint(0, 6))
        v = r.randbytes(r.randint(0, 20))
        model[k] = v
        pending.append(("put", k, v))
        if len(pending) == 200:
            big.write_batch(pending)
            pending = []
    big.write_batch(pending)
    dels = [("delete", k) for k in r.sample(sorted(model), 300)]
    for _, k in dels:
        del model[k]
    for b in range(0, len(dels), 100):
        big.write_batch(dels[b:b + 100])
    ordered = sorted(model.items())

    def rnd_ranges():
        for _ in range(150):
            a = r.randbytes(r.randint(0, 3)) if r.random() < 0.8 else None
            b = r.randbytes(r.randint(0, 3)) if r.random() < 0.8 else None
            lim = r.choice([None, 1, 5, 50])
            exp = [kv for kv in ordered if (a is None or kv[0] >= a) and (b is None or kv[0] < b)]
            if lim is not None:
                exp = exp[:lim]
            if list(big.scan(a, b, lim)) != exp:
                return False
        return True

    c.add(rnd_ranges)
    return c.score()


def s_batch():
    kvs = load_kv()
    d = tmpdb()
    s = kvs.KVStore(d)
    c = Checks()
    s.write_batch([("put", b"a", b"1"), ("put", b"a", b"2"), ("put", b"b", b"x"), ("delete", b"b"), ("put", b"c", b"3")])
    c.add(lambda: s.get(b"a") == b"2" and s.get(b"b") is None and s.get(b"c") == b"3")
    s.write_batch([("delete", b"nope"), ("delete", b"a"), ("put", b"a", b"again")])
    c.add(lambda: s.get(b"a") == b"again")
    s.write_batch([])
    c.add(lambda: len(s) == 2)
    before = list(s.scan())
    c.add(lambda: raises(ValueError, s.write_batch, [("put", b"z", b"1"), ("bogus", b"q")]))
    c.add(lambda: list(s.scan()) == before)
    c.add(lambda: raises(TypeError, s.write_batch, [("put", b"z", b"1"), ("put", "str", b"2")]))
    c.add(lambda: list(s.scan()) == before)
    c.add(lambda: raises(ValueError, s.write_batch, [("put", b"z")]))
    c.add(lambda: list(s.scan()) == before)
    s.write_batch([("put", b"t%d" % i, b"v") for i in range(500)])
    s.close()
    s2 = kvs.KVStore(d)
    c.add(lambda: len(s2) == 502 and s2.get(b"a") == b"again" and s2.get(b"t499") == b"v")
    s2.close()
    return c.score()


def s_persist():
    kvs = load_kv()
    d = tmpdb()
    model, pool, n = {}, 400, 600
    s = kvs.KVStore(d)
    ok = []
    for i in range(n):
        op = make_op("persist", i, pool)
        run_op(s, op)
        apply_model(model, op)
        if i % 200 == 199:
            s.close()
            s = kvs.KVStore(d)
            ok.append(same_state(s, model))
        if i == 300:
            s.compact()
            ok.append(same_state(s, model))
    s.compact()
    s.compact()
    ok.append(same_state(s, model))
    s.put(b"after-compact", b"yes")
    model[b"after-compact"] = b"yes"
    s.close()
    s = kvs.KVStore(d)
    ok.append(same_state(s, model))
    ok.append(all(s.get(k) == v for k, v in model.items()))
    leftovers = [f for f in os.listdir(d) if f.endswith(".tmp")]
    ok.append(not leftovers)
    s.close()
    return sum(ok) / len(ok)



def build_trace(seed, n, pool):
    kvs = load_kv()
    d = tmpdb()
    s = kvs.KVStore(d)
    wal = os.path.join(d, "wal.log")
    sizes = [os.path.getsize(wal)]
    model, models = {}, [{}]
    for i in range(n):
        op = make_op(seed, i, pool)
        run_op(s, op)
        apply_model(model, op)
        sizes.append(os.path.getsize(wal))
        models.append(dict(model))
    s.close()
    return d, sizes, models


def damage_trials(kind):
    kvs = load_kv()
    r = random.Random(99 if kind == "trunc" else 77)
    base, sizes, models = build_trace("trace-" + kind, 150, 60)
    growth = [j for j in range(1, len(sizes)) if sizes[j] > sizes[j - 1]]
    good = trials = 0
    for t in range(40):
        j = r.choice(growth)
        if kind == "trunc":
            pt = sizes[j] if t % 5 == 0 else r.randrange(sizes[j - 1], sizes[j])
        else:
            pt = r.randrange(sizes[j - 1], sizes[j])
        expected = models[bisect.bisect_right(sizes, pt) - 1]
        trials += 1
        try:
            d = tmpdb()
            shutil.copytree(base, d)
            wal = os.path.join(d, "wal.log")
            if kind == "trunc":
                with open(wal, "r+b") as f:
                    f.truncate(pt)
            else:
                with open(wal, "r+b") as f:
                    f.seek(pt)
                    b = f.read(1)
                    f.seek(pt)
                    f.write(bytes([b[0] ^ r.randrange(1, 256)]))
            s = kvs.KVStore(d)
            if not same_state(s, expected):
                s.close()
                continue
            s.put(b"post-recovery", b"ok")
            s.close()
            s = kvs.KVStore(d)
            exp2 = dict(expected)
            exp2[b"post-recovery"] = b"ok"
            if same_state(s, exp2):
                good += 1
            s.close()
        except Exception:
            pass
    return good / trials


def s_torn():
    return damage_trials("trunc")


def s_corrupt():
    return damage_trials("flip")


def read_ack(path):
    try:
        data = open(path, "rb").read()
    except OSError:
        return 0
    lines = data.split(b"\n")
    lines = lines[:-1]  # last piece is empty or a partial line
    return int(lines[-1]) if lines else 0


def s_kill():
    kvs = load_kv()
    r = random.Random(1234)
    runs, good = 25, 0
    for run in range(runs):
        d = tmpdb()
        ack = os.path.join(tmpdir(), "ack")
        seed, pool = "kill%d" % run, r.choice([150, 3000])
        p = subprocess.Popen([sys.executable, SELF, "child", d, seed, str(pool), ack, str(r.choice([0, 200, 700]))],
                             cwd=APP, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        t0 = time.time()
        while time.time() - t0 < 20 and p.poll() is None and read_ack(ack) < 1:
            time.sleep(0.01)
        time.sleep(r.uniform(0, 0.9))
        p.kill()
        p.wait()
        try:
            k = read_ack(ack)
            if k < 1:
                continue
            m = {}
            for i in range(k):
                apply_model(m, make_op(seed, i, pool))
            m2 = dict(m)
            apply_model(m2, make_op(seed, k, pool))
            t1 = time.time()
            s = kvs.KVStore(d)
            if time.time() - t1 > 20:
                s.close()
                continue
            if not (same_state(s, m) or same_state(s, m2)):
                s.close()
                continue
            s.put(b"after-kill", b"1")
            s.close()
            s = kvs.KVStore(d)
            if s.get(b"after-kill") == b"1":
                good += 1
            s.close()
        except Exception:
            pass
    return good / runs


def s_lock():
    kvs = load_kv()
    d = tmpdb()
    c = Checks()
    s = kvs.KVStore(d)
    c.add(lambda: raises(kvs.LockedError, kvs.KVStore, d))
    c.add(lambda: subprocess.call([sys.executable, SELF, "lockprobe", d], cwd=APP) == 7)
    s.close()
    c.add(lambda: subprocess.call([sys.executable, SELF, "lockprobe", d], cwd=APP) == 0)
    ready = os.path.join(tmpdir(), "ready")
    holder = subprocess.Popen([sys.executable, SELF, "hold", d, ready], cwd=APP,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    t0 = time.time()
    while not os.path.exists(ready) and time.time() - t0 < 20 and holder.poll() is None:
        time.sleep(0.02)
    c.add(lambda: raises(kvs.LockedError, kvs.KVStore, d))
    holder.kill()
    holder.wait()

    def reopen_after_kill():
        s2 = kvs.KVStore(d)
        s2.close()
        return True

    c.add(reopen_after_kill)
    return c.score()



def s_memory():
    d = tmpdb()
    try:
        p = subprocess.run([sys.executable, SELF, "memchild", d], cwd=APP, timeout=900,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    except subprocess.TimeoutExpired:
        return 0.0
    if p.returncode != 0:
        print("memchild stderr:", p.stderr.decode(errors="replace")[-500:])
    return 1.0 if p.returncode == 0 else 0.0


PERF = {}


def fsync_cost():
    d = tmpdir()
    fd = os.open(os.path.join(d, "f"), os.O_WRONLY | os.O_CREAT | os.O_APPEND)
    ts = []
    for _ in range(15):
        t = time.time()
        os.write(fd, b"x" * 200)
        os.fsync(fd)
        ts.append(time.time() - t)
    os.close(fd)
    ts.sort()
    return ts[len(ts) // 2]


def perf_fixture():
    if PERF:
        return PERF
    kvs = load_kv()
    cost = fsync_cost()
    d = tmpdb()
    s = kvs.KVStore(d)
    n = 200000

    def key(i):
        return b"pk-%07d" % i

    def val(i):
        return (b"%07d" % i) * 7

    t = time.time()
    for b in range(0, n, 1000):
        s.write_batch([("put", key(i), val(i)) for i in range(b, b + 1000)])
    PERF["write"] = time.time() - t
    PERF["fsync_ms"] = cost * 1000
    # 200 calls; allow up to 2 fsyncs per call, so only CPU/IO overhead beyond that is scored
    PERF["write_adj"] = max(0.0, PERF["write"] - 2 * 200 * cost)
    s.close()
    t = time.time()
    s = kvs.KVStore(d)
    PERF["recover"] = time.time() - t
    r = random.Random(3)
    idxs = [r.randrange(n) for _ in range(30000)]
    t = time.time()
    good = all(s.get(key(i)) == val(i) for i in idxs)
    PERF["read"] = time.time() - t
    t = time.time()
    cnt = sum(1 for _ in s.scan())
    PERF["scan"] = time.time() - t
    PERF["ok"] = good and cnt == n and len(s) == n
    s.close()
    return PERF


def s_perf_write():
    p = perf_fixture()
    return tier(p["write_adj"], W_FULL, W_HALF) if p["ok"] else 0.0


def s_perf_recover():
    p = perf_fixture()
    return tier(p["recover"], R_FULL, R_HALF) if p["ok"] else 0.0


def s_perf_read():
    p = perf_fixture()
    return tier(p["read"], G_FULL, G_HALF) if p["ok"] else 0.0


def s_perf_scan():
    p = perf_fixture()
    return tier(p["scan"], S_FULL, S_HALF) if p["ok"] else 0.0


def s_space():
    kvs = load_kv()
    d = tmpdb()
    s = kvs.KVStore(d)
    r = random.Random(21)
    keys = [b"sp-%04d" % i for i in range(1000)]
    final = {}
    for rnd in range(100):
        batch = []
        for k in keys:
            v = r.randbytes(1000)
            final[k] = v
            batch.append(("put", k, v))
        s.write_batch(batch)
    s.compact()
    intact = same_state(s, final)
    s.close()
    size = sum(os.path.getsize(os.path.join(d, f)) for f in os.listdir(d))
    live = sum(len(k) + len(v) for k, v in final.items())
    print("space: size=%d live=%d ratio=%.2f" % (size, live, size / live))
    if not intact:
        return 0.0
    return tier(size / live, 3.0, 10.0)



W_FULL, W_HALF = 6.0, 20.0
R_FULL, R_HALF = 3.0, 10.0
G_FULL, G_HALF = 2.0, 6.0
S_FULL, S_HALF = 3.0, 10.0

SCENARIOS = [
    ("basic semantics", 8, s_basic),
    ("scan semantics", 8, s_scan),
    ("batch semantics", 8, s_batch),
    ("persistence + compaction", 8, s_persist),
    ("torn wal tail recovery", 12, s_torn),
    ("mid-log corruption recovery", 10, s_corrupt),
    ("SIGKILL crash consistency", 17, s_kill),
    ("directory locking", 4, s_lock),
    ("memory-bounded large values", 7, s_memory),
    ("perf: bulk write", 4, s_perf_write),
    ("perf: recovery time", 3, s_perf_recover),
    ("perf: point reads", 3, s_perf_read),
    ("perf: full scan", 2, s_perf_scan),
    ("space after compaction", 6, s_space),
]

FORBIDDEN = re.compile(r"\b(sqlite3|shelve|lmdb|plyvel|rocksdb|leveldb|dbm|tinydb|diskcache)\b")


def anti_cheat():
    files = []
    single = os.path.join(APP, "kvstore.py")
    pkg = os.path.join(APP, "kvstore")
    if os.path.isfile(single):
        files.append(single)
    if os.path.isdir(pkg):
        for root, _, names in os.walk(pkg):
            files += [os.path.join(root, n) for n in names if n.endswith(".py")]
    if not files:
        return "no kvstore.py or kvstore/ package found"
    for f in files:
        m = FORBIDDEN.search(open(f, errors="replace").read())
        if m:
            return "forbidden library referenced: %s" % m.group(1)
    return None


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
        print("%-34s weight %2d  score %.2f  (%.1fs)" % (name, w, sc, time.time() - t))
    if PERF:
        print("perf raw:", {k: (round(v, 2) if isinstance(v, float) else v) for k, v in PERF.items()})
    reward = got / total
    print("REWARD %.4f" % reward)
    write_reward(reward)
    shutil.rmtree(TMPROOT, ignore_errors=True)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        cmd = sys.argv[1]
        if cmd == "child":
            child_run(sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5], int(sys.argv[6]))
        elif cmd == "lockprobe":
            child_lockprobe(sys.argv[2])
        elif cmd == "hold":
            child_hold(sys.argv[2], sys.argv[3])
        elif cmd == "memchild":
            child_mem(sys.argv[2])
    else:
        main()
