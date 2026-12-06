#!/bin/bash
set -e
cat > /app/kvstore.py <<'KVEOF'

import bisect
import fcntl
import os
import struct
import zlib


class LockedError(Exception):



_REC = struct.Struct("<II")   # crc32, payload length
_OPH = struct.Struct("<BII")  # op, key length, value length
_PUT, _DEL = 1, 2
_AUTO_COMPACT_MIN = 64 << 20
_CHUNK_BYTES = 4 << 20


def _need_bytes(x, what):
    if not isinstance(x, bytes):
        raise TypeError("%s must be bytes" % what)


def _frame(payload):
    ln = len(payload)
    crc = zlib.crc32(payload, zlib.crc32(struct.pack("<I", ln)))
    return _REC.pack(crc, ln) + payload


def _parse(payload):
    ops, p, n = [], 0, len(payload)
    while p < n:
        if p + 9 > n:
            return None
        kind, kl, vl = _OPH.unpack_from(payload, p)
        p += 9
        if kind == _PUT:
            need = kl + vl
        elif kind == _DEL and vl == 0:
            need = kl
        else:
            return None
        if p + need > n:
            return None
        key = payload[p:p + kl]
        ops.append((kind, key, p + kl, vl))
        p += need
    return ops


class KVStore:
    def __init__(self, path):
        self._closed = True
        self._fd = self._lockfd = -1
        self._dir = os.fspath(path)
        os.makedirs(self._dir, exist_ok=True)
        self._lockfd = os.open(os.path.join(self._dir, "LOCK"), os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(self._lockfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(self._lockfd)
            raise LockedError(self._dir) from None
        try:
            self._wal = os.path.join(self._dir, "wal.log")
            if os.path.exists(self._wal + ".tmp"):
                os.unlink(self._wal + ".tmp")
            existed = os.path.exists(self._wal)
            self._fd = os.open(self._wal, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o644)
            if not existed:
                self._fsync_dir()
            self._idx = {}
            self._live = 0
            self._sorted = None
            self._size = self._recover()
            self._closed = False
        except BaseException:
            for fd in (self._fd, self._lockfd):
                if fd >= 0:
                    os.close(fd)
            raise

    # ---- internals ----
    def _fsync_dir(self):
        fd = os.open(self._dir, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def _check_open(self):
        if self._closed:
            raise ValueError("store is closed")

    def _apply(self, kind, k, voff, vlen):
        if kind == _PUT:
            old = self._idx.get(k)
            if old is None:
                self._sorted = None
                self._live += len(k) + vlen + 9
            else:
                self._live += vlen - old[1]
            self._idx[k] = (voff, vlen)
        else:
            old = self._idx.pop(k, None)
            if old is not None:
                self._live -= len(k) + old[1] + 9
                self._sorted = None

    def _recover(self):
        size = os.fstat(self._fd).st_size
        pos = 0
        with open(self._wal, "rb", buffering=1 << 20) as f:
            while pos + 8 <= size:
                hdr = f.read(8)
                if len(hdr) < 8:
                    break
                crc, ln = _REC.unpack(hdr)
                if ln > size - pos - 8:
                    break
                payload = f.read(ln)
                if len(payload) != ln:
                    break
                if zlib.crc32(payload, zlib.crc32(struct.pack("<I", ln))) != crc:
                    break
                ops = _parse(payload)
                if ops is None:
                    break
                base = pos + 8
                for kind, k, voff, vlen in ops:
                    self._apply(kind, k, base + voff, vlen)
                pos += 8 + ln
        if pos != size:
            os.ftruncate(self._fd, pos)
            os.fsync(self._fd)
        return pos

    def _pread(self, n, off):
        if n == 0:
            return b""
        out = os.pread(self._fd, n, off)
        while len(out) < n:
            more = os.pread(self._fd, n - len(out), off + len(out))
            if not more:
                raise IOError("short read")
            out += more
        return out

    def _commit(self, ops):
        parts, layout, off = [], [], 0
        for op in ops:
            if op[0] == "put":
                k, v = op[1], op[2]
                parts += [_OPH.pack(_PUT, len(k), len(v)), k, v]
                layout.append((_PUT, k, off + 9 + len(k), len(v)))
                off += 9 + len(k) + len(v)
            else:
                k = op[1]
                parts += [_OPH.pack(_DEL, len(k), 0), k]
                layout.append((_DEL, k, 0, 0))
                off += 9 + len(k)
        rec = _frame(b"".join(parts))
        start = self._size
        try:
            mv, w = memoryview(rec), 0
            while w < len(rec):
                w += os.write(self._fd, mv[w:])
            os.fsync(self._fd)
        except BaseException:
            try:
                os.ftruncate(self._fd, start)
            except OSError:
                pass
            raise
        self._size = start + len(rec)
        for kind, k, voff, vlen in layout:
            self._apply(kind, k, start + 8 + voff, vlen)
        if self._size > _AUTO_COMPACT_MIN and self._size - self._live > self._live:
            self.compact()

    def _sorted_keys(self):
        if self._sorted is None:
            self._sorted = sorted(self._idx)
        return self._sorted

    
    def put(self, key, value):
        self._check_open()
        _need_bytes(key, "key")
        _need_bytes(value, "value")
        self._commit([("put", key, value)])

    def get(self, key):
        self._check_open()
        _need_bytes(key, "key")
        loc = self._idx.get(key)
        if loc is None:
            return None
        return self._pread(loc[1], loc[0])

    def delete(self, key):
        self._check_open()
        _need_bytes(key, "key")
        if key not in self._idx:
            return False
        self._commit([("delete", key)])
        return True

    def write_batch(self, ops):
        self._check_open()
        norm = []
        for op in ops:
            if not isinstance(op, (tuple, list)) or not op:
                raise ValueError("bad op")
            if op[0] == "put" and len(op) == 3:
                _need_bytes(op[1], "key")
                _need_bytes(op[2], "value")
                norm.append(("put", op[1], op[2]))
            elif op[0] == "delete" and len(op) == 2:
                _need_bytes(op[1], "key")
                norm.append(("delete", op[1]))
            else:
                raise ValueError("bad op")
        if norm:
            self._commit(norm)

    def scan(self, start=None, end=None, limit=None):
        self._check_open()
        keys = self._sorted_keys()
        lo = 0 if start is None else bisect.bisect_left(keys, start)
        hi = len(keys) if end is None else bisect.bisect_left(keys, end)
        sel = keys[lo:hi] if limit is None else keys[lo:min(hi, lo + max(limit, 0))]
        return self._iter(sel)

    def _iter(self, sel):
        for k in sel:
            loc = self._idx.get(k)
            if loc is not None:
                yield k, self._pread(loc[1], loc[0])

    def compact(self):
        self._check_open()
        tmp = self._wal + ".tmp"
        keys = self._sorted_keys()
        newidx, pos = {}, 0
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
        try:
            i = 0
            while i < len(keys):
                parts, layout, off, nbytes = [], [], 0, 0
                while i < len(keys) and nbytes < _CHUNK_BYTES:
                    k = keys[i]
                    voff0, vl = self._idx[k]
                    v = self._pread(vl, voff0)
                    parts += [_OPH.pack(_PUT, len(k), vl), k, v]
                    layout.append((k, off + 9 + len(k), vl))
                    off += 9 + len(k) + vl
                    nbytes += 9 + len(k) + vl
                    i += 1
                rec = _frame(b"".join(parts))
                mv, w = memoryview(rec), 0
                while w < len(rec):
                    w += os.write(fd, mv[w:])
                for k, voff, vl in layout:
                    newidx[k] = (pos + 8 + voff, vl)
                pos += len(rec)
            os.fsync(fd)
        except BaseException:
            os.close(fd)
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        os.close(fd)
        os.rename(tmp, self._wal)
        self._fsync_dir()
        os.close(self._fd)
        self._fd = os.open(self._wal, os.O_RDWR | os.O_APPEND)
        self._idx = newidx
        self._size = pos
        self._live = sum(len(k) + v[1] + 9 for k, v in newidx.items())

    def __len__(self):
        self._check_open()
        return len(self._idx)

    def close(self):
        if self._closed:
            return
        self._closed = True
        os.close(self._fd)
        os.close(self._lockfd)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass
KVEOF
