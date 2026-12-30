"""SQLite storage and the price-file importer.

The rest of the program only reads the `packs` and `prices` tables, so another
data source (such as the Medicines Agency's LMS files) only needs its own
import function here.
"""
import re
import sqlite3
from datetime import date, datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS packs (
    vnr TEXT PRIMARY KEY, atc TEXT, name TEXT, strength TEXT, form TEXT,
    firm TEXT, pack TEXT, units REAL);
CREATE INDEX IF NOT EXISTS packs_product ON packs (name, strength, form);
CREATE INDEX IF NOT EXISTS packs_atc ON packs (atc);
CREATE TABLE IF NOT EXISTS prices (
    vnr TEXT, start TEXT, price REAL, PRIMARY KEY (vnr, start)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS periods (start TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS substitutes (
    vnr TEXT PRIMARY KEY, period TEXT NOT NULL, grp TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS substitutes_grp ON substitutes (grp);
CREATE TABLE IF NOT EXISTS imported (url TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS medicines (
    id INTEGER PRIMARY KEY, vnr TEXT NOT NULL, per_day REAL NOT NULL,
    units_left REAL NOT NULL, counted_on TEXT NOT NULL, email TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS sent (key TEXT PRIMARY KEY);
"""

# The dispensing fee with VAT. It is part of what people pay, and of the prices on
# medicinpriser.dk, but it is not in the spreadsheet.
FEE_KR = 10
VERSION = 1     # 1: prices include the fee

COLUMNS = ["ATC", "Lægemiddel", "Varenummer", "Pakning", "Styrke", "Form", "Firma", "Indikator"]
SHEETS = ["Medicinpriser data", "DATA"]    # current name, and the one used in 2022
_UNITS = re.compile(
    r"^\s*(?:(\d+)\s*x\s*)?(\d+)\s*(?:\(\s*\d+\s*x\s*\d+\s*\)\s*)?(?:stk|doser|dosis)\b", re.I)


def connect(path):
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    if db.execute("PRAGMA user_version").fetchone()[0] < VERSION:
        # Prices are quick to fetch again. The person's own medicines are kept.
        with db:
            for table in ("prices", "periods", "imported"):
                db.execute(f"DELETE FROM {table}")
            db.execute(f"PRAGMA user_version = {VERSION}")
    return db


def parse_units(pack):
    """Tablets or doses in a pack: '3 x 100 stk.' -> 300. None if not countable."""
    m = _UNITS.match(str(pack or ""))
    if not m:
        return None
    return float(int(m[1] or 1) * int(m[2])) or None


def normalise_vnr(value):
    return str(value).strip().zfill(6)


def _period(header):
    """'20220110' -> '2022-01-10'; None for columns that are not a price period."""
    if isinstance(header, (datetime, date)):
        return header.strftime("%Y-%m-%d")
    text = str(header or "").strip()
    if not re.fullmatch(r"\d{8}", text):
        return None
    return datetime.strptime(text, "%Y%m%d").date().isoformat()


def import_excel(db, path):
    """Load the 14-day price spreadsheet from eSundhed / Sundhedsdatabank."""
    import openpyxl

    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    sheet = next((s for s in SHEETS if s in book.sheetnames), None)
    if sheet is None:
        raise ValueError(f"No sheet named {' or '.join(SHEETS)} in {path}; found {book.sheetnames}")
    rows = book[sheet].iter_rows(values_only=True)
    header = list(next(rows))
    missing = [c for c in COLUMNS if c not in header]
    if missing:
        raise ValueError(f"Missing columns in {path}: {missing}")
    at = {c: header.index(c) for c in COLUMNS}
    periods = [(i, p) for i, h in enumerate(header) if (p := _period(h))]
    if not periods:
        raise ValueError(f"No price periods (columns such as 20220110) in {path}")

    packs, prices = [], []
    for row in rows:
        # AUP is the retail price. The file also holds AIP (the pharmacy's own
        # purchase price), which must never be mixed in.
        row += (None,) * (len(header) - len(row))  # trailing empty cells are left out
        if row[at["Indikator"]] != "AUP":
            continue
        vnr = normalise_vnr(row[at["Varenummer"]])
        text = {c: str(row[at[c]] or "").strip() for c in COLUMNS}
        packs.append((vnr, text["ATC"], text["Lægemiddel"], text["Styrke"], text["Form"],
                      text["Firma"], text["Pakning"], parse_units(text["Pakning"])))
        prices += [(vnr, start, round(row[i] + FEE_KR, 2)) for i, start in periods
                   if isinstance(row[i], (int, float)) and row[i] > 0]
    book.close()
    if not prices:
        raise ValueError(f"No retail prices (AUP) in {path}")
    starts = [p for _, p in periods]
    with db:
        # The file is the full truth for its periods, so replace them entirely.
        db.executemany("DELETE FROM prices WHERE start = ?", [(s,) for s in starts])
        db.executemany("INSERT OR REPLACE INTO packs VALUES (?,?,?,?,?,?,?,?)", packs)
        db.executemany("INSERT OR REPLACE INTO prices VALUES (?,?,?)", prices)
        db.executemany("INSERT OR IGNORE INTO periods VALUES (?)", [(s,) for s in starts])
    return len(packs), starts[0], starts[-1]


def search(db, text):
    """Countable packs matching every word of `text`, those on sale now first."""
    words = text.split()
    where = " AND ".join("(name || ' ' || strength || ' ' || pack) LIKE ?" for _ in words)
    return db.execute(
        f"""SELECT packs.*, (SELECT price FROM prices WHERE vnr = packs.vnr
                 AND start = (SELECT MAX(start) FROM periods)) AS price
            FROM packs WHERE units IS NOT NULL AND {where or '1'}
            ORDER BY price IS NULL, name, strength, units LIMIT 60""",
        [f"%{w}%" for w in words]).fetchall()
