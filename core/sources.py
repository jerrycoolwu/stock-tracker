"""Public data sources. Every fetcher returns plain Python data and raises
net.FetchError on network trouble. Parsers are separated from fetchers so
they can be unit-tested with saved samples (tests/fixtures).

Sources (all free, no sign-in):
  TDCC  集保戶股權分散表 (weekly, latest week only)
  TWSE  三大法人買賣超 T86 (daily, after ~15:00)
  TPEx  上櫃三大法人買賣明細 (daily, after ~15:00)
  TWSE / TPEx 每日收盤行情 + 公司產業別 (daily, after close)
  TWSE  類股指數 MI_INDEX (daily, after close)
  TWSE  MIS 即時報價 getStockInfo (intraday, a few seconds delay)
  Stooq 美股日線 (SIMO, daily)
"""
import csv
import datetime as dt
import io
import time

from . import net

TWSE_INDUSTRY = {
    "01": "水泥", "02": "食品", "03": "塑膠", "04": "紡織纖維", "05": "電機機械",
    "06": "電器電纜", "08": "玻璃陶瓷", "09": "造紙", "10": "鋼鐵", "11": "橡膠",
    "12": "汽車", "14": "建材營造", "15": "航運", "16": "觀光餐旅", "17": "金融保險",
    "18": "貿易百貨", "19": "綜合", "20": "其他", "21": "化學", "22": "生技醫療",
    "23": "油電燃氣", "24": "半導體", "25": "電腦及週邊", "26": "光電",
    "27": "通信網路", "28": "電子零組件", "29": "電子通路", "30": "資訊服務",
    "31": "其他電子", "32": "文化創意", "33": "農業科技", "34": "電子商務",
    "35": "綠能環保", "36": "數位雲端", "37": "運動休閒", "38": "居家生活",
}


