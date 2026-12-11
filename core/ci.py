"""GitHub Actions entry point.

The repository is public, so this run prints no stock codes, names or
error details (Actions logs of a public repo are public), keeps the
holdings list in a repository secret, and stores its SQLite history only
in encrypted form (state/tracker.db.enc), locked with the page password.
"""
import json
import os
import sys

from . import db, snapshot, update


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
    result = update.run(con, cfg, log=lambda m: None)  # silent: details may name holdings
    for step, r in result.items():
        print(f"{step}: {'成功' if r == 'ok' else '失敗'}")
    counts = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
              for t in ("tdcc", "inst", "quotes", "industry", "sector_index", "us_daily")}
    print("資料筆數：", ", ".join(f"{k}={v}" for k, v in counts.items()))
    if not pw:
        print("::error::還沒設定密鑰 TRACKER_SNAPSHOT_PASSWORD，為了不公開持股，這次不產生頁面。")
        return 1
    html = snapshot.render(dict(snapshot.collect(con, cfg), demo=False), pw)
    site = os.path.join(base, "site")
    os.makedirs(site, exist_ok=True)
    with open(os.path.join(site, "index.html"), "w", encoding="utf-8") as f:
        f.write(html)
    with open(os.path.join(site, "robots.txt"), "w") as f:
        f.write("User-agent: *\nDisallow: /\n")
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
