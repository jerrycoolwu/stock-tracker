"""After-close snapshot: one self-contained HTML file built for a phone.

No CDN, no server: data and charts (inline SVG) live inside the file, so it
can be opened from any static host, a synced folder, or straight from disk.

Optional lock: with a password set, the data is encrypted inside the file
and the page asks for the password before showing anything. Scheme (stdlib
only, mirrored in the browser with WebCrypto):
  k = PBKDF2-HMAC-SHA256(password, salt, 200000 rounds, 64 bytes)
  plaintext is zlib-compressed first (v2, "z": 1)
  keystream block i = HMAC-SHA256(k[:32], nonce || i)     (counter mode)
  tag = HMAC-SHA256(k[32:], salt || nonce || ciphertext)
The per-stock files (s/<code>.json) use the same salt, so the browser
derives the key once; each file has its own nonce.
"""
import base64
import hashlib
import hmac
import json
import os
import shutil
import subprocess
import zlib

from . import rotation, analytics, market, news, update, watch

ROUNDS = 200_000
TEMPLATE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "snapshot.html")


# ------------------------------------------------------------- data

def _maxdate(con, table):
    """Latest date stored in a table, or None if the table is missing or empty."""
    try:
        return con.execute(f"SELECT max(date) FROM {table}").fetchone()[0]
    except Exception:  # noqa: BLE001 - table not created yet
        return None


def _close_quotes(con):
    d = con.execute("SELECT max(date) FROM quotes").fetchone()[0]
    if not d:
        return None, {}
    rows = con.execute("SELECT code, name, close, pct, value FROM quotes WHERE date=?", (d,)).fetchall()
    return d, {r["code"]: {"code": r["code"], "name": r["name"], "price": r["close"],
                           "pct": r["pct"], "value": r["value"], "limit_up": None} for r in rows}


def _fx(con):
    """Latest US dollar rate in NT dollars, or None."""
    r = con.execute("SELECT date, close FROM us_daily WHERE symbol='TWD=X' ORDER BY date DESC LIMIT 1").fetchone()
    return {"date": r["date"], "rate": r["close"]} if r and r["close"] else None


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
                          "price_date": us[-1]["date"] if us else None,
                          "shares": h.get("shares"), "cost": h.get("cost")})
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
                      "signals": analytics.signals(bh, summ),
                      "shares": h.get("shares"), "cost": h.get("cost")})
    ind_date, inds = analytics.industry_ranking(con)
    idx_d = con.execute("SELECT max(date) FROM sector_index").fetchone()[0]
    idx = [dict(r) for r in con.execute(
        "SELECT name, pct FROM sector_index WHERE date=? ORDER BY pct DESC", (idx_d,))]
    groups = analytics.group_ranking(quotes, cfg["concept_groups"], [h["code"] for h in cfg["holdings"]])
    return {"generated": update.now_tpe().strftime("%Y-%m-%d %H:%M"),
            "quote_date": qdate, "tdcc_week": con.execute("SELECT max(date) FROM tdcc").fetchone()[0],
            "inst_date": con.execute("SELECT max(date) FROM inst").fetchone()[0],
            "margin_date": _maxdate(con, "margin"), "sbl_date": _maxdate(con, "sbl"), "pe_date": _maxdate(con, "pe"),
            "holdings": holds, "fx": _fx(con),
            "bench": {"name": "0050", "px": [[r["date"], r["close"]] for r in analytics.price_series(con, "0050", 60)]}, "groups": groups, "industries": inds[:40], "industry_date": ind_date,
            "sector_index": idx, "sector_date": idx_d}


# ------------------------------------------------------------- lock
def derive(password, salt, rounds=ROUNDS):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, rounds, 64)


def _keystream(key, nonce, n):
    mac = hmac.new(key, digestmod=hashlib.sha256)
    out = bytearray()
    i = 0
    while len(out) < n:
        m = mac.copy()
        m.update(nonce + i.to_bytes(4, "big"))
        out += m.digest()
        i += 1
    return bytes(out[:n])


def _xor(a, b):
    return (int.from_bytes(a, "big") ^ int.from_bytes(b, "big")).to_bytes(len(a), "big") if a else b""


def _b64(x):
    return base64.b64encode(x).decode()


def seal(plain: bytes, k: bytes, salt: bytes, z=True) -> dict:
    """Encrypt with an already derived key (one PBKDF2 for many files)."""
    if z:
        plain = zlib.compress(plain, 9)
    nonce = os.urandom(16)
    ct = _xor(plain, _keystream(k[:32], nonce, len(plain)))
    tag = hmac.new(k[32:], salt + nonce + ct, hashlib.sha256).digest()
    return {"v": 2, "z": 1 if z else 0, "rounds": ROUNDS, "salt": _b64(salt), "nonce": _b64(nonce),
            "ct": _b64(ct), "tag": _b64(tag)}


def encrypt(plain: bytes, password: str, z=True) -> dict:
    salt = os.urandom(16)
    return seal(plain, derive(password, salt), salt, z)


