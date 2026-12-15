"""Intraday (盤中) quotes: MIS parsing edge cases and core.live batching.
Crafted JSON in the shape of mis.twse.com.tw getStockInfo; generic codes only."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import live, net, sources  # noqa: E402


def row(c, ex="tse", **kw):
    m = {"c": c, "n": "N" + c, "ex": ex, "y": "100.00", "z": "101.00", "v": "10",
         "t": "10:00:00", "d": "20261214", "u": "110.00"}
    m.update(kw)
    return m


class Mis(unittest.TestCase):
    def test_no_trade_uses_last_trade_pz(self):
        q = sources.parse_mis({"msgArray": [row("2330", z="-", pz="102.00", b="101.50_101.00_")]})
        self.assertAlmostEqual(q["2330"]["price"], 102)

    def test_locked_limit_down_uses_ask_not_ref(self):
        # Locked at limit-down: no trade in the snapshot, no bids, asks at the limit.
        q = sources.parse_mis({"msgArray": [row("1234", ex="otc", z="-", b="-", a="90.00_90.10_")]})
        self.assertAlmostEqual(q["1234"]["price"], 90)
        self.assertAlmostEqual(q["1234"]["pct"], -10)

    def test_locked_limit_up_uses_bid(self):
        q = sources.parse_mis({"msgArray": [row("1234", z="-", b="110.00_109.50_", a="-")]})
        self.assertAlmostEqual(q["1234"]["pct"], 10)

    def test_nothing_at_all_falls_back_to_ref(self):
        q = sources.parse_mis({"msgArray": [row("0050", z="-", b="-", a="-")]})
        self.assertAlmostEqual(q["0050"]["pct"], 0)

    def test_zero_prices_ignored(self):
        q = sources.parse_mis({"msgArray": [row("0050", z="-", pz="0.0000", b="0.0000_", a="99.00_")]})
        self.assertAlmostEqual(q["0050"]["price"], 99)

    def test_date(self):
        q = sources.parse_mis({"msgArray": [row("2330"), row("1234", d="")]})
        self.assertEqual(q["2330"]["date"], "2026-12-14")
        self.assertEqual(q["1234"]["date"], "")


class Build(unittest.TestCase):
    CFG = {"holdings": [{"code": "2330"}, {"code": "1234"}, {"code": "AAPL", "market": "US"}],
           "themes": {"g": ["2330", "1234", "0050"]}}

    def test_quote_date_and_missing(self):
        js = {"msgArray": [row("2330", d="20261211", t="13:30:00"), row("0050", d="20261211"),
                           {"c": "t00", "n": "IDX", "ex": "tse", "y": "100", "z": "101", "t": "13:30:00", "d": "20261211"}]}
        d = live.build(self.CFG, sources.parse_mis(js))
        self.assertEqual(d["date"], "2026-12-11")   # trading day of the quotes, not the run day
        self.assertEqual(d["time"], "13:30:00")
        self.assertEqual(d["hold_missing"], 1)
        self.assertIn("加權指數", d["index"])
        # every fetched stock (not the index) gets a compact quote for phone-added holdings
        self.assertIn("0050", d["q"])
        self.assertNotIn("t00", d["q"])
        self.assertEqual(len(d["q"]["0050"]), 3)


class Fetch(unittest.TestCase):
    def test_short_timeout_and_gives_up_after_failures_in_a_row(self):
        calls = []

        def boom(url, params=None, **kw):
            calls.append(kw)
            raise net.FetchError("down")
        with mock.patch.object(net, "get_json", boom):
            got, bad = live.fetch([f"tse_{i:04d}.tw" for i in range(200)], batch=20)
        self.assertEqual(got, {})
        self.assertEqual(len(calls), 3)              # stopped early instead of 10 slow batches
        self.assertEqual(bad, 10)                    # every batch counted as failed
        self.assertEqual(calls[0]["timeout"], 10)
        self.assertEqual(calls[0]["retries"], 1)

    def test_one_bad_batch_does_not_stop(self):
        n = {"i": 0}

        def flaky(url, params=None, **kw):
            n["i"] += 1
            if n["i"] == 1:
                raise net.FetchError("blip")
            return {"msgArray": [row(params["ex_ch"].split("|")[0][4:8])]}
        with mock.patch.object(net, "get_json", flaky):
            got, bad = live.fetch(["tse_1234.tw", "tse_2330.tw", "tse_0050.tw"], batch=1)
        self.assertEqual(bad, 1)
        self.assertEqual(sorted(got), ["0050", "2330"])


class Main(unittest.TestCase):
    def test_writes_trading_day_next_to_file(self):
        import json
        import tempfile
        js = {"msgArray": [row("2330", d="20261211"), row("1234", d="20261211")]}
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, {"TRACKER_SNAPSHOT_PASSWORD": "x", "TRACKER_HOLDINGS": "2330"}), \
                mock.patch.object(live, "fetch", lambda keys: (sources.parse_mis(js), 0)), \
                mock.patch.object(live.snapshot, "encrypt", lambda b, pw: {"box": len(b)}):
            out = os.path.join(d, "live.json")
            self.assertEqual(live.main(out), 0)
            self.assertEqual(open(live.day_path(out), encoding="utf-8").read(), "2026-12-11")
            self.assertIn("box", json.load(open(out, encoding="utf-8")))

    def test_no_quotes_writes_nothing(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, {"TRACKER_SNAPSHOT_PASSWORD": "x", "TRACKER_HOLDINGS": "2330"}), \
                mock.patch.object(live, "fetch", lambda keys: ({}, 5)):
            out = os.path.join(d, "live.json")
            self.assertEqual(live.main(out), 1)
            self.assertFalse(os.path.exists(live.day_path(out)))


if __name__ == "__main__":
    unittest.main()
