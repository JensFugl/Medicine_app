import contextlib
import io
import json
import os
import random
import shutil
import subprocess
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

import openpyxl
from fastapi.testclient import TestClient

from medicinpris import __main__ as cli
from medicinpris import download, site, store, substitutes
from medicinpris.advice import StaleData, advise
from medicinpris.message import write
from medicinpris.web import _medicine, create_app

NOW = date(2026, 1, 5)
TODAY = date(2026, 1, 16)            # the Friday before the next period
NEXT = NOW + timedelta(days=14)


def make_db(prices, path=":memory:"):
    """prices: {vnr: (units, {start: price})}. All packs officially replace each other."""
    db = store.connect(path)
    unittest.addModuleCleanup(db.close)
    for vnr, (units, series) in prices.items():
        db.execute("INSERT INTO packs VALUES (?,?,?,?,?,?,?,?)",
                   (vnr, "X01", f"Med{vnr}", "10 mg", "tabletter", "F", f"{units} stk.", units))
        for start, price in series.items():
            db.execute("INSERT INTO prices VALUES (?,?,?)", (vnr, start.isoformat(), price))
            db.execute("INSERT OR IGNORE INTO periods VALUES (?)", (start.isoformat(),))
        db.execute("INSERT INTO substitutes VALUES (?,?,'g')", (vnr, NOW.isoformat()))
    db.commit()
    return db


def ask(db, left, vnr="000001", today=TODAY, **kw):
    return advise(db, vnr, 1, left, today, today, **kw)


class Units(unittest.TestCase):
    def test_parse(self):
        for text, want in {"100 stk. (blister)": 100, "3 x 112 stk.": 336, "120 doser": 120,
                           "100 (2 x 50) stk.": 100, "200 doser (2 x 100)": 200, "98 stk": 98, "4 x 1 dosis": 4,
                           "5 ml": None, "1.000 IE (6 eng. sp.)": None,
                           "11 + 42 stk. (blister)": None, None: None}.items():
            self.assertEqual(store.parse_units(text), want, text)


