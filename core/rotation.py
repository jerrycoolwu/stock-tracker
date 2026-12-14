"""主流族群：find today's leading themes fast.

Borrowed ideas:
- Finviz / TradingView / Goodinfo: 熱力圖（size = 成交值, colour = 漲跌）.
- XQ / CMoney 籌碼K線: 族群漲跌排行 with breadth（上漲家數比）and 領漲股.
- Finviz Groups: performance over 1/5/20 days next to relative volume.
- 相對強弱 vs 大盤 (RS), 資金占比變化 (where today's money went), 法人 flow per theme.
- 族群輪動 grid: each theme's daily rank over the last 10 days, so a theme that
  stays on top (主流) is told apart from a one-day spike.
- 漲停／大漲股集中在哪些族群 (XQ 漲停族群).

Input is market.load(con) (per-code arrays); no network.
"""
LOOKBACK = 10        # days in the rotation grid
TOP = 5              # "on top" = daily rank within this many
MIN_MEMBERS = 3
MIN_LIQ = 2e7        # 20 日均成交值門檻（RS、建議成分股）
SUGGEST_LIQ = 1e8
SUGGEST_CORR = .6
HOT_PCT = 7.0        # 大漲 threshold for the 漲停/大漲 table
HOT_VALUE = 5e7      # with at least this 成交值 (NT$)


def _ret(c, k):
    """return over the last k days (%), or None."""
    if len(c) <= k or c[-1] is None or c[-1 - k] in (None, 0):
        return None
    return (c[-1] / c[-1 - k] - 1) * 100


def _clip(x, lo=-10.5, hi=10.5):
    return max(lo, min(hi, x))


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _pctile(vals):
    """value -> 0..100 rank among the list (None stays None)."""
    good = sorted(v for v in vals if v is not None)
    n = len(good)
    if n <= 1:
        return [50 if v is not None else None for v in vals]
    return [None if v is None else 100 * sum(1 for g in good if g < v) / (n - 1) for v in vals]


def _bench(M):
    """成交值加權的全市場報酬（代替大盤）: per day pct, and r1/r5/r20."""
    S = M["S"]
    n = len(M["dates"])
    daily = []
    for i in range(n):
        num = den = 0.0
        for s in S.values():
            p, v = s["pct"][i], s["val"][i]
            if p is None or not v:
                continue
            num += _clip(p) * v
            den += v
        daily.append(num / den if den else 0.0)

    def comp(k):
        x = 1.0
        for p in daily[-k:]:
            x *= 1 + p / 100
        return (x - 1) * 100
    return daily, {"r1": round(daily[-1], 2), "r5": round(comp(5), 2), "r20": round(comp(20), 2)}


def rs_ratings(M):
    """IBD 式相對強度 1～99：0.4×20日 + 0.3×60日 + 0.3×120日報酬，在流動性夠的股票間排名。"""
    raw = {}
    for c, s in M["S"].items():
        v20 = _mean(s["val"][-20:])
        if not v20 or v20 < MIN_LIQ:
            continue
        r20, r60, r120 = _ret(s["c"], 20), _ret(s["c"], 60), _ret(s["c"], len(s["c"]) - 1)
        if r20 is None or r60 is None:
            continue
        raw[c] = .4 * r20 + .3 * r60 + .3 * (r120 if r120 is not None else r60)
    codes = list(raw)
    pr = _pctile([raw[c] for c in codes])
    return {c: max(1, min(99, round(p))) for c, p in zip(codes, pr)}


def _flows(M, mem):
    """外資、投信 5/20 日（億元），融資 5 日增減（億元），集保 400 張大戶週變化（百分點，成員平均）。"""
    S = M["S"]
    out = {"f5": 0.0, "t5": 0.0, "f20": 0.0, "t20": 0.0, "m5": 0.0}
    for c in mem:
        s = S[c]
        for i in range(1, 21):
            if len(s["f"]) < i:
                break
            px = s["c"][-i] or s["c"][-1] or 0
            f = (s["f"][-i] or 0) * 1000 * px / 1e8
            t = (s["t"][-i] or 0) * 1000 * px / 1e8
            out["f20"] += f
            out["t20"] += t
            if i <= 5:
                out["f5"] += f
                out["t5"] += t
        mf = [x for x in s.get("mf", [])[-6:]]
        if len(mf) == 6 and mf[0] is not None and mf[-1] is not None:
            out["m5"] += (mf[-1] - mf[0]) * 1000 * (s["c"][-1] or 0) / 1e8
    chg = []
    for c in mem:
        w = M.get("weeks", {}).get(c, [])
        if len(w) >= 2 and w[-1][0] == (M.get("week_dates") or [None])[-1]:
            chg.append(w[-1][1] - w[-2][1])
    out["big_chg"] = _mean(chg)
    out["big_n"] = len(chg)
    return out


