
import re
import sys
import unittest

sys.path.insert(0, "/app")
import regex_engine as rx  # noqa: E402

CASES = [
    (r"a+b", "xaab"), (r"(a|ab)(c|bcd)(d*)", "abcd"), (r"(?P<x>\w+)@(\w+)\.com", "me@site.com"),
    (r"(a)\1", "aa"), (r"a(?=b)", "ab"), (r"(?<=a)b", "ab"), (r"<.*?>", "<a><b>"), (r"^b$", "a\nb"),
]


class Basic(unittest.TestCase):
    def test_search(self):
        for pat, s in CASES:
            a, b = re.search(pat, s), rx.search(pat, s)
            self.assertEqual(a and (a.span(), a.groups()), b and (b.span(), b.groups()), pat)

    def test_error(self):
        with self.assertRaises(rx.error):
            rx.compile("(")


if __name__ == "__main__":
    unittest.main()
