"""after-close guard: late or extra scheduled runs skip when the data is already built."""
import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import due  # noqa: E402

T = due.TPE


def at(s):
    return dt.datetime.fromisoformat(s).replace(tzinfo=T)


class Slots(unittest.TestCase):
    def test_latest_slot(self):
        self.assertEqual(due.latest_slot(at("2026-12-15T16:00")), at("2026-12-15T15:35"))   # Tue
        self.assertEqual(due.latest_slot(at("2026-12-15T15:44")), at("2026-12-15T15:35"))
        self.assertEqual(due.latest_slot(at("2026-12-15T14:44")), at("2026-12-14T21:35"))
        self.assertEqual(due.latest_slot(at("2026-12-15T14:45")), at("2026-12-15T14:45"))
        self.assertEqual(due.latest_slot(at("2026-12-15T18:00")), at("2026-12-15T17:05"))
        self.assertEqual(due.latest_slot(at("2026-12-15T21:40")), at("2026-12-15T21:35"))
        self.assertEqual(due.latest_slot(at("2026-12-19T09:00")), at("2026-12-18T21:35"))  # Sat morning
        self.assertEqual(due.latest_slot(at("2026-12-21T12:00")), at("2026-12-19T10:00"))  # Mon noon
        # a UTC time is converted first
        utc = dt.datetime(2026, 12, 15, 4, 2, tzinfo=dt.timezone.utc)   # Tue 12:02 Taipei
        self.assertEqual(due.latest_slot(utc), at("2026-12-14T21:35"))

    def test_run_shortly_before_old_slot_builds(self):
        # 12/16: a late run at 15:42 skipped because the last build was 11:10 and the next slot was 15:45
        self.assertTrue(due.due(at("2026-12-16T15:42"), "state 2026-12-16T11:10+08:00 success"))


class Due(unittest.TestCase):
    def test_late_run_skips_when_already_built(self):
        # Monday's 21:40 run arriving Tuesday noon after a manual build at 22:25 Monday
        self.assertFalse(due.due(at("2026-12-15T12:02"), "state 2026-12-14T22:25+08:00 success"))

    def test_late_run_builds_when_missing(self):
        self.assertTrue(due.due(at("2026-12-15T12:02"), "state 2026-12-14T16:00+08:00 success"))

    def test_failed_build_is_retried(self):
        self.assertTrue(due.due(at("2026-12-15T22:47"), "state 2026-12-15T21:41+08:00 failure"))

    def test_unknown_or_old_message_builds(self):
        for m in ("", "state 2026-12-14", "garbage", "state 2026-13-99T99:99+08:00 success"):
            self.assertTrue(due.due(at("2026-12-15T16:00"), m), m)

    def test_saturday_tdcc_and_sunday(self):
        fri_night = "state 2026-12-18T21:45+08:00 success"
        self.assertTrue(due.due(at("2026-12-19T10:05"), fri_night))     # Saturday weekly data
        self.assertFalse(due.due(at("2026-12-19T09:00"), fri_night))
        self.assertFalse(due.due(at("2026-12-20T10:23"), "state 2026-12-19T10:03+08:00 success"))

    def test_main_writes_output(self):
        import tempfile
        with tempfile.NamedTemporaryFile("r", suffix=".txt", delete=False) as f:
            path = f.name
        old = os.environ.get("GITHUB_OUTPUT")
        os.environ["GITHUB_OUTPUT"] = path
        try:
            due.main(["x", ""])
            self.assertIn("skip=false", open(path, encoding="utf-8").read())
        finally:
            os.unlink(path)
            if old is None:
                del os.environ["GITHUB_OUTPUT"]
            else:
                os.environ["GITHUB_OUTPUT"] = old


if __name__ == "__main__":
    unittest.main()
