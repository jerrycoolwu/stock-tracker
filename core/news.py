"""產業新聞、重大訊息、月營收。

All sources are public and need no sign-in:
  * Google 新聞 RSS search (one query per 族群, last 2 days; and one per
    持股 name, last 7 days). Only headline, source, time and link are kept.
  * Yahoo 股市 RSS (盤勢 headlines).
  * 證交所 / 櫃買中心 OpenAPI: 每日重大訊息 and 每月營業收入彙總表.
Headlines are stored in the encrypted history, so news 熱度 (how many
headlines a 族群 got in 24 hours vs. its own recent days) builds up over time.
"""
import datetime as dt
import email.utils
import hashlib
import html
import re
import statistics
import time

from . import db, net

GNEWS = "https://news.google.com/rss/search"
YAHOO_MARKET = "https://tw.stock.yahoo.com/rss?category=tw-market"
MATERIAL = {"tse": "https://openapi.twse.com.tw/v1/opendata/t187ap04_L",
            "otc": "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O"}
EXDIV = {"tse": "https://openapi.twse.com.tw/v1/exchangeReport/TWT48U_ALL",
         "otc": "https://www.tpex.org.tw/openapi/v1/tpex_exright_prepost"}
REVENUE = {"tse": "https://openapi.twse.com.tw/v1/opendata/t187ap05_L",
           "otc": "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O"}

net.HOST_GAP.setdefault("news.google.com", 1.3)
net.HOST_GAP.setdefault("openapi.twse.com.tw", 1.5)

SCHEMA = """
CREATE TABLE IF NOT EXISTS news (id TEXT PRIMARY KEY, ts INTEGER, title TEXT, src TEXT, url TEXT);
CREATE TABLE IF NOT EXISTS news_tag (id TEXT, tag TEXT, PRIMARY KEY(id, tag));
CREATE TABLE IF NOT EXISTS news_count (date TEXT, tag TEXT, n INTEGER, PRIMARY KEY(date, tag));
CREATE TABLE IF NOT EXISTS mops (date TEXT, time TEXT, code TEXT, name TEXT, subj TEXT,
  PRIMARY KEY(date, code, time, subj));
CREATE TABLE IF NOT EXISTS revenue (ym TEXT, code TEXT, name TEXT, rev REAL, mom REAL, yoy REAL,
  cum_yoy REAL, PRIMARY KEY(ym, code));
CREATE INDEX IF NOT EXISTS revenue_code ON revenue(code, ym);
CREATE INDEX IF NOT EXISTS news_ts ON news(ts);
CREATE TABLE IF NOT EXISTS exdiv (date TEXT, code TEXT, name TEXT, kind TEXT, cash REAL, stock REAL,
  PRIMARY KEY(date, code));
"""

# 族群 -> Google 新聞搜尋字詞（可在 config.json 的 news_queries 覆寫或新增）
DEFAULT_Q = {
    "晶圓代工": "晶圓代工", "IC設計權值": "IC設計", "ASIC/矽智財": "ASIC OR 矽智財",
    "AI伺服器": "AI伺服器", "機殼/滑軌": "伺服器機殼 OR 滑軌", "散熱/水冷": "散熱 OR 水冷",
    "電源供應": "電源供應器", "BBU/電池": "BBU OR 電池模組", "光通訊/CPO": "CPO OR 矽光子 OR 光通訊",
    "高速傳輸/連接器": "連接器 OR 高速傳輸", "PCB/載板": "PCB OR ABF載板",
    "CCL/玻纖布": "CCL OR 銅箔基板 OR 玻纖布", "CoWoS設備": "CoWoS 設備", "封測": "封測 OR 先進封裝",
    "探針卡/測試介面": "探針卡 OR 測試介面", "記憶體": "記憶體 OR DRAM OR NAND", "矽晶圓": "矽晶圓",
    "廠務/無塵室": "廠務 OR 無塵室", "被動元件": "被動元件 OR MLCC", "重電/電網": "重電 OR 強韌電網",
    "機器人/自動化": "機器人 OR 人形機器人", "低軌衛星": "低軌衛星",
    "化合物半導體": "碳化矽 OR 氮化鎵 OR 化合物半導體", "網通": "網通 OR 交換器", "資安/軟體": "資安 OR 資安股",
    "蘋概/光學": "蘋果概念股 OR 蘋概股", "AI PC/品牌": "AI PC OR 筆電", "面板/電子紙": "面板 OR 電子紙",
    "驅動IC": "驅動IC", "軍工/無人機": "無人機 OR 軍工", "綠能": "綠能 OR 太陽能 OR 離岸風電",
    "車用電子": "車用電子 OR 電動車", "生技醫療": "生技 OR 新藥", "金融": "金控 OR 銀行股",
    "航運": "航運 OR 貨櫃", "塑化/鋼鐵": "塑化 OR 鋼價", "營建": "營建股 OR 房市",
    "觀光/餐飲": "觀光股 OR 餐飲股",
}
KEEP_DAYS = 10