# ---------------------------------------------------------------- helpers
def num(s):
    """'1,234' -> 1234.0 ; '--', '', 'X' -> None ; '+1.5' -> 1.5"""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    s = str(s).strip().replace(",", "").replace("X", "").replace("+", "")
    s = s.replace("<p style= color:red>", "").replace("</p>", "")
    if s in ("", "-", "--", "---", "N/A", "除權息", "除權", "除息"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def roc(d):
    return f"{d.year - 1911}/{d.month:02d}/{d.day:02d}"


def pick_key(row, *cands):
    """First key of dict row matching any candidate (exact, then substring)."""
    for c in cands:
        if c in row:
            return c
    for c in cands:
        for k in row:
            if c.lower() in k.lower():
                return k
    return None


def find_col(fields, include, exclude=()):
    hits = [i for i, f in enumerate(fields)
            if all(x in f for x in include) and not any(x in f for x in exclude)]
    return hits[0] if len(hits) == 1 else None


def iter_tables(js):
    """Yield (fields, rows) from the table shapes TWSE/TPEx use."""
    if isinstance(js, dict):
        if "fields" in js and "data" in js:
            yield js["fields"], js["data"]
        for t in js.get("tables") or []:
            if isinstance(t, dict) and t.get("data"):
                yield t.get("fields") or [], t["data"]
        if js.get("aaData"):
            yield [], js["aaData"]


# ------------------------------------------------- TDCC 集保股權分散
TDCC_CSV = "https://opendata.tdcc.com.tw/getOD.ashx?id=1-5"
TDCC_API = "https://openapi.tdcc.com.tw/v1/opendata/1-5"


def parse_tdcc_csv(text, codes=None):
    rows = []
    rdr = csv.reader(io.StringIO(text))
    header = next(rdr, None)
    for r in rdr:
        if len(r) < 6:
            continue
        code = r[1].strip()
        if codes and code not in codes:
            continue
        tier = num(r[2])
        if tier is None:
            continue
        rows.append({"date": r[0].strip(), "code": code, "tier": int(tier),
                     "holders": num(r[3]) or 0, "shares": num(r[4]) or 0,
                     "pct": num(r[5]) or 0})
    return rows


def parse_tdcc_json(js, codes=None):
    rows = []
    for d in js:
        k_code = pick_key(d, "證券代號")
        code = str(d.get(k_code, "")).strip()
        if codes and code not in codes:
            continue
        tier = num(d.get(pick_key(d, "持股分級")))
        if tier is None:
            continue
        rows.append({"date": str(d.get(pick_key(d, "資料日期"), "")).strip(),
                     "code": code, "tier": int(tier),
                     "holders": num(d.get(pick_key(d, "人數"))) or 0,
                     "shares": num(d.get(pick_key(d, "股數"))) or 0,
                     "pct": num(d.get(pick_key(d, "占集保庫存數比例", "比例"))) or 0})
    return rows


def fetch_tdcc(codes=None):
    try:
        return parse_tdcc_csv(net.get_text(TDCC_CSV, timeout=90), codes)
    except net.FetchError:
        return parse_tdcc_json(net.get_json(TDCC_API, timeout=90), codes)


# ------------------------------------------------- 三大法人
TWSE_T86 = "https://www.twse.com.tw/rwd/zh/fund/T86"
TPEX_3I_NEW = "https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade"
TPEX_3I_OLD = "https://www.tpex.org.tw/web/stock/3insti/daily_trade/3itrade_hedge_result.php"

# Column positions of TPEx rows without usable headers (order from the
# data.gov.tw dataset 11856 description, without the leading date column).
_TPEX_POS = {"code": 0, "name": 1, "foreign": 4, "trust": 13, "dealer": 22, "total": 23}


def _inst_from_table(fields, rows, positional=None):
    cols = None
    if fields:
        f = [str(x) for x in fields]
        cols = {
            "code": find_col(f, ["代號"]),
            "name": find_col(f, ["名稱"]),
            "foreign": find_col(f, ["外", "不含", "買賣超"]),
            "trust": find_col(f, ["投信", "買賣超"]),
            "dealer": find_col(f, ["自營商", "買賣超"], ["外資", "自行", "避險"]),
            "total": find_col(f, ["三大法人", "買賣超"]) if find_col(f, ["三大法人", "買賣超"]) is not None
            else find_col(f, ["合計"]),
        }
        if any(v is None for v in cols.values()):
            cols = None
    if cols is None and positional:
        cols = positional
    if cols is None:
        return {}
    out = {}
    for r in rows:
        if len(r) <= max(cols.values()):
            continue
        code = str(r[cols["code"]]).strip()
        if not code:
            continue
        out[code] = {"name": str(r[cols["name"]]).strip(),
                     "foreign": num(r[cols["foreign"]]) or 0,
                     "trust": num(r[cols["trust"]]) or 0,
                     "dealer": num(r[cols["dealer"]]) or 0,
                     "total": num(r[cols["total"]]) or 0}
    return out


def _looks_date(x):
    x = str(x).strip()
    return ("/" in x or "-" in x) and any(ch.isdigit() for ch in x) or (len(x) == 8 and x.isdigit())


def parse_inst(js, positional=None):
    out = {}
    for fields, rows in iter_tables(js):
        pos = positional
        if positional and rows and len(rows[0]) >= 25 and _looks_date(rows[0][0]):
            pos = {k: v + 1 for k, v in positional.items()}
        out.update(_inst_from_table(fields, rows, pos))
    return out


def fetch_twse_inst(day):
    js = net.get_json(TWSE_T86, {"date": day.strftime("%Y%m%d"),
                                 "selectType": "ALLBUT0999", "response": "json"})
    if str(js.get("stat", "")).upper() != "OK":
        return None  # holiday / not yet published
    return parse_inst(js)


def fetch_tpex_inst(day):
    errors = []
    try:
        js = net.get_json(TPEX_3I_NEW, {"type": "Daily", "sect": "EW",
                                        "date": day.strftime("%Y/%m/%d"), "response": "json"})
        res = parse_inst(js, _TPEX_POS)
        if res:
            return res
        if str(js.get("stat", "")).lower() == "ok" and js.get("totalCount") == 0:
            return None
    except net.FetchError as e:
        errors.append(str(e))
    try:
        js = net.get_json(TPEX_3I_OLD, {"l": "zh-tw", "se": "EW", "t": "D",
                                        "d": roc(day), "o": "json"})
        res = parse_inst(js, _TPEX_POS)
        return res or None
    except net.FetchError as e:
        errors.append(str(e))
    raise net.FetchError(" ; ".join(errors))


# ------------------------------------------------- 收盤行情 / 產業別
TWSE_DAY_ALL = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
TPEX_DAY_ALL = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes"
TWSE_COMPANY = "https://openapi.twse.com.tw/v1/opendata/t187ap03_L"
TPEX_COMPANY = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O"
TWSE_INDEX = "https://openapi.twse.com.tw/v1/exchangeReport/MI_INDEX"


def _quote_rows(js, market):
    out = []
    for d in js or []:
        code = str(d.get(pick_key(d, "Code", "SecuritiesCompanyCode", "代號"), "")).strip()
        if len(code) != 4 or not code.isdigit() or code.startswith("00"):
            continue  # common stocks only (skip ETFs/warrants)
        close = num(d.get(pick_key(d, "ClosingPrice", "Close", "收盤")))
        chg = num(d.get(pick_key(d, "Change", "漲跌")))
        value = num(d.get(pick_key(d, "TradeValue", "TransactionAmount", "成交金額")))
        vol = num(d.get(pick_key(d, "TradeVolume", "TradingShares", "成交股數")))
        if close is None or chg is None:
            continue
        prev = close - chg
        out.append({"code": code, "market": market,
                    "name": str(d.get(pick_key(d, "Name", "CompanyName", "名稱"), "")).strip(),
                    "close": close, "change": chg,
                    "pct": (chg / prev * 100) if prev else 0.0,
                    "value": value or 0.0, "volume": vol or 0.0,
                    "date": str(d.get(pick_key(d, "Date", "日期"), "")).strip()})
    return out


def fetch_day_quotes():
    res, errs = [], []
    for url, mk in ((TWSE_DAY_ALL, "tse"), (TPEX_DAY_ALL, "otc")):
        try:
            res += _quote_rows(net.get_json(url), mk)
        except net.FetchError as e:
            errs.append(str(e))
    return res, errs


def parse_industry(js, default_market):
    out = {}
    for d in js or []:
        kc = pick_key(d, "公司代號", "SecuritiesCompanyCode", "CompanyCode")
        ki = pick_key(d, "產業別", "SecuritiesIndustryCode", "IndustryCode", "Industry")
        if not kc or not ki:
            continue
        code = str(d[kc]).strip()
        ind = str(d[ki]).strip()
        out[code] = TWSE_INDUSTRY.get(ind.zfill(2) if ind.isdigit() else ind, ind)
    return out


def fetch_industry_map():
    res, errs = {}, []
    for url, mk in ((TWSE_COMPANY, "tse"), (TPEX_COMPANY, "otc")):
        try:
            res.update(parse_industry(net.get_json(url), mk))
        except net.FetchError as e:
            errs.append(str(e))
    return res, errs


def parse_sector_index(js):
    out = []
    for d in js or []:
        name = str(d.get(pick_key(d, "指數"), ""))
        if "類指數" not in name and "類報酬" not in name:
            continue
        if "報酬" in name:
            continue
        pct = num(d.get(pick_key(d, "漲跌百分比")))
        sign = str(d.get("漲跌", "")).strip()
        if pct is not None and sign == "-" and pct > 0:
            pct = -pct
        out.append({"name": name.replace("類指數", ""), "pct": pct,
                    "close": num(d.get(pick_key(d, "收盤指數")))})
    return sorted(out, key=lambda x: -(x["pct"] or -999))


def fetch_sector_index():
    return parse_sector_index(net.get_json(TWSE_INDEX))


# ------------------------------------------------- 即時報價 (MIS)
MIS_URL = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp"


def parse_mis(js):
    out = {}
    for m in (js or {}).get("msgArray", []):
        y = num(m.get("y"))
        p = num(m.get("z"))
        if p is None:  # no trade in this snapshot: use best bid, else ref
            bids = [num(x) for x in str(m.get("b", "")).split("_") if num(x)]
            p = bids[0] if bids else y
        vol = num(m.get("v")) or 0  # 張
        if y is None or p is None:
            continue
        out[m.get("c")] = {"code": m.get("c"), "name": m.get("n", ""),
                           "market": m.get("ex", ""), "price": p, "ref": y,
                           "pct": (p - y) / y * 100 if y else 0.0,
                           "volume": vol, "value": p * vol * 1000,
                           "high": num(m.get("h")), "low": num(m.get("l")),
                           "limit_up": num(m.get("u")), "time": m.get("t", "")}
    return out


def fetch_mis(codes, market_of, batch=20):
    """codes: list of 4-digit codes. market_of: dict code -> 'tse'/'otc'.
    Unknown markets are asked both ways (the empty one is ignored)."""
    keys = []
    for c in codes:
        mk = market_of.get(c)
        keys += [f"{mk}_{c}.tw"] if mk else [f"tse_{c}.tw", f"otc_{c}.tw"]
    out = {}
    for i in range(0, len(keys), batch):
        part = "|".join(keys[i:i + batch])
        js = net.get_json(MIS_URL, {"ex_ch": part, "json": "1", "delay": "0",
                                    "_": str(int(time.time() * 1000))},
                          referer="https://mis.twse.com.tw/stock/index.jsp")
        out.update(parse_mis(js))
    return out


# ------------------------------------------------- 美股 (Stooq)
STOOQ = "https://stooq.com/q/d/l/"


def parse_stooq(text):
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        c = num(r.get("Close"))
        if c is None:
            continue
        rows.append({"date": r.get("Date"), "close": c, "volume": num(r.get("Volume")) or 0})
    return rows


def fetch_us_daily(symbol):
    rows = parse_stooq(net.get_text(STOOQ, {"s": symbol.lower() + ".us", "i": "d"}))
    if not rows:
        raise net.FetchError(f"Stooq 沒有 {symbol} 的資料")
    return rows[-120:]


def trading_days_back(n, today=None):
    """Weekdays going back from today (holidays are skipped later when the
    exchange returns no data)."""
    d = today or dt.date.today()
    out = []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= dt.timedelta(days=1)
    return out
