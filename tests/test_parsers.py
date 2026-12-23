"""Run: python -m unittest discover -s tests   (from the stock-tracker folder)
Samples follow the field layouts the exchanges document; they are small
hand-made extracts, not live data."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import analytics, db, sources, update  # noqa: E402

CFG = {"big_holder": {"big_tiers": [12, 13, 14, 15], "whale_tiers": [15],
                      "retail_tiers": [1, 2, 3, 4, 5, 6, 7, 8]}}


class T(unittest.TestCase):
    def test_num(self):
        self.assertEqual(sources.num("1,234"), 1234)
        self.assertEqual(sources.num("+1.50"), 1.5)
        self.assertEqual(sources.num("-0.5"), -0.5)
        self.assertIsNone(sources.num("--"))
        self.assertEqual(sources.num("X0.00"), 0)

    def test_norm_date(self):
        self.assertEqual(update.norm_date("1151210"), "2026-12-10")
        self.assertEqual(update.norm_date("115/12/10"), "2026-12-10")
        self.assertEqual(update.norm_date("20261205"), "2026-12-05")

    def test_tdcc_csv(self):
        txt = ("資料日期,證券代號,持股分級,人數,股數,占集保庫存數比例%\n"
               "20261204,8299,1,30000,5000000,2.50\n"
               "20261204,8299,15,120,150000000,75.10\n"
               "20261204,2330,1,1,1,0.01\n")
        rows = sources.parse_tdcc_csv(txt, {"8299"})
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["tier"], 15)
        self.assertAlmostEqual(rows[1]["pct"], 75.1)

    def test_twse_t86(self):
        js = {"stat": "OK", "fields": [
            "證券代號", "證券名稱", "外陸資買進股數(不含外資自營商)", "外陸資賣出股數(不含外資自營商)",
            "外陸資買賣超股數(不含外資自營商)", "外資自營商買進股數", "外資自營商賣出股數", "外資自營商買賣超股數",
            "投信買進股數", "投信賣出股數", "投信買賣超股數", "自營商買賣超股數",
            "自營商買進股數(自行買賣)", "自營商賣出股數(自行買賣)", "自營商買賣超股數(自行買賣)",
            "自營商買進股數(避險)", "自營商賣出股數(避險)", "自營商買賣超股數(避險)", "三大法人買賣超股數"],
            "data": [["6770", "力積電", "10,000", "4,000", "6,000", "0", "0", "0", "2,000", "0", "2,000",
                      "-500", "0", "0", "0", "0", "500", "-500", "7,500"]]}
        r = sources.parse_inst(js)
        self.assertEqual(r["6770"], {"name": "力積電", "foreign": 6000, "trust": 2000,
                                     "dealer": -500, "total": 7500})

    def test_tpex_positional(self):
        row = ["8299", "群聯"] + ["0"] * 22
        row[4], row[13], row[22], row[23] = "1,000", "2,000", "-300", "2,700"
        r = sources.parse_inst({"aaData": [row]}, sources._TPEX_POS)
        self.assertEqual(r["8299"]["foreign"], 1000)
        self.assertEqual(r["8299"]["trust"], 2000)
        self.assertEqual(r["8299"]["dealer"], -300)
        dated = ["115/12/10"] + row
        r = sources.parse_inst({"tables": [{"fields": [], "data": [dated]}]}, sources._TPEX_POS)
        self.assertEqual(r["8299"]["total"], 2700)

    def test_quotes_and_industry(self):
        twse = [{"Date": "1151210", "Code": "8081", "Name": "致新", "TradeVolume": "1,000,000",
                 "TradeValue": "200,000,000", "OpeningPrice": "199", "HighestPrice": "201",
                 "LowestPrice": "198", "ClosingPrice": "200.00", "Change": "+10.00", "Transaction": "900"},
                {"Date": "1151210", "Code": "0050", "Name": "元大台灣50", "ClosingPrice": "1", "Change": "0"}]
        q = sources._quote_rows(twse, "tse")
        codes = [x["code"] for x in q]
        self.assertEqual(codes, ["8081", "0050"])  # ETFs are kept (no ranking, own page)
        r = [x for x in q if x["code"] == "8081"][0]
        self.assertAlmostEqual(r["pct"], 10 / 190 * 100)
        ind = sources.parse_industry([{"公司代號": "8081", "產業別": "24"}], "tse")
        self.assertEqual(ind["8081"], "半導體")

    def test_sector_index(self):
        js = [{"指數": "半導體類指數", "收盤指數": "800", "漲跌": "-", "漲跌點數": "8", "漲跌百分比": "1.00"},
              {"指數": "半導體類報酬指數", "收盤指數": "900", "漲跌": "-", "漲跌點數": "8", "漲跌百分比": "1.00"},
              {"指數": "發行量加權股價指數", "收盤指數": "1", "漲跌": "+", "漲跌點數": "1", "漲跌百分比": "1"}]
        r = sources.parse_sector_index(js)
        self.assertEqual(r, [{"name": "半導體", "pct": -1.0, "close": 800.0}])

    def test_mis(self):
        js = {"msgArray": [{"c": "8299", "n": "群聯", "ex": "otc", "z": "-", "y": "500.00",
                            "b": "505.00_504.00_", "v": "1234", "u": "550", "t": "10:01:02"},
                           {"c": "2330", "n": "台積電", "ex": "tse", "z": "1000.00", "y": "990.00", "v": "20000"}]}
        q = sources.parse_mis(js)
        self.assertAlmostEqual(q["8299"]["price"], 505)
        self.assertAlmostEqual(q["8299"]["pct"], 1.0)
        self.assertEqual(q["2330"]["market"], "tse")

    def test_analytics(self):
        path = "/tmp/_t.db"
        if os.path.exists(path):
            os.remove(path)
        con = db.connect(path)
        rows = []
        for d, big in (("2026-11-20", 60), ("2026-11-27", 61), ("2026-12-04", 62), ("2026-12-11", 63)):
            for t in range(1, 16):
                pct = big / 4 if t >= 12 else (100 - big) / 11
                rows.append({"date": d, "code": "8299", "tier": t, "holders": 10, "shares": 0, "pct": pct})
        db.save_tdcc(con, rows)
        bh = analytics.big_holder_series(con, "8299", CFG)
        self.assertAlmostEqual(bh[-1]["big_pct"], 63)
        for i, d in enumerate(["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10"]):
            db.save_inst(con, d, {"8299": {"name": "群聯", "foreign": -1000, "trust": 3000, "dealer": 0, "total": 0}})
        s = analytics.inst_summary(analytics.inst_series(con, "8299"))
        self.assertEqual(s["trust_streak"], 4)
        self.assertEqual(s["foreign_streak"], -4)
        self.assertEqual(s["trust_5d"], 12)
        tags = [t["text"] for t in analytics.signals(bh, s)]
        self.assertIn("投信連買 4 日", tags)
        self.assertIn("大戶連 3 週增加", tags)
        g = analytics.group_ranking({"8299": {"code": "8299", "name": "群聯", "pct": 3, "price": 1, "value": 10},
                                     "2408": {"code": "2408", "name": "南亞科", "pct": -1, "price": 1, "value": 30}},
                                    {"記憶體": ["8299", "2408", "9999"]}, ["8299"])
        self.assertEqual(g[0]["n"], 2)
        self.assertAlmostEqual(g[0]["avg_pct"], 1.0)
        self.assertTrue(g[0]["has_holding"])


class Snap(unittest.TestCase):
    def test_lock_roundtrip(self):
        from core import snapshot
        box = snapshot.encrypt("盤後資料 abc".encode(), "pw1")
        self.assertEqual(snapshot.decrypt(box, "pw1").decode(), "盤後資料 abc")
        with self.assertRaises(ValueError):
            snapshot.decrypt(box, "pw2")


class Full(unittest.TestCase):
    def test_twse_day(self):
        js = {"stat": "OK", "tables": [{"fields": ["指數", "收盤指數"], "data": [["發行量加權股價指數", "23,000"]]},
              {"fields": ["證券代號", "證券名稱", "成交股數", "成交筆數", "成交金額", "開盤價", "最高價", "最低價",
                          "收盤價", "漲跌(+/-)", "漲跌價差"],
               "data": [["2330", "台積電", "30,000,000", "1", "30,000,000,000", "990.00", "1,010.00", "985.00",
                         "1,000.00", "<p style= color:green>-</p>", "10.00"],
                        ["0050", "元大台灣50", "1", "1", "1", "1", "1", "1", "1", "+", "0"],
                        ["1101", "台泥", "0", "0", "0", "--", "--", "--", "--", " ", "0.00"]]}]}
        rows = sources.finish_quotes(sources.parse_twse_day(js))
        self.assertEqual([r["code"] for r in rows], ["2330", "0050"])
        r = rows[0]
        self.assertEqual((r["open"], r["high"], r["close"], r["change"]), (990, 1010, 1000, -10))
        self.assertAlmostEqual(r["pct"], -10 / 1010 * 100)

    def test_tpex_day(self):
        js = {"stat": "ok", "date": "20261210", "tables": [{"fields": [
            "代號", "名稱", "收盤 ", "漲跌", "開盤 ", "最高 ", "最低", "成交股數  ", " 成交金額(元)"],
            "data": [["8299", "群聯", "500.00", "+5.00", "495.00", "505.00", "490.00", "1,000,000", "500,000,000"]]}]}
        r = sources.finish_quotes(sources.parse_tpex_day(js))[0]
        self.assertEqual((r["market"], r["close"], r["change"], r["low"], r["volume"]), ("otc", 500, 5, 490, 1e6))

    def test_twse_margin(self):
        g = ["買進", "賣出", "現金償還", "前日餘額", "今日餘額", "次一營業日限額"]
        js = {"stat": "OK", "tables": [{"fields": ["代號", "名稱"] + g + g + ["資券互抵", "註記"],
              "data": [["　", "合計", "1", "1", "1", "1", "1", "1", "1", "1", "1", "1", "1", "1", "0", ""],
                       ["2330", "台積電", "500", "300", "0", "10,000", "10,200", "0",
                        "10", "20", "0", "1,000", "1,010", "0", "0", ""]]}]}
        m = sources.parse_twse_margin(js)
        self.assertEqual(m, {"2330": {"fin": 10200, "fin_chg": 200, "short": 1010, "short_chg": 10}})

    def test_tpex_margin(self):
        js = {"stat": "ok", "tables": [{"fields": ["代號", "名稱", "前資餘額(張)", "資買", "資賣", "現償", "資餘額",
              "資屬證金", "資使用率(%)", "資限額", "前券餘額(張)", "券賣", "券買", "券償", "券餘額"],
              "data": [["8299", "群聯", "2,000", "1", "1", "0", "1,950", "0", "1", "1", "100", "1", "1", "0", "130"]]}]}
        self.assertEqual(sources.parse_tpex_margin(js)["8299"],
                         {"fin": 1950, "fin_chg": -50, "short": 130, "short_chg": 30})

    def test_twse_sbl(self):
        js = {"stat": "OK", "tables": [{"fields": ["代號", "名稱", "前日餘額", "賣出", "買進", "現券", "今日餘額", "限額",
              "前日餘額", "當日賣出", "當日還券", "當日調整", "當日餘額", "次一營業日可限額", "備註"],
              "data": [["2330", "台積電", "1", "1", "1", "1", "1", "1",
                        "5,000,000", "200,000", "100,000", "0", "5,100,000", "1", ""]]}]}
        self.assertEqual(sources.parse_twse_sbl(js)["2330"], {"bal": 5100, "sell": 200, "ret": 100})

    def test_qfii(self):
        js = {"stat": "OK", "fields": ["證券代號", "證券名稱", "發行股數", "外資及陸資尚可投資股數",
              "全體外資及陸資持有股數", "外資及陸資尚可投資比率", "全體外資及陸資持股比率"],
              "data": [["2330", "台積電", "1", "1", "1", "26.00", "73.50"], ["0050", "x", "1", "1", "1", "1", "50"]]}
        self.assertEqual(sources.parse_qfii(js), {"2330": 73.5, "0050": 50.0})

    def test_summarize_tdcc(self):
        rows = [{"date": "2026-12-04", "code": "8299", "tier": 1, "holders": 30000, "pct": 2.5},
                {"date": "2026-12-04", "code": "8299", "tier": 12, "holders": 50, "pct": 10.0},
                {"date": "2026-12-04", "code": "8299", "tier": 15, "holders": 120, "pct": 60.0},
                {"date": "2026-12-04", "code": "8299", "tier": 17, "holders": 30170, "pct": 100.0}]
        s = sources.summarize_tdcc(rows, CFG["big_holder"])[0]
        self.assertEqual((s["holders"], s["big"], s["whale"], s["retail"], s["big_holders"]),
                         (30170, 70.0, 60.0, 2.5, 170))

    def test_encrypt_roundtrip(self):
        from core import snapshot
        msg = ("台積電" * 500).encode()
        box = snapshot.encrypt(msg, "pw")
        self.assertEqual(box["v"], 2)
        self.assertEqual(snapshot.decrypt(box, "pw"), msg)
        with self.assertRaises(Exception):
            snapshot.decrypt(box, "wrong")


class Rotation(unittest.TestCase):
    def test_rotation(self):
        from core import rotation
        n = 25
        S, names, ind = {}, {}, {}
        def mk(code, step, val=1e8):
            c, x = [], 100.0
            for i in range(n):
                x *= 1 + step / 100
                c.append(round(x, 4))
            pct = [None] + [(c[i] / c[i - 1] - 1) * 100 for i in range(1, n)]
            S[code] = {"c": c, "pct": pct, "val": [val] * (n - 1) + [val * 2],
                       "f": [10] * 20, "t": [5] * 20}
            names[code] = "n" + code
            ind[code] = "IND"
        for i, code in enumerate(["1101", "1102", "1103"]):
            mk(code, 2.0)
        for code in ["2101", "2102", "2103"]:
            mk(code, -1.0)
        M = {"dates": [f"2026-11-{i + 1:02d}" for i in range(n)], "S": S, "names": names, "ind": ind}
        cfg = {"holdings": [{"code": "2101"}], "themes": {"強": ["1101", "1102", "1103"], "弱": ["2101", "2102", "2103", "9999"]}}
        R = rotation.build(M, cfg)
        self.assertEqual([t["name"] for t in R["themes"]], ["強", "弱"])
        strong, weak = R["themes"]
        self.assertAlmostEqual(strong["r1"], 2.0, places=3)
        self.assertEqual(strong["up"], 3)
        self.assertEqual(weak["n"], 3)          # missing code dropped
        self.assertTrue(weak["has_holding"])
        self.assertEqual(strong["dranks"], [1] * rotation.LOOKBACK)
        self.assertAlmostEqual(strong["vol_ratio"], 2.0)
        self.assertGreater(strong["score"], weak["score"])
        self.assertEqual(R["code_themes"]["1101"], ["強"])


    def test_suggest_and_rs(self):
        import math
        from core import rotation
        n = 70
        S, names = {}, {}
        def mk(code, f, val=2e8):
            c, x, pct = [], 100.0, []
            for i in range(n):
                p = f(i)
                x *= 1 + p / 100
                c.append(x)
                pct.append(p)
            S[code] = {"c": c, "pct": pct, "val": [val] * n, "f": [0] * 60, "t": [0] * 60, "mf": [0] * 60}
            names[code] = code
        wave = lambda i: 2 * math.sin(i / 3) + .3
        for code in ("1101", "1102", "1103"):
            mk(code, wave)
        mk("1104", lambda i: wave(i) + .1 * math.cos(i))   # moves with the theme, not in the list
        mk("2201", lambda i: 2 * math.cos(i * 1.7))         # unrelated
        M = {"dates": [str(i) for i in range(n)], "S": S, "names": names, "ind": {}}
        R = rotation.build(M, {"themes": {"波": ["1101", "1102", "1103"]}})
        t = R["themes"][0]
        self.assertEqual([x[0] for x in t["suggest"]], ["1104"])
        self.assertTrue(all(1 <= v <= 99 for v in R["rs"].values()))
        self.assertIn("1104", R["rs"])


class Etf(unittest.TestCase):
    def test_extra(self):
        for c in ("1234", "0099", "00999", "00999X"):
            self.assertTrue(sources.is_stock(c), c)
        for c in ("030001", "12345", "0012345", "00AB"):
            self.assertFalse(sources.is_stock(c), c)


class News(unittest.TestCase):
    GN = ("<?xml version=\"1.0\"?><rss><channel><title>x</title>"
          "<item><title>連接器族群大漲：健策（3653）鎖漲停 - CMoney投資網誌</title>"
          "<link>https://news.google.com/rss/articles/ABC?oc=5</link>"
          "<pubDate>Mon, 14 Dec 2026 02:02:52 GMT</pubDate>"
          "<source url=\"https://www.cmoney.tw\">CMoney投資網誌</source></item>"
          "<item><title>壞連結</title><link>javascript:alert(1)</link></item></channel></rss>")
    YH = ("<rss><channel><item><title><![CDATA[【收盤】台股漲213點&amp;站回37K]]></title>"
          "<link>https://tw.news.yahoo.com/a-055500084.html</link>"
          "<pubDate>Mon, 14 Dec 2026 05:55:00 GMT</pubDate></item></channel></rss>")

    def test_rss(self):
        from core import news
        a = news.parse_rss(self.GN)
        self.assertEqual(len(a), 1)
        self.assertEqual(a[0]["title"], "連接器族群大漲：健策（3653）鎖漲停")
        self.assertEqual(a[0]["src"], "CMoney投資網誌")
        self.assertEqual(a[0]["ts"], 1797213772)
        b = news.parse_rss(self.YH)
        self.assertEqual(b[0]["title"], "【收盤】台股漲213點&站回37K")
        self.assertEqual(news.nid("台股 漲!"), news.nid("台股漲"))

    def test_mops_revenue(self):
        from core import news
        m = news.parse_material([{"發言日期": "1151213", "發言時間": "70003", "SecuritiesCompanyCode": "3489",
                                  "CompanyName": "長耀地產", "主旨": "公告更名\r\n說明"},
                                 {"發言日期": "1151213", "發言時間": "214018", "公司代號": "6598",
                                  "公司名稱": "ABC-KY", "主旨 ": "簽訂供貨合約"}])
        self.assertEqual(m[0], {"date": "2026-12-13", "time": "07:00", "code": "3489", "name": "長耀地產",
                                "subj": "公告更名 說明"})
        self.assertEqual(m[1]["subj"], "簽訂供貨合約")
        r = news.parse_revenue([{"資料年月": "11511", "公司代號": "1101", "公司名稱": "台泥",
                                 "營業收入-當月營收": "13955298", "營業收入-上月比較增減(%)": "-14.68",
                                 "營業收入-去年同月增減(%)": "6.35", "累計營業收入-前期比較增減(%)": "5.07"}])
        self.assertEqual(r[0]["ym"], "2026-11")
        self.assertAlmostEqual(r[0]["rev"], 139.55298)
        self.assertEqual(r[0]["yoy"], 6.35)

    def test_build(self):
        import time
        from core import news
        con = db.connect(":memory:")
        news.ensure(con)
        now = int(time.time())
        news.save_items(con, [{"title": "健策（3653）接單滿載，嘉澤也受惠", "src": "s", "url": "https://x/1", "ts": now - 60}],
                        "t:連接器")
        for d, n in (("2026-12-10", 2), ("2026-12-11", 3), ("2026-12-14", 12)):
            con.execute("INSERT INTO news_count VALUES (?,?,?)", (d, "t:連接器", n))
        con.execute("INSERT INTO mops VALUES ('2099-01-01','17:00','3653','健策','董事會決議')")
        con.execute("INSERT INTO revenue VALUES ('2026-11','3653','健策',30,5,40,35)")
        M = {"names": {"3653": "健策", "3533": "嘉澤", "1101": "台泥"},
             "S": {c: {"val": [2e8]} for c in ("3653", "3533", "1101")}}
        cfg = {"themes": {"連接器": ["3653", "3533", "1101"]}, "holdings": []}
        rot = {"themes": [{"name": "連接器", "rank": 14, "r1": -0.5}], "rs": {"3653": 90}}
        out = news.build(con, cfg, M, rot)
        t = out["themes"]["連接器"]
        self.assertEqual(t["n"], 12)
        self.assertEqual(t["ratio"], 4.8)
        self.assertEqual(t["items"][0][4], ["3653", "3533"])
        self.assertEqual(out["rising"][0][:4], ["連接器", 12, 4.8, 14])
        self.assertIn("3533", out["stocks"])
        self.assertEqual(out["mops"]["3653"][0][2], "董事會決議")
        self.assertEqual(out["revenue"]["3653"][3], 40)
        scr = news.revenue_screen(M, out["revenue"], rot["rs"])
        self.assertEqual(scr["lists"][2]["rows"][0]["code"], "3653")


if __name__ == "__main__":
    unittest.main()


class UsYahoo(unittest.TestCase):
    def test_chart(self):
        from core import sources
        js = {"chart": {"result": [{"meta": {"gmtoffset": -18000},
                                    "timestamp": [1765549800, 1765809000, 1765895400],
                                    "indicators": {"quote": [{"close": [10.5, None, 11.25],
                                                              "volume": [100, 50, None]}]}}]}}
        rows = sources.parse_yahoo_chart(js)
        self.assertEqual([r["close"] for r in rows], [10.5, 11.25])
        self.assertEqual(rows[0]["date"], "2025-12-12")
        self.assertEqual(rows[-1]["volume"], 0.0)
        self.assertEqual(sources.parse_yahoo_chart({"chart": {"result": None}}), [])


class EtfRefetch(unittest.TestCase):
    def test_clears_recent_marks_once(self):
        from core import db, update
        con = db.connect(":memory:")
        today = update.now_tpe().date()
        old = (today - __import__("datetime").timedelta(days=200)).isoformat()
        for d in (today.isoformat(), old):
            db.mark_day(con, "quotes", d, "tse", "ok")
        msgs = []
        update.refetch_for_etfs(con, "quotes", "quotes", 90, msgs.append)
        self.assertIsNone(db.day_status(con, "quotes", today.isoformat(), "tse"))
        self.assertEqual(db.day_status(con, "quotes", old, "tse"), "ok")
        db.mark_day(con, "quotes", today.isoformat(), "tse", "ok")
        update.refetch_for_etfs(con, "quotes", "quotes", 90, msgs.append)
        self.assertEqual(db.day_status(con, "quotes", today.isoformat(), "tse"), "ok")


class Watch(unittest.TestCase):
    def test_items(self):
        from core import watch
        n = 30
        c = [10.0] * (n - 1) + [9.0]
        s = {"c": c, "pct": [0.0] * (n - 1) + [-10.0], "v": [100] * (n - 1) + [1000],
             "f": [None, -1, -2, -3], "t": [1, 1, 0, 1], "mf": [1000, 1000, 1000, 1000, 1000, 1200],
             "sb": [None] * 6}
        M = {"S": {"1234": s}, "E": {}, "weeks": {"1234": [["a", 30.0], ["b", 29.5]]}, "dates": ["d"] * n}
        texts = [t[1] for t in watch.items_for(M, "1234", [["2026-12-14", "", "公告"]], ["2026-11", 1, 0, -30, 0, False], "2026-12-12")]
        for want in ("跌破 20 日均線", "大跌 10.0%", "外資連賣 3 天", "融資 5 天增加 20%", "大戶上週減少 0.50%", "重大訊息：公告", "年減 30%", "20 日均量的 10.0 倍"):
            self.assertTrue(any(want in t for t in texts), want)
        self.assertEqual(watch.items_for(M, "9999"), [("warn", "沒有這檔的行情資料")])


class HoldingsCost(unittest.TestCase):
    def test_codes_shares_cost(self):
        import tracker
        h = tracker.parse_holdings("2330:1000:580, 0050, AAPL:US:10:190.5\n2317")
        self.assertEqual(h[0], {"code": "2330", "name": "2330", "shares": 1000.0, "cost": 580.0})
        self.assertEqual(h[1], {"code": "0050", "name": "0050"})
        self.assertEqual(h[2]["market"], "US")
        self.assertEqual((h[2]["shares"], h[2]["cost"]), (10.0, 190.5))
        self.assertEqual(h[3], {"code": "2317", "name": "2317"})

    def test_json(self):
        import tracker
        h = tracker.parse_holdings('[{"code": "2330", "shares": "1,000", "cost": 580}]')
        self.assertEqual((h[0]["shares"], h[0]["cost"]), (1000.0, 580.0))


class ExDividend(unittest.TestCase):
    def test_both_markets(self):
        from core import news
        twse = [{"Date": "1151214", "Code": "2330", "Name": "台積電", "Exdividend": "息",
                 "CashDividend": "5.000000", "StockDividendRatio": ""},
                {"Date": "", "Code": "1234", "Name": "X", "Exdividend": "息"}]
        tpex = [{"ExRrightsExDividendDate": "1151210", "SecuritiesCompanyCode": "1234", "CompanyName": "示範",
                 "ExRrightsExDividend": "除權", "CashDividend": "0", "StockDividendRatio": "0.05"}]
        a, b = news.parse_exdiv(twse), news.parse_exdiv(tpex)
        self.assertEqual(len(a), 1)
        self.assertEqual(a[0], {"date": "2026-12-14", "code": "2330", "name": "台積電", "kind": "息",
                                "cash": 5.0, "stock": None})
        self.assertEqual(b[0]["date"], "2026-12-10")
        self.assertEqual(b[0]["kind"], "權")
        self.assertIsNone(b[0]["cash"])
        self.assertEqual(b[0]["stock"], 0.05)

    def test_store_and_list(self):
        import sqlite3
        from core import news
        con = sqlite3.connect(":memory:")
        news.ensure(con)
        con.execute("INSERT INTO exdiv VALUES ('2099-01-05','2317','鴻海','息',5.3,NULL)")
        con.execute("INSERT INTO exdiv VALUES ('2000-01-05','2330','台積電','息',4.0,NULL)")
        self.assertEqual(news.exdiv_list(con), [["2099-01-05", "2317", "鴻海", "息", 5.3, None]])


class KSignal(unittest.TestCase):
    @staticmethod
    def _rows(tail, start=100, step=-1.5):
        rows, p = [], start
        for _ in range(30):
            rows.append([p, p + 1, p - 2, p - 1.5] if step < 0 else [p, p + 2, p - 1, p + 1.5])
            p += step
        return rows + [[a + p - start + 100 for a in r] for r in tail]

    def test_morning_star(self):
        from core import ksignal
        p = 55.0
        rows = self._rows([])
        rows += [[p, p + 0.5, p - 6, p - 5.5], [p - 7, p - 6.5, p - 7.8, p - 7.2], [p - 6.8, p - 1.5, p - 7, p - 2]]
        o, h, l, c = ([r[k] for r in rows] for k in range(4))
        self.assertIn("morning", ksignal.patterns(o, h, l, c)[-1])

    def test_signals_text(self):
        from core import ksignal
        p = 55.0
        rows = self._rows([])
        rows += [[p, p + 0.5, p - 6, p - 5.5], [p - 7, p - 6.5, p - 7.8, p - 7.2], [p - 6.8, p - 1.5, p - 7, p - 2]]
        s = {k: [r[n] for r in rows] for n, k in enumerate("ohlc")}
        s["v"] = [1000] * len(rows)
        dates = [f"2026-01-{i + 1:02d}" if i < 31 else f"2026-02-{i - 30:02d}" for i in range(len(rows))]
        sig = ksignal.signals(s, dates)
        self.assertTrue(any(t == "up" and "晨星" in x for t, x in sig), sig)


class ShortHistory(unittest.TestCase):
    """The first runs (or a run after a source outage) may have only a few
    trading days; the page must still build."""

    @staticmethod
    def _M(n):
        from core import market  # noqa: F401
        S, names = {}, {}
        for k, code in enumerate(["2330", "2317", "1234"]):
            c = [100.0 + k + i for i in range(n)]
            S[code] = {"o": c[:], "h": [x + 1 for x in c], "l": [x - 1 for x in c], "c": c, "v": [1000] * n,
                       "val": [5e8] * n, "pct": [None] + [1.0] * (n - 1),
                       "f": [10] * n, "t": [5] * n, "d": [0] * n, "mf": [None] * n, "ms": [None] * n,
                       "sb": [None] * n, "ss": [None] * n}
            names[code] = "n" + code
        return {"dates": [f"2026-12-{i + 1:02d}" for i in range(n)], "fdates": [f"2026-12-{i + 1:02d}" for i in range(n)],
                "S": S, "E": {}, "names": names, "mkt": {}, "ind": {}, "qfii": {}, "qfii_date": None,
                "weeks": {}, "week_dates": []}

    def test_rotation_fewer_days_than_grid(self):
        from core import rotation
        R = rotation.build(self._M(5), {"themes": {"g": ["2330", "2317", "1234"]}})
        self.assertEqual(len(R["themes"][0]["dranks"]), 5)
        self.assertEqual(len(R["dates"]), 5)

    def test_screens_one_day(self):
        from core import market
        keys = [s["key"] for s in market.screens(self._M(1))]
        self.assertIn("tech", keys)


class RevenueScreen(unittest.TestCase):
    def test_high_without_yoy(self):
        from core import news
        M = {"S": {"2330": {"val": [5e8]}, "1234": {"val": [5e8]}}}
        rev = {"2330": ["2026-11", 10.0, None, None, None, 1], "1234": ["2026-11", 5.0, 1.0, 25.0, 3.0, 1]}
        scr = news.revenue_screen(M, rev, {"1234": 85})
        high = [x for x in scr["lists"] if "創新高" in x["title"]][0]["rows"]
        self.assertEqual({r["code"] for r in high}, {"2330", "1234"})
        self.assertNotIn("None", high[0]["m"] + high[1]["m"])


class BareUsTicker(unittest.TestCase):
    def test_letters_only_code_is_us(self):
        import tracker
        h = tracker.parse_holdings("2330:1000:580,AAPL,BRK.B:US:2:400,0050,00679B:1000:30")
        self.assertEqual([x.get("market", "TW") for x in h], ["TW", "US", "US", "TW", "TW"])
        self.assertEqual(h[1], {"code": "AAPL", "name": "AAPL", "market": "US"})
        self.assertEqual(h[4]["shares"], 1000.0)


class FlowPatterns(unittest.TestCase):
    def _m(self):
        from core import market
        n = 30
        dates = [f"2026-11-{i + 1:02d}" for i in range(n)]

        def stock(cl, inst, mf, vol=5000):
            return {"o": cl, "h": cl, "l": cl, "c": cl, "v": [vol] * n, "val": [vol * 1000 * x for x in cl],
                    "pct": [0] * n, "f": inst, "t": [0] * n, "d": [0] * n, "mf": mf, "ms": [0] * n,
                    "sb": [None] * n, "ss": [None] * n}
        flat = [100 - i * 0.1 for i in range(n)]
        rise = [100 * 1.015 ** i for i in range(n)]
        S = {"2330": stock(flat, [0] * 20 + [100, 200, 300, 400, 500, 600, 700, 800, 900, 1000],
                           [5000 - i * 20 for i in range(n)]),
             "2317": stock(rise, [0] * n, [3000] * n),
             "1234": stock(flat, [0] * n, [3000] * n),
             # 融資推升的飆股：漲得快、法人沒買、融資一直增加（像 12 月的資安股）
             "0050": stock([100 * 1.03 ** i for i in range(n)], [0] * n, [1000 + i * 100 for i in range(n)])}
        return market, {"S": S, "dates": dates, "fdates": dates, "names": {c: c for c in S}}

    def test_patterns(self):
        market, M = self._m()
        A, B, C = market.flow_patterns(M)
        self.assertEqual([r["code"] for r in A], ["2330"])
        self.assertEqual([r["code"] for r in B], ["2317"])
        self.assertIn("融資 -200 張", A[0]["m"])
        # 飆股清單不限是誰在買：融資推升的那檔也在，漲最多的排前面
        self.assertEqual([r["code"] for r in C], ["0050", "2317"])
        self.assertIn("融資大增", C[0]["m"])
        self.assertNotIn("融資大增", C[1]["m"])

    def test_screen_section(self):
        market, M = self._m()
        sec = market.screens({**M, "week_dates": [], "weeks": {}})[0]
        self.assertEqual(sec["key"], "pattern")
        self.assertEqual(len(sec["lists"]), 3)


class Fund(unittest.TestCase):
    def test_parsers(self):
        from core import fund
        tw = {"stat": "OK", "fields": ["證券代號", "證券名稱", "收盤價", "殖利率(%)", "股利年度", "本益比", "股價淨值比", "財報年/季"],
              "data": [["2330", "台積電", "1000.00", "1.50", 114, "20.50", "6.00", "115/3"],
                       ["1234", "虧損", "10.00", "0.00", 114, "-", "0.80", "115/3"]]}
        r = fund.parse_twse_pe(tw)
        self.assertEqual(r["2330"]["pe"], 20.5)
        self.assertEqual(r["2330"]["fq"], "115Q3")
        self.assertIsNone(r["1234"]["pe"])
        tp = {"tables": [{"fields": ["股票代號", "公司名稱", "本益比", "每股股利", "股利年度", "殖利率(%)", "股價淨值比", "財報年/季"],
                          "data": [["2317", "示範", "11.33", "0.5", 114, "0.96", "1.60", "115Q3"]]}]}
        self.assertEqual(fund.parse_tpex_pe(tp)["2317"]["pe"], 11.33)
        html_ = ("<table class='hasBorder'><tr><th>公司代號</th><th>公司名稱</th><th>營業收入</th><th>基本每股盈餘（元）</th></tr>"
                 "<tr><td>2330</td><td>示範</td><td>1,000</td><td>78.75</td></tr>"
                 "<tr><td>1234</td><td>示範</td><td>10</td><td>-0.50</td></tr></table>")
        self.assertEqual(fund.parse_mops_eps(html_), {"2330": 78.75, "1234": -0.5})

    def test_seasons_and_single(self):
        import datetime as dt
        from core import fund
        self.assertEqual(fund.seasons_for(dt.date(2026, 12, 14)), ((115, 3), (115, 2)))
        self.assertEqual(fund.seasons_for(dt.date(2027, 2, 1)), ((115, 3), (115, 2)))
        self.assertEqual(fund.seasons_for(dt.date(2027, 4, 10)), ((115, 4), (115, 3)))
        self.assertEqual(fund.seasons_for(dt.date(2027, 6, 1)), ((116, 1), None))
        self.assertEqual(fund.single_quarter({"2330": 78.75, "1234": 1.0}, {"2330": 49.33}, 3), {"2330": 29.42})
        self.assertEqual(fund.single_quarter({"2330": 20.0}, {}, 1), {"2330": 20.0})


class FundEdge(unittest.TestCase):
    def test_numbers(self):
        from core import fund
        self.assertEqual(fund._f("(0.12)"), -0.12)
        self.assertEqual(fund._f("-1,234.50"), -1234.5)
        self.assertIsNone(fund._f("\xa0"))
        self.assertIsNone(fund._f("-"))
        self.assertIsNone(fund._f("nan"))
        self.assertIsNone(fund._f(None))

    def test_short_rows(self):
        from core import fund
        tw = {"stat": "OK", "fields": ["證券代號", "證券名稱", "收盤價", "殖利率(%)", "股利年度", "本益比", "股價淨值比", "財報年/季"],
              "data": [["2330", "示範", "1000.00", "1.50", 114, "20.50"], []]}
        self.assertEqual(fund.parse_twse_pe(tw), {"2330": {"pe": 20.5, "dy": 1.5, "pb": None, "fq": ""}})

    def test_mops_edge(self):
        from core import fund
        html_ = ('<table class="hasBorder"><thead><tr><th colspan="3">示範標題</th></tr></thead>'
                 "<tr><th>公司代號</th><th>公司名稱</th><th>基本每股盈餘（元）</th></tr>"
                 "<tr><td>2330</td><td>示範</td><td>(1.25)</td></tr>"
                 "<tr><th>公司代號</th><th>公司名稱</th><th>基本每股盈餘（元）</th></tr>"
                 "<tr><td>2317</td><td>示範</td><td>&nbsp;</td></tr>"
                 "<tr><td>1234A</td><td>示範</td><td>1,002.50</td></tr></table>"
                 "<table class='hasBorder'><tr><th>公司代號</th><th>公司名稱</th><th>基本每股盈餘</th></tr>"
                 "<tr><td> 2317 </td><td>示範保險</td><td>0.63</td></tr></table>")
        self.assertEqual(fund.parse_mops_eps(html_), {"2330": -1.25, "1234A": 1002.5, "2317": 0.63})

    def _con(self):
        import sqlite3
        from core import fund
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE quotes (date TEXT)")
        con.execute("INSERT INTO quotes VALUES ('2026-12-14')")
        fund.ensure(con)
        return con

    def test_step_pe_keeps_other_market(self):
        from core import fund, net
        con = self._con()
        con.execute("INSERT INTO pe VALUES ('2026-12-11','1234',10,1,1,'115Q3')")
        con.execute("INSERT INTO pe VALUES ('2026-12-11','2317',12,1,1,'115Q3')")
        tw = {"stat": "OK", "fields": ["證券代號", "證券名稱", "收盤價", "殖利率(%)", "股利年度", "本益比", "股價淨值比", "財報年/季"],
              "data": [["2330", "示範", "1000.00", "1.50", 114, "20.50", "6.00", "115/3"]]}
        orig = net.get_json
        net.get_json = lambda url, **kw: tw if "twse" in url else {"tables": []}
        try:
            with self.assertRaises(net.FetchError):
                fund.step_pe(con, {}, lambda m: None)
            self.assertEqual({r[0] for r in con.execute("SELECT code FROM pe")}, {"1234", "2317", "2330"})
            net.get_json = lambda url, **kw: tw if "twse" in url else {"tables": [{
                "fields": ["股票代號", "公司名稱", "本益比", "殖利率(%)", "股價淨值比", "財報年/季"],
                "data": [["2317", "示範", "11.00", "1.0", "1.5", "115Q3"]]}]}
            fund.step_pe(con, {}, lambda m: None)
            self.assertEqual({r[0] for r in con.execute("SELECT code FROM pe")}, {"2317", "2330"})
        finally:
            net.get_json = orig

    def test_eps_q4_and_fallback(self):
        import datetime as dt
        from core import fund, net
        con = self._con()
        rows = [(115, 2, "2330", 30.0), (115, 3, "2330", 50.0), (115, 4, "2330", 72.0), (115, 4, "1234", 1.0)]
        con.executemany("INSERT INTO eps VALUES (?,?,?,?,'x')", rows)
        F = fund.load(con)
        self.assertEqual((F["q_label"], F["q"]), ("115Q4", {"2330": 22.0}))
        # 第四季抓不到：不刪前面的季，load 退回第三季
        con.execute("DELETE FROM eps WHERE season=4")
        orig_get, orig_today = net.get, fund._tpe_today
        net.get = lambda *a, **kw: b"<html></html>"
        fund._tpe_today = lambda: dt.date(2027, 4, 10)
        try:
            with self.assertRaises(net.FetchError):
                fund.step_eps(con, {}, lambda m: None)
        finally:
            net.get, fund._tpe_today = orig_get, orig_today
        F = fund.load(con)
        self.assertEqual((F["q_label"], F["q"]), ("115Q3", {"2330": 20.0}))

    def test_eps_q1_and_empty(self):
        from core import fund
        con = self._con()
        self.assertEqual(fund.load(con), {"pe": {}, "pe_date": None, "q": {}, "q_label": None})
        con.execute("INSERT INTO eps VALUES (116,1,'2330',12.5,'x')")
        self.assertEqual(fund.load(con)["q"], {"2330": 12.5})

    def test_fund_of_uses_pe_date_price(self):
        from core import market
        s = {"c": [100.0, 110.0]}
        M = {"S": {"2330": s}, "E": {}, "dates": ["2026-12-11", "2026-12-14"],
             "fund": {"pe": {"2330": [20.0, 1.0, 2.0, "115Q3"]}, "pe_date": "2026-12-11",
                      "q": {"2330": 2.5}, "q_label": "115Q3"}}
        f = market.fund_of(M, "2330")
        self.assertEqual(f["ttm"], 5.0)       # 100 / 20，不是最新價 110 / 20
        self.assertEqual(f["fpe"], 11.0)      # 110 / (2.5 × 4)