def ensure(con):
    con.executescript(SCHEMA)


def theme_query(name, cfg):
    q = (cfg.get("news_queries") or {}).get(name) or DEFAULT_Q.get(name)
    return q or " OR ".join(p for p in re.split(r"[/、]", name) if p)


def all_themes(cfg):
    th = dict(cfg.get("themes") or {})
    for g, codes in (cfg.get("concept_groups") or {}).items():
        th.setdefault(g, codes)
    return th


# ------------------------------------------------------------------ parsing
def _text(s):
    s = re.sub(r"^\s*<!\[CDATA\[(.*)\]\]>\s*$", r"\1", s or "", flags=re.S)
    return html.unescape(re.sub(r"\s+", " ", s)).strip()


def _tag(block, name):
    m = re.search(rf"<{name}\b[^>]*>(.*?)</{name}>", block, re.S)
    return _text(m.group(1)) if m else ""


def parse_rss(txt):
    """[{title, src, url, ts}] from an RSS 2.0 document (Google 新聞 or Yahoo)."""
    out = []
    for blk in re.findall(r"<item\b[^>]*>(.*?)</item>", txt, re.S):
        title, url, src = _tag(blk, "title"), _tag(blk, "link"), _tag(blk, "source")
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3].strip()
        elif not src and " - " in title and "news.google." in url:
            title, src = title.rsplit(" - ", 1)
        try:
            ts = int(email.utils.parsedate_to_datetime(_tag(blk, "pubDate")).timestamp())
        except (TypeError, ValueError):
            ts = 0
        if title and url.startswith("https://"):
            out.append({"title": title[:160], "src": src[:40], "url": url[:600], "ts": ts})
    return out


def nid(title):
    key = re.sub(r"[\s\W_]+", "", title.lower())[:60]
    return hashlib.sha1(key.encode()).hexdigest()[:16]


def roc_date(s):
    s = str(s or "").strip()
    if len(s) == 7 and s.isdigit():
        return f"{int(s[:3]) + 1911}-{s[3:5]}-{s[5:]}"
    return s


def hhmm(s):
    s = str(s or "").strip().zfill(6)
    return f"{s[:2]}:{s[2:4]}" if s.isdigit() else ""


def _pick(row, *keys):
    for k in keys:
        for rk, v in row.items():
            if rk.strip() == k:
                return v
    return None