def decrypt(box: dict, password: str) -> bytes:
    d = lambda k: base64.b64decode(box[k])  # noqa: E731
    salt, nonce, ct = d("salt"), d("nonce"), d("ct")
    k = derive(password, salt, box["rounds"])
    if not hmac.compare_digest(hmac.new(k[32:], salt + nonce + ct, hashlib.sha256).digest(), d("tag")):
        raise ValueError("密碼錯誤")
    plain = _xor(ct, _keystream(k[:32], nonce, len(ct)))
    return zlib.decompress(plain) if box.get("z") else plain


# ------------------------------------------------------------- build
def _dumps(x):
    return json.dumps(x, ensure_ascii=False, default=str, separators=(",", ":"))


def render(data, password=None, k=None, salt=None):
    """HTML page with the main data inside (encrypted when a password is set)."""
    with open(TEMPLATE, encoding="utf-8") as f:
        tpl = f.read()
    raw = _dumps(data).encode()
    if password and k is None:
        salt = os.urandom(16)
        k = derive(password, salt)
    payload = {"locked": seal(raw, k, salt)} if k is not None else {"data": data}
    return tpl.replace("/*__PAYLOAD__*/null", _dumps(payload).replace("</", "<\\/"))


def write_site(con, cfg, out_dir, password, demo=False, log=print):
    """index.html + s/<code>.json (one small encrypted file per stock, read on
    demand when a stock is opened) + robots.txt."""
    data = collect(con, cfg)
    data["demo"] = demo
    M = market.load(con)
    k = salt = None
    if password:
        salt = os.urandom(16)
        k = derive(password, salt)
    sdir = os.path.join(out_dir, "s")
    if os.path.isdir(sdir):
        shutil.rmtree(sdir)
    os.makedirs(sdir, exist_ok=True)
    n = 0
    if M:
        data["stocks"] = market.index_list(M)
        data["screens"] = market.screens(M)
        data["breadth"] = market.breadth(M)
        data["rotation"] = rotation.build(M, cfg)
        try:
            data["news"] = news.build(con, cfg, M, data["rotation"])
            scr = news.revenue_screen(M, data["news"]["revenue"], (data["rotation"] or {}).get("rs") or {})
            if scr:
                data["screens"].append(scr)
        except Exception as e:  # noqa: BLE001 - news is optional; never block the page
            log(f"新聞整理失敗：{e}")
        try:
            data["watch"] = watch.build(M, cfg["holdings"], data.get("news"))
        except Exception as e:  # noqa: BLE001 - never block the page
            log(f"持股重點整理失敗：{e}")
        for code in list(M["S"]) + list(M.get("E", {})):
            raw = _dumps(market.stock_pack(M, code)).encode()
            box = seal(raw, k, salt) if k is not None else {"data": json.loads(raw)}
            with open(os.path.join(sdir, code + ".json"), "w", encoding="utf-8") as f:
                f.write(_dumps(box))
            n += 1
    with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(render(data, password, k, salt))
    with open(os.path.join(out_dir, "robots.txt"), "w") as f:
        f.write("User-agent: *\nDisallow: /\n")
    log(f"頁面已產生：{out_dir}（個股檔 {n} 個，{'有密碼' if password else '沒有密碼'}）")
    rot = data.get("rotation") or {}
    nw = data.get("news") or {}
    return {"stocks": n, "themes": len(rot.get("themes", [])), "industries": len(rot.get("industries", [])),
            "news": sum(len(t["items"]) for t in (nw.get("themes") or {}).values()),
            "mops": len(nw.get("mops_recent") or []), "revenue": len(nw.get("revenue") or {})}


def build(con, cfg, base_dir, log=print, demo=False):
    sc = cfg.get("snapshot", {})
    password = os.environ.get("TRACKER_SNAPSHOT_PASSWORD") or sc.get("password") or None
    out_dir = os.path.join(base_dir, "data", "snapshot")
    os.makedirs(out_dir, exist_ok=True)
    write_site(con, cfg, out_dir, password, demo, log)
    out = os.path.join(out_dir, "index.html")
    for d in sc.get("copy_to", []) or []:
        d = os.path.expanduser(d)
        try:
            os.makedirs(d, exist_ok=True)
            shutil.copyfile(out, os.path.join(d, "index.html"))
            if os.path.isdir(os.path.join(d, "s")):
                shutil.rmtree(os.path.join(d, "s"))
            shutil.copytree(os.path.join(out_dir, "s"), os.path.join(d, "s"))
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
    cmds = [["git", "add", "index.html", "s"],
            ["git", "commit", "-m", "snapshot " + update.now_tpe().strftime("%Y-%m-%d %H:%M")],
            ["git", "push"]]
    for c in cmds:
        r = subprocess.run(c, cwd=d, capture_output=True, text=True)
        if r.returncode != 0 and "nothing to commit" not in (r.stdout + r.stderr):
            log(f"{' '.join(c)} 失敗：{(r.stderr or r.stdout).strip()[:200]}")
            return
    log(f"已推送到 {d} 的 git 遠端")
