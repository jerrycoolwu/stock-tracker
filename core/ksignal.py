"""K 線訊號：盤後幫持股找反轉型態、準備上漲的訊號和要注意的訊號。

The rules match the candlestick patterns the page draws on the K chart
(web/snapshot.html, patternsOf). Each signal says what the chart shows,
not what to do. This is information, not investment advice.
"""

BULL = {"morning": "晨星", "morningDoji": "晨星十字", "islandBot": "島狀反轉（底）", "engulfUp": "多頭吞噬",
        "haramiUp": "多頭母子", "soldiers": "紅三兵", "hammer": "錘子線", "invHammer": "倒鎚線"}
BEAR = {"evening": "黃昏之星", "eveningDoji": "黃昏十字星", "islandTop": "島狀反轉（頂）", "engulfDown": "空頭吞噬",
        "haramiDown": "空頭母子", "crows": "黑三鴉", "hanging": "吊人線", "shooting": "流星"}
# 越前面越重要，同一天只報最重要的一個
RANK = ["islandBot", "islandTop", "morningDoji", "eveningDoji", "morning", "evening", "engulfUp", "engulfDown",
        "soldiers", "crows", "haramiUp", "haramiDown", "hammer", "hanging", "invHammer", "shooting"]


def patterns(o, h, l, c):
    """List of pattern keys for each day (same rules as the page)."""
    n = len(c)
    out = [[] for _ in range(n)]

    def ok(i):
        return 0 <= i < n and None not in (o[i], h[i], l[i], c[i])

    def body(i):
        return abs(c[i] - o[i])

    def rng(i):
        return h[i] - l[i]

    def up(i):
        return c[i] > o[i]

    def dn(i):
        return c[i] < o[i]

    def top(i):
        return max(o[i], c[i])

    def bot(i):
        return min(o[i], c[i])

    def avg_b(i):
        xs = [body(j) for j in range(i - 10, i) if ok(j)]
        return sum(xs) / len(xs) if xs else None

    def ret(i, d):
        return c[i] / c[i - d] - 1 if ok(i) and ok(i - d) and c[i - d] else 0

    def t_down(i):
        return ret(i, 5) <= -0.03

    def t_up(i):
        return ret(i, 5) >= 0.03

    def long_(i):
        a = avg_b(i)
        return a is not None and body(i) >= 1.5 * a and body(i) >= 0.015 * c[i]

    def small(i, ref):
        return body(i) <= 0.35 * body(ref)

    def doji(i):
        return rng(i) > 0 and body(i) <= 0.1 * rng(i)

    for i in range(1, n):
        if not ok(i) or not ok(i - 1):
            continue
        add = out[i].append
        for j in range(i - 1, max(1, i - 6) - 1, -1):
            if not ok(j) or not ok(j - 1):
                break
            lo = min(l[m] for m in range(j, i))
            hi = max(h[m] for m in range(j, i))
            if lo > h[j - 1] and h[i] < lo:
                add("islandTop")
                break
            if hi < l[j - 1] and l[i] > hi:
                add("islandBot")
                break
        if i >= 2 and ok(i - 2):
            a, b = i - 2, i - 1
            mid = (o[a] + c[a]) / 2
            if dn(a) and long_(a) and t_down(a) and small(b, a) and top(b) < c[a] and up(i) and c[i] > mid:
                add("morningDoji" if doji(b) else "morning")
            if up(a) and long_(a) and t_up(a) and small(b, a) and bot(b) > c[a] and dn(i) and c[i] < mid:
                add("eveningDoji" if doji(b) else "evening")
            ab = avg_b(i)
            three = (a, b, i)
            if (all(up(x) for x in three) and c[b] > c[a] and c[i] > c[b] and c[a] >= o[b] > o[a]
                    and c[b] >= o[i] > o[b] and ab and all(body(x) >= 0.6 * ab for x in three)):
                add("soldiers")
            if (all(dn(x) for x in three) and c[b] < c[a] and c[i] < c[b] and c[a] <= o[b] < o[a]
                    and c[b] <= o[i] < o[b] and ab and all(body(x) >= 0.6 * ab for x in three)):
                add("crows")
        p = i - 1
        if dn(p) and up(i) and o[i] <= c[p] and c[i] >= o[p] and body(i) > body(p) and t_down(p):
            add("engulfUp")
        if up(p) and dn(i) and o[i] >= c[p] and c[i] <= o[p] and body(i) > body(p) and t_up(p):
            add("engulfDown")
        if dn(p) and long_(p) and t_down(p) and up(i) and small(i, p) and top(i) < o[p] and bot(i) > c[p]:
            add("haramiUp")
        if up(p) and long_(p) and t_up(p) and dn(i) and small(i, p) and top(i) < c[p] and bot(i) > o[p]:
            add("haramiDown")
        low_s, up_s = bot(i) - l[i], h[i] - top(i)
        bd, ab = max(body(i), rng(i) * 0.02), avg_b(i)
        sized = ab is not None and rng(i) >= 1.2 * ab
        if sized and low_s >= 2 * bd and up_s <= max(bd * 0.6, rng(i) * 0.1):
            if t_down(p):
                add("hammer")
            elif t_up(p):
                add("hanging")
        if sized and up_s >= 2 * bd and low_s <= max(bd * 0.6, rng(i) * 0.1):
            if t_up(p):
                add("shooting")
            elif t_down(p):
                add("invHammer")
    return out