def _num(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def parse_material(rows):
    out = []
    for r in rows or []:
        code = str(_pick(r, "公司代號", "SecuritiesCompanyCode") or "").strip()
        subj = _text(str(_pick(r, "主旨") or ""))
        if not code or not subj:
            continue
        out.append({"date": roc_date(_pick(r, "發言日期")), "time": hhmm(_pick(r, "發言時間")), "code": code,
                    "name": str(_pick(r, "公司名稱", "CompanyName") or "").strip(), "subj": subj[:120]})
    return out


def parse_revenue(rows):
    out = []
    for r in rows or []:
        code = str(_pick(r, "公司代號") or "").strip()
        ym = str(_pick(r, "資料年月") or "").strip()
        rev = _num(_pick(r, "營業收入-當月營收"))
        if not code or not ym or rev is None:
            continue
        ym = f"{int(ym[:-2]) + 1911}-{ym[-2:]}" if ym.isdigit() and len(ym) >= 5 else ym
        out.append({"ym": ym, "code": code, "name": str(_pick(r, "公司名稱") or "").strip(),
                    "rev": rev / 1e5,  # 千元 -> 億元
                    "mom": _num(_pick(r, "營業收入-上月比較增減(%)")),
                    "yoy": _num(_pick(r, "營業收入-去年同月增減(%)")),
                    "cum_yoy": _num(_pick(r, "累計營業收入-前期比較增減(%)"))})
    return out


def _kind(v):
    v = str(v or "").replace("除", "").strip()
    return v if v in ("息", "權", "權息") else ("權息" if "息" in v and "權" in v else v[:2])


def parse_exdiv(rows):
    """除權息預告：上市 TWT48U_ALL 與上櫃 tpex_exright_prepost 兩種格式都收。"""
    out = []
    for r in rows or []:
        code = str(_pick(r, "Code", "SecuritiesCompanyCode", "股票代號") or "").strip()
        day = roc_date(_pick(r, "Date", "ExRrightsExDividendDate"))
        if not code or not re.match(r"\d{4}-\d{2}-\d{2}$", day):
            continue
        cash = _num(_pick(r, "CashDividend", "現金股利"))
        stock = _num(_pick(r, "StockDividendRatio"))
        out.append({"date": day, "code": code, "name": str(_pick(r, "Name", "CompanyName", "名稱") or "").strip(),
                    "kind": _kind(_pick(r, "Exdividend", "ExRrightsExDividend", "除權息")),
                    "cash": cash if cash and cash > 0 else None, "stock": stock if stock and stock > 0 else None})
    return out


# ------------------------------------------------------------------ fetch + save
def fetch_gnews(q, when="2d"):
    txt = net.get_text(GNEWS, {"q": f"{q} when:{when}", "hl": "zh-TW", "gl": "TW", "ceid": "TW:zh-Hant"},
                       encodings=("utf-8",), timeout=30, retries=1)
    return parse_rss(txt)


def save_items(con, items, tag):
    for it in items:
        i = nid(it["title"])
        con.execute("INSERT OR IGNORE INTO news VALUES (?,?,?,?,?)", (i, it["ts"], it["title"], it["src"], it["url"]))
        con.execute("INSERT OR IGNORE INTO news_tag VALUES (?,?)", (i, tag))
    con.commit()


def _today():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat()


def step_news(con, cfg, log):
    ensure(con)
    now, ok, bad = time.time(), 0, 0
    try:
        save_items(con, parse_rss(net.get_text(YAHOO_MARKET, encodings=("utf-8",), retries=1)), "mkt")
        ok += 1
    except net.FetchError as e:
        bad += 1
        log(f"盤勢新聞失敗：{e}")
    for name in all_themes(cfg):
        try:
            items = fetch_gnews(theme_query(name, cfg))
        except net.FetchError as e:
            bad += 1
            log(f"族群新聞失敗：{name} {e}")
            continue
        ok += 1
        save_items(con, items, "t:" + name)
        n24 = sum(1 for it in items if it["ts"] >= now - 86400)
        con.execute("INSERT OR REPLACE INTO news_count VALUES (?,?,?)", (_today(), "t:" + name, n24))
    names = {r[0]: r[1] for r in con.execute(
        "SELECT code, name FROM quotes WHERE date=(SELECT max(date) FROM quotes)")}
    for h in cfg.get("holdings", []):
        if h.get("market") == "US":
            continue
        nm = names.get(h["code"]) or h.get("name")
        if not nm:
            continue
        try:
            save_items(con, fetch_gnews(f'"{nm}"', "7d"), "h:" + h["code"])
            ok += 1
        except net.FetchError as e:
            bad += 1
            log(f"持股新聞失敗：{e}")
    cut = int(now - KEEP_DAYS * 86400)
    con.execute("DELETE FROM news_tag WHERE id IN (SELECT id FROM news WHERE ts < ?)", (cut,))
    con.execute("DELETE FROM news WHERE ts < ?", (cut,))
    con.execute("DELETE FROM news_count WHERE date < ?",
                ((dt.date.fromisoformat(_today()) - dt.timedelta(days=40)).isoformat(),))
    con.commit()
    log(f"新聞：成功 {ok} 組，失敗 {bad} 組")
    if not ok or bad > ok:
        raise net.FetchError(f"新聞來源大多失敗（{bad} 組）")


def step_mops(con, cfg, log):
    ensure(con)
    got = 0
    for mk, url in MATERIAL.items():
        try:
            rows = parse_material(net.get_json(url, retries=1))
        except net.FetchError as e:
            log(f"重大訊息失敗 {mk}：{e}")
            continue
        con.executemany("INSERT OR IGNORE INTO mops VALUES (:date,:time,:code,:name,:subj)", rows)
        got += 1
    con.execute("DELETE FROM mops WHERE date < ?", ((dt.date.fromisoformat(_today()) - dt.timedelta(days=60)).isoformat(),))
    con.commit()
    if not got:
        raise net.FetchError("重大訊息兩個市場都失敗")


def step_revenue(con, cfg, log):
    ensure(con)
    got = 0
    for mk, url in REVENUE.items():
        try:
            rows = parse_revenue(net.get_json(url, retries=1))
        except net.FetchError as e:
            log(f"月營收失敗 {mk}：{e}")
            continue
        con.executemany("INSERT OR REPLACE INTO revenue VALUES (:ym,:code,:name,:rev,:mom,:yoy,:cum_yoy)", rows)
        got += 1
    con.commit()
    if not got:
        raise net.FetchError("月營收兩個市場都失敗")


def step_exdiv(con, cfg, log):
    ensure(con)
    got = 0
    for mk, url in EXDIV.items():
        try:
            rows = parse_exdiv(net.get_json(url, retries=1))
        except net.FetchError as e:
            log(f"除權息預告失敗 {mk}：{e}")
            continue
        con.executemany("INSERT OR REPLACE INTO exdiv VALUES (:date,:code,:name,:kind,:cash,:stock)", rows)
        got += 1
        log(f"除權息預告 {mk}：{len(rows)} 筆")
    old = (dt.date.fromisoformat(_today()) - dt.timedelta(days=60)).isoformat()
    con.execute("DELETE FROM exdiv WHERE date < ?", (old,))
    con.commit()
    if not got:
        raise net.FetchError("除權息預告兩個市場都失敗")


def exdiv_list(con, days_back=7):
    """近 7 天到未來所有已公告的除權息，依日期排。"""
    ensure(con)
    since = (dt.date.fromisoformat(_today()) - dt.timedelta(days=days_back)).isoformat()
    return [[r[0], r[1], r[2], r[3], r[4], r[5]] for r in
            con.execute("SELECT date, code, name, kind, cash, stock FROM exdiv WHERE date >= ? ORDER BY date, code",
                        (since,))]


# ------------------------------------------------------------------ page data
def _matcher(M, rot, cfg):
    """Which stock names a headline mentions. Names of 3+ characters always
    count; 2-character names only for stocks in a 族群 list, holdings or the
    300 most traded (short common words like 統一 would match too much)."""
    names = M["names"] if M else {}
    keep = set()
    for codes in all_themes(cfg).values():
        keep.update(codes)
    keep.update(h["code"] for h in cfg.get("holdings", []))
    if M:
        val = sorted(M["S"], key=lambda c: -(M["S"][c]["val"][-1] or 0))
        keep.update(val[:300])
    pairs = sorted(((nm, c) for c, nm in names.items()
                    if nm and (len(nm) >= 3 or (len(nm) == 2 and c in keep))), key=lambda x: -len(x[0]))
    big = re.compile("|".join(re.escape(nm) for nm, _ in pairs)) if pairs else None
    by_name = dict(pairs)

    def find(title):
        hit = []
        for c in re.findall(r"[（(](\d{4,6})[)）]", title):
            if c in names and c not in hit:
                hit.append(c)
        if big:
            for m in big.finditer(title):
                c = by_name.get(m.group(0))
                if c and c not in hit:
                    hit.append(c)
        return hit[:4]
    return find


def build(con, cfg, M, rot):
    ensure(con)
    now = time.time()
    find = _matcher(M, rot, cfg)
    rows = con.execute("SELECT n.id, n.ts, n.title, n.src, n.url, t.tag FROM news n JOIN news_tag t ON n.id=t.id "
                       "WHERE n.ts >= ? ORDER BY n.ts DESC", (int(now - 7 * 86400),)).fetchall()
    item, tags = {}, {}
    for r in rows:
        if r[0] not in item:
            item[r[0]] = [r[2], r[3], r[4], r[1], find(r[2])]
        tags.setdefault(r[5], []).append(r[0])
    rank = {t["name"]: t for t in (rot or {}).get("themes", [])}
    dates = [d[0] for d in con.execute("SELECT DISTINCT date FROM news_count ORDER BY date DESC LIMIT 8")]
    counts = {}
    for r in con.execute("SELECT date, tag, n FROM news_count WHERE date >= ?", (dates[-1] if dates else "",)):
        counts.setdefault(r[1], {})[r[0]] = r[2]
    themes = {}
    for name in all_themes(cfg):
        ids = [i for i in tags.get("t:" + name, []) if item[i][3] >= now - 3 * 86400][:8]
        c = counts.get("t:" + name, {})
        n24 = c.get(dates[0]) if dates else None
        past = [c[d] for d in dates[1:] if d in c]
        base = statistics.mean(past) if len(past) >= 2 else None
        ratio = round(n24 / max(base, 1), 1) if n24 is not None and base is not None else None
        themes[name] = {"n": n24, "base": round(base, 1) if base is not None else None, "ratio": ratio,
                        "items": [item[i] for i in ids]}
    rising = []
    for name, t in themes.items():
        if t["n"] is not None and t["ratio"] is not None and t["n"] >= 6 and t["ratio"] >= 1.8:
            rt = rank.get(name) or {}
            rising.append([name, t["n"], t["ratio"], rt.get("rank"), rt.get("r1")])
    rising.sort(key=lambda x: -x[2])
    # 個股新聞：標題提到的股票，加上持股自己的搜尋結果
    stocks = {}
    for i, it in item.items():
        for c in it[4]:
            stocks.setdefault(c, []).append(i)
    stocks = {c: [item[i][:4] for i in sorted(ids, key=lambda i: -item[i][3])[:6]] for c, ids in stocks.items() if ids}
    market = [item[i][:4] + [item[i][4]] for i in tags.get("mkt", [])[:15]]
    # 重大訊息：近 10 天
    since = (dt.date.fromisoformat(_today()) - dt.timedelta(days=10)).isoformat()
    mops, recent = {}, []
    mrows = con.execute("SELECT date, time, code, name, subj FROM mops WHERE date >= ? ORDER BY date DESC, time DESC",
                        (since,)).fetchall()
    for r in mrows:
        lst = mops.setdefault(r[2], [])
        if len(lst) < 6:
            lst.append([r[0], r[1], r[4]])
    mdates = sorted({r[0] for r in mrows}, reverse=True)[:3]
    for r in mrows:
        if r[0] in mdates:
            recent.append([r[0], r[1], r[2], r[3], r[4]])
    # 月營收：每檔最新一個月
    ym = con.execute("SELECT max(ym) FROM revenue").fetchone()[0]
    rev = {}
    if ym:
        for r in con.execute("SELECT r.code, r.ym, r.rev, r.mom, r.yoy, r.cum_yoy FROM revenue r JOIN "
                             "(SELECT code, max(ym) m FROM revenue GROUP BY code) x ON r.code=x.code AND r.ym=x.m"):
            hist = [x[0] for x in con.execute("SELECT rev FROM revenue WHERE code=? AND ym < ?", (r[0], r[1]))]
            high = len(hist) >= 6 and r[2] > max(hist)
            rev[r[0]] = [r[1], round(r[2], 2), _r(r[3]), _r(r[4]), _r(r[5]), 1 if high else 0]
    return {"at": time.strftime("%m-%d %H:%M", time.gmtime(now + 8 * 3600)), "market": market,
            "themes": themes, "rising": rising, "stocks": stocks, "heat_days": len(dates),
            "mops": mops, "mops_recent": recent[:300], "revenue": rev, "revenue_ym": ym,
            "exdiv": exdiv_list(con), "today": _today()}


def _r(v):
    return None if v is None else round(v, 1)


def revenue_screen(M, rev, rs):
    """盤後排行裡的「營收」分頁。"""
    if not rev or not M:
        return None
    liq = {c for c, s in M["S"].items() if (s["val"][-1] or 0) >= 1e8}

    def row(c, txt):
        return {"code": c, "m": txt}
    have = [(c, v) for c, v in rev.items() if c in M["S"]]
    yoy = sorted([x for x in have if x[0] in liq and x[1][3] is not None], key=lambda x: -x[1][3])[:20]
    cum = sorted([x for x in have if x[0] in liq and x[1][4] is not None], key=lambda x: -x[1][4])[:20]
    strong = sorted([x for x in have if x[1][3] is not None and x[1][3] >= 20 and (rs.get(x[0]) or 0) >= 80],
                    key=lambda x: -(rs.get(x[0]) or 0))[:20]
    high = [x for x in have if x[1][5]][:30]
    fmt = lambda v: (f"月營收 {v[1]:,.1f} 億" + (f"・年增 {v[3]:+.1f}%" if v[3] is not None else "")  # noqa: E731
                     + (f"・月增 {v[2]:+.1f}%" if v[2] is not None else ""))
    ym = max(v[0] for _, v in have) if have else ""
    lists = [{"title": "營收年增最多（成交值 1 億以上）", "rows": [row(c, fmt(v)) for c, v in yoy]},
             {"title": "累計營收年增最多（成交值 1 億以上）", "rows": [row(c, f"今年累計年增 {v[4]:+.1f}%・月營收 {v[1]:,.1f} 億") for c, v in cum]},
             {"title": "營收年增 20% 以上、RS 80 以上", "rows": [row(c, fmt(v) + f"・RS {rs.get(c)}") for c, v in strong]}]
    if high:
        lists.append({"title": "營收創新高（有 6 個月以上紀錄）", "rows": [row(c, fmt(v)) for c, v in high]})
    return {"key": "revenue", "title": "月營收", "lists": lists,
            "note": f"{ym} 月營收（證交所、櫃買中心公開資料，每月 10 日前公布）。基本面配合股價強勢的股票比較值得追。"}
