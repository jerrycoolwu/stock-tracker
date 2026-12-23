"""Whole-market views for the after-close page: a per-stock data pack for
every listed/OTC common stock, and ranked lists (法人, 大戶, 信用, 技術, 行情).

Everything here reads the SQLite history only; no network."""
from collections import defaultdict

from . import fund

N_DAYS = 120     # trading days of price history per stock
N_FLOW = 60      # trading days of 法人 / 融資融券 / 借券 per stock
N_WEEKS = 26     # weeks of 集保 summary per stock
MIN_VALUE = 2e7  # 成交值 floor (NT$) for technical lists, to skip illiquid names


# ------------------------------------------------------------ indicators
def sma(xs, n):
    out, s, q = [], 0.0, []
    for x in xs:
        if x is None:
            out.append(None)
            continue
        q.append(x)
        s += x
        if len(q) > n:
            s -= q.pop(0)
        out.append(s / n if len(q) == n else None)
    return out


def ema(xs, n):
    k, out, e = 2 / (n + 1), [], None
    for x in xs:
        if x is None:
            out.append(e)
            continue
        e = x if e is None else e + k * (x - e)
        out.append(e)
    return out


def rsi(cl, n=14):
    out, ag, al, prev = [], None, None, None
    gains, losses = [], []
    for x in cl:
        if prev is None or x is None:
            out.append(None)
            prev = x if x is not None else prev
            continue
        g, l_ = max(x - prev, 0), max(prev - x, 0)
        prev = x
        if ag is None:
            gains.append(g)
            losses.append(l_)
            if len(gains) == n:
                ag, al = sum(gains) / n, sum(losses) / n
            else:
                out.append(None)
                continue
        else:
            ag = (ag * (n - 1) + g) / n
            al = (al * (n - 1) + l_) / n
        out.append(100.0 if al == 0 else 100 - 100 / (1 + ag / al))
    return out


def kd(hi, lo, cl, n=9):
    ks, ds, k, d = [], [], 50.0, 50.0
    for i in range(len(cl)):
        win = [(h, l_) for h, l_ in zip(hi[max(0, i - n + 1):i + 1], lo[max(0, i - n + 1):i + 1])
               if h is not None and l_ is not None]
        if cl[i] is None or len(win) < n:
            ks.append(None)
            ds.append(None)
            continue
        hh, ll = max(w[0] for w in win), min(w[1] for w in win)
        rsv = 50.0 if hh == ll else (cl[i] - ll) / (hh - ll) * 100
        k = k * 2 / 3 + rsv / 3
        d = d * 2 / 3 + k / 3
        ks.append(k)
        ds.append(d)
    return ks, ds


def macd(cl, fast=12, slow=26, sig=9):
    ef, es = ema(cl, fast), ema(cl, slow)
    dif = [a - b if a is not None and b is not None else None for a, b in zip(ef, es)]
    dea = ema(dif, sig)
    hist = [a - b if a is not None and b is not None else None for a, b in zip(dif, dea)]
    return dif, dea, hist


def streak(vals):
    n = 0
    for v in reversed(vals):
        if v is None:
            break
        if v > 0 and n >= 0:
            n += 1
        elif v < 0 and n <= 0:
            n -= 1
        else:
            break
    return n


# ------------------------------------------------------------ loading
def _dates(con, table, n):
    return [r[0] for r in con.execute(f"SELECT DISTINCT date FROM {table} ORDER BY date DESC LIMIT ?", (n,))][::-1]