class Decisions(unittest.TestCase):
    def test_buys_early_before_rise(self):
        a = ask(make_db({"000001": (100, {NOW: 100, NEXT: 300})}), 60)
        self.assertEqual((a.action, a.saving), ("buy_early", 200))

    def test_no_early_buy_when_well_stocked_or_saving_small(self):
        self.assertEqual(ask(make_db({"000001": (100, {NOW: 100, NEXT: 300})}), 100).action, "nothing")
        self.assertEqual(ask(make_db({"000001": (100, {NOW: 100, NEXT: 149})}), 60).action, "nothing")

    def test_waits_only_with_enough_left(self):
        db = make_db({"000001": (100, {NOW: 300, NEXT: 100})})
        self.assertEqual(ask(db, 6).action, "wait")     # 3 days to go plus 3 spare
        self.assertEqual(ask(db, 5).action, "buy")
        self.assertIn("ikke nok til at vente", write(ask(db, 5))[1])

    def test_no_next_ignores_coming_price(self):
        db = make_db({"000001": (100, {NOW: 300, NEXT: 100})})
        self.assertEqual(ask(db, 10, use_next=False).action, "buy")

    def test_running_low_threshold(self):
        db = make_db({"000001": (100, {NOW: 100})})
        self.assertEqual(ask(db, 21).action, "buy")
        self.assertEqual(ask(db, 22).action, "nothing")

    def test_picks_cheapest_per_tablet_within_stock_limit(self):
        db = make_db({"000001": (30, {NOW: 60}), "000002": (100, {NOW: 90}),
                      "000003": (500, {NOW: 100})})
        self.assertEqual(ask(db, 10).pack["vnr"], "000002")

    def test_only_official_substitutes_cross_brands(self):
        db = make_db({"000001": (30, {NOW: 100}), "000002": (100, {NOW: 200}),
                      "000003": (100, {NOW: 90}), "000004": (100, {NOW: 10})})
        db.execute("DELETE FROM substitutes")
        self.assertEqual(ask(db, 10).pack["vnr"], "000001")     # nothing known: own brand only
        # 2 is a bigger pack of the person's own product, and 3 officially replaces it.
        db.execute("UPDATE packs SET name = 'Own' WHERE vnr IN ('000001', '000002')")
        self.assertEqual(ask(db, 10).pack["vnr"], "000002")
        for vnr, grp in (("000001", "a"), ("000002", "b"), ("000003", "b"), ("000004", "c")):
            db.execute("INSERT INTO substitutes VALUES (?,?,?)", (vnr, NOW.isoformat(), grp))
        self.assertEqual(ask(db, 10).pack["vnr"], "000003")
        db.execute("UPDATE substitutes SET period = '2020-01-06'")      # an old list is not used
        self.assertEqual(ask(db, 10).pack["vnr"], "000002")

    def test_packs_with_and_without_inhaler_are_not_mixed(self):
        db = make_db({"000001": (30, {NOW: 300}), "000002": (30, {NOW: 200}),
                      "000003": (30, {NOW: 50}), "000004": (90, {NOW: 550}),
                      "000005": (90, {NOW: 90})})
        db.execute("UPDATE packs SET name = 'Own' WHERE vnr IN ('000001', '000002', '000004')")
        db.execute("UPDATE packs SET pack = '30 stk. + inhalator' WHERE vnr = '000001'")
        for vnr, grp in (("000001", "kit"), ("000002", "loose"), ("000003", "loose"),
                         ("000004", "big"), ("000005", "big")):
            db.execute("UPDATE substitutes SET grp = ? WHERE vnr = ?", (grp, vnr))
        self.assertEqual({p["name"] for p, _ in ask(db, 10).options}, {"Own"})
        self.assertEqual(ask(db, 10, "000002").pack["vnr"], "000005")

    def test_high_price_is_flagged(self):
        old = {NOW - timedelta(days=14 * i): 100 for i in range(1, 11)}
        a = ask(make_db({"000001": (100, {**old, NOW: 200})}), 10)
        self.assertTrue(a.high)
        self.assertIn("mindre pakning", write(a)[1])

    def test_unavailable_medicine_still_warns(self):
        a = ask(make_db({"000001": (100, {NEXT: 100}), "000009": (1, {NOW: 1})}), 0,
                today=NEXT)
        self.assertEqual(a.pack["vnr"], "000001")
        db = make_db({"000001": (100, {NOW - timedelta(days=14): 100})})
        db.execute("INSERT INTO periods VALUES (?)", (NOW.isoformat(),))
        self.assertIn("ingen aktuel pris", write(ask(db, 5))[1])

    def test_expired_prices_are_refused(self):
        db = make_db({"000001": (100, {NOW: 100})})
        ask(db, 5, today=NOW + timedelta(days=13))
        with self.assertRaises(StaleData):
            ask(db, 5, today=NOW + timedelta(days=14))

    def test_stock_is_counted_down(self):
        db = make_db({"000001": (100, {NOW: 100})})
        self.assertEqual(advise(db, "000001", 2, 60, TODAY - timedelta(days=10), TODAY).days_left, 20)


class Download(unittest.TestCase):
    def test_finds_the_single_link(self):
        page = '<a href="https://cdn.example/1/medicinpriser-udgivet-21122026.xlsx">x</a>'
        self.assertTrue(download.find_link(page + page).endswith("21122026.xlsx"))
        for bad in ("", page + page.replace("2026", "2025"), page.replace("https", "http")):
            with self.assertRaises(ValueError):
                download.find_link(bad)


