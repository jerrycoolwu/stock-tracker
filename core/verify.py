"""Cross-check: each Taiwan holding's stored close against a second, independent
source (Yahoo's public daily chart) for the same trading day.

The repository is public, so this prints positions in the holdings list and
differences only, never codes, names or prices.
"""
import urllib.parse

from . import net, sources


def yahoo_closes(code, market):
    """{date: close} for the last few days from Yahoo, trying the likely suffix first."""
    sufs = [".TWO", ".TW"] if market == "otc" else [".TW", ".TWO"]
    for suf in sufs:
        try:
            js = net.get_json(sources.YAHOO_CHART + urllib.parse.quote(code + suf),
                              {"range": "1mo", "interval": "1d"}, timeout=15, retries=1)
        except net.FetchError:
            continue
        rows = sources.parse_yahoo_chart(js)
        if rows:
            return {r["date"]: r["close"] for r in rows}
    return {}


def compare(ours, theirs, tol=0.006):
    """'ok' when the two closes agree within tol (0.6%, about one tick on cheap stocks),
    'diff' otherwise, 'missing' when the second source has no close for that day."""
    if theirs is None:
        return "missing", None
    gap = (ours - theirs) / theirs if theirs else 0.0
    return ("ok" if abs(gap) <= tol else "diff"), gap


def run(con, cfg, fetch=yahoo_closes):
    out = []
    for i, h in enumerate(cfg.get("holdings", []), 1):
        if h.get("market") == "US":
            continue
        r = con.execute("SELECT date, close, market FROM quotes WHERE code=? ORDER BY date DESC LIMIT 1",
                        (h["code"],)).fetchone()
        if not r or r[1] is None:
            out.append((i, "none", None, None))
            continue
        try:
            theirs = fetch(h["code"], r[2]).get(r[0])
        except Exception:  # noqa: BLE001 - a second-source failure must not stop the build
            theirs = None
        st, gap = compare(float(r[1]), theirs)
        out.append((i, st, gap, r[0]))
    return out


def report(rows):
    ok = sum(1 for r in rows if r[1] == "ok")
    lines = [f"交叉比對（Yahoo 日線）：{ok}/{len(rows)} 檔收盤價一致"]
    for i, st, gap, day in rows:
        if st == "diff":
            lines.append(f"::warning::持股第 {i} 檔 {day} 收盤價和 Yahoo 差 {gap * 100:+.2f}%")
        elif st == "missing":
            lines.append(f"持股第 {i} 檔 {day}：Yahoo 還沒有這天的收盤，沒辦法比對")
        elif st == "none":
            lines.append(f"::warning::持股第 {i} 檔沒有收盤價")
    return lines
