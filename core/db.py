"""SQLite storage. History builds up locally: TDCC only publishes the latest
week, so each weekly run adds one snapshot and the 大戶 trend grows over time."""
import os
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS tdcc (date TEXT, code TEXT, tier INTEGER,
  holders REAL, shares REAL, pct REAL, PRIMARY KEY(date, code, tier));
CREATE TABLE IF NOT EXISTS inst (date TEXT, code TEXT, name TEXT, foreign_net REAL,
  trust_net REAL, dealer_net REAL, total_net REAL, PRIMARY KEY(date, code));
CREATE TABLE IF NOT EXISTS inst_days (date TEXT, market TEXT, status TEXT,
  PRIMARY KEY(date, market));
CREATE TABLE IF NOT EXISTS quotes (date TEXT, code TEXT, market TEXT, name TEXT,
  close REAL, change REAL, pct REAL, value REAL, volume REAL, PRIMARY KEY(date, code));
CREATE TABLE IF NOT EXISTS industry (code TEXT PRIMARY KEY, industry TEXT);
CREATE TABLE IF NOT EXISTS us_daily (symbol TEXT, date TEXT, close REAL, volume REAL,
  PRIMARY KEY(symbol, date));
CREATE TABLE IF NOT EXISTS sector_index (date TEXT, name TEXT, pct REAL, close REAL,
  PRIMARY KEY(date, name));
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS days (kind TEXT, date TEXT, market TEXT, status TEXT,
  PRIMARY KEY(kind, date, market));
CREATE TABLE IF NOT EXISTS margin (date TEXT, code TEXT, fin REAL, fin_chg REAL,
  short REAL, short_chg REAL, PRIMARY KEY(date, code));
CREATE TABLE IF NOT EXISTS sbl (date TEXT, code TEXT, bal REAL, sell REAL, ret REAL,
  PRIMARY KEY(date, code));
CREATE TABLE IF NOT EXISTS qfii (date TEXT, code TEXT, pct REAL, PRIMARY KEY(date, code));
CREATE TABLE IF NOT EXISTS tdcc_sum (date TEXT, code TEXT, holders REAL, big REAL, whale REAL,
  retail REAL, big_holders REAL, PRIMARY KEY(date, code));
CREATE INDEX IF NOT EXISTS quotes_code ON quotes(code, date);
CREATE INDEX IF NOT EXISTS inst_code ON inst(code, date);
"""

QUOTE_EXTRA = ("open", "high", "low")


def connect(path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    con = sqlite3.connect(path, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    have = {r[1] for r in con.execute("PRAGMA table_info(quotes)")}
    for c in QUOTE_EXTRA:
        if c not in have:
            con.execute(f"ALTER TABLE quotes ADD COLUMN {c} REAL")
    con.commit()
    return con


def set_meta(con, k, v):
    con.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (k, str(v)))
    con.commit()


def get_meta(con, k, default=None):
    r = con.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    return r[0] if r else default


def save_tdcc(con, rows):
    con.executemany("INSERT OR REPLACE INTO tdcc VALUES (:date,:code,:tier,:holders,:shares,:pct)", rows)
    con.commit()


def save_inst(con, date, data):
    con.executemany("INSERT OR REPLACE INTO inst VALUES (?,?,?,?,?,?,?)",
                    [(date, c, v["name"], v["foreign"], v["trust"], v["dealer"], v["total"])
                     for c, v in data.items()])
    con.commit()


def mark_inst_day(con, date, market, status):
    con.execute("INSERT OR REPLACE INTO inst_days VALUES (?,?,?)", (date, market, status))
    con.commit()


def inst_day_status(con, date, market):
    r = con.execute("SELECT status FROM inst_days WHERE date=? AND market=?", (date, market)).fetchone()
    return r[0] if r else None


def save_quotes(con, date, rows):
    con.executemany("INSERT OR REPLACE INTO quotes (date, code, market, name, close, change, pct, value,"
                    " volume, open, high, low) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    [(date, r["code"], r["market"], r["name"], r["close"], r["change"],
                      r["pct"], r["value"], r["volume"], r.get("open"), r.get("high"), r.get("low"))
                     for r in rows])
    con.commit()


def day_status(con, kind, date, market):
    r = con.execute("SELECT status FROM days WHERE kind=? AND date=? AND market=?",
                    (kind, date, market)).fetchone()
    return r[0] if r else None


def mark_day(con, kind, date, market, status):
    con.execute("INSERT OR REPLACE INTO days VALUES (?,?,?,?)", (kind, date, market, status))
    con.commit()


def save_margin(con, date, data):
    con.executemany("INSERT OR REPLACE INTO margin VALUES (?,?,?,?,?,?)",
                    [(date, c, v["fin"], v["fin_chg"], v["short"], v["short_chg"]) for c, v in data.items()])
    con.commit()


def save_sbl(con, date, data):
    con.executemany("INSERT OR REPLACE INTO sbl VALUES (?,?,?,?,?)",
                    [(date, c, v["bal"], v["sell"], v["ret"]) for c, v in data.items()])
    con.commit()


def save_qfii(con, date, data):
    con.executemany("INSERT OR REPLACE INTO qfii VALUES (?,?,?)", [(date, c, v) for c, v in data.items()])
    con.commit()


def save_tdcc_sum(con, rows):
    con.executemany("INSERT OR REPLACE INTO tdcc_sum VALUES (:date,:code,:holders,:big,:whale,:retail,"
                    ":big_holders)", rows)
    con.commit()


def prune(con, keep_days=200, keep_weeks=60):
    """Keep the history file small: drop daily rows older than keep_days
    trading days and weekly 集保 summaries older than keep_weeks."""
    for t in ("quotes", "inst", "margin", "sbl", "qfii"):
        ds = [r[0] for r in con.execute(f"SELECT DISTINCT date FROM {t} ORDER BY date DESC")]
        if len(ds) > keep_days:
            con.execute(f"DELETE FROM {t} WHERE date < ?", (ds[keep_days - 1],))
    ws = [r[0] for r in con.execute("SELECT DISTINCT date FROM tdcc_sum ORDER BY date DESC")]
    if len(ws) > keep_weeks:
        con.execute("DELETE FROM tdcc_sum WHERE date < ?", (ws[keep_weeks - 1],))
    con.commit()


def save_industry(con, mapping):
    con.executemany("INSERT OR REPLACE INTO industry VALUES (?,?)", list(mapping.items()))
    con.commit()


def save_us(con, symbol, rows):
    con.executemany("INSERT OR REPLACE INTO us_daily VALUES (?,?,?,?)",
                    [(symbol, r["date"], r["close"], r["volume"]) for r in rows])
    con.commit()


def save_sector_index(con, date, rows):
    con.executemany("INSERT OR REPLACE INTO sector_index VALUES (?,?,?,?)",
                    [(date, r["name"], r["pct"], r["close"]) for r in rows])
    con.commit()
