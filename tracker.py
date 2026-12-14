#!/usr/bin/env python3
"""台股追蹤器 — 持股大戶籌碼、三大法人、當日族群強弱

用法:
  python tracker.py            啟動儀表板 (http://127.0.0.1:8765)
  python tracker.py update     只跑一次收盤後更新
  python tracker.py check      檢查每個資料來源連不連得到
  python tracker.py demo       用隨機示範資料看畫面（不連網）
  python tracker.py snapshot   產生手機版盤後頁面 data/snapshot/index.html
  python tracker.py ci         GitHub Actions 用：還原加密歷史、更新、產生 site/、再加密保存
"""
import argparse
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from core import db, net, server, sources, update  # noqa: E402


def _num(x):
    try:
        v = float(str(x).replace(",", "").strip())
    except ValueError:
        return None
    return v if v > 0 else None


def parse_holdings(text):
    """'2330,2317,AAPL:US' or a JSON list -> holdings list.

    Shares and average cost may follow the code: '2330:1000:580' is 1000
    shares bought at 580 on average, 'AAPL:US:10:190' is the same for a US
    stock (cost in US dollars). Either part can be left out."""
    text = text.strip()
    if text.startswith("["):
        out = json.loads(text)
        for h in out:
            for k in ("shares", "cost"):
                if k in h:
                    h[k] = _num(h[k])
        return out
    out = []
    for part in text.replace("\n", ",").split(","):
        bits = [b.strip() for b in part.strip().split(":")]
        if not bits[0]:
            continue
        h = {"code": bits[0], "name": bits[0]}
        rest = bits[1:]
        if rest and rest[0].upper() == "US":
            h["market"] = "US"
            rest = rest[1:]
        elif not any(ch.isdigit() for ch in bits[0]):
            h["market"] = "US"  # bare US ticker such as AAPL; Taiwan codes always have digits
        if len(rest) > 0 and _num(rest[0]):
            h["shares"] = _num(rest[0])
        if len(rest) > 1 and _num(rest[1]):
            h["cost"] = _num(rest[1])
        out.append(h)
    return out


def load_cfg(path):
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    local = os.path.join(os.path.dirname(path), "config.local.json")
    if os.path.exists(local):
        with open(local, encoding="utf-8") as f:
            cfg.update({k: v for k, v in json.load(f).items() if not k.startswith("_")})
    env = os.environ.get("TRACKER_HOLDINGS")
    if env:
        cfg["holdings"] = parse_holdings(env)
    return cfg


def check(cfg):
    tests = []

    def t(name, fn):
        try:
            r = fn()
            tests.append((name, "OK", r))
        except Exception as e:  # noqa: BLE001
            tests.append((name, "失敗", str(e)[:200]))

    def last_inst(fn):
        for d in sources.trading_days_back(6, update.now_tpe().date() - dt.timedelta(days=1)):
            r = fn(d)
            if r:
                sample = next(iter(r.items()))
                return f"{d} 共 {len(r)} 檔，例：{sample}"
        return "最近 6 個交易日都沒有資料"

    codes = update.tw_codes(cfg)
    t("集保股權分散 TDCC", lambda: (lambda r: f"{len(r)} 筆，週 {r[0]['date'] if r else '-'}")(sources.fetch_tdcc(codes)))
    t("上市三大法人 TWSE T86", lambda: last_inst(sources.fetch_twse_inst))
    t("上櫃三大法人 TPEx", lambda: last_inst(sources.fetch_tpex_inst))
    t("收盤行情 TWSE+TPEx", lambda: (lambda r: f"{len(r[0])} 檔，錯誤 {r[1]}")(sources.fetch_day_quotes()))
    t("產業別 TWSE+TPEx", lambda: (lambda r: f"{len(r[0])} 家，錯誤 {r[1]}")(sources.fetch_industry_map()))
    t("上市類股指數", lambda: f"{len(sources.fetch_sector_index())} 類")
    t("即時報價 MIS", lambda: (lambda q: f"{len(q)} 檔：" + ", ".join(f"{v['name']} {v['price']}" for v in list(q.values())[:4]))(
        sources.fetch_mis(["2330", "8299"], {})))
    for h in cfg["holdings"]:
        if h.get("market") == "US":
            t(f"美股 {h['code']} Stooq", lambda s=h["code"]: f"最新 {sources.fetch_us_daily(s)[-1]}")
    print()
    for name, st, r in tests:
        print(f"[{st}] {name}: {r}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", default="serve", choices=["serve", "update", "check", "demo", "snapshot", "ci"])
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    ap.add_argument("--db", default=os.path.join(HERE, "data", "tracker.db"))
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--demo-data", action="store_true", help="snapshot 用示範資料（測試畫面用）")
    a = ap.parse_args()
    cfg = load_cfg(a.config)

    if a.cmd == "check":
        return check(cfg)
    if a.cmd == "ci":
        from core import ci
        sys.exit(ci.run(cfg, HERE))
    if a.cmd == "snapshot":
        from core import snapshot
        if a.demo_data:
            from core import demo
            path = os.path.join(HERE, "data", "demo.db")
            if os.path.exists(path):
                os.remove(path)
            con = db.connect(path)
            demo.build(con, cfg)
        else:
            con = db.connect(a.db)
        snapshot.build(con, cfg, HERE, demo=a.demo_data)
        return None
    if a.cmd == "demo":
        from core import demo
        path = os.path.join(HERE, "data", "demo.db")
        if os.path.exists(path):
            os.remove(path)
        con = db.connect(path)
        demo.build(con, cfg)
        return server.serve(con, cfg, a.port, demo=demo.DemoFeed(cfg))
    con = db.connect(a.db)
    if a.cmd == "update":
        print(update.run(con, cfg))
        from core import snapshot
        snapshot.build(con, cfg, HERE)
        return None
    return server.serve(con, cfg, a.port)


if __name__ == "__main__":
    _ = net
    main()