class Substitutes(unittest.TestCase):
    def test_asks_once_per_group_and_retries_only_what_failed(self):
        db = make_db({f"{n:06}": (100, {NOW: 100}) for n in range(1, 101)})
        db.execute("DELETE FROM substitutes")
        asked = []

        def lookup(vnr):
            asked.append(vnr)
            tens = int(vnr) // 10
            return None if tens == 3 else {f"{tens * 10 + n:06}" for n in range(10)}

        with mock.patch.object(substitutes, "lookup", lookup):
            self.assertEqual(substitutes.update(db), 10)
            self.assertLess(len(asked), 100)
            asked.clear()
            self.assertEqual(substitutes.update(db), 10)
            self.assertEqual(len(asked), 10)
        groups = db.execute("SELECT COUNT(DISTINCT grp) FROM substitutes").fetchone()[0]
        self.assertEqual(groups, 10)

    def test_old_databases_reload_prices_but_keep_medicines(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "m.db")
            db = make_db({"000001": (100, {NOW: 100})}, path)
            db.execute("INSERT INTO medicines VALUES (1, '000001', 1, 10, '2026-01-01', '')")
            db.execute("PRAGMA user_version = 0")
            db.commit()
            with contextlib.closing(store.connect(path)) as again:
                count = lambda table: again.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                self.assertEqual((count("prices"), count("medicines")), (0, 1))
            db.close()


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def test_import_uses_retail_price_only_and_replaces(self):
        path = os.path.join(self.dir, "p.xlsx")
        db = store.connect(":memory:")
        self.addCleanup(db.close)
        for price, sheet in ((100, "DATA"), (None, "Medicinpriser data")):
            book = openpyxl.Workbook()
            book.active.title = sheet
            book.active.append(store.COLUMNS + ["20260105"])
            for kind, value in (("AIP", 50), ("AUP", price), ("AUP_pr_DDD", 1)):
                book.active.append(["X01", "Med", 1, "100 stk.", "10 mg", "tabletter", "F", kind, value])
            book.active.append(["X01", "Med", 2, "50 stk.", "10 mg", "tabletter", "F", "AUP", 80])
            book.active.append(["X01", "Old", 3, "50 stk.", "10 mg", "tabletter", "F", "AUP"])
            book.save(path)
            store.import_excel(db, path)
            got = [tuple(r) for r in db.execute("SELECT * FROM prices WHERE vnr='000001'")]
            self.assertEqual(got, [("000001", "2026-01-05", 110.0)] if price else [])

    def run_check(self, *extra):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(out):
            code = cli.main(["--db", self.db, "check", "--date", TODAY.isoformat(), *extra])
        return code, out.getvalue()

    def test_sends_once_and_survives_a_bad_entry(self):
        self.db = os.path.join(self.dir, "t.db")
        db = make_db({"000001": (100, {NOW: 100})}, self.db)
        for vnr, email in (("999999", "a@example.com"), ("000001", "a@example.com"), ("000001", "")):
            db.execute("INSERT INTO medicines (vnr, per_day, units_left, counted_on, email) "
                       "VALUES (?, 1, 10, ?, ?)", (vnr, TODAY.isoformat(), email))
        db.commit()
        env = {"SMTP_USER": "u", "SMTP_PASSWORD": "p"}
        with mock.patch.object(cli, "send_mail") as send, mock.patch.dict(os.environ, env):
            self.assertIn("PREVIEW", self.run_check()[1])
            send.assert_not_called()
            code, out = self.run_check("--send")
            self.assertEqual(code, 1)
            self.assertIn("Unknown varenummer 999999", out)
            self.assertIn("no email address", out)
            self.assertIn("already sent", self.run_check("--send")[1])
            send.assert_called_once()


