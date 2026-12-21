"""Cross-check against a second source, without the network."""
import os
import sqlite3
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import db, verify  # noqa: E402


class Verify(unittest.TestCase):
    def setUp(self):
        self.con = db.connect(":memory:")
        cols = [r[1] for r in self.con.execute("PRAGMA table_info(quotes)")]
        def put(code, mk, close):
            row = {c: None for c in cols}
            row.update(date="2026-12-21", code=code, market=mk, name="x", close=close)
            self.con.execute(f"INSERT INTO quotes ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                             [row[c] for c in cols])
        put("1234", "tse", 100.0)
        put("2330", "otc", 50.0)
        self.cfg = {"holdings": [{"code": "1234"}, {"code": "AAPL", "market": "US"}, {"code": "2330"}, {"code": "0050"}]}

    def test_positions_and_states(self):
        theirs = {"1234": {"2026-12-21": 100.0}, "2330": {"2026-12-21": 52.0}}
        rows = verify.run(self.con, self.cfg, fetch=lambda c, m: theirs.get(c, {}))
        self.assertEqual([(r[0], r[1]) for r in rows], [(1, "ok"), (3, "diff"), (4, "none")])
        text = "\n".join(verify.report(rows))
        self.assertIn("1/3", text)
        self.assertIn("持股第 3 檔", text)
        for code in ("1234", "2330", "0050", "AAPL"):
            self.assertNotIn(code, text)

    def test_missing_and_fetch_error(self):
        def boom(c, m):
            raise RuntimeError("x")
        rows = verify.run(self.con, {"holdings": [{"code": "1234"}]}, fetch=boom)
        self.assertEqual(rows[0][1], "missing")

    def test_tolerance(self):
        self.assertEqual(verify.compare(100.5, 100.0)[0], "ok")
        self.assertEqual(verify.compare(101.0, 100.0)[0], "diff")


if __name__ == "__main__":
    unittest.main()