def load(con):
    """Read the last N days of everything into per-code arrays."""
    dates = _dates(con, "quotes", N_DAYS)
    if not dates:
        return None
    di = {d: i for i, d in enumerate(dates)}
    n = len(dates)
    last = dates[-1]
    names, mkt = {}, {}
    for r in con.execute("SELECT code, name, market FROM quotes WHERE date=?", (last,)):
        names[r[0]], mkt[r[0]] = r[1], r[2]
    ind = {r[0]: r[1] for r in con.execute("SELECT code, industry FROM industry")}
    S = {c: {"o": [None] * n, "h": [None] * n, "l": [None] * n, "c": [None] * n, "v": [None] * n,
             "val": [None] * n, "pct": [None] * n} for c in names}
    for r in con.execute("SELECT date, code, open, high, low, close, volume, value, pct FROM quotes "
                         "WHERE date >= ?", (dates[0],)):
        s = S.get(r[1])
        if s is None or r[0] not in di:
            continue
        i = di[r[0]]
        s["o"][i], s["h"][i], s["l"][i], s["c"][i] = r[2], r[3], r[4], r[5]
        s["v"][i] = round((r[6] or 0) / 1000)
        s["val"][i], s["pct"][i] = r[7], r[8]
    fdates = dates[-N_FLOW:]
    fi = {d: i for i, d in enumerate(fdates)}
    m = len(fdates)
    for s in S.values():
        for k in ("f", "t", "d", "mf", "ms", "sb", "ss"):
            s[k] = [None] * m
    for r in con.execute("SELECT date, code, foreign_net, trust_net, dealer_net FROM inst WHERE date >= ?",
                         (fdates[0],)):
        s = S.get(r[1])
        if s is not None and r[0] in fi:
            i = fi[r[0]]
            s["f"][i], s["t"][i], s["d"][i] = (round((x or 0) / 1000) for x in r[2:5])
    for r in con.execute("SELECT date, code, fin, short FROM margin WHERE date >= ?", (fdates[0],)):
        s = S.get(r[1])
        if s is not None and r[0] in fi:
            i = fi[r[0]]
            s["mf"][i], s["ms"][i] = r[2], r[3]
    for r in con.execute("SELECT date, code, bal, sell FROM sbl WHERE date >= ?", (fdates[0],)):
        s = S.get(r[1])
        if s is not None and r[0] in fi:
            s["sb"][fi[r[0]]] = round(r[2])
            s["ss"][fi[r[0]]] = round(r[3] or 0)
    qd = con.execute("SELECT max(date) FROM qfii").fetchone()[0]
    qf = {r[0]: r[1] for r in con.execute("SELECT code, pct FROM qfii WHERE date=?", (qd,))} if qd else {}
    wk = defaultdict(list)
    weeks = _dates(con, "tdcc_sum", N_WEEKS)
    if weeks:
        for r in con.execute("SELECT date, code, big, whale, retail, holders FROM tdcc_sum WHERE date >= ? "
                             "ORDER BY date", (weeks[0],)):
            wk[r[1]].append([r[0], round(r[2], 2), round(r[3], 2), round(r[4], 2), int(r[5])])
    # ETFs get their own page but stay out of rankings, 族群 and market breadth
    E = {c: S.pop(c) for c in list(S) if c.startswith("00")}
    try:
        F = fund.load(con)
    except Exception:  # noqa: BLE001 - 本益比只是加分項
        F = {"pe": {}, "pe_date": None, "q": {}, "q_label": None}
    return {"dates": dates, "fdates": fdates, "S": S, "E": E, "names": names, "mkt": mkt, "ind": ind,
            "qfii": qf, "qfii_date": qd, "weeks": wk, "week_dates": weeks, "fund": F}


# ------------------------------------------------------------ per-stock pack
def _r2(xs):
    return [round(x, 2) if isinstance(x, float) else x for x in xs]


def stock_pack(M, code):
    s = M["S"].get(code) or M["E"][code]
    return {"code": code, "name": M["names"].get(code, code), "market": M["mkt"].get(code),
            "industry": M["ind"].get(code, ""), "dates": M["dates"], "fdates": M["fdates"],
            "o": _r2(s["o"]), "h": _r2(s["h"]), "l": _r2(s["l"]), "c": _r2(s["c"]), "v": s["v"],
            "f": s["f"], "t": s["t"], "d": s["d"], "mf": s["mf"], "ms": s["ms"], "sb": s["sb"], "ss": s.get("ss"),
            "qfii": M["qfii"].get(code), "qfii_date": M["qfii_date"], "w": M["weeks"].get(code, []),
            "fund": fund_of(M, code)}