def _theme_stats(M, codes, bench_daily, mkt_val, mkt_val_avg):
    S, n = M["S"], len(M["dates"])
    mem = [c for c in dict.fromkeys(codes) if c in S and S[c]["c"][-1] is not None]
    if len(mem) < MIN_MEMBERS:
        return None
    # daily equal-weight return over the window (clipped so one limit-up name can't dominate)
    daily = []
    for i in range(n):
        daily.append(_mean([_clip(S[c]["pct"][i]) if S[c]["pct"][i] is not None else None for c in mem]) or 0.0)

    def comp(k):
        x = 1.0
        for p in daily[-k:]:
            x *= 1 + p / 100
        return (x - 1) * 100
    r1, r5, r20 = daily[-1], comp(5), comp(20)
    b5 = 1.0
    for p in bench_daily[-5:]:
        b5 *= 1 + p / 100
    b20 = 1.0
    for p in bench_daily[-20:]:
        b20 *= 1 + p / 100
    val = sum(S[c]["val"][-1] or 0 for c in mem)
    val_avg = sum(_mean(S[c]["val"][-21:-1]) or 0 for c in mem)
    share = val / mkt_val * 100 if mkt_val else 0
    share_avg = val_avg / mkt_val_avg * 100 if mkt_val_avg else 0
    up = sum(1 for c in mem if (S[c]["pct"][-1] or 0) > 0)
    above = 0
    for c in mem:
        cl = [x for x in S[c]["c"][-20:] if x is not None]
        if len(cl) >= 15 and S[c]["c"][-1] >= sum(cl) / len(cl):
            above += 1

    def inst(k):
        t = 0.0
        for c in mem:
            s = S[c]
            for i in range(1, k + 1):
                if len(s["f"]) < i:
                    break
                lots = (s["f"][-i] or 0) + (s["t"][-i] or 0)
                px = s["c"][-i] or s["c"][-1]
                t += lots * 1000 * px / 1e8
        return t
    # cumulative index for the sparkline (last 20 days), and the theme vs bench
    idx, x = [], 100.0
    bidx, y = [], 100.0
    for p, b in zip(daily[-20:], bench_daily[-20:]):
        x *= 1 + p / 100
        y *= 1 + b / 100
        idx.append(round(x, 2))
        bidx.append(round(y, 2))
    members = []
    for c in mem:
        s = S[c]
        members.append([c, M["names"].get(c, c), round(s["pct"][-1], 2) if s["pct"][-1] is not None else None,
                        round((s["val"][-1] or 0) / 1e8, 2),
                        round(_ret(s["c"], 5), 2) if _ret(s["c"], 5) is not None else None,
                        round(((s["f"][-1] or 0) + (s["t"][-1] or 0)) if s["f"] else 0)])
    members.sort(key=lambda m: -(m[2] if m[2] is not None else -99))
    ups = [m for m in members if (m[2] or 0) > 0]
    leader = max(ups, key=lambda m: m[3])[0] if ups else None      # 成交值最大的上漲股 = 龍頭
    return {"n": len(mem), "daily": daily[-LOOKBACK:], "daily_full": daily, "codes": mem, **_flows(M, mem), "r1": r1, "r5": r5, "r20": r20,
            "rs5": r5 - (b5 - 1) * 100, "rs20": r20 - (b20 - 1) * 100,
            "up": up, "up_ratio": up / len(mem), "above20": above / len(mem),
            "value": val, "vol_ratio": val / val_avg if val_avg else None,
            "share": share, "share_chg": share - share_avg,
            "inst1": inst(1), "inst5": inst(5),
            "idx": idx, "bidx": bidx, "members": members, "leader": leader}


