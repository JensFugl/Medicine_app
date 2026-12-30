"""Builds the home screen app: plain files that need no server of their own.

The app does its sums in the browser (static/browser.js) from data.json, so a
person's medicines never leave their phone. All prices are in the one file, so
the web host cannot tell which medicine somebody looks at either.
"""
import html
import json
import re
import shutil
from datetime import date, timedelta
from pathlib import Path

from . import advice

# Link to the sign-up form (such as a Google form) for the waiting list. While it is empty, the
# page says that the list opens soon.
WAITING_LIST = ""

STATIC = Path(__file__).parent / "static"
REMINDER_DAYS = 400     # app.js offers dates up to a year ahead, and the site is rebuilt weekly
PERIODS = 364 // advice.PERIOD_DAYS + 1     # the past year and the current period


def reminder(day):
    """A calendar event at 17:00. It names no medicine, as calendars are often shared."""
    d = day.strftime("%Y%m%d")
    return "\r\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Medicinpris//DA", "BEGIN:VEVENT",
        f"UID:{d}@medicinpris", f"DTSTAMP:{d}T000000Z", f"DTSTART:{d}T170000", f"DTEND:{d}T171500",
        "SUMMARY:Køb medicin", "DESCRIPTION:Åbn Medicinpris\\, og se den billigste pakning.",
        "BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:Køb medicin", "TRIGGER:PT0S", "END:VALARM",
        "END:VEVENT", "END:VCALENDAR", ""])


def price_data(db, today):
    # Prices that have not started are left out: it is not settled whether the
    # agency's advance prices may be published.
    starts = [r["start"] for r in db.execute(
        "SELECT start FROM periods WHERE start <= ? ORDER BY start DESC LIMIT ?",
        (today.isoformat(), PERIODS))][::-1]
    if not starts:
        raise ValueError("There are no prices to publish. Run update first.")
    column = {s: i for i, s in enumerate(starts)}
    prices = {}
    for r in db.execute("SELECT * FROM prices WHERE start BETWEEN ? AND ?",
                        (starts[0], starts[-1])):
        prices.setdefault(r["vnr"], [0] * len(starts))[column[r["start"]]] = r["price"]
    official = dict(db.execute("SELECT vnr, grp FROM substitutes WHERE period = ?",
                               (starts[-1],)).fetchall())
    groups, packs = {}, []
    for p in db.execute("SELECT * FROM packs WHERE units IS NOT NULL ORDER BY vnr"):
        if p["vnr"] in prices:
            grp = official.get(p["vnr"])
            group = -1 if grp is None else groups.setdefault(grp, len(groups))
            packs.append([p["vnr"], p["name"], p["strength"], p["form"], p["pack"],
                          int(p["units"]), group, prices[p["vnr"]]])
    return {
        "rules": {"periodDays": advice.PERIOD_DAYS, "runningLowDays": advice.RUNNING_LOW_DAYS,
                  "maxStockDays": advice.MAX_STOCK_DAYS, "highPrice": advice.HIGH_PRICE},
        "starts": starts, "packs": packs}


def build(db, folder, today=None):
    today = today or date.today()
    data = price_data(db, today)
    folder = Path(folder)
    shutil.copytree(STATIC, folder, dirs_exist_ok=True)
    (folder / "server.js").unlink()
    page = (folder / "index.html").read_text("utf-8")
    (folder / "index.html").write_text(page.replace('"server.js"', '"browser.js"'), "utf-8")
    if WAITING_LIST:
        page = (folder / "waitlist.html").read_text("utf-8")
        link = (f'<a class="button primary wide" href="{html.escape(WAITING_LIST)}" target="_blank" '
                'rel="noopener">Skriv mig på ventelisten</a>')
        page = re.sub(r"<!-- join -->.*<!-- /join -->", lambda _: link, page)
        (folder / "waitlist.html").write_text(page, "utf-8")
    (folder / "data.json").write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")), "utf-8")
    # Real files, because iPhones often refuse calendar files made inside a home screen app.
    (folder / "calendar").mkdir(exist_ok=True)
    for n in range(REMINDER_DAYS):
        day = today + timedelta(days=n)
        (folder / "calendar" / f"{day}.ics").write_bytes(reminder(day).encode())
    return data["starts"][-1]
