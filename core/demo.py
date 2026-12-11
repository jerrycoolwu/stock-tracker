"""Synthetic data so the dashboard can be seen without network access.
Numbers are random and mean nothing."""
import datetime as dt
import random

from . import db, update


class DemoFeed:
    name = "示範資料（隨機，非真實行情）"

    def __init__(self, cfg):
        self.cfg = cfg
        self.rng = random.Random(7)
        self.base = {}

    def set_markets(self, m):
        pass

    def quotes(self, codes):
        out = {}
        for c in codes:
            b = self.base.setdefault(c, (self.rng.uniform(20, 900), self.rng.gauss(0, 2.5)))
            pct = max(-9.9, min(9.9, b[1] + self.rng.gauss(0, 0.4)))
            ref = b[0]
            vol = self.rng.randint(500, 40000)
            out[c] = {"code": c, "name": f"示範{c}", "market": "tse", "price": round(ref * (1 + pct / 100), 2),
                      "ref": ref, "pct": pct, "volume": vol, "value": ref * vol * 1000,
                      "high": None, "low": None, "limit_up": ref * 1.1, "time": "13:30:00"}
        return out


def build(con, cfg):
    rng = random.Random(1)
    today = update.now_tpe().date()
    codes = sorted(update.tw_codes(cfg))
    # TDCC: 8 weeks
    rows = []
    for c in codes:
        big = rng.uniform(40, 75)
        for w in range(8, 0, -1):
            d = (today - dt.timedelta(days=today.weekday() + 3 + 7 * (w - 1))).isoformat()
            big += rng.gauss(0.2, 0.6)
            retail = max(5, 100 - big - rng.uniform(10, 20))
            mid = 100 - big - retail
            for tier in range(1, 16):
                if tier in (12, 13, 14, 15):
                    pct = big / 4 * (1.6 if tier == 15 else 0.8)
                elif tier <= 8:
                    pct = retail / 8
                else:
                    pct = mid / 3
                rows.append({"date": d, "code": c, "tier": tier,
                             "holders": int(rng.uniform(5, 30) if tier >= 12 else rng.uniform(300, 9000)),
                             "shares": 0, "pct": pct})
    db.save_tdcc(con, rows)
    # institutional + quotes: 20 days
    from .sources import trading_days_back
    days = list(reversed(trading_days_back(20, today)))
    for c in codes:
        px = rng.uniform(30, 800)
        bias = rng.gauss(0, 300)
        for d in days:
            ch = px * rng.gauss(0, 0.02)
            px += ch
            db.save_quotes(con, d.isoformat(), [{"code": c, "market": "tse", "name": f"示範{c}",
                                                 "close": round(px, 2), "change": ch,
                                                 "pct": ch / (px - ch) * 100, "value": rng.uniform(1e8, 5e9),
                                                 "volume": 0}])
            db.save_inst(con, d.isoformat(), {c: {"name": f"示範{c}",
                                                  "foreign": (bias + rng.gauss(0, 800)) * 1000,
                                                  "trust": (bias / 3 + rng.gauss(0, 200)) * 1000,
                                                  "dealer": rng.gauss(0, 150) * 1000, "total": 0}})
    inds = ["半導體", "電子零組件", "電腦及週邊", "光電", "通信網路"]
    db.save_industry(con, {c: inds[i % len(inds)] for i, c in enumerate(codes)})
    db.save_sector_index(con, days[-1].isoformat(),
                         [{"name": n, "pct": rng.gauss(0, 1.5), "close": 100} for n in inds])
    s, px = [], 30.0
    for d in days:
        px *= 1 + rng.gauss(0, 0.02)
        s.append({"date": d.isoformat(), "close": round(px, 2), "volume": 0})
    for h in cfg["holdings"]:
        if h.get("market") == "US":
            db.save_us(con, h["code"], s)
    db.set_meta(con, "updated_at", "示範資料")