def _rank_block(M, groups, holdings, bench_daily, kind):
    S = M["S"]
    mkt_val = sum(s["val"][-1] or 0 for s in S.values())
    mkt_val_avg = sum(_mean(s["val"][-21:-1]) or 0 for s in S.values())
    rows = []
    for name, codes in groups.items():
        st = _theme_stats(M, codes, bench_daily, mkt_val, mkt_val_avg)
        if st:
            st["name"] = name
            st["kind"] = kind
            st["has_holding"] = any(c in holdings for c in codes)
            rows.append(st)
    if not rows:
        return []
    # composite strength score (0-100): today, this week, this month, money, 法人, breadth
    parts = [("r1", .25), ("r5", .20), ("rs20", .10), ("vol_ratio", .15), ("inst5", .15), ("above20", .15)]
    pr = {k: _pctile([r[k] for r in rows]) for k, _ in parts}
    for i, r in enumerate(rows):
        tot = wsum = 0.0
        for k, w in parts:
            if pr[k][i] is not None:
                tot += pr[k][i] * w
                wsum += w
        r["score"] = tot / wsum if wsum else 0
    rows.sort(key=lambda r: -r["score"])
    for i, r in enumerate(rows):
        r["rank"] = i + 1
    # daily ranks over the grid window, and how often each theme was on top
    for d in range(len(rows[0]["daily"])):  # fewer than LOOKBACK days early on
        order = sorted(rows, key=lambda r: -r["daily"][d])
        for i, r in enumerate(order):
            r.setdefault("dranks", []).append(i + 1)
    for r in rows:
        r["top_days"] = sum(1 for x in r["dranks"] if x <= TOP)
    return rows


