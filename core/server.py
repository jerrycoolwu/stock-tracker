"""Local dashboard server (stdlib only). Binds to 127.0.0.1 so only your
own computer can open it."""
import datetime as dt
import json
import os
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import analytics, net, update
from .feeds import make_feed

WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")


def market_open(now):
    if now.weekday() >= 5:
        return False
    m = now.hour * 60 + now.minute
    return 8 * 60 + 59 <= m <= 13 * 60 + 36


class State:
    def __init__(self, con, cfg, demo=None):
        self.con, self.cfg, self.demo = con, cfg, demo
        self.lock = threading.Lock()
        self.quotes, self.quotes_at, self.quotes_err = {}, None, None
        self.log = []
        self.updating = False
        self.feed = make_feed(cfg) if not demo else demo

    def add_log(self, msg):
        line = f"{update.now_tpe():%m-%d %H:%M:%S} {msg}"
        print(line, flush=True)
        self.log = (self.log + [line])[-200:]

    def watch_codes(self):
        return sorted(update.tw_codes(self.cfg))

    def refresh_quotes(self):
        rows = self.con.execute(
            "SELECT code, market FROM quotes WHERE date=(SELECT max(date) FROM quotes)").fetchall()
        self.feed.set_markets({r["code"]: r["market"] for r in rows})
        try:
            q = self.feed.quotes(self.watch_codes())
            with self.lock:
                self.quotes, self.quotes_at, self.quotes_err = q, update.now_tpe(), None
        except Exception as e:  # noqa: BLE001
            self.quotes_err = str(e)
            self.add_log(f"即時報價失敗：{e}")

    def run_update(self):
        if self.updating:
            return
        self.updating = True
        try:
            update.run(self.con, self.cfg, self.add_log)
            from . import snapshot
            snapshot.build(self.con, self.cfg, os.path.dirname(WEB), self.add_log)
        except Exception as e:  # noqa: BLE001
            self.add_log(f"更新或手機頁面產生失敗：{e}")
        finally:
            self.updating = False

    # background loops ------------------------------------------------
    def intraday_loop(self):
        poll = self.cfg["intraday"]["poll_seconds"]
        while True:
            now = update.now_tpe()
            stale = self.quotes_at is None or (now - self.quotes_at).total_seconds() > 1800
            if market_open(now) or stale:
                self.refresh_quotes()
            time.sleep(poll if market_open(now) else 60)

    def schedule_loop(self):
        if self.demo:
            return
        last = update.now_tpe() - dt.timedelta(days=1)
        ua = self.con.execute("SELECT v FROM meta WHERE k='updated_at'").fetchone()
        if not ua or ua[0] < (update.now_tpe() - dt.timedelta(hours=12)).strftime("%Y-%m-%d %H:%M"):
            self.run_update()
        while True:
            now = update.now_tpe()
            hm = (now.hour, now.minute)
            due = (now.weekday() < 5 and hm in ((15, 40), (21, 30))) or (now.weekday() == 5 and hm == (10, 0))
            if due and (now - last).total_seconds() > 120:
                last = now
                self.run_update()
            time.sleep(30)

    # API -------------------------------------------------------------
    def overview(self):
        out = []
        for h in self.cfg["holdings"]:
            code = h["code"]
            if h.get("market") == "US":
                s = analytics.us_series(self.con, code, 2)
                row = {"code": code, "name": h.get("name", code), "market": "US"}
                if s:
                    row.update(price=s[-1]["close"], price_date=s[-1]["date"],
                               pct=(s[-1]["close"] / s[0]["close"] - 1) * 100 if len(s) == 2 else None)
                out.append(row)
                continue
            q = self.quotes.get(code)
            ps = analytics.price_series(self.con, code, 1)
            bh = analytics.big_holder_series(self.con, code, self.cfg)
            ins = analytics.inst_summary(analytics.inst_series(self.con, code, 20))
            row = {"code": code, "name": (q or {}).get("name") or h.get("name", code),
                   "market": "TW",
                   "price": q["price"] if q else (ps[-1]["close"] if ps else None),
                   "pct": q["pct"] if q else (ps[-1]["pct"] if ps else None),
                   "price_src": "即時" if q else ("收盤 " + ps[-1]["date"] if ps else ""),
                   "bh": bh[-1] if bh else None, "bh_prev": bh[-2] if len(bh) > 1 else None,
                   "bh_weeks": len(bh), "inst": ins,
                   "signals": analytics.signals(bh, ins)}
            out.append(row)
        return out

    def stock(self, code):
        h = next((x for x in self.cfg["holdings"] if x["code"] == code), {})
        if h.get("market") == "US":
            return {"code": code, "us": analytics.us_series(self.con, code, 120)}
        return {"code": code,
                "bh": analytics.big_holder_series(self.con, code, self.cfg),
                "inst": analytics.inst_series(self.con, code, 20),
                "price": analytics.price_series(self.con, code, 60)}

    def groups(self):
        with self.lock:
            q = dict(self.quotes)
        holds = [h["code"] for h in self.cfg["holdings"]]
        return {"at": self.quotes_at.strftime("%H:%M:%S") if self.quotes_at else None,
                "open": market_open(update.now_tpe()), "error": self.quotes_err,
                "source": self.feed.name,
                "groups": analytics.group_ranking(q, self.cfg["concept_groups"], holds)}

    def industry(self):
        d, rows = analytics.industry_ranking(self.con)
        idx_d = self.con.execute("SELECT max(date) FROM sector_index").fetchone()[0]
        idx = [dict(r) for r in self.con.execute(
            "SELECT name, pct FROM sector_index WHERE date=? ORDER BY pct DESC", (idx_d,))]
        return {"date": d, "industries": rows, "index_date": idx_d, "sector_index": idx}

    def status(self):
        g = lambda k: self.con.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()  # noqa: E731
        ua = g("updated_at")
        tdcc = self.con.execute("SELECT max(date) FROM tdcc").fetchone()[0]
        inst = self.con.execute("SELECT max(date) FROM inst").fetchone()[0]
        return {"updated_at": ua[0] if ua else None, "tdcc_week": tdcc, "inst_date": inst,
                "updating": self.updating, "log": self.log[-30:], "demo": bool(self.demo)}