def _px_on(M, s, date):
    """本益比是交易所用「那一天」的收盤價算的；算近四季 EPS 要用同一天的價，不是最新價。"""
    if not s:
        return None
    try:
        i = M["dates"].index(date) if date else len(M["dates"]) - 1
    except ValueError:
        i = len(M["dates"]) - 1
    return s["c"][i] if i < len(s["c"]) else s["c"][-1]


def fund_of(M, code):
    """個股頁用：近四季本益比、殖利率、淨值比、財報季，以及最新單季 EPS 與預估本益比。"""
    F = M.get("fund") or {}
    s = M["S"].get(code) or M["E"].get(code)
    px = s["c"][-1] if s else None
    p = (F.get("pe") or {}).get(code)
    q = (F.get("q") or {}).get(code)
    if not p and q is None:
        return None
    out = {"date": F.get("pe_date"), "fq": p[3] if p else None}
    if p:
        ppx = _px_on(M, s, F.get("pe_date"))
        out.update({"pe": p[0], "dy": p[1], "pb": p[2],
                    "ttm": round(ppx / p[0], 2) if ppx and p[0] else None})
    if q is not None:
        out.update({"q": q, "q_label": F.get("q_label"),
                    "fpe": round(px / (q * 4), 1) if px and q > 0 else None})
    return out


def index_list(M):
    """Search list for every stock: code, name, industry, close, pct, 成交值(億)."""
    out = []
    E = M.get("E", {})
    for c in sorted(list(M["S"]) + list(E)):
        s = M["S"].get(c) or E[c]
        out.append([c, M["names"].get(c, c), "ETF" if c in E else M["ind"].get(c, ""), s["c"][-1],
                    round(s["pct"][-1], 2) if s["pct"][-1] is not None else None,
                    round((s["val"][-1] or 0) / 1e8, 2)])
    return out


# ------------------------------------------------------------ ranked lists
def _row(M, c, metric, sort):
    s = M["S"][c]
    return {"code": c, "name": M["names"].get(c, c), "close": s["c"][-1],
            "pct": round(s["pct"][-1], 2) if s["pct"][-1] is not None else None,
            "m": metric, "_k": sort}


def _top(rows, n=20, reverse=True):
    rows = [r for r in rows if r["_k"] is not None]
    rows.sort(key=lambda r: r["_k"], reverse=reverse)
    for r in rows:
        r.pop("_k", None)
    return rows[:n]


def _amt(lots, price):
    """張 × 價 -> 億元"""
    return lots * 1000 * price / 1e8 if lots is not None and price else None


# ------------------------------------------------------------ 籌碼型態觀察清單
PAT_DAYS = 10          # 看最近幾個交易日
PAT_MIN_AVG_VALUE = 5e7  # 這段期間日均成交值至少 5000 萬，量太小的不列


def _chg(a, b):
    return (a / b - 1) * 100 if a is not None and b else None