def _sma(xs, n):
    out, q = [], []
    for x in xs:
        if x is None:
            out.append(None)
            continue
        q.append(x)
        if len(q) > n:
            q.pop(0)
        out.append(sum(q) / n if len(q) == n else None)
    return out


def _ema(xs, n):
    k, e, out = 2 / (n + 1), None, []
    for x in xs:
        if x is not None:
            e = x if e is None else e + k * (x - e)
        out.append(e)
    return out


def _kd(h, l, c, n=9):
    K, D, k, d = [], [], 50.0, 50.0
    for i in range(len(c)):
        w = [(h[j], l[j]) for j in range(max(0, i - n + 1), i + 1) if h[j] is not None and l[j] is not None]
        if c[i] is None or len(w) < n:
            K.append(None)
            D.append(None)
            continue
        hh, ll = max(x[0] for x in w), min(x[1] for x in w)
        rsv = 50 if hh == ll else (c[i] - ll) / (hh - ll) * 100
        k = k * 2 / 3 + rsv / 3
        d = d * 2 / 3 + k / 3
        K.append(k)
        D.append(d)
    return K, D


def _macd_hist(c):
    f, s = _ema(c, 12), _ema(c, 26)
    dif = [x - y if x is not None and y is not None else None for x, y in zip(f, s)]
    dea = _ema(dif, 9)
    return [x - y if x is not None and y is not None else None for x, y in zip(dif, dea)]


def _md(date):
    return date[5:].replace("-", "/")


def signals(s, dates, look=2):
    """[(tone, text)] for the last `look` trading days. tone: up = 偏多／準備上漲, down = 要注意."""
    o, h, l, c, v = s["o"], s["h"], s["l"], s["c"], s["v"]
    idx = [i for i, x in enumerate(c) if x is not None]
    if len(idx) < 30:
        return []
    last = idx[-1]
    out = []
    pats = patterns(o, h, l, c)
    for i in idx[-look:]:
        keys = sorted((k for k in pats[i] if k in BULL or k in BEAR), key=RANK.index)
        if keys:
            k = keys[0]
            when = "今天" if i == last else _md(dates[i])
            if k in BULL:
                out.append(("up", f"{when} K 線出現{BULL[k]}（偏多）"))
            else:
                out.append(("down", f"{when} K 線出現{BEAR[k]}（要留意轉弱）"))
    px = c[last]
    # 準備上漲：貼近 60 日高點、量增
    hs = [h[i] for i in idx[-61:-1] if h[i] is not None]
    if hs:
        hi = max(hs)
        vavg = [v[i] for i in idx[-21:-1] if v[i]]
        vavg = sum(vavg) / len(vavg) if vavg else None
        if px > hi:
            out.append(("up", f"突破 60 日高點 {hi:g}"))
        elif px >= hi * 0.97 and vavg and v[last] and v[last] >= 1.3 * vavg:
            out.append(("up", f"離 60 日高點 {hi:g} 只差 {(1 - px / hi) * 100:.1f}%，量也放大"))
    m5, m20, m60 = _sma(c, 5), _sma(c, 20), _sma(c, 60)
    j = idx[-2]
    if None not in (m5[last], m20[last], m60[last], m5[j], m20[j], m60[j]):
        now_bull = m5[last] > m20[last] > m60[last]
        was_bull = m5[j] > m20[j] > m60[j]
        if now_bull and not was_bull:
            out.append(("up", "5、20、60 日均線剛轉成多頭排列"))
        elif was_bull and not now_bull and px < m20[last]:
            out.append(("down", "多頭排列被破壞，收在 20 日均線下"))
        # 回測月線、季線有撐
        for ma, name in ((m20, "月線"), (m60, "季線")):
            if ma[last] and l[last] is not None and l[last] <= ma[last] * 1.01 and px > ma[last] and m20[last] > m60[last]:
                out.append(("up", f"回測{name}（{ma[last]:.2f}）有撐，收在上方"))
                break
    K, D = _kd(h, l, c)
    if None not in (K[last], D[last], K[j], D[j]):
        if K[j] <= D[j] and K[last] > D[last] and K[last] < 30:
            out.append(("up", f"KD 在低檔黃金交叉（K {K[last]:.0f}）"))
        elif K[j] >= D[j] and K[last] < D[last] and K[last] > 75:
            out.append(("down", f"KD 在高檔死亡交叉（K {K[last]:.0f}）"))
    hist = _macd_hist(c)
    if hist[last] is not None and hist[j] is not None:
        if hist[j] <= 0 < hist[last]:
            out.append(("up", "MACD 柱狀體由綠翻紅"))
        elif hist[j] >= 0 > hist[last]:
            out.append(("down", "MACD 柱狀體由紅翻綠"))
    seen, res = set(), []
    for t in out:
        if t[1] not in seen:
            seen.add(t[1])
            res.append(t)
    return res
