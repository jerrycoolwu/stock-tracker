"""Turns stored data into the numbers the dashboard shows."""
from collections import defaultdict


def big_holder_series(con, code, cfg):
    bh = cfg["big_holder"]
    rows = con.execute("SELECT date, tier, holders, pct FROM tdcc WHERE code=? ORDER BY date",
                       (code,)).fetchall()
    by_date = defaultdict(dict)
    for r in rows:
        by_date[r["date"]][r["tier"]] = (r["holders"], r["pct"])
    out = []
    for d in sorted(by_date):
        t = by_date[d]
        s = lambda tiers, i: sum(t.get(x, (0, 0))[i] for x in tiers)  # noqa: E731
        total_holders = sum(t.get(x, (0, 0))[0] for x in range(1, 16))
        out.append({"date": d,
                    "big_pct": round(s(bh["big_tiers"], 1), 2),
                    "whale_pct": round(s(bh["whale_tiers"], 1), 2),
                    "retail_pct": round(s(bh["retail_tiers"], 1), 2),
                    "big_holders": int(s(bh["big_tiers"], 0)),
                    "total_holders": int(total_holders)})
    return out


def inst_series(con, code, n=20):
    rows = con.execute("SELECT date, foreign_net, trust_net, dealer_net, total_net FROM inst "
                       "WHERE code=? ORDER BY date DESC LIMIT ?", (code, n)).fetchall()
    return [{"date": r["date"], "foreign": r["foreign_net"] / 1000, "trust": r["trust_net"] / 1000,
             "dealer": r["dealer_net"] / 1000, "total": r["total_net"] / 1000}
            for r in reversed(rows)]  # 張


def streak(values):
    """+N = bought N days in a row up to the latest day, -N = sold."""
    n = 0
    for v in reversed(values):
        if v > 0 and n >= 0:
            n += 1
        elif v < 0 and n <= 0:
            n -= 1
        else:
            break
    return n


def inst_summary(series):
    if not series:
        return None
    f = [x["foreign"] for x in series]
    t = [x["trust"] for x in series]
    d = [x["dealer"] for x in series]
    return {"date": series[-1]["date"],
            "foreign_today": f[-1], "trust_today": t[-1], "dealer_today": d[-1],
            "foreign_5d": sum(f[-5:]), "trust_5d": sum(t[-5:]), "dealer_5d": sum(d[-5:]),
            "foreign_20d": sum(f), "trust_20d": sum(t),
            "foreign_streak": streak(f), "trust_streak": streak(t), "days": len(series)}


def price_series(con, code, n=60):
    rows = con.execute("SELECT date, close, pct FROM quotes WHERE code=? ORDER BY date DESC LIMIT ?",
                       (code, n)).fetchall()
    return [dict(r) for r in reversed(rows)]


def us_series(con, symbol, n=60):
    rows = con.execute("SELECT date, close FROM us_daily WHERE symbol=? ORDER BY date DESC LIMIT ?",
                       (symbol, n)).fetchall()
    return [dict(r) for r in reversed(rows)]


def signals(bh, inst):
    """Plain-language tags. Thresholds are deliberately simple; phase 2
    moves them into config.json as alert rules."""
    tags = []
    if len(bh) >= 2:
        d = bh[-1]["big_pct"] - bh[-2]["big_pct"]
        if abs(d) >= 0.3:
            tags.append(("up" if d > 0 else "down", f"400張大戶週{'增' if d > 0 else '減'} {d:+.2f}%"))
        r = bh[-1]["retail_pct"] - bh[-2]["retail_pct"]
        if d > 0 and r < 0:
            tags.append(("up", "籌碼往大戶集中"))
        weeks = 0
        for a, b in zip(reversed(bh[:-1]), reversed(bh[1:])):
            if b["big_pct"] > a["big_pct"]:
                weeks += 1
            else:
                break
        if weeks >= 3:
            tags.append(("up", f"大戶連 {weeks} 週增加"))
    if inst:
        if inst["trust_streak"] >= 3:
            tags.append(("up", f"投信連買 {inst['trust_streak']} 日"))
        if inst["trust_streak"] <= -3:
            tags.append(("down", f"投信連賣 {-inst['trust_streak']} 日"))
        if inst["foreign_streak"] >= 3:
            tags.append(("up", f"外資連買 {inst['foreign_streak']} 日"))
        if inst["foreign_streak"] <= -3:
            tags.append(("down", f"外資連賣 {-inst['foreign_streak']} 日"))
    return [{"tone": t, "text": s} for t, s in tags]


def group_ranking(quotes, groups, holdings=()):
    hold = set(holdings)
    out = []
    for g, codes in groups.items():
        mem = [quotes[c] for c in codes if c in quotes]
        if not mem:
            continue
        val = sum(m["value"] for m in mem)
        avg = sum(m["pct"] for m in mem) / len(mem)
        wavg = sum(m["pct"] * m["value"] for m in mem) / val if val else avg
        mem_sorted = sorted(mem, key=lambda m: -m["pct"])
        out.append({"group": g, "avg_pct": avg, "wavg_pct": wavg,
                    "up": sum(m["pct"] > 0 for m in mem), "down": sum(m["pct"] < 0 for m in mem),
                    "n": len(mem), "value": val,
                    "limit_up": sum(1 for m in mem if m.get("limit_up") and m["price"] >= m["limit_up"]),
                    "has_holding": any(c in hold for c in codes),
                    "members": [{"code": m["code"], "name": m["name"], "pct": m["pct"],
                                 "price": m["price"], "value": m["value"],
                                 "held": m["code"] in hold} for m in mem_sorted]})
    return sorted(out, key=lambda x: -x["avg_pct"])


def industry_ranking(con):
    d = con.execute("SELECT max(date) FROM quotes").fetchone()[0]
    if not d:
        return None, []
    rows = con.execute("SELECT q.code, q.name, q.pct, q.value, coalesce(i.industry,'未分類') ind "
                       "FROM quotes q LEFT JOIN industry i ON q.code=i.code WHERE q.date=?",
                       (d,)).fetchall()
    agg = defaultdict(list)
    for r in rows:
        agg[r["ind"]].append(r)
    out = []
    for ind, mem in agg.items():
        if len(mem) < 3:
            continue
        val = sum(m["value"] for m in mem)
        wavg = sum(m["pct"] * m["value"] for m in mem) / val if val else 0
        top = sorted(mem, key=lambda m: -m["pct"])[:3]
        out.append({"industry": ind, "wavg_pct": wavg, "n": len(mem), "value": val,
                    "up": sum(m["pct"] > 0 for m in mem), "down": sum(m["pct"] < 0 for m in mem),
                    "top": [{"code": m["code"], "name": m["name"], "pct": m["pct"]} for m in top]})
    return d, sorted(out, key=lambda x: -x["wavg_pct"])
