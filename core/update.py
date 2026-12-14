"""After-close update for the whole market: daily quotes (OHLC), 三大法人,
融資融券, 借券賣出, 外資持股 (all backfilled by date), TDCC weekly, industry
map, sector index, US daily. Each step is independent: one failed
source does not stop the others."""
import datetime as dt
import os
import traceback

from . import db, fund, net, news, sources

TPE = dt.timezone(dt.timedelta(hours=8))


def now_tpe():
    return dt.datetime.now(TPE)


def norm_date(s):
    """'1151210' / '115/12/10' / '20261210' / '2026-12-10' -> '2026-12-10'"""
    s = str(s).strip().replace("/", "").replace("-", "")
    if len(s) == 7 and s.isdigit():
        return f"{int(s[:3]) + 1911}-{s[3:5]}-{s[5:]}"
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    return s


def tw_codes(cfg):
    codes = {h["code"] for h in cfg["holdings"] if h.get("market", "TW") != "US"}
    for g in cfg["concept_groups"].values():
        codes.update(g)
    return codes


def us_codes(cfg):
    return [h["code"] for h in cfg["holdings"] if h.get("market") == "US"]


def step_tdcc(con, cfg, log):
    rows = sources.fetch_tdcc(None)
    for r in rows:
        r["date"] = norm_date(r["date"])
    focus = tw_codes(cfg)
    db.save_tdcc(con, [r for r in rows if r["code"] in focus])
    db.save_tdcc_sum(con, sources.summarize_tdcc(rows, cfg["big_holder"]))
    d = max((r["date"] for r in rows), default=None)
    log(f"集保股權分散：{len(rows)} 筆，資料週 {d}")
    if not rows:
        raise net.FetchError("集保沒有資料")
    return d


_T0 = [None]


def _time_left(budget_min):
    import time
    if _T0[0] is None:
        _T0[0] = time.time()
    return time.time() - _T0[0] < budget_min * 60


