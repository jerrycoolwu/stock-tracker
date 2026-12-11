"""After-close snapshot: one self-contained HTML file built for a phone.

No CDN, no server: data and charts (inline SVG) live inside the file, so it
can be opened from any static host, a synced folder, or straight from disk.

Optional lock: with a password set, the data is encrypted inside the file
and the page asks for the password before showing anything. Scheme (stdlib
only, mirrored in the browser with WebCrypto):
  k = PBKDF2-HMAC-SHA256(password, salt, 200000 rounds, 64 bytes)
  keystream block i = HMAC-SHA256(k[:32], nonce || i)     (counter mode)
  tag = HMAC-SHA256(k[32:], salt || nonce || ciphertext)
"""
import base64
import hashlib
import hmac
import json
import os
import shutil
import subprocess

from . import analytics, update

ROUNDS = 200_000
TEMPLATE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "snapshot.html")


# ------------------------------------------------------------- data
def _close_quotes(con):
    d = con.execute("SELECT max(date) FROM quotes").fetchone()[0]
    if not d:
        return None, {}
    rows = con.execute("SELECT code, name, close, pct, value FROM quotes WHERE date=?", (d,)).fetchall()
    return d, {r["code"]: {"code": r["code"], "name": r["name"], "price": r["close"],
                           "pct": r["pct"], "value": r["value"], "limit_up": None} for r in rows}


def collect(con, cfg):
    qdate, quotes = _close_quotes(con)
    holds = []
    for h in cfg["holdings"]:
        code = h["code"]
        if h.get("market") == "US":
            us = analytics.us_series(con, code, 60)
            holds.append({"code": code, "name": h.get("name", code), "market": "US", "us": us,
                          "price": us[-1]["close"] if us else None,
                          "pct": (us[-1]["close"] / us[-2]["close"] - 1) * 100 if len(us) > 1 else None,
                          "price_date": us[-1]["date"] if us else None})
            continue
        bh = analytics.big_holder_series(con, code, cfg)
        inst = analytics.inst_series(con, code, 20)
        summ = analytics.inst_summary(inst)
        ps = analytics.price_series(con, code, 60)
        q = quotes.get(code, {})
        holds.append({"code": code, "name": q.get("name") or h.get("name", code), "market": "TW",
                      "price": ps[-1]["close"] if ps else None, "pct": ps[-1]["pct"] if ps else None,
                      "price_date": ps[-1]["date"] if ps else None,
                      "bh": bh[-12:], "inst": inst, "inst_sum": summ, "px": ps,
                      "signals": analytics.signals(bh, summ)})
    ind_date, inds = analytics.industry_ranking(con)
    idx_d = con.execute("SELECT max(date) FROM sector_index").fetchone()[0]
    idx = [dict(r) for r in con.execute(
        "SELECT name, pct FROM sector_index WHERE date=? ORDER BY pct DESC", (idx_d,))]
    groups = analytics.group_ranking(quotes, cfg["concept_groups"], [h["code"] for h in cfg["holdings"]])
    return {"generated": update.now_tpe().strftime("%Y-%m-%d %H:%M"),
            "quote_date": qdate, "tdcc_week": con.execute("SELECT max(date) FROM tdcc").fetchone()[0],
            "inst_date": con.execute("SELECT max(date) FROM inst").fetchone()[0],
            "holdings": holds, "groups": groups, "industries": inds[:40], "industry_date": ind_date,
            "sector_index": idx, "sector_date": idx_d}


# ------------------------------------------------------------- lock
def _keystream(key, nonce, n):
    out = bytearray()
    i = 0
    while len(out) < n:
        out += hmac.new(key, nonce + i.to_bytes(4, "big"), hashlib.sha256).digest()
        i += 1
    return bytes(out[:n])


def encrypt(plain: bytes, password: str) -> dict:
    salt, nonce = os.urandom(16), os.urandom(16)
    k = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ROUNDS, 64)
    ct = bytes(a ^ b for a, b in zip(plain, _keystream(k[:32], nonce, len(plain))))
    tag = hmac.new(k[32:], salt + nonce + ct, hashlib.sha256).digest()
    b64 = lambda x: base64.b64encode(x).decode()  # noqa: E731
    return {"v": 1, "rounds": ROUNDS, "salt": b64(salt), "nonce": b64(nonce), "ct": b64(ct), "tag": b64(tag)}


def decrypt(box: dict, password: str) -> bytes:
    d = lambda k: base64.b64decode(box[k])  # noqa: E731
    salt, nonce, ct = d("salt"), d("nonce"), d("ct")
    k = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, box["rounds"], 64)
    if not hmac.compare_digest(hmac.new(k[32:], salt + nonce + ct, hashlib.sha256).digest(), d("tag")):
        raise ValueError("密碼錯誤")
    return bytes(a ^ b for a, b in zip(ct, _keystream(k[:32], nonce, len(ct))))


# ------------------------------------------------------------- build
def render(data, password=None):
    with open(TEMPLATE, encoding="utf-8") as f:
        tpl = f.read()
    raw = json.dumps(data, ensure_ascii=False, default=str, separators=(",", ":"))
    payload = {"locked": encrypt(raw.encode(), password)} if password else {"data": data}
    blob = json.dumps(payload, ensure_ascii=False, default=str, separators=(",", ":"))
    return tpl.replace("/*__PAYLOAD__*/null", blob.replace("</", "<\\/"))


def build(con, cfg, base_dir, log=print, demo=False):
    sc = cfg.get("snapshot", {})
    password = os.environ.get("TRACKER_SNAPSHOT_PASSWORD") or sc.get("password") or None
    data = collect(con, cfg)
    data["demo"] = demo
    html = render(data, password)
    out = os.path.join(base_dir, "data", "snapshot", "index.html")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    log(f"手機版盤後頁面：{out}（{'有密碼' if password else '沒有密碼'}）")
    for d in sc.get("copy_to", []) or []:
        d = os.path.expanduser(d)
        try:
            os.makedirs(d, exist_ok=True)
            shutil.copyfile(out, os.path.join(d, "index.html"))
            log(f"已複製到 {d}")
            if sc.get("git_push") and os.path.isdir(os.path.join(d, ".git")):
                if password:
                    _git_push(d, log)
                else:
                    log("沒有設定密碼，為了不把持股公開到網路上，這次不推送 git")
        except OSError as e:
            log(f"複製到 {d} 失敗：{e}")
    return out


def _git_push(d, log):
    cmds = [["git", "add", "index.html"],
            ["git", "commit", "-m", "snapshot " + update.now_tpe().strftime("%Y-%m-%d %H:%M")],
            ["git", "push"]]
    for c in cmds:
        r = subprocess.run(c, cwd=d, capture_output=True, text=True)
        if r.returncode != 0 and "nothing to commit" not in (r.stdout + r.stderr):
            log(f"{' '.join(c)} 失敗：{(r.stderr or r.stdout).strip()[:200]}")
            return
    log(f"已推送到 {d} 的 git 遠端")
