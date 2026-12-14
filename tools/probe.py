"""Print the shape of candidate public data endpoints (fields + first rows)
so parsers can be written against real responses. Public market data only;
prints nothing about holdings."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import net  # noqa: E402

D = os.environ.get("PROBE_DATE", "20261210")
Y, M, DD = D[:4], D[4:6], D[6:]
ROC = f"{int(Y) - 1911}/{M}/{DD}"
SL = f"{Y}/{M}/{DD}"
URLS = [
    ("twse_mi_index_all", f"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={D}&type=ALLBUT0999&response=json"),
    ("tpex_quotes_new", f"https://www.tpex.org.tw/www/zh-tw/afterTrading/otc?date={SL}&type=EW&response=json"),
    ("tpex_quotes_old", f"https://www.tpex.org.tw/web/stock/aftertrading/otc_quotes_no1430/stk_wn1430_result.php?l=zh-tw&d={ROC}&se=EW&o=json"),
    ("twse_margin", f"https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN?date={D}&selectType=STOCK&response=json"),
    ("tpex_margin_new", f"https://www.tpex.org.tw/www/zh-tw/margin/balance?date={SL}&response=json"),
    ("tpex_margin_old", f"https://www.tpex.org.tw/web/stock/margin_trading/margin_balance/margin_bal_result.php?l=zh-tw&o=json&d={ROC}"),
    ("twse_sbl", f"https://www.twse.com.tw/rwd/zh/marginTrading/TWT93U?date={D}&response=json"),
    ("twse_qfiis", f"https://www.twse.com.tw/rwd/zh/fund/MI_QFIIS?date={D}&selectType=ALLBUT0999&response=json"),
    ("stooq_simo", "https://stooq.com/q/d/l/?s=simo.us&i=d"),
    ("tpex_inst_new", f"https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade?type=Daily&sect=EW&date={SL}&response=json"),
]


def short(x, n=160):
    s = json.dumps(x, ensure_ascii=False) if not isinstance(x, str) else x
    return s[:n]


def show(name, url):
    print(f"\n===== {name}")
    try:
        raw = net.get(url, timeout=40, retries=1)
    except net.FetchError as e:
        print("FETCH ERROR", str(e)[:300])
        return
    print("bytes", len(raw))
    try:
        js = json.loads(raw.decode("utf-8-sig"))
    except Exception:  # noqa: BLE001
        print("TEXT", raw[:400].decode("utf-8", "replace"))
        return
    if isinstance(js, list):
        print("LIST len", len(js), "first", short(js[:2], 500))
        return
    print("keys", list(js.keys())[:20])
    for k in ("stat", "date", "totalCount", "reportDate", "iTotalRecords", "title"):
        if k in js:
            print(k, "=", short(js[k]))
    tabs = []
    if "fields" in js and "data" in js:
        tabs.append({"title": js.get("title"), "fields": js["fields"], "data": js["data"]})
    for t in js.get("tables") or []:
        if isinstance(t, dict):
            tabs.append(t)
    if js.get("aaData"):
        tabs.append({"title": "aaData", "fields": js.get("fields") or [], "data": js["aaData"]})
    for i, t in enumerate(tabs):
        data = t.get("data") or []
        print(f"-- table {i} title={short(t.get('title'), 80)} rows={len(data)}")
        print("   fields", short(t.get("fields"), 900))
        for r in data[:2]:
            print("   row", short(r, 600))
        if t.get("groups"):
            print("   groups", short(t.get("groups"), 400))


NEWS_URLS = [
    ("gnews_cowos", "https://news.google.com/rss/search?q=CoWoS%20when:3d&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"),
    ("gnews_ai_server", "https://news.google.com/rss/search?q=AI%E4%BC%BA%E6%9C%8D%E5%99%A8%20%E5%8F%B0%E8%82%A1%20when:2d&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"),
    ("twse_material_info", "https://openapi.twse.com.tw/v1/opendata/t187ap04_L"),
    ("tpex_material_info", "https://www.tpex.org.tw/openapi/v1/mopsfe_t187ap04_O"),
    ("yahoo_tw_market", "https://tw.stock.yahoo.com/rss?category=tw-market"),
    ("yahoo_tw_tech", "https://tw.stock.yahoo.com/rss?category=tech"),
]


def show_rss(name, url):
    import re
    print(f"\n===== {name}")
    try:
        raw = net.get(url, timeout=40, retries=1)
    except net.FetchError as e:
        print("FETCH ERROR", str(e)[:300])
        return
    txt = raw.decode("utf-8", "replace")
    print("bytes", len(raw), "head", txt[:300].replace("\n", " "))
    items = re.findall(r"<item>(.*?)</item>", txt, re.S)
    print("items", len(items))
    for it in items[:4]:
        print("   ITEM", it[:500].replace("\n", " "))


def show_swagger(name, url, keys=("重大訊息", "營業收入", "營收")):
    print(f"\n===== {name}")
    try:
        js = json.loads(net.get(url, timeout=40, retries=1).decode("utf-8-sig"))
    except Exception as e:  # noqa: BLE001
        print("ERROR", str(e)[:300])
        return
    for path, ops in (js.get("paths") or {}).items():
        for op in ops.values():
            txt = json.dumps(op, ensure_ascii=False)
            if any(k in txt for k in keys):
                print("PATH", path, short(op.get("summary") or op.get("description"), 120))


if os.environ.get("PROBE_SET") == "eps":
    import re
    for typek, yr, ssn in (("sii", 115, 3), ("sii", 115, 2), ("otc", 115, 3), ("sii", 114, 4)):
        q = f"encodeURIComponent=1&step=1&firstin=1&off=1&isQuery=Y&TYPEK={typek}&year={yr}&season={ssn:02d}"
        try:
            txt = net.get(f"https://mopsov.twse.com.tw/mops/web/ajax_t163sb04?{q}", timeout=60, retries=1).decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            print("ERR", typek, yr, ssn, str(e)[:200])
            continue
        tabs = re.findall(r"<table[^>]*class='hasBorder'[^>]*>(.*?)</table>", txt, re.S)
        print(f"\n===== {typek} {yr}Q{ssn} tables {len(tabs)} bytes {len(txt)}")
        for t in tabs[:7]:
            rows = re.findall(r"<tr[^>]*>(.*?)</tr>", t, re.S)
            cells = [[re.sub(r"<[^>]+>|&nbsp;", "", c).strip() for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", r, re.S)] for r in rows]
            head = cells[0] if cells else []
            print("  rows", len(rows), "head", head[:3], "...", head[-4:])
            ix = [i for i, h in enumerate(head) if "每股盈餘" in h]
            for r in cells[1:]:
                if r and r[0] in ("1101", "2330", "2317", "1240", "6488"):
                    print("   ", r[0], [r[i] for i in ix if i < len(r)])
        print("  snippet", txt[txt.find("<table"):txt.find("<table") + 300].replace("\n", " ") if "<table" in txt else "")
    sys.exit(0)

if os.environ.get("PROBE_SET") == "pe":
    show("twse_bwibbu_open", "https://openapi.twse.com.tw/v1/exchangeReport/BWIBBU_ALL")
    show("twse_bwibbu_rwd", f"https://www.twse.com.tw/rwd/zh/afterTrading/BWIBBU_d?date={D}&selectType=ALL&response=json")
    show("tpex_pe_open", "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_peratio_analysis")
    show("tpex_pe_new", f"https://www.tpex.org.tw/www/zh-tw/afterTrading/peQryDate?date={SL}&response=json")
    for suf in ("ci", "basi", "bd", "fh", "ins", "mim"):
        show(f"twse_is_{suf}", f"https://openapi.twse.com.tw/v1/opendata/t187ap06_L_{suf}")
    for suf in ("ci", "basi"):
        show(f"tpex_is_{suf}", f"https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap06_O_{suf}")
    show("twse_eps_ind", "https://openapi.twse.com.tw/v1/opendata/t187ap14_L")
    show_swagger("twse_swagger", "https://openapi.twse.com.tw/v1/swagger.json", ("每股盈餘", "本益比", "損益"))
    show_swagger("tpex_swagger", "https://www.tpex.org.tw/openapi/swagger.json", ("每股盈餘", "本益比", "損益"))
    q = "encodeURIComponent=1&step=1&firstin=1&off=1&isQuery=Y&TYPEK=sii&year=115&season=02"
    for host in ("mops.twse.com.tw", "mopsov.twse.com.tw"):
        try:
            raw = net.get(f"https://{host}/mops/web/ajax_t163sb04?{q}", timeout=40, retries=1)
            txt = raw.decode("utf-8", "replace")
            print(f"\n===== mops {host} bytes", len(raw), "has_eps", "每股盈餘" in txt, "tables", txt.count("<table"))
            print(txt[:300].replace("\n", " "))
        except Exception as e:  # noqa: BLE001
            print(f"\n===== mops {host} ERROR", str(e)[:200])
    sys.exit(0)

if os.environ.get("PROBE_SET") == "div":
    show("twse_twt48u_open", "https://openapi.twse.com.tw/v1/exchangeReport/TWT48U_ALL")
    show("twse_twt48u_rwd", "https://www.twse.com.tw/rwd/zh/exRight/TWT48U?response=json")
    show_swagger("tpex_swagger", "https://www.tpex.org.tw/openapi/swagger.json", ("除權", "除息", "股利"))
    show("tpex_exright", "https://www.tpex.org.tw/openapi/v1/tpex_exright_prepost")
    sys.exit(0)

if os.environ.get("PROBE_SET") == "us":
    show("cboe_hist", "https://cdn.cboe.com/api/global/delayed_quotes/charts/historical/SPY.json")
    show("cboe_quote", "https://cdn.cboe.com/api/global/delayed_quotes/quotes/AAPL.json")
    show("yahoo_chart", "https://query1.finance.yahoo.com/v8/finance/chart/AAPL?range=1mo&interval=1d")
    show("nasdaq_hist", "https://api.nasdaq.com/api/quote/AAPL/historical?assetclass=stocks&limit=5")
    show("twse_today", f"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={D}&type=ALLBUT0999&response=json")
    show("tpex_today", f"https://www.tpex.org.tw/www/zh-tw/afterTrading/otc?date={SL}&type=EW&response=json")
    sys.exit(0)

if os.environ.get("PROBE_SET") == "news2":
    show_swagger("tpex_swagger", "https://www.tpex.org.tw/openapi/swagger.json")
    show_swagger("twse_swagger", "https://openapi.twse.com.tw/v1/swagger.json")
    show("twse_revenue", "https://openapi.twse.com.tw/v1/opendata/t187ap05_L")
    show("tpex_material", "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O")
    show("tpex_revenue", "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O")
    sys.exit(0)

if os.environ.get("PROBE_SET") == "news":
    for n, u in NEWS_URLS:
        (show if "openapi" in u else show_rss)(n, u)
    sys.exit(0)

for n, u in URLS:
    show(n, u)
