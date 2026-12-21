"""GitHub Actions entry point.

The repository is public, so this run prints no stock codes, names or
error details (Actions logs of a public repo are public), keeps the
holdings list in a repository secret, and stores its SQLite history only
in encrypted form (state/tracker.db.enc), locked with the page password.
"""
import json
import os
import sys

from . import db, fund, news, snapshot, update, verify


def price_check(con, cfg):
    """One line per holding with the date of its latest price, by position in
    the secret's list only (no codes), so a missing price can be found."""
    tw_last = con.execute("SELECT max(date) FROM quotes").fetchone()[0]
    for i, h in enumerate(cfg["holdings"], 1):
        if h.get("market") == "US":
            r = con.execute("SELECT max(date) FROM us_daily WHERE symbol=?", (h["code"],)).fetchone()
            kind = "美股"
        else:
            r = con.execute("SELECT max(date), count(*) FROM quotes WHERE code=?", (h["code"],)).fetchone()
            kind = "台股"
        d = r[0]
        note = "沒有價格" if not d else ("" if kind == "美股" or d == tw_last else "（不是最新交易日）")
        extra = f"，{r[1]} 天" if kind == "台股" and d else ""
        print(f"持股第 {i} 檔（{kind}）：{d or '-'}{extra}{note}")
    if any(h.get("market") == "US" for h in cfg.get("holdings", [])):
        r = con.execute("SELECT max(date) FROM us_daily WHERE symbol='TWD=X'").fetchone()
        print(f"美元匯率：{r[0] or '沒有'}")
    n = sum(1 for h in cfg.get("holdings", []) if h.get("shares"))
    print(f"有填股數的持股：{n} 檔")


def run(cfg, base):
    pw = os.environ.get("TRACKER_SNAPSHOT_PASSWORD", "")
    if not cfg.get("holdings"):
        print("::warning::沒有持股清單（密鑰 TRACKER_HOLDINGS 未設定），頁面只會有族群與產業。")
    state = os.path.join(base, "state", "tracker.db.enc")
    dbp = os.path.join(base, "data", "tracker.db")
    os.makedirs(os.path.dirname(dbp), exist_ok=True)
    if pw and os.path.exists(state):
        try:
            with open(state, encoding="utf-8") as f:
                plain = snapshot.decrypt(json.load(f), pw)
            with open(dbp, "wb") as f:
                f.write(plain)
            print("已還原加密的歷史資料")
        except Exception:  # noqa: BLE001 - wrong password after a change, or a damaged file
            print("::warning::無法解開舊的歷史資料（可能換過密碼），從頭開始累積")
    con = db.connect(dbp)
    news.ensure(con)
    fund.ensure(con)
    result = update.run(con, cfg, log=lambda m: None)  # silent: details may name holdings
    for step, r in result.items():
        print(f"{step}: {'成功' if r == 'ok' else '略過' if r == 'skip' else '失敗'}")
    counts = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
              for t in ("quotes", "inst", "margin", "sbl", "qfii", "tdcc_sum", "industry", "us_daily",
                        "news", "mops", "revenue", "pe", "eps")}
    counts["days"] = con.execute("SELECT count(DISTINCT date) FROM quotes").fetchone()[0]
    print("資料筆數：", ", ".join(f"{k}={v}" for k, v in counts.items()))
    latest = {}
    for label, table in (("收盤", "quotes"), ("法人", "inst"), ("融資", "margin"), ("借券", "sbl"),
                         ("外資持股", "qfii"), ("本益比", "pe"), ("集保", "tdcc_sum")):
        try:
            latest[label] = con.execute(f"SELECT max(date) FROM {table}").fetchone()[0] or "-"
        except Exception:  # noqa: BLE001 - table not created yet
            latest[label] = "-"
    print("各類資料最新日期：", "，".join(f"{k} {v}" for k, v in latest.items()))
    price_check(con, cfg)
    try:
        for line in verify.report(verify.run(con, cfg)):
            print(line)
    except Exception:  # noqa: BLE001 - the cross-check never stops the build
        print("::warning::交叉比對沒有完成")
    if not pw:
        print("::error::還沒設定密鑰 TRACKER_SNAPSHOT_PASSWORD，為了不公開持股，這次不產生頁面。")
        return 1
    site = os.path.join(base, "site")
    os.makedirs(site, exist_ok=True)
    info = snapshot.write_site(con, cfg, site, pw, log=lambda m: None)
    print(f"個股檔：{len(os.listdir(os.path.join(site, 's')))} 個，族群 {info['themes']} 個，產業 {info['industries']} 個，"
          f"族群新聞 {info['news']} 則，近期重大訊息 {info['mops']} 則，月營收 {info['revenue']} 家")
    con.execute("VACUUM")
    con.close()
    with open(dbp, "rb") as f:
        box = snapshot.encrypt(f.read(), pw)
    os.makedirs(os.path.dirname(state), exist_ok=True)
    with open(state, "w", encoding="utf-8") as f:
        json.dump(box, f)
    print("已產生加密頁面 site/index.html 並保存加密歷史")
    ok = sum(1 for r in result.values() if r == "ok")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(run({}, "."))
