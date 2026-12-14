"""持股重點整理：每檔持股要留意的變化，用白話寫成短句。

Rules are simple and visible on purpose; each item says what changed, not
what to do. This is information, not investment advice.
"""


from . import ksignal  # noqa: E402


def _vals(xs):
    return [x for x in xs if x is not None]


def _avg(xs):
    xs = _vals(xs)
    return sum(xs) / len(xs) if xs else None


def _streak(xs):
    """Consecutive buy (+n) or sell (-n) days at the end of a net series."""
    n = 0
    for x in reversed(xs):
        if x is None or x == 0:
            break
        if n == 0:
            n = 1 if x > 0 else -1
        elif (x > 0) == (n > 0):
            n += 1 if n > 0 else -1
        else:
            break
    return n


def _chg_pct(xs, back):
    xs = _vals(xs)
    if len(xs) <= back or not xs[-1 - back]:
        return None
    return (xs[-1] / xs[-1 - back] - 1) * 100


def items_for(M, code, mops=None, rev=None, today=None):
    """[(tone, text)], tone: up / down / warn / info. Most important first."""
    s = M["S"].get(code) or M.get("E", {}).get(code)
    if not s:
        return [("warn", "沒有這檔的行情資料")]
    out = []
    c = s["c"]
    idx = [i for i, x in enumerate(c) if x is not None]
    if len(idx) < 2:
        return [("info", "行情資料還太少")]
    i, j = idx[-1], idx[-2]
    px, prev = c[i], c[j]
    closes = [c[k] for k in idx]

    def ma(n, upto):
        xs = closes[:upto][-n:]
        return sum(xs) / n if len(xs) == n else None

    n = len(closes)
    for w in (20, 60):
        now_ma, prev_ma = ma(w, n), ma(w, n - 1)
        if now_ma and prev_ma:
            if prev >= prev_ma and px < now_ma:
                out.append(("down", f"今天跌破 {w} 日均線（{now_ma:.2f}）"))
            elif prev <= prev_ma and px > now_ma:
                out.append(("up", f"今天站上 {w} 日均線（{now_ma:.2f}）"))
    pct = s["pct"][i]
    if pct is not None and abs(pct) >= 5:
        out.append(("up" if pct > 0 else "down", f"今天{'大漲' if pct > 0 else '大跌'} {abs(pct):.1f}%"))
    d5 = _chg_pct(closes, 5)
    if d5 is not None and abs(d5) >= 8:
        out.append(("up" if d5 > 0 else "down", f"5 天{'漲' if d5 > 0 else '跌'} {abs(d5):.1f}%"))
    hi = max(closes[-60:])
    dd = (px / hi - 1) * 100
    if dd <= -20:
        out.append(("warn", f"離 60 日高點 {hi:g} 還差 {dd:.0f}%"))
    elif px >= hi and n >= 20:
        out.append(("up", "收在 60 日新高"))
    v = s["v"]
    vt, vavg = v[i], _avg(v[max(0, i - 20):i])
    if vt and vavg and vt >= 2 * vavg and vt >= 500:
        out.append(("warn", f"成交量 {vt:,} 張，是 20 日均量的 {vt / vavg:.1f} 倍"))
    for key, who in (("f", "外資"), ("t", "投信")):
        st = _streak(s[key])
        if abs(st) >= 3:
            out.append(("up" if st > 0 else "down", f"{who}連{'買' if st > 0 else '賣'} {abs(st)} 天"))
    mf = _vals(s["mf"])
    if len(mf) >= 6 and mf[-6] and mf[-1] >= 200:
        g = (mf[-1] / mf[-6] - 1) * 100
        if g >= 15:
            out.append(("warn", f"融資 5 天增加 {g:.0f}%（{mf[-1]:,.0f} 張）"))
    sb = _vals(s["sb"])
    if len(sb) >= 6 and sb[-6] and sb[-1] >= 500:
        g = (sb[-1] / sb[-6] - 1) * 100
        if g >= 20:
            out.append(("warn", f"借券賣出餘額 5 天增加 {g:.0f}%"))
    wk = M["weeks"].get(code, [])
    if len(wk) >= 2:
        d = wk[-1][1] - wk[-2][1]
        if abs(d) >= 0.3:
            out.append(("up" if d > 0 else "down", f"400 張大戶上週{'增加' if d > 0 else '減少'} {abs(d):.2f}%"))
    for m in (mops or [])[:2]:
        if today and m[0] >= today:
            out.append(("info", f"重大訊息：{m[2][:40]}"))
    if rev:
        ym, _, _, yoy, _, high = (rev + [None] * 6)[:6]
        if high:
            out.append(("up", f"{ym} 月營收創新高"))
        elif yoy is not None and yoy <= -20:
            out.append(("down", f"{ym} 月營收年減 {abs(yoy):.0f}%"))
        elif yoy is not None and yoy >= 30:
            out.append(("up", f"{ym} 月營收年增 {yoy:.0f}%"))
    order = {"down": 0, "warn": 1, "info": 2, "up": 3}
    return sorted(out, key=lambda t: order[t[0]])


def build(M, holdings, news_data=None):
    """{'date', 'up', 'down', 'flat', 'avg', 'best', 'worst', 'items': {code: [...]}}"""
    if not M:
        return None
    nw = news_data or {}
    mops, rev = nw.get("mops") or {}, nw.get("revenue") or {}
    dates = M["dates"]
    today = dates[-3] if len(dates) >= 3 else dates[0]  # 重大訊息：最近 3 個交易日
    items, moves, ksig = {}, [], {}
    for h in holdings:
        if h.get("market") == "US":
            continue
        code = h["code"]
        items[code] = items_for(M, code, mops.get(code), rev.get(code), today)
        s = M["S"].get(code) or M.get("E", {}).get(code)
        if s:
            try:
                sig = ksignal.signals(s, dates)
            except Exception:  # noqa: BLE001 - one bad series must not hide the rest
                sig = []
            if sig:
                ksig[code] = sig
        if s and s["pct"] and s["pct"][-1] is not None:
            moves.append((s["pct"][-1], code))
    if not moves:
        return {"date": dates[-1], "items": items, "ksig": ksig}
    moves.sort()
    return {"date": dates[-1], "items": items, "ksig": ksig,
            "up": sum(1 for p, _ in moves if p > 0), "down": sum(1 for p, _ in moves if p < 0),
            "flat": sum(1 for p, _ in moves if p == 0), "avg": round(sum(p for p, _ in moves) / len(moves), 2),
            "best": [moves[-1][1], round(moves[-1][0], 2)], "worst": [moves[0][1], round(moves[0][0], 2)]}