def flow_patterns(M, n=PAT_DAYS):
    """兩種籌碼型態（只是找出來觀察，不是買賣建議）：
    A 法人默默買：三大法人合計 n 日內多數天買超、累計買超明顯且後半段比前半段買得多，
      融資餘額減少，股價持平或下跌（n 日漲跌 -15% ~ +3%）。
    B 沒人追也漲：股價 n 日漲 8% 以上、多數天收漲、站上月線，
      三大法人沒有明顯買超、融資沒有增加，量能夠（日均成交值 ≥ 5000 萬且近 5 日量不縮）。
    C 強勢飆股：n 日漲 15% 以上、站上月線、近 5 日量大於月均量；不限是誰在買，
      標出法人買賣與融資變化（例如融資、當沖推升的資安股也會列進來）。"""
    S = M["S"]
    m = len(M["fdates"])
    A, B, C = [], [], []
    if m < n + 1 or len(M["dates"]) < n + 1:
        return A, B, C
    for c, s in S.items():
        cl = s["c"]
        if any(x is None for x in cl[-(n + 1):]):
            continue
        val = [x or 0 for x in s["val"][-n:]]
        avg_val = sum(val) / n
        if avg_val < PAT_MIN_AVG_VALUE:
            continue
        inst = [None if all(s[k][i] is None for k in "ftd") else sum(s[k][i] or 0 for k in "ftd")
                for i in range(m - n, m)]
        if sum(x is None for x in inst) > 2:
            continue
        inst = [x or 0 for x in inst]
        net = sum(inst)
        vol = sum(x or 0 for x in s["v"][-n:]) or 1
        share = net / vol * 100                 # 法人買超占這段成交量 %
        buy_days = sum(1 for x in inst if x > 0)
        half = n // 2
        mf0, mf1 = s["mf"][-(n + 1)], s["mf"][-1]
        dmf = mf1 - mf0 if mf0 is not None and mf1 is not None else None
        pc = _chg(cl[-1], cl[-(n + 1)])
        up_days = sum(1 for i in range(-n, 0) if cl[i] > cl[i - 1])
        mf_txt = f"融資 {dmf:+,.0f} 張" if dmf is not None else "沒有融資資料"
        if (buy_days >= n * 0.6 and share >= 5 and sum(inst[half:]) >= sum(inst[:half]) and sum(inst[half:]) > 0
                and dmf is not None and dmf < 0 and -15 <= pc <= 3):
            amt = _amt(net, cl[-1]) or 0
            A.append(_row(M, c, f"法人 {n} 日買 {net:+,} 張（{buy_days} 天買、占量 {share:.0f}%）｜{mf_txt}｜股價 {pc:+.1f}%",
                          amt))
        ma20 = sma(cl, 20)[-1]
        v5 = sum(x or 0 for x in s["v"][-5:]) / 5
        v20 = sum(x or 0 for x in s["v"][-20:]) / max(1, min(20, len(s["v"])))
        mf_ok = dmf is None or dmf <= max(50, abs(mf0 or 0) * 0.02)
        if (pc >= 8 and up_days >= n * 0.6 and ma20 and cl[-1] > ma20 and share <= 2 and mf_ok and v5 >= v20 * 0.9):
            B.append(_row(M, c, f"{n} 日漲 {pc:+.1f}%（{up_days} 天收漲）｜法人 {net:+,} 張｜{mf_txt}｜日均 {avg_val / 1e8:.1f} 億",
                          pc))
        # C 強勢飆股：不管是誰在買，n 日漲 15% 以上、站上月線、量放大；把法人和融資列出來讓你自己判斷是誰推的
        if pc >= 15 and ma20 and cl[-1] > ma20 and v5 >= v20:
            who = "法人買" if share >= 5 else "法人賣" if share <= -5 else "法人沒明顯進出"
            hot = "、融資大增" if dmf is not None and dmf > max(300, abs(mf0 or 0) * 0.1) else ""
            C.append(_row(M, c, f"{n} 日漲 {pc:+.1f}%｜{who}{hot}（法人 {net:+,} 張｜{mf_txt}）｜量是月均 {v5 / max(v20, 1):.1f} 倍",
                          pc))
    return _top(A, 30), _top(B, 30), _top(C, 30)


