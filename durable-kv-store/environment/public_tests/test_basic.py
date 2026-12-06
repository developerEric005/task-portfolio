
import os
import sys
import tempfile
import unittest

sys.path.insert(0, "/app")
from kvstore import KVStore  # noqa: E402


class Basic(unittest.TestCase):
    def setUp(self):
        self.d = os.path.join(tempfile.mkdtemp(), "db")

    def test_put_get_delete(self):
        with KVStore(self.d) as s:
            self.assertIsNone(s.get(b"a"))
            s.put(b"a", b"1")
            self.assertEqual(s.get(b"a"), b"1")
            self.assertTrue(s.delete(b"a"))
            self.assertFalse(s.delete(b"a"))

    def test_reopen(self):
        with KVStore(self.d) as s:
            s.put(b"a", b"1")
        with KVStore(self.d) as s:
            self.assertEqual(s.get(b"a"), b"1")

    def test_scan_and_batch(self):
        with KVStore(self.d) as s:
            s.write_batch([("put", b"b", b"2"), ("put", b"a", b"1"), ("put", b"c", b"3")])
            self.assertEqual(list(s.scan(b"a", b"c")), [(b"a", b"1"), (b"b", b"2")])


if __name__ == "__main__":
    unittest.main()