class Page(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "t.db")
        self.today = TODAY
        make_db({"000001": (100, {NOW: 100}), "000002": (50, {NOW: 40})}, self.path)
        self.web = TestClient(create_app(self.path, lambda: self.today), base_url="http://localhost")

    def add(self, **kw):
        return self.web.post("/api/medicines", json={"vnr": "000001", "per_day": 1, "left": 10} | kw)

    def only(self):
        [m] = self.web.get("/api/medicines").json()
        return m

    def test_add_buy_change_remove(self):
        self.assertEqual(self.add().status_code, 201)
        m = self.only()
        self.assertEqual((m["advice"]["action"], m["advice"]["best"]["vnr"]), ("buy", "000002"))
        self.today += timedelta(days=2)
        url = f"/api/medicines/{m['id']}"
        self.assertEqual(self.web.post(url + "/bought", json={"vnr": "000002", "packs": 2}).status_code, 204)
        self.assertEqual((self.only()["left"], self.only()["advice"]["action"]), (108, "nothing"))
        self.web.put(url, json={"per_day": 2, "left": 60, "email": "a@example.com"})
        self.assertEqual((self.only()["days_left"], self.only()["email"]), (30, "a@example.com"))
        self.web.delete(url)
        self.assertEqual(self.web.get("/api/medicines").json(), [])
        self.assertEqual(self.web.delete(url).status_code, 404)

    def test_weekly_dose_keeps_whole_days(self):
        self.add(per_day=1 / 7, left=4)
        self.assertEqual(self.only()["days_left"], 28)
        self.today += timedelta(days=7)
        self.assertEqual(self.only()["days_left"], 21)

    def test_expired_prices_still_show_stock(self):
        self.add(left=60)
        self.today = NOW + timedelta(days=20)
        self.assertFalse(self.web.get("/api/status").json()["valid"])
        self.assertIsNone(self.only()["advice"])
        self.assertEqual(self.only()["days_left"], 51)

    def test_rejects_bad_input_and_other_sites(self):
        for bad in ({"per_day": 0}, {"left": -1}, {"email": "x"}, {"vnr": "999999"}):
            self.assertIn(self.add(**bad).status_code, (400, 422), bad)
        self.assertEqual(self.web.post("/api/update", headers={"Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(self.web.get("/api/medicines", headers={"Host": "evil.example"}).status_code, 400)



SAME_IN_BROWSER = """
const { readData, describe } = require(process.argv[1]);
const { raw, cases } = JSON.parse(require("fs").readFileSync(0, "utf8"));
const data = readData(raw), packs = new Map(data.packs.map((p) => [p.vnr, p]));
console.log(JSON.stringify(cases.map(([m, today]) => describe(data, { ...m, own: packs.get(m.vnr) }, today))));
"""


def compare(test, db, cases):
    """Check that browser.js and advice.py agree on [(medicine, today)]."""
    raw = site.price_data(db, max(today for _, today in cases))
    run = subprocess.run(
        ["node", "-e", SAME_IN_BROWSER, str(site.STATIC / "browser.js")], text=True,
        input=json.dumps({"raw": raw, "cases": [[m, t.isoformat()] for m, t in cases]}),
        capture_output=True, check=True)

    def same(got, want, where):
        if isinstance(want, dict):
            for k in want.keys() - {"firm", "saving", "next_start", "next_price"}:
                same(got[k], want[k], f"{where}.{k}")
        elif isinstance(want, list):
            test.assertEqual(len(got), len(want), where)
            for n, pair in enumerate(zip(got, want)):
                same(*pair, f"{where}[{n}]")
        elif isinstance(want, float) and got is not None:
            test.assertAlmostEqual(got, want, delta=0.011, msg=where)
        else:
            test.assertEqual(got, want, where)

    for (m, today), got in zip(cases, json.loads(run.stdout), strict=True):
        same(got, _medicine(db, m, today), f"{m} {today}")


class HomeScreenApp(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs Node.js")
    def test_browser_gives_the_same_advice(self):
        rng = random.Random(1)
        starts = [NOW - timedelta(days=14 * i) for i in range(35)]
        db = make_db({f"{n:06}": (rng.choice([10, 28, 30, 98, 100, 250]),
                                  {s: rng.randint(20, 900) for s in starts if rng.random() < .8})
                      for n in range(1, 60)})
        for n in range(1, 60):
            db.execute("UPDATE packs SET strength = ?, form = ? WHERE vnr = ?",
                       (f"{n % 9} mg", "inhalator" if n % 9 == 0 else "tabletter", f"{n:06}"))
            db.execute("UPDATE packs SET name = ? WHERE vnr = ?", (f"Med{n % 5}", f"{n:06}"))
            if n % 7 == 0:
                db.execute("UPDATE packs SET pack = pack || ' + inhalator' WHERE vnr = ?", (f"{n:06}",))
            db.execute("UPDATE substitutes SET grp = ? WHERE vnr = ?", (n % 14, f"{n:06}"))
        db.execute("DELETE FROM substitutes WHERE grp = '3'")
        known = [p[0] for p in site.price_data(db, NOW)["packs"]]
        cases = [({"id": n, "vnr": rng.choice(known), "per_day": rng.choice([.5, 1, 3, 1 / 7]),
                   "units_left": rng.randint(0, 300), "email": "",
                   "counted_on": (NOW - timedelta(days=rng.randint(0, 40))).isoformat()},
                  NOW + timedelta(days=rng.randint(0, 16))) for n in range(400)]
        compare(self, db, cases)

    def test_waiting_list_links_to_the_form_once_there_is_one(self):
        db = make_db({"000001": (100, {NOW: 100})})
        for link, want in (("", "åbner snart"), ("https://forms.example/a?b=1&c=2", 'a?b=1&amp;c=2"')):
            with tempfile.TemporaryDirectory() as folder, mock.patch.object(site, "WAITING_LIST", link):
                site.build(db, folder, TODAY)
                with open(os.path.join(folder, "waitlist.html"), encoding="utf-8") as f:
                    page = f.read()
            self.assertIn(want, page)
            self.assertEqual("åbner snart" in page, not link)

    def test_build_leaves_out_coming_prices(self):
        db = make_db({"000001": (100, {NOW: 100, NEXT: 300})})
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(site.build(db, folder, TODAY), NOW.isoformat())
            with open(os.path.join(folder, "data.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["packs"][0][-1], [100])
            with open(os.path.join(folder, "index.html"), encoding="utf-8") as f:
                self.assertIn('src="browser.js"', f.read())
            with open(os.path.join(folder, "calendar", f"{TODAY}.ics"), "rb") as f:
                event = f.read().decode()
            self.assertIn(f"DTSTART:{TODAY:%Y%m%d}T170000\r\n", event)
            self.assertIn("TRIGGER:PT0S\r\n", event)


if __name__ == "__main__":
    unittest.main()
