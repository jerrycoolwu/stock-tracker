"""Guard for the after-close workflow's scheduled runs.

GitHub runs scheduled workflows late (hours late is common) or skips them, so
after-close.yml lists several extra start times. Each scheduled run first asks
this module whether a build is still due: it is due unless the last successful
build started at or after the most recent time new data should exist
(weekdays 14:45, 15:35, 17:05 and 21:35, Saturday 10:00, Taipei). Manual runs always build.

The last build's start time comes from the `state` branch commit message,
"state <Taipei start time ISO> <outcome>"; anything else (older format, no
branch) counts as "no build yet", so the run goes ahead. Only times are
printed, never stock codes.

Usage: python -m core.due "<last state commit message>"   (writes skip=true|false to $GITHUB_OUTPUT)
"""
import datetime as dt
import os
import re
import sys

TPE = dt.timezone(dt.timedelta(hours=8))
# weekday() -> (hour, minute) when that day's data should be complete enough to build
# 14:45 收盤價、15:35 三大法人、17:05 外資持股與本益比、21:35 融資融券與借券
WEEKDAY = [(14, 45), (15, 35), (17, 5), (21, 35)]
SLOTS = {0: WEEKDAY, 1: WEEKDAY, 2: WEEKDAY, 3: WEEKDAY, 4: WEEKDAY, 5: [(10, 0)]}


def latest_slot(now):
    """Most recent slot at or before `now` (an aware datetime)."""
    now = now.astimezone(TPE)
    for back in range(8):
        d = (now - dt.timedelta(days=back)).date()
        for h, m in sorted(SLOTS.get(d.weekday(), []), reverse=True):
            t = dt.datetime(d.year, d.month, d.day, h, m, tzinfo=TPE)
            if t <= now:
                return t
    return None


def parse_last(msg):
    """'state 2026-12-15T22:05+08:00 success' -> (aware datetime, True)."""
    m = re.match(r"state (\d{4}-\d\d-\d\dT\d\d:\d\d(?:[+-]\d\d:\d\d)?) (\w+)", (msg or "").strip())
    if not m:
        return None, False
    try:
        t = dt.datetime.fromisoformat(m.group(1))
    except ValueError:
        return None, False
    if t.tzinfo is None:
        t = t.replace(tzinfo=TPE)
    return t, m.group(2) == "success"


def due(now, msg):
    slot = latest_slot(now)
    last, ok = parse_last(msg)
    return not (ok and last is not None and slot is not None and last >= slot)


def main(argv):
    now = dt.datetime.now(TPE)
    msg = argv[1] if len(argv) > 1 else ""
    need = due(now, msg)
    last, ok = parse_last(msg)
    slot = latest_slot(now)
    print(f"上次建置：{last.astimezone(TPE).strftime('%m-%d %H:%M') if last else '沒有紀錄'}"
          f"{'' if ok or not last else '（沒成功）'}；最近該更新的時間：{slot.strftime('%m-%d %H:%M') if slot else '-'}；"
          f"{'這次要跑' if need else '資料已是最新，這次跳過'}")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"skip={'false' if need else 'true'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