def backfill(con, kind, want, fetchers, save, log, ready=(15, 30), max_fetch=300, budget_min=40):
    """Fetch one kind of daily data for the last `want` trading days, newest
    first, skipping days already stored. fetchers: [(market, fn(day))],
    fn returns data or None (holiday / not published yet)."""
    now = now_tpe()
    ok_days, fetched = 0, 0
    fails = {m: 0 for m, _ in fetchers}
    for day in sources.trading_days_back(want + want // 4 + 10, now.date()):
        if ok_days >= want or fetched >= max_fetch or not _time_left(budget_min):
            break
        if day == now.date() and now.hour * 60 + now.minute < ready[0] * 60 + ready[1]:
            continue
        key = day.isoformat()
        got_any = False
        for market, fn in fetchers:
            st = db.day_status(con, kind, key, market)
            if st == "ok":
                got_any = True
                continue
            if st == "empty" and day < now.date() - dt.timedelta(days=3):
                continue
            if fails[market] >= 3:
                continue  # source looks down; try again next run
            try:
                data = fn(day)
                fetched += 1
                fails[market] = 0
            except net.FetchError as e:
                fails[market] += 1
                log(f"{kind} {market} {key} 失敗：{e}")
                continue
            if data:
                save(con, key, data)
                db.mark_day(con, kind, key, market, "ok")
                got_any = True
            else:
                db.mark_day(con, kind, key, market, "empty")
        if got_any:
            ok_days += 1
    log(f"{kind}：已有 {ok_days} 個交易日（本次抓 {fetched} 次）")
    if ok_days == 0:
        raise net.FetchError(f"{kind} 一天都沒有抓到")
    return ok_days


def _migrate_inst_days(con):
    con.execute("INSERT OR IGNORE INTO days SELECT 'inst', date, market, status FROM inst_days")
    con.commit()


def refetch_for_etfs(con, kind, table, days, log):
    """Days stored before ETFs were tracked have no ETF rows. Clear the recent
    day marks once so those days are fetched again with ETFs included."""
    flag = f"etf_refetch_{kind}"
    if db.get_meta(con, flag):
        return
    has = con.execute(f"SELECT 1 FROM {table} WHERE code LIKE '00%' LIMIT 1").fetchone()
    if not has:
        since = (now_tpe().date() - dt.timedelta(days=days)).isoformat()
        n = con.execute("DELETE FROM days WHERE kind=? AND date>=?", (kind, since)).rowcount
        log(f"{kind}：重抓最近 {days} 天（{n} 筆）以補上 ETF")
    db.set_meta(con, flag, "1")
    con.commit()


def step_quotes(con, cfg, log):
    want = cfg.get("history", {}).get("quote_days", 120)
    refetch_for_etfs(con, "quotes", "quotes", 90, log)
    # TWSE and TPEx publish the day's closing table soon after 14:00.
    backfill(con, "quotes", want,
             [("tse", sources.fetch_twse_day), ("otc", sources.fetch_tpex_day)],
             db.save_quotes, log, ready=(14, 0))


def step_inst(con, cfg, log):
    _migrate_inst_days(con)
    want = cfg.get("history", {}).get("inst_days", cfg["institutional"]["backfill_days"])
    refetch_for_etfs(con, "inst", "inst", 30, log)
    backfill(con, "inst", want,
             [("tse", sources.fetch_twse_inst), ("otc", sources.fetch_tpex_inst)],
             db.save_inst, log, ready=(15, 30))


def step_margin(con, cfg, log):
    want = cfg.get("history", {}).get("margin_days", 60)
    backfill(con, "margin", want,
             [("tse", sources.fetch_twse_margin), ("otc", sources.fetch_tpex_margin)],
             db.save_margin, log, ready=(21, 30))


def step_sbl(con, cfg, log):
    want = cfg.get("history", {}).get("sbl_days", 40)
    backfill(con, "sbl", want, [("tse", sources.fetch_twse_sbl)], db.save_sbl, log, ready=(21, 30))


def step_qfii(con, cfg, log):
    backfill(con, "qfii", 3, [("tse", sources.fetch_twse_qfii)], db.save_qfii, log, ready=(17, 0))


def step_industry(con, cfg, log):
    last = db.get_meta(con, "industry_at")
    if not last or last < (now_tpe().date() - dt.timedelta(days=7)).isoformat():
        mp, errs = sources.fetch_industry_map()
        for e in errs:
            log(f"產業別失敗：{e}")
        if mp:
            db.save_industry(con, mp)
            db.set_meta(con, "industry_at", now_tpe().date().isoformat())
            log(f"產業別：{len(mp)} 家")
    try:
        idx = sources.fetch_sector_index()
        d = con.execute("SELECT max(date) FROM quotes").fetchone()[0] or now_tpe().date().isoformat()
        db.save_sector_index(con, d, idx)
        log(f"上市類股指數：{len(idx)} 類")
    except net.FetchError as e:
        log(f"類股指數失敗：{e}")
    if not con.execute("SELECT count(*) FROM industry").fetchone()[0]:
        raise net.FetchError("沒有產業別資料")


class Skip(Exception):
    pass


FX_SYMBOL = "TWD=X"


def step_us(con, cfg, log):
    syms = us_codes(cfg)
    if not syms:
        raise Skip("沒有美股持股")
    ok, bad, latest = 0, 0, []
    for sym in syms:
        try:
            rows = sources.fetch_us_daily(sym)
        except net.FetchError:
            bad += 1
            continue
        db.save_us(con, sym, rows)
        ok += 1
        latest.append(rows[-1]["date"])
    # Symbols stay out of the public log; only counts and dates are printed.
    log(f"美股：{ok} 檔有日線，{bad} 檔沒抓到，最新 {max(latest) if latest else '無'}")
    try:  # 美元兌新台幣，用來把美股損益換成台幣
        db.save_us(con, FX_SYMBOL, sources.fetch_us_yahoo(FX_SYMBOL))
        log("匯率：有")
    except net.FetchError:
        log("匯率：沒抓到")
    if bad:
        raise net.FetchError(f"{bad} 檔美股沒抓到日線")


STEPS = [("收盤行情", step_quotes), ("三大法人", step_inst), ("產業與類股指數", step_industry),
         ("集保股權分散", step_tdcc), ("融資融券", step_margin), ("借券賣出", step_sbl),
         ("外資持股比率", step_qfii), ("美股", step_us), ("產業新聞", news.step_news),
         ("重大訊息", news.step_mops), ("月營收", news.step_revenue), ("除權息預告", news.step_exdiv),
         ("本益比", fund.step_pe), ("每季 EPS", fund.step_eps)]


def run(con, cfg, log=print):
    result = {}
    for name, fn in STEPS:
        try:
            fn(con, cfg, log)
            result[name] = "ok"
        except Skip as e:
            result[name] = "skip"
            log(f"{name} 略過：{e}")
        except Exception as e:  # noqa: BLE001
            result[name] = f"失敗：{e}"
            log(f"{name} 失敗：{e}")
            if not isinstance(e, net.FetchError):
                log(traceback.format_exc(limit=3))
    db.prune(con)
    db.set_meta(con, "updated_at", now_tpe().strftime("%Y-%m-%d %H:%M"))
    return result
