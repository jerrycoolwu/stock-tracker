"""Intraday quote feeds.

Default: TWSE MIS public quotes (free, a few seconds delay, no 大戶/散戶
split). To use your own broker feed later, write a class with the same
`quotes(codes)` method and set "feed" in config.json. Credentials stay in
your own environment variables; this project never stores them.
"""
from . import sources


class MisFeed:
    name = "證交所 MIS 公開即時報價"

    def __init__(self, cfg):
        self.batch = cfg["intraday"]["batch_size"]
        self.market_of = {}

    def set_markets(self, market_of):
        self.market_of.update(market_of)

    def quotes(self, codes):
        q = sources.fetch_mis(codes, self.market_of, self.batch)
        for c, v in q.items():
            if v.get("market") in ("tse", "otc"):
                self.market_of[c] = v["market"]
        return q


class ShioajiFeed:  # pragma: no cover - needs the user's own account
    """Plug-in point for your existing Shioaji tick classifier.

    Fill in `quotes()` to return {code: {code,name,price,ref,pct,volume,value,
    high,low,limit_up,time}} and, for phase 2, `big_orders()` to return the
    大戶單 your classifier already detects. Read your keys from environment
    variables (for example SJ_API_KEY / SJ_SECRET_KEY) inside __init__.
    """
    name = "Shioaji（自有帳號）"

    def __init__(self, cfg):
        raise NotImplementedError("在 tracker/feeds.py 的 ShioajiFeed 接上你自己的 Shioaji 程式")

    def set_markets(self, market_of):
        pass

    def quotes(self, codes):
        raise NotImplementedError


def make_feed(cfg):
    return ShioajiFeed(cfg) if cfg.get("feed") == "shioaji" else MisFeed(cfg)
