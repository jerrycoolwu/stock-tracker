"""After-close update: TDCC weekly, 三大法人 (with backfill), closing quotes,
industry map, sector index, US daily. Each step is independent: one failed
source does not stop the others."""
import datetime as dt
import traceback

from . import db, net, sources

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
    rows = sources.fetch_tdcc(tw_codes(cfg))
    for r in rows:
        r["date"] = norm_date(r["date"])
    db.save_tdcc(con, rows)
    d = max((r["date"] for r in rows), default=None)
    log(f"集保股權分散：{len(rows)} 筆，資料週 {d}")
    return d


def step_inst(con, cfg, log):
    want = cfg["institutional"]["backfill_days"]
    now = now_tpe()
    ok_days, fetched = 0, 0
    fails = {"tse": 0, "otc": 0}
    for day in sources.trading_days_back(want + 12, now.date()):
        if ok_days >= want:
            break
        if day == now.date() and now.hour * 60 + now.minute < 15 * 60 + 30:
            continue  # today's report is published after ~15:00
        key = day.isoformat()
        got_any = False
        for market, fn in (("tse", sources.fetch_twse_inst), ("otc", sources.fetch_tpex_inst)):
            st = db.inst_day_status(con, key, market)
            if st == "ok":
                got_any = True
                continue
            if st == "empty" and day < now.date() - dt.timedelta(days=3):
                continue
            if fails[market] >= 3:
                continue  # source looks down; try again next update
            try:
                data = fn(day)
                fetched += 1
                fails[market] = 0
            except net.FetchError as e:
                fails[market] += 1
                log(f"三大法人 {market} {key} 失敗：{e}")
                continue
            if data:
                db.save_inst(con, key, data)
                db.mark_inst_day(con, key, market, "ok")
                got_any = True
            else:
                db.mark_inst_day(con, key, market, "empty")
        if got_any:
            ok_days += 1
    log(f"三大法人：已有 {ok_days} 個交易日（本次抓 {fetched} 次）")
    if ok_days == 0:
        raise net.FetchError("三大法人一天都沒有抓到")


def step_quotes(con, cfg, log):
    rows, errs = sources.fetch_day_quotes()
    for e in errs:
        log(f"收盤行情失敗：{e}")
    if rows:
        dates = {}
        for r in rows:
            dates.setdefault(norm_date(r["date"]) if r["date"] else now_tpe().date().isoformat(), []).append(r)
        for d, rs in dates.items():
            db.save_quotes(con, d, rs)
        log(f"收盤行情：{len(rows)} 檔，日期 {', '.join(sorted(dates))}")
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
        d = max((r for r in rows), key=lambda r: r["date"])["date"] if rows else now_tpe().date().isoformat()
        db.save_sector_index(con, norm_date(d), idx)
        log(f"上市類股指數：{len(idx)} 類")
    except net.FetchError as e:
        log(f"類股指數失敗：{e}")
    if not rows:
        raise net.FetchError("收盤行情沒有資料")


def step_us(con, cfg, log):
    for sym in us_codes(cfg):
        rows = sources.fetch_us_daily(sym)
        db.save_us(con, sym, rows)
        log(f"{sym}：{len(rows)} 天日線，最新 {rows[-1]['date']}")


STEPS = [("集保股權分散", step_tdcc), ("三大法人", step_inst),
         ("收盤行情與族群", step_quotes), ("美股", step_us)]


def run(con, cfg, log=print):
    result = {}
    for name, fn in STEPS:
        try:
            fn(con, cfg, log)
            result[name] = "ok"
        except Exception as e:  # noqa: BLE001
            result[name] = f"失敗：{e}"
            log(f"{name} 失敗：{e}")
            if not isinstance(e, net.FetchError):
                log(traceback.format_exc(limit=3))
    db.set_meta(con, "updated_at", now_tpe().strftime("%Y-%m-%d %H:%M"))
    return result
