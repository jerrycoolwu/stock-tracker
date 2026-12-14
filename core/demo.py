"""Synthetic data so the dashboard can be seen without network access.
Numbers are random and mean nothing."""
import datetime as dt
import random

from . import db, fund, update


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
    # whole-market style data: focus codes + 120 random stocks, 130 days
    from .sources import summarize_tdcc, trading_days_back
    db.save_tdcc_sum(con, summarize_tdcc(rows, cfg["big_holder"]))
    days = list(reversed(trading_days_back(130, today)))
    extra = [str(3000 + i * 7) for i in range(120)]
    theme_of = {}
    for g, cs in list(cfg.get("themes", {}).items()) + list(cfg.get("concept_groups", {}).items()):
        for c in cs:
            theme_of.setdefault(c, g)
    universe = codes + [c for c in list(theme_of) + extra if c not in codes]
    universe = list(dict.fromkeys(universe))
    # one shared daily factor per theme, with a few themes in a strong run lately
    tf = {}
    for g in dict.fromkeys(theme_of.values()):
        mu, out = rng.gauss(0, 0.002), []
        hot = rng.random() < 0.2
        for k in range(len(days)):
            m = mu + (0.012 if hot and k > len(days) - 8 else 0)
            out.append(rng.gauss(m, 0.012))
        tf[g] = out
    wk = sorted({r["date"] for r in rows})
    for c in universe:
        px = rng.uniform(15, 900)
        drift = rng.gauss(0.0005, 0.002)
        bias = rng.gauss(0, 300)
        fin = rng.uniform(500, 20000)
        sb = rng.uniform(0, 5000)
        q, ins, mg, sl = [], [], [], []
        fac = tf.get(theme_of.get(c))
        for k, d in enumerate(days):
            prev = px
            px = max(5, px * (1 + drift + rng.gauss(0, 0.015) + (fac[k] if fac else 0)))
            ch = px - prev
            hi = max(px, prev) * (1 + abs(rng.gauss(0, 0.01)))
            lo = min(px, prev) * (1 - abs(rng.gauss(0, 0.01)))
            vol = rng.uniform(200, 30000) * 1000
            q.append((d, {"code": c, "market": "tse" if int(c) % 2 else "otc", "name": f"示範{c}",
                          "open": round(prev, 2), "high": round(hi, 2), "low": round(lo, 2),
                          "close": round(px, 2), "change": ch, "pct": ch / prev * 100,
                          "value": vol * px, "volume": vol}))
            f = (bias + rng.gauss(0, 800)) * 1000
            t = (bias / 3 + rng.gauss(0, 200)) * 1000
            dd = rng.gauss(0, 150) * 1000
            ins.append((d, {c: {"name": f"示範{c}", "foreign": f, "trust": t, "dealer": dd, "total": f + t + dd}}))
            nf = max(0, fin + rng.gauss(0, 300))
            mg.append((d, {c: {"fin": round(nf), "fin_chg": round(nf - fin), "short": round(nf * 0.1),
                               "short_chg": 0}}))
            fin = nf
            sb = max(0, sb + rng.gauss(0, 200))
            sl.append((d, {c: {"bal": round(sb), "sell": round(rng.uniform(0, 400)), "ret": 0}}))
        for d, r in q:
            db.save_quotes(con, d.isoformat(), [r])
        for d, r in ins[-60:]:
            db.save_inst(con, d.isoformat(), r)
        for d, r in mg[-60:]:
            db.save_margin(con, d.isoformat(), r)
        for d, r in sl[-40:]:
            db.save_sbl(con, d.isoformat(), r)
        db.save_qfii(con, days[-1].isoformat(), {c: rng.uniform(2, 75)})
        if c not in codes:
            big = rng.uniform(30, 80)
            db.save_tdcc_sum(con, [{"date": w, "code": c, "holders": 5000 + i * rng.randint(-50, 50),
                                    "big": big + i * rng.gauss(0, 0.3), "whale": big * 0.7,
                                    "retail": 15, "big_holders": 40} for i, w in enumerate(wk)])
    # 本益比與每季 EPS
    fund.ensure(con)
    (ly, ls), prev = fund.seasons_for(today)
    last_close = {r[0]: r[1] for r in con.execute(
        "SELECT code, close FROM quotes WHERE date=(SELECT max(date) FROM quotes)")}
    pe_rows, eps_rows = [], []
    for c, px in last_close.items():
        if not px:
            continue
        q = rng.gauss(px / 60, px / 50)                 # 單季 EPS，有些會是負的
        cum_prev = q * (ls - 1) * rng.uniform(0.6, 1.4)
        ttm = q * 4 * rng.uniform(0.6, 1.3)
        pe_rows.append((days[-1].isoformat(), c, round(px / ttm, 2) if ttm > 0 else None,
                        round(rng.uniform(0, 7), 2), round(rng.uniform(0.6, 6), 2), f"{ly}Q{ls}"))
        eps_rows.append((ly, ls, c, round(cum_prev + q, 2), today.isoformat()))
        if prev:
            eps_rows.append((prev[0], prev[1], c, round(cum_prev, 2), today.isoformat()))
    con.executemany("INSERT OR REPLACE INTO pe VALUES (?,?,?,?,?,?)", pe_rows)
    con.executemany("INSERT OR REPLACE INTO eps VALUES (?,?,?,?,?)", eps_rows)
    inds = ["半導體", "電子零組件", "電腦及週邊", "光電", "通信網路"]
    db.save_industry(con, {c: inds[i % len(inds)] for i, c in enumerate(universe)})
    db.save_sector_index(con, days[-1].isoformat(),
                         [{"name": n, "pct": rng.gauss(0, 1.5), "close": 100} for n in inds])
    s, px = [], 30.0
    for d in days:
        px *= 1 + rng.gauss(0, 0.02)
        s.append({"date": d.isoformat(), "close": round(px, 2), "volume": 0})
    for h in cfg["holdings"]:
        if h.get("market") == "US":
            db.save_us(con, h["code"], s)
    _demo_news(con, cfg, rng, universe, days)
    db.set_meta(con, "updated_at", "示範資料")


