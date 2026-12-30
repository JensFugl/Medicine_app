"""Fetches the official list of which packs can replace each other.

It comes from the Medicines Agency's open API. The API looks up one pack at a
time and answers with the pack's whole group, so each group is only asked for
once per price period. A pack that could not be looked up has no group, and then
only its own brand is suggested.
"""
import json
import random
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.request import Request, urlopen

URL = "https://api.medicinpriser.dk/v1/produkter/detaljer/{}?format=json"
AT_ONCE = 4         # be gentle: this is a free public service
BATCH = 40


def lookup(vnr):
    """Everything in the pack's group, itself included. None if there was no answer."""
    for _ in range(2):
        try:
            request = Request(URL.format(vnr), headers={"User-Agent": "medicinpris/1.0"})
            with urlopen(request, timeout=20) as response:
                return {vnr, *(s["Varenummer"] for s in json.load(response)["Substitutioner"])}
        except HTTPError as err:
            if err.code == 404:
                return {vnr}
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return None


def missing(db):
    """The newest period, and its packs that still need a lookup.

    A pack is skipped when no other brand has its ATC code.
    """
    period = db.execute("SELECT MAX(start) FROM periods").fetchone()[0]
    return period, [r[0] for r in db.execute(
        """SELECT p.vnr FROM packs p JOIN prices USING (vnr)
           WHERE start = ?1 AND units IS NOT NULL
             AND vnr NOT IN (SELECT vnr FROM substitutes WHERE period = ?1)
             AND EXISTS (SELECT 1 FROM packs o JOIN prices USING (vnr)
                         WHERE o.atc = p.atc AND o.name <> p.name AND start = ?1)
           ORDER BY p.vnr""", (period,))]


def update(db):
    """Fill in what is missing. Returns how many packs are still without an answer."""
    period, todo = missing(db)
    random.shuffle(todo)    # so that packs from one group rarely end up in the same batch
    unanswered = 0
    with ThreadPoolExecutor(AT_ONCE) as pool:
        while todo:
            batch, todo = todo[:BATCH], todo[BATCH:]
            groups = [g for g in pool.map(lookup, batch) if g]
            unanswered += len(batch) - len(groups)
            with db:
                db.execute("DELETE FROM substitutes WHERE period <> ?", (period,))
                db.executemany("INSERT OR REPLACE INTO substitutes VALUES (?,?,?)",
                               [(vnr, period, min(g)) for g in groups for vnr in g])
            if not groups:
                return unanswered + len(todo)   # the service is down, so try again another time
            known = set().union(*groups)
            todo = [vnr for vnr in todo if vnr not in known]
    return unanswered
