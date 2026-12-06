# Durable key-value store

Implement a persistent, crash-safe key-value store in **pure Python (standard library only)**
in `/app/kvstore.py`. A stub with the full API is already there. You may split the code into a
package `/app/kvstore/` instead, but `import kvstore` must expose the API below.

Your work is graded by a hidden verifier that kills your process at random moments, damages your
files on disk, limits your memory, and measures speed. A few visible sanity tests live in
`/app/public_tests` (`python -m unittest discover /app/public_tests`); passing them is far from enough.

## API

```python
class LockedError(Exception): ...

class KVStore:
    def __init__(self, path)                 # creates the directory if missing, then recovers
    def put(self, key: bytes, value: bytes) -> None
    def get(self, key: bytes) -> bytes | None
    def delete(self, key: bytes) -> bool     # True if the key existed
    def write_batch(self, ops: list) -> None # ("put", k, v) / ("delete", k) items, all-or-nothing
    def scan(self, start=None, end=None, limit=None)  # iterator of (key, value), sorted by key bytes
    def compact(self) -> None
    def __len__(self) -> int                 # number of live keys
    def close(self) -> None                  # idempotent; also usable as a context manager
```

- Keys and values are `bytes` (empty key and empty value are both valid; an empty value is not
  the same as a missing key). Anything else raises `TypeError`. Any call after `close()` raises `ValueError`.
- `scan` returns keys in bytewise order, `start` inclusive, `end` exclusive, at most `limit` items.
  The store is not modified while a scan is being consumed.
- In a batch, ops apply in order (the last op on a key wins). A malformed op raises `ValueError`
  and must leave the store completely unchanged. An empty batch is a no-op.
- The store is single-threaded, but a directory may be open by only one `KVStore` at a time, in
  any process. A second open raises `LockedError`. The lock must be released if the holder is killed.

## Durability and crash consistency

- When `put`, `delete` or `write_batch` returns, its effect must survive the process being killed
  with `SIGKILL` at any moment, and a batch is atomic. After a kill, reopening must show exactly the
  state after the last acknowledged call, or that state plus the one call that was in flight, applied
  completely. Never anything in between.
- `compact()` may be interrupted at any point without losing or changing any data.

## On-disk contract (the verifier relies on it)

- The store lives in the directory `path`. The write-ahead log is the file `path/wal.log`. It is
  append-only until a compaction replaces it.
- Every call that changes the store and succeeds appends exactly **one** record to `wal.log`
  (a `write_batch` is one record). A `delete` of a missing key and an empty batch may append nothing.
- The first bytes of the file are not special: an empty store may have an empty `wal.log`.
  The log contents up to the end of record _i_ must fully determine the state after call _i_.
- On open, a record that is truncated or corrupted (any single damaged byte in a record) is
  discarded together with everything after it. Recovery must then leave the store **writable**:
  later writes must survive another reopen, so bad bytes must not resurface.
- No automatic compaction or log rotation may happen while `wal.log` is below 64 MiB.

## Resource limits

- Do not hold all values in memory. The grader opens a store holding hundreds of MiB under a 256 MiB
  data-memory limit, including recovery, `get` and a full `scan`.
- Recovery of a store with 200,000 small keys, bulk writing, point reads, a full scan, and the
  on-disk size after `compact()` (it must be within a small factor of the live data) are all timed or measured.

## Rules

- Standard library only. Do not use or mention `sqlite3`, `dbm`, `shelve`, `lmdb`, `leveldb`,
  `plyvel`, `rocksdb`, `tinydb` or `diskcache`; a solution that does scores 0.
- The machine is offline. Your final answer is whatever is in `/app` when you finish.