def _demo_news(con, cfg, rng, universe, days):
    import time
    from . import news
    news.ensure(con)
    now = int(time.time())
    ths = news.all_themes(cfg)
    for k, (name, codes) in enumerate(ths.items()):
        items = []
        for j in range(rng.randint(2, 9)):
            c = rng.choice(codes)
            items.append({"title": f"示範新聞：{name}需求{rng.choice(['升溫', '回溫', '持平'])}，示範{c}（{c}）{rng.choice(['接單', '擴產', '法說'])} {j}",
                          "src": rng.choice(["示範日報", "示範財經"]), "url": "https://example.com/n" + str(k * 10 + j),
                          "ts": now - rng.randint(0, 2 * 86400)})
        news.save_items(con, items, "t:" + name)
        for d in range(6):
            day = (days[-1] - __import__("datetime").timedelta(days=d)).isoformat()
            n = rng.randint(2, 6) if not (k % 9 == 0 and d == 0) else 14
            con.execute("INSERT OR REPLACE INTO news_count VALUES (?,?,?)", (day, "t:" + name, n))
    news.save_items(con, [{"title": f"示範盤勢：台股收漲 {i} 點", "src": "示範社", "url": "https://example.com/m" + str(i),
                           "ts": now - i * 1800} for i in range(8)], "mkt")
    d0 = days[-1].isoformat()
    con.executemany("INSERT OR IGNORE INTO mops VALUES (?,?,?,?,?)",
                    [(d0, "17:30", c, f"示範{c}", "公告本公司董事會決議示範事項") for c in universe[:40]])
    con.executemany("INSERT OR REPLACE INTO revenue VALUES (?,?,?,?,?,?,?)",
                    [("2026-11", c, f"示範{c}", rng.uniform(1, 500), rng.gauss(0, 10), rng.gauss(10, 30), rng.gauss(8, 20))
                     for c in universe])
    con.commit()
