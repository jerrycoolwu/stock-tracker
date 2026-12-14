"""Small HTTP helper (stdlib only) with per-host pacing so we stay polite
to the public exchange sites, which block IPs that request too fast."""
import json
import ssl
import time
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (personal stock tracker; low-frequency)"

# Minimum seconds between two requests to the same host.
HOST_GAP = {
    "www.twse.com.tw": 3.2,
    "www.tpex.org.tw": 3.0,
    "mis.twse.com.tw": 2.5,
    "query1.finance.yahoo.com": 1.5,
}
_last_hit = {}


class FetchError(Exception):
    pass


def _pace(host):
    gap = HOST_GAP.get(host, 1.0)
    last = _last_hit.get(host, 0.0)
    wait = last + gap - time.time()
    if wait > 0:
        time.sleep(wait)
    _last_hit[host] = time.time()


def get(url, params=None, timeout=30, retries=2, referer=None):
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    host = urllib.parse.urlparse(url).netloc
    headers = {"User-Agent": UA, "Accept": "*/*"}
    if referer:
        headers["Referer"] = referer
    ctx = ssl.create_default_context()
    err = None
    for attempt in range(retries + 1):
        _pace(host)
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001 - report any network error
            err = e
            time.sleep(2 * (attempt + 1))
    raise FetchError(f"{url} -> {err}")


def get_json(url, params=None, **kw):
    raw = get(url, params, **kw)
    try:
        return json.loads(raw.decode("utf-8-sig"))
    except Exception as e:  # noqa: BLE001
        raise FetchError(f"{url} 回傳不是 JSON: {raw[:120]!r}") from e


def get_text(url, params=None, encodings=("utf-8-sig", "big5", "cp950"), **kw):
    raw = get(url, params, **kw)
    for enc in encodings:
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")