def _tag(rows):
    n = len(rows)
    if not n:
        return
    k_top = max(3, n // 6)
    inst_sorted = sorted(rows, key=lambda r: -r["inst5"])
    inst_top = {id(r) for r in inst_sorted[:k_top] if r["inst5"] > 0}
    for r in rows:
        t = []
        if r["rank"] <= k_top and r["up_ratio"] >= .6 and r["top_days"] >= 3 and r["r5"] > 0:
            t.append(["up", "主流"])
        if r["rank"] <= k_top and r["top_days"] <= 1 and r["r1"] > 0:
            t.append(["up", "新面孔"])
        if r["vol_ratio"] and r["vol_ratio"] >= 1.5 and r["r1"] > 0:
            t.append(["up", f"資金湧入 {r['vol_ratio']:.1f} 倍"])
        if id(r) in inst_top:
            t.append(["up", "法人 5 日買超"])
        if r["top_days"] >= 3 and r["r1"] < -1 and r["vol_ratio"] and r["vol_ratio"] >= 1.3:
            t.append(["down", "強勢族群爆量收黑"])
        if r["inst5"] > 0 and r["m5"] < 0:
            t.append(["up", "法人買、融資減"])
        if r["inst5"] < 0 and r["m5"] > 0:
            t.append(["down", "法人賣、融資增"])
        if r["big_chg"] is not None and r["big_n"] >= 3 and r["big_chg"] >= .3:
            t.append(["up", f"大戶週增 {r['big_chg']:+.2f}%"])
        if r["big_chg"] is not None and r["big_n"] >= 3 and r["big_chg"] <= -.3:
            t.append(["down", f"大戶週減 {r['big_chg']:+.2f}%"])
        if r["rs20"] < -5 and r["r1"] > 2:
            t.append(["", "弱勢反彈"])
        r["tags"] = t


def _out(r):
    rd = lambda x, k=2: None if x is None else round(x, k)
    return {"name": r["name"], "kind": r["kind"], "n": r["n"], "rank": r["rank"], "score": round(r["score"]),
            "r1": rd(r["r1"]), "r5": rd(r["r5"]), "r20": rd(r["r20"]), "rs5": rd(r["rs5"]), "rs20": rd(r["rs20"]),
            "up": r["up"], "up_ratio": rd(r["up_ratio"]), "above20": rd(r["above20"]),
            "value_e8": rd(r["value"] / 1e8, 1), "vol_ratio": rd(r["vol_ratio"]),
            "share": rd(r["share"]), "share_chg": rd(r["share_chg"]),
            "inst1": rd(r["inst1"], 1), "inst5": rd(r["inst5"], 1),
            "daily": [rd(x) for x in r["daily"]], "dranks": r["dranks"], "top_days": r["top_days"],
            "idx": r["idx"], "bidx": r["bidx"], "leader": r["leader"], "members": r["members"],
            "tags": r.get("tags", []), "has_holding": r["has_holding"],
            "f5": rd(r["f5"], 1), "t5": rd(r["t5"], 1), "f20": rd(r["f20"], 1), "t20": rd(r["t20"], 1),
            "m5": rd(r["m5"], 1), "big_chg": rd(r["big_chg"]), "big_n": r["big_n"],
            "suggest": r.get("suggest", [])}


def _corr(a, b):
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    sab = saa = sbb = 0.0
    for x, y in zip(a, b):
        dx, dy = x - ma, y - mb
        sab += dx * dy
        saa += dx * dx
        sbb += dy * dy
    return sab / (saa * sbb) ** .5 if saa and sbb else 0.0


def _suggest(M, T, days=60, k=5):
    """不在清單裡、但近 60 日走勢跟族群高度同步的股票（可能漏掉的成分股）。"""
    S = M["S"]
    cand = {}
    for c, s in S.items():
        if (_mean(s["val"][-20:]) or 0) < SUGGEST_LIQ:
            continue
        p = s["pct"][-days:]
        if len(p) < days or sum(1 for x in p if x is None) > 5:
            continue
        cand[c] = [_clip(x) if x is not None else 0.0 for x in p]
    for t in T:
        idx = t["daily_full"][-days:]
        if len(idx) < days:
            continue
        mine = set(t["codes"])
        sc = []
        for c, p in cand.items():
            if c in mine:
                continue
            r = _corr(p, idx)
            if r >= SUGGEST_CORR:
                sc.append((r, c))
        sc.sort(reverse=True)
        t["suggest"] = [[c, M["names"].get(c, c), round(r, 2), round(S[c]["pct"][-1] or 0, 2)] for r, c in sc[:k]]


def build(M, cfg):
    if not M or len(M["dates"]) < 2:
        return None
    holdings = {h["code"] for h in cfg.get("holdings", [])}
    themes = dict(cfg.get("themes", {}))
    for g, codes in cfg.get("concept_groups", {}).items():
        if g not in themes:
            themes[g] = codes
    bench_daily, bench = _bench(M)
    T = _rank_block(M, themes, holdings, bench_daily, "theme")
    _tag(T)
    # official industries (at least 5 members)
    by_ind = {}
    for c, ind in M["ind"].items():
        if c in M["S"] and ind:
            by_ind.setdefault(ind, []).append(c)
    I = _rank_block(M, {k: v for k, v in by_ind.items() if len(v) >= 5}, holdings, bench_daily, "industry")
    _tag(I)
    # 大漲股集中在哪些族群
    code_themes = {}
    for t in T:
        for m in t["members"]:
            code_themes.setdefault(m[0], []).append(t["name"])
    rs = rs_ratings(M)
    for blk in (T, I):
        for t in blk:
            for m in t["members"]:
                m.append(rs.get(m[0]))
    _suggest(M, T)
    # 主流族群裡的領頭股：前 8 名族群中 RS ≥ 80、離 60 日高點 10% 以內
    leaders, seen = [], set()
    for t in T[:8]:
        for m in t["members"]:
            c = m[0]
            s = M["S"][c]
            hi = max([x for x in s["c"][-60:] if x is not None] or [0])
            if c in seen or (rs.get(c) or 0) < 80 or not hi or s["c"][-1] < hi * .9:
                continue
            seen.add(c)
            leaders.append([c, m[1], m[2], rs[c], round((s["c"][-1] / hi - 1) * 100, 1), t["name"]])
    leaders.sort(key=lambda x: -x[3])
    # 清單外的強勢股：不在任何題材，RS ≥ 90，流動性夠
    in_any = {c for t in T for c in t["codes"]}
    outside = []
    for c, r in rs.items():
        s = M["S"][c]
        if c in in_any or r < 90 or (_mean(s["val"][-20:]) or 0) < SUGGEST_LIQ:
            continue
        outside.append([c, M["names"].get(c, c), round(s["pct"][-1] or 0, 2), r,
                        round(_ret(s["c"], 20) or 0, 1), M["ind"].get(c, "")])
    outside.sort(key=lambda x: -x[3])
    hot = []
    for c, s in M["S"].items():
        p, v = s["pct"][-1], s["val"][-1] or 0
        if p is not None and p >= HOT_PCT and v >= HOT_VALUE:
            hot.append([c, M["names"].get(c, c), round(p, 2), round(v / 1e8, 2),
                        code_themes.get(c, []) or [M["ind"].get(c, "") + "（產業）"]])
    hot.sort(key=lambda h: -h[3])
    cnt = {}
    for h in hot:
        for t in h[4]:
            cnt[t] = cnt.get(t, 0) + 1
    return {"date": M["dates"][-1], "dates": M["dates"][-LOOKBACK:], "bench": bench,
            "themes": [_out(r) for r in T], "industries": [_out(r) for r in I],
            "hot": hot[:40], "hot_count": sorted(cnt.items(), key=lambda x: -x[1])[:12],
            "code_themes": code_themes, "rs": rs, "leaders": leaders[:30], "outside": outside[:30],
            "week": (M.get("week_dates") or [None])[-1], "weeks_n": len(M.get("week_dates") or [])}
