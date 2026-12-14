"""本益比與每季 EPS（公開資料）。

- 近四季本益比：證交所「個股日本益比、殖利率及股價淨值比」與櫃買中心「個股本益比」，
  交易所用最近四季 EPS 計算，虧損的公司本益比是空的。
- 每季 EPS：公開資訊觀測站「綜合損益表彙總報表」（上市 sii、上櫃 otc）。
  這張表的基本每股盈餘是「年初累計到該季」，所以單季 EPS = 本季累計 − 上季累計（第一季就是累計）。
  預估本益比 = 收盤價 ÷（最新一季單季 EPS × 4）。
"""
import datetime as dt
import html
import re

from . import net

SCHEMA = """
CREATE TABLE IF NOT EXISTS pe (date TEXT, code TEXT, pe REAL, dy REAL, pb REAL, fq TEXT, PRIMARY KEY(code));
CREATE TABLE IF NOT EXISTS eps (year INTEGER, season INTEGER, code TEXT, eps REAL, fetched TEXT,
                                PRIMARY KEY(year, season, code));
"""
TWSE_PE = "https://www.twse.com.tw/rwd/zh/afterTrading/BWIBBU_d?date={d}&selectType=ALL&response=json"
TPEX_PE = "https://www.tpex.org.tw/www/zh-tw/afterTrading/peQryDate?date={sl}&response=json"
MOPS_IS = ("https://mopsov.twse.com.tw/mops/web/ajax_t163sb04?encodeURIComponent=1&step=1&firstin=1&off=1"
           "&isQuery=Y&TYPEK={typek}&year={year}&season={season:02d}")


def ensure(con):
    con.executescript(SCHEMA)