def pe_screens(M):
    F = M.get("fund") or {}
    P, Q, lab = F.get("pe") or {}, F.get("q") or {}, F.get("q_label")
    if not P and not Q:
        return None
    S = M["S"]
    trail, fwd, grow = [], [], []
    for c, s in S.items():
        px = s["c"][-1]
        if not px or (s["val"][-1] or 0) < MIN_VALUE:
            continue
        p = (P.get(c) or [None])[0]
        q = Q.get(c)
        fpe = px / (q * 4) if q is not None and q > 0 else None
        if p and p >= 1:
            ttm = (_px_on(M, s, F.get("pe_date")) or px) / p
            m = f"本益比 {p:.1f}｜近四季 EPS {ttm:.2f}"
            if P[c][1]:
                m += f"｜殖利率 {P[c][1]:.1f}%"
            trail.append(_row(M, c, m, p))
        if fpe and fpe >= 1:
            m = f"預估本益比 {fpe:.1f}｜{lab} EPS {q:.2f}（×4＝{q * 4:.2f}）"
            if p:
                m += f"｜近四季本益比 {p:.1f}"
            fwd.append(_row(M, c, m, fpe))
            if p and fpe <= p * 0.7 and fpe <= 25:
                grow.append(_row(M, c, f"預估 {fpe:.1f} 倍，比近四季 {p:.1f} 倍低 {(1 - fpe / p) * 100:.0f}%｜{lab} EPS {q:.2f}",
                                 fpe))
    fq = max((v[3] for v in P.values() if v[3]), default="")
    note = (f"近四季本益比是證交所、櫃買中心公布的（{F.get('pe_date') or '–'}，財報到 {fq or '–'}）。"
            f"預估本益比＝收盤價 ÷（{lab or '最新一季'} 單季 EPS × 4），EPS 來自公開資訊觀測站，單季＝本季累計減上季累計。"
            "虧損、沒有財報或成交值不到 2000 萬的不列。季節性強的公司單季×4 會失真，只當參考。")
    return {"key": "pe", "title": "低本益比", "note": note, "lists": [
        {"title": "近四季本益比最低", "rows": _top(trail, 50, reverse=False)},
        {"title": f"預估本益比最低（{lab or '最新一季'} EPS × 4）", "rows": _top(fwd, 50, reverse=False)},
        {"title": "預估本益比 25 倍以下、比近四季低 30% 以上（獲利變好）", "rows": _top(grow, 50, reverse=False)}]}