def make_handler(state):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, ensure_ascii=False, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            p = self.path.split("?")[0]
            try:
                if p in ("/", "/index.html"):
                    with open(os.path.join(WEB, "index.html"), "rb") as f:
                        return self._send(200, f.read(), "text/html; charset=utf-8")
                if p == "/api/overview":
                    return self._send(200, state.overview())
                if p.startswith("/api/stock/"):
                    return self._send(200, state.stock(p.rsplit("/", 1)[1]))
                if p == "/api/groups":
                    return self._send(200, state.groups())
                if p == "/api/industry":
                    return self._send(200, state.industry())
                if p == "/api/status":
                    return self._send(200, state.status())
                return self._send(404, {"error": "not found"})
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                return self._send(500, {"error": str(e)})

        def do_POST(self):
            if self.path == "/api/update":
                threading.Thread(target=state.run_update, daemon=True).start()
                return self._send(200, {"started": True})
            if self.path == "/api/quotes":
                threading.Thread(target=state.refresh_quotes, daemon=True).start()
                return self._send(200, {"started": True})
            return self._send(404, {"error": "not found"})
    return H


def serve(con, cfg, port=8765, demo=None):
    state = State(con, cfg, demo)
    threading.Thread(target=state.intraday_loop, daemon=True).start()
    threading.Thread(target=state.schedule_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(state))
    print(f"打開瀏覽器： http://127.0.0.1:{port}   （Ctrl+C 結束）", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return state


_ = net  # re-exported for tests