def _f(x):
    try:
        v = float(str(x).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return v


def _fq(x):
    """'115/3' 或 '115Q3' -> '115Q3'"""
    m = re.match(r"\s*(\d{2,3})\D*(\d)", str(x or ""))
    return f"{m.group(1)}Q{m.group(2)}" if m else ""


def parse_twse_pe(js):
    out = {}
    if not js or js.get("stat") != "OK":
        return out
    f = js.get("fields") or []
    ix = {k: f.index(k) for k in ("證券代號", "本益比", "殖利率(%)", "股價淨值比") if k in f}
    iq = f.index("財報年/季") if "財報年/季" in f else None
    if len(ix) < 4:
        return out
    for r in js.get("data") or []:
        c = str(r[ix["證券代號"]]).strip()
        pe = _f(r[ix["本益比"]])
        out[c] = {"pe": pe if pe and pe > 0 else None, "dy": _f(r[ix["殖利率(%)"]]),
                  "pb": _f(r[ix["股價淨值比"]]), "fq": _fq(r[iq]) if iq is not None else ""}
    return out


def parse_tpex_pe(js):
    out = {}
    tabs = (js or {}).get("tables") or []
    for t in tabs:
        f = t.get("fields") or []
        if "股票代號" not in f or "本益比" not in f:
            continue
        ic, ip = f.index("股票代號"), f.index("本益比")
        iy = f.index("殖利率(%)") if "殖利率(%)" in f else None
        ib = f.index("股價淨值比") if "股價淨值比" in f else None
        iq = f.index("財報年/季") if "財報年/季" in f else None
        for r in t.get("data") or []:
            c = str(r[ic]).strip()
            pe = _f(r[ip])
            out[c] = {"pe": pe if pe and pe > 0 else None, "dy": _f(r[iy]) if iy is not None else None,
                      "pb": _f(r[ib]) if ib is not None else None, "fq": _fq(r[iq]) if iq is not None else ""}
    return out


def parse_mops_eps(txt):
    """綜合損益表彙總報表 HTML -> {code: 累計基本每股盈餘}。各業別的表欄位不同，只認公司代號和基本每股盈餘兩欄。"""
    out = {}
    for t in re.findall(r"<table[^>]*class='hasBorder'[^>]*>(.*?)</table>", txt, re.S):
        rows = re.findall(r"<tr[^>]*>(.*?)</tr>", t, re.S)
        if not rows:
            continue
        cells = [[html.unescape(re.sub(r"<[^>]+>", "", c)).replace("\xa0", " ").strip()
                  for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", r, re.S)] for r in rows]
        head = cells[0]
        if not head or head[0] != "公司代號":
            continue
        ie = next((i for i, h in enumerate(head) if h.startswith("基本每股盈餘")), None)
        if ie is None:
            continue
        for r in cells[1:]:
            if len(r) > ie and re.fullmatch(r"\d{4}[0-9A-Z]{0,2}", r[0] or ""):
                v = _f(r[ie])
                if v is not None:
                    out[r[0]] = v
    return out


def seasons_for(day):
    """依申報期限推算最新一季已公布的財報（民國年, 季）與它的前一季。
    第一季 5/15、第二季 8/14、第三季 11/14、年報隔年 3/31。"""
    y = day.year - 1911
    md = (day.month, day.day)
    if md > (11, 14):
        last = (y, 3)
    elif md > (8, 14):
        last = (y, 2)
    elif md > (5, 15):
        last = (y, 1)
    elif md > (3, 31):
        last = (y - 1, 4)
    else:
        last = (y - 1, 3)
    prev = (last[0], last[1] - 1) if last[1] > 1 else None
    return last, prev


def single_quarter(cur, prev, season):
    """累計 EPS -> 單季 EPS。"""
    out = {}
    for c, v in cur.items():
        if season == 1:
            out[c] = v
        elif c in prev:
            out[c] = round(v - prev[c], 2)
    return out


def step_pe(con, cfg, log):
    ensure(con)
    last = con.execute("SELECT max(date) FROM quotes").fetchone()[0]
    if not last:
        raise net.FetchError("還沒有行情")
    d = dt.date.fromisoformat(last)
    got = {}
    for name, url, parse in (("上市", TWSE_PE.format(d=d.strftime("%Y%m%d")), parse_twse_pe),
                             ("上櫃", TPEX_PE.format(sl=d.strftime("%Y/%m/%d")), parse_tpex_pe)):
        try:
            rows = parse(net.get_json(url, retries=1))
        except net.FetchError as e:
            log(f"本益比 {name} 失敗：{e}")
            continue
        log(f"本益比 {name}：{len(rows)} 檔")
        got.update(rows)
    if not got:
        raise net.FetchError("本益比兩個市場都沒有資料（可能還沒公布）")
    con.execute("DELETE FROM pe")
    con.executemany("INSERT INTO pe VALUES (?,?,?,?,?,?)",
                    [(last, c, r["pe"], r["dy"], r["pb"], r["fq"]) for c, r in got.items()])
    con.commit()


def _fetch_season(con, year, season, log):
    allv = {}
    for typek in ("sii", "otc"):
        try:
            txt = net.get(MOPS_IS.format(typek=typek, year=year, season=season), timeout=60, retries=1)
        except net.FetchError as e:
            log(f"每季 EPS {year}Q{season} {typek} 失敗：{e}")
            continue
        allv.update(parse_mops_eps(txt.decode("utf-8", "replace")))
    today = dt.date.today().isoformat()
    con.executemany("INSERT OR REPLACE INTO eps VALUES (?,?,?,?,?)",
                    [(year, season, c, v, today) for c, v in allv.items()])
    con.commit()
    log(f"每季 EPS {year}Q{season}：{len(allv)} 家")
    return len(allv)


def step_eps(con, cfg, log):
    ensure(con)
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date()
    last, prev = seasons_for(today)
    # 最新一季每天補抓一次（晚交的公司會陸續出現）；前一季沒有才抓
    row = con.execute("SELECT count(*), max(fetched) FROM eps WHERE year=? AND season=?", last).fetchone()
    if not row[0] or row[1] != today.isoformat():
        _fetch_season(con, *last, log)
    if prev and con.execute("SELECT count(*) FROM eps WHERE year=? AND season=?", prev).fetchone()[0] < 500:
        _fetch_season(con, *prev, log)
    keep = [last] + ([prev] if prev else [])
    con.execute("DELETE FROM eps WHERE (year, season) NOT IN (%s)" % ",".join("(?,?)" for _ in keep),
                [x for k in keep for x in k])
    con.commit()


def load(con):
    """-> {"pe": {code: [pe, dy, pb, fq]}, "pe_date": d, "q": {code: 單季 EPS}, "q_label": "115Q3"}"""
    ensure(con)
    pe = {r[0]: [r[1], r[2], r[3], r[4]] for r in con.execute("SELECT code, pe, dy, pb, fq FROM pe")}
    pe_date = con.execute("SELECT max(date) FROM pe").fetchone()[0]
    ss = [tuple(r) for r in con.execute("SELECT DISTINCT year, season FROM eps ORDER BY year DESC, season DESC")]
    q, label = {}, None
    if ss:
        y, s = ss[0]
        cur = {r[0]: r[1] for r in con.execute("SELECT code, eps FROM eps WHERE year=? AND season=?", (y, s))}
        prv = {}
        if s > 1:
            prv = {r[0]: r[1] for r in con.execute("SELECT code, eps FROM eps WHERE year=? AND season=?", (y, s - 1))}
        q = single_quarter(cur, prv, s)
        label = f"{y}Q{s}" if q else None
    return {"pe": pe, "pe_date": pe_date, "q": q, "q_label": label}
