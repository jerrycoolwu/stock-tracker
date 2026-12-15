"""盤中即時：持股與各族群成分股的即時價（證交所 MIS，延遲幾秒），
加密後放到 `live` 分支的 live.json，頁面按「刷新」時讀取。

The repository is public, so this prints counts only, never codes.
Usage: python -m core.live out/live.json
"""
import json
import os
import sys
import time

from . import net, snapshot, sources, update

INDEX_KEYS = {"tse_t00.tw": "加權指數", "otc_o00.tw": "櫃買指數"}


def themes(cfg):
    """Same theme list as the daily page: themes plus concept groups."""
    t = dict(cfg.get("themes") or {})
    for g, codes in (cfg.get("concept_groups") or {}).items():
        t.setdefault(g, codes)
    return t


def _keys(codes):
    # MIS needs the market; asking both ways is cheap and the empty one is ignored.
    out = []
    for c in codes:
        out += [f"tse_{c}.tw", f"otc_{c}.tw"]
    return out


def fetch(keys, batch=40, max_bad_in_row=3):
    # Short timeout and one retry: with net.get's defaults (30 s x 3 tries) a slow or
    # blocking MIS could outlast the job's 10-minute limit and nothing would be pushed.
    got = {}
    bad = in_row = 0
    for i in range(0, len(keys), batch):
        part = "|".join(keys[i:i + batch])
        try:
            js = net.get_json(sources.MIS_URL, {"ex_ch": part, "json": "1", "delay": "0",
                                                "_": str(int(time.time() * 1000))},
                              referer="https://mis.twse.com.tw/stock/index.jsp", timeout=10, retries=1)
        except net.FetchError:
            bad += 1
            in_row += 1
            if in_row >= max_bad_in_row:  # MIS is down or blocking us: give up early
                bad += len(range(i + batch, len(keys), batch))
                break
            continue
        in_row = 0
        got.update(sources.parse_mis(js))
    return got, bad


def build(cfg, quotes):
    hold_codes = [h["code"] for h in cfg["holdings"] if h.get("market", "TW") != "US"]
    hold = {c: quotes[c] for c in hold_codes if c in quotes}
    groups = []
    for name, codes in themes(cfg).items():
        qs = [quotes[c] for c in codes if c in quotes]
        if len(qs) < 3:
            continue
        qs.sort(key=lambda q: -q["pct"])
        groups.append({"name": name, "avg": round(sum(q["pct"] for q in qs) / len(qs), 2),
                       "up": sum(1 for q in qs if q["pct"] > 0), "down": sum(1 for q in qs if q["pct"] < 0),
                       "n": len(qs),
                       "lim": sum(1 for q in qs if q["limit_up"] and q["price"] >= q["limit_up"]),
                       "lead": [[q["code"], q["name"], round(q["pct"], 2)] for q in qs[:3]]})
    groups.sort(key=lambda g: -g["avg"])
    idx = {name: {"price": quotes[c]["price"], "pct": round(quotes[c]["pct"], 2)}
           for c, name in (("t00", "加權指數"), ("o00", "櫃買指數")) if c in quotes}
    stocks_by_code = {c: q for c, q in quotes.items() if c not in ("t00", "o00")}
    stocks = list(stocks_by_code.values())
    times = sorted(q["time"] for q in stocks if q.get("time"))
    dates = sorted(q["date"] for q in stocks if q.get("date"))
    # "date" is the trading day of the quotes (MIS 'd'), not the run day: on a market
    # holiday or before the open MIS still serves the previous session.
    return {"at": update.now_tpe().strftime("%Y-%m-%d %H:%M"), "date": dates[-1] if dates else "",
            "time": times[-1] if times else "",
            "index": idx, "hold": {c: {k: q[k] for k in ("price", "pct", "high", "low", "volume", "ref", "time")}
                                   for c, q in hold.items()},
            "hold_missing": len(hold_codes) - len(hold), "groups": groups,
            # 每檔一組 [價, 漲跌%, 時間]：給手機上自己加的持股用
            "q": {c: [round(q["price"], 2), round(q["pct"], 2), q.get("time", "")] for c, q in stocks_by_code.items()
                  if q.get("price") is not None and q.get("pct") is not None}}


def main(out_path):
    from tracker import load_cfg  # noqa: E402 - same config loading as the daily job
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = load_cfg(os.path.join(here, "config.json"))
    pw = os.environ.get("TRACKER_SNAPSHOT_PASSWORD", "")
    if not pw:
        print("::error::沒有設定 TRACKER_SNAPSHOT_PASSWORD")
        return 1
    codes = sorted({h["code"] for h in cfg["holdings"] if h.get("market", "TW") != "US"}
                   | {c for cs in themes(cfg).values() for c in cs})
    quotes, bad = fetch(list(INDEX_KEYS) + _keys(codes))
    data = build(cfg, quotes)
    print(f"即時報價：{len(quotes) - len(data['index'])} 檔，指數 {len(data['index'])} 個，失敗批次 {bad}，族群 {len(data['groups'])} 個，"
          f"持股缺價 {data['hold_missing']} 檔，資料時間 {data['date']} {data['time']}")
    if len(quotes) <= len(data["index"]):  # nothing but the indices: keep the last good file
        print("::error::沒有抓到即時報價")
        return 1
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(snapshot.encrypt(json.dumps(data, ensure_ascii=False).encode(), pw), f)
    # Plain trading day of the quotes next to the file (a date only, never pushed): the
    # workflow loop reads it to stop early when the market is closed today.
    with open(day_path(out_path), "w", encoding="utf-8") as f:
        f.write(data["date"])
    return 0


def day_path(out_path):
    return os.path.splitext(out_path)[0] + ".day"


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "live/live.json"))
