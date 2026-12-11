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
        self.assertEqual(codes, ["8081"])  # ETF 0050 skipped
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


if __name__ == "__main__":
    unittest.main()