def screens(M):
    S, out = M["S"], []
    codes = list(S)

    def sec(key, title, note, lists):
        out.append({"key": key, "title": title, "note": note, "lists": lists})

    # ---- 籌碼型態觀察清單
    A, B, C = flow_patterns(M)
    if len(M["fdates"]) > PAT_DAYS:
        sec("pattern", "籌碼觀察", f"看最近 {PAT_DAYS} 個交易日（{M['fdates'][-PAT_DAYS]} 起），日均成交值 5000 萬以上。"
            "只是挑出值得觀察的型態，不是買賣建議。", [
                {"title": "法人一直買、融資減少、股價沒漲", "rows": A},
                {"title": "股價一直漲、法人融資都沒追、量夠", "rows": B},
                {"title": "強勢飆股：10 日漲 15% 以上、量放大（不管是誰在買）", "rows": C}])

    # ---- 本益比
    pe_sec = pe_screens(M)
    if pe_sec:
        out.append(pe_sec)

    # ---- 法人
    have_inst = any(S[c]["f"][-1] is not None for c in codes)
    if have_inst:
        L = []
        for who, k in (("外資", "f"), ("投信", "t"), ("自營商", "d")):
            buy, sell = [], []
            for c in codes:
                lots, px = S[c][k][-1], S[c]["c"][-1]
                a = _amt(lots, px)
                if a is None or lots == 0:
                    continue
                (buy if lots > 0 else sell).append(_row(M, c, f"{lots:+,} 張｜{a:+.2f} 億", a))
            L.append({"title": f"{who}買超", "rows": _top(buy)})
            L.append({"title": f"{who}賣超", "rows": _top(sell, reverse=False)})
        both = []
        for c in codes:
            f, t, px = S[c]["f"][-1], S[c]["t"][-1], S[c]["c"][-1]
            if f and t and f > 0 and t > 0:
                both.append(_row(M, c, f"外資 {f:+,}｜投信 {t:+,} 張", _amt(f + t, px)))
        L.insert(2, {"title": "外資投信同步買超（土洋同買）", "rows": _top(both)})
        for who, k, need in (("投信", "t", 3), ("外資", "f", 5)):
            rows = []
            for c in codes:
                st = streak(S[c][k])
                if st >= need:
                    tot = sum(x or 0 for x in S[c][k][-st:])
                    rows.append(_row(M, c, f"連買 {st} 天，共 {tot:+,} 張", st * 1e6 + (_amt(tot, S[c]['c'][-1]) or 0)))
            L.append({"title": f"{who}連續買超 {need} 天以上", "rows": _top(rows, 30)})
        sec("inst", "法人買賣", f"資料日 {M['fdates'][-1]}，金額＝張數×收盤價估算", L)

    # ---- 大戶 (集保)
    wd = M["week_dates"]
    if len(wd) >= 2:
        up, down, conc = [], [], []
        for c in codes:
            w = M["weeks"].get(c) or []
            if len(w) < 2 or w[-1][0] != wd[-1] or w[-2][0] != wd[-2]:
                continue
            db_ = w[-1][1] - w[-2][1]
            dh = w[-1][4] - w[-2][4]
            m = f"400張以上 {w[-1][1]:.2f}%（{db_:+.2f}）｜股東 {dh:+,} 人"
            (up if db_ > 0 else down).append(_row(M, c, m, db_))
            if db_ > 0 and dh < 0:
                conc.append(_row(M, c, m, db_))
        sec("big", "大戶動向", f"集保週資料 {wd[-2]} → {wd[-1]}", [
            {"title": "400張大戶比例增加", "rows": _top(up, 30)},
            {"title": "籌碼集中：大戶增、股東人數減", "rows": _top(conc, 30)},
            {"title": "400張大戶比例減少", "rows": _top(down, 30, reverse=False)}])
    else:
        sec("big", "大戶動向", "集保每週更新一次，要累積兩週才能比較增減；下週六起會出現排行。", [])

    # ---- 信用
    have_m = any(S[c]["mf"][-1] is not None for c in codes)
    L = []
    if have_m and len(M["fdates"]) >= 2:
        fu, fd, su = [], [], []
        for c in codes:
            a, b = S[c]["mf"][-1], S[c]["mf"][-2]
            if a is not None and b is not None and a != b:
                (fu if a > b else fd).append(_row(M, c, f"融資 {a - b:+,.0f} 張，餘額 {a:,.0f}", a - b))
            x, y = S[c]["ms"][-1], S[c]["ms"][-2]
            if x is not None and y is not None and x > y:
                ratio = x / a * 100 if a else 0
                su.append(_row(M, c, f"融券 {x - y:+,.0f} 張，券資比 {ratio:.1f}%", x - y))
        L += [{"title": "融資增加", "rows": _top(fu)}, {"title": "融資減少", "rows": _top(fd, reverse=False)},
              {"title": "融券增加", "rows": _top(su)}]
    have_s = any(S[c]["sb"][-1] is not None for c in codes)
    if have_s and len(M["fdates"]) >= 2:
        sbu = []
        for c in codes:
            a, b = S[c]["sb"][-1], S[c]["sb"][-2]
            if a is not None and b is not None and a > b:
                sbu.append(_row(M, c, f"借券賣出餘額 {a - b:+,} 張，共 {a:,} 張", a - b))
        L.append({"title": "借券賣出餘額增加（上市）", "rows": _top(sbu)})
    if L:
        sec("credit", "融資融券與借券", f"資料日 {M['fdates'][-1]}，晚上 9 點半後更新", L)

    # ---- 技術
    vol_x, hi60, bull, ma20x, kdx, macdx, oversold = [], [], [], [], [], [], []
    for c in codes:
        s = S[c]
        cl = s["c"]
        if len(cl) < 2 or cl[-1] is None or (s["val"][-1] or 0) < MIN_VALUE:
            continue
        v = [x or 0 for x in s["v"]]
        ma5, ma10, ma20, ma60 = sma(cl, 5), sma(cl, 10), sma(cl, 20), sma(cl, 60)
        vma = sma(v, 20)
        p = s["pct"][-1] or 0
        if vma[-2] and v[-1] >= 2 * vma[-2] and p > 0:
            vol_x.append(_row(M, c, f"量 {v[-1]:,} 張，是 20 日均量 {v[-1] / vma[-2]:.1f} 倍", v[-1] / vma[-2]))
        past = [x for x in cl[-61:-1] if x is not None]
        if len(past) >= 55 and cl[-1] > max(past):
            hi60.append(_row(M, c, "收盤創 60 日新高", p))
        if all(x is not None for x in (ma5[-1], ma10[-1], ma20[-1], ma60[-1], ma5[-2], ma60[-2])):
            now = cl[-1] > ma5[-1] > ma10[-1] > ma20[-1] > ma60[-1]
            was = cl[-2] is not None and cl[-2] > ma5[-2] > ma10[-2] > ma20[-2] > ma60[-2]
            if now and not was:
                bull.append(_row(M, c, "今天剛形成均線多頭排列", p))
        if ma20[-1] and ma20[-2] and cl[-2] is not None and cl[-2] < ma20[-2] and cl[-1] > ma20[-1]:
            ma20x.append(_row(M, c, f"收盤站上月線 {ma20[-1]:.2f}", p))
        k, d = kd(s["h"], s["l"], cl)
        if None not in (k[-1], d[-1], k[-2], d[-2]) and k[-2] <= d[-2] and k[-1] > d[-1] and k[-1] < 50:
            kdx.append(_row(M, c, f"KD 低檔黃金交叉 K{k[-1]:.0f}/D{d[-1]:.0f}", p))
        _, _, h = macd(cl)
        if h[-1] is not None and h[-2] is not None and h[-2] <= 0 < h[-1]:
            macdx.append(_row(M, c, "MACD 柱狀體翻正", p))
        r = rsi(cl)
        if r[-1] is not None and r[-1] < 25:
            oversold.append(_row(M, c, f"RSI {r[-1]:.0f}（超賣）", -r[-1]))
    sec("tech", "技術面篩選", f"成交值 2000 萬以上，資料日 {M['dates'][-1]}", [
        {"title": "爆量上漲", "rows": _top(vol_x, 30)},
        {"title": "創 60 日新高", "rows": _top(hi60, 30)},
        {"title": "剛形成多頭排列", "rows": _top(bull, 30)},
        {"title": "站上月線", "rows": _top(ma20x, 30)},
        {"title": "KD 低檔黃金交叉", "rows": _top(kdx, 30)},
        {"title": "MACD 柱狀體翻正", "rows": _top(macdx, 30)},
        {"title": "RSI 超賣", "rows": _top(oversold, 30)}])

    # ---- 行情
    up, dn, val = [], [], []
    for c in codes:
        s = S[c]
        p, vv = s["pct"][-1], s["val"][-1] or 0
        if p is None:
            continue
        m = f"成交值 {vv / 1e8:.2f} 億"
        up.append(_row(M, c, m, p))
        dn.append(_row(M, c, m, p))
        val.append(_row(M, c, m, vv))
    sec("move", "漲跌與成交值", f"資料日 {M['dates'][-1]}", [
        {"title": "成交值最大", "rows": _top(val)}, {"title": "漲幅最大", "rows": _top(up)},
        {"title": "跌幅最大", "rows": _top(dn, reverse=False)}])
    return out


def breadth(M):
    S = M["S"]
    ps = [S[c]["pct"][-1] for c in S if S[c]["pct"][-1] is not None]
    val = sum((S[c]["val"][-1] or 0) for c in S)
    lim = sum(1 for p in ps if p >= 9.5)
    return {"date": M["dates"][-1], "up": sum(p > 0 for p in ps), "down": sum(p < 0 for p in ps),
            "flat": sum(p == 0 for p in ps), "limit_up": lim, "value_e8": round(val / 1e8)}
