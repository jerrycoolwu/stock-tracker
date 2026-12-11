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
"""


def connect(path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    con = sqlite3.connect(path, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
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
    con.executemany("INSERT OR REPLACE INTO quotes VALUES (?,?,?,?,?,?,?,?,?)",
                    [(date, r["code"], r["market"], r["name"], r["close"], r["change"],
                      r["pct"], r["value"], r["volume"]) for r in rows])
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
