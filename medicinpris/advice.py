"""Decides whether a person should buy now, wait, or hear nothing."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from statistics import median

PERIOD_DAYS = 14
RUNNING_LOW_DAYS = 21   # one price period plus a week's margin
WAIT_MARGIN_DAYS = 3    # stock that must be left when a cheaper price starts
MAX_STOCK_DAYS = 180
MIN_SAVING_KR = 50
HIGH_PRICE = 1.3        # times the median of the past year

# ATC codes where another brand is never suggested, even for tablets.
SAME_BRAND_ONLY = (
    "A10BJ",    # Ozempic, Wegovy and Rybelsus share a code but treat different things
    "L04AD",    # ciclosporin and tacrolimus: switching brand can be harmful
)


class StaleData(Exception):
    pass


@dataclass
class Advice:
    action: str                 # "buy", "buy_early", "wait" or "nothing"
    days_left: int
    period: str
    pack: dict | None = None
    price: float = 0
    saving: float = 0           # compared with the next period's price
    next_start: str | None = None
    next_price: float | None = None
    usual_price: float | None = None
    own: dict | None = None     # the pack the person normally buys
    own_price: float | None = None
    options: list = field(default_factory=list)   # (pack, price) now, cheapest per unit first
    history: list = field(default_factory=list)   # (start, price) of a pack's worth, past year

    @property
    def high(self):
        return bool(self.usual_price and self.price >= HIGH_PRICE * self.usual_price)


def group_key(pack):
    """Packs with the same key may be suggested in place of each other.

    Other brands are only suggested for tablets and capsules. Injections, inhalers
    and the like must be the same brand. So must the drugs in SAME_BRAND_ONLY.
    """
    form = pack["form"].lower()
    other_brands_ok = (("tablet" in form or "kaps" in form) and "inhalation" not in form
                       and not pack["atc"].startswith(SAME_BRAND_ONLY))
    return (pack["atc"], pack["strength"], pack["form"], "" if other_brands_ok else pack["name"])


def remaining(units_left, as_of, units_per_day, today):
    return max(0, units_left - max(0, (today - as_of).days) * units_per_day)


def days_left(units_left, as_of, units_per_day, today):
    # The small addition keeps rounding errors in e.g. 1/7 a day from losing a day.
    return int(remaining(units_left, as_of, units_per_day, today) / units_per_day + 1e-6)


def current_period(db, today):
    row = db.execute("SELECT MAX(start) AS s FROM periods WHERE start <= ?",
                     (today.isoformat(),)).fetchone()
    if not row["s"]:
        raise StaleData("There are no prices for this date. Import a price file first.")
    if (today - date.fromisoformat(row["s"])).days >= PERIOD_DAYS:
        raise StaleData(f"The newest prices are from {row['s']} and have expired. "
                        "Import a newer price file.")
    return row["s"]


def advise(db, vnr, units_per_day, units_left, as_of, today, use_next=True):
    own = db.execute("SELECT * FROM packs WHERE vnr = ?", (vnr,)).fetchone()
    if own is None:
        raise ValueError(f"Unknown varenummer {vnr}")
    if not own["units"]:
        raise ValueError(f"{own['name']} {own['pack']}: only packs counted in "
                         "pieces or doses are supported")
    now = current_period(db, today)
    left = days_left(units_left, as_of, units_per_day, today)

    group = {r["vnr"]: dict(r) for r in db.execute(
        """SELECT * FROM packs WHERE atc = ? AND strength = ? AND form = ?
           AND units IS NOT NULL""", (own["atc"], own["strength"], own["form"]))
        if group_key(r) == group_key(own)}
    year_ago = (date.fromisoformat(now) - timedelta(days=364)).isoformat()
    following = (date.fromisoformat(now) + timedelta(days=PERIOD_DAYS)).isoformat()
    by_period = defaultdict(dict)
    marks = ",".join("?" * len(group))
    for r in db.execute(f"""SELECT * FROM prices WHERE vnr IN ({marks})
                            AND start >= ? AND start <= ?""", [*group, year_ago, following]):
        by_period[r["start"]][r["vnr"]] = r["price"]

    # Suggest at most MAX_STOCK_DAYS of stock, but always allow the smallest pack
    # on sale and the size the person already buys.
    room = (MAX_STOCK_DAYS - left) * units_per_day
    smallest = min((group[v]["units"] for v in by_period.get(now, {})), default=0)
    fits = {v for v, p in group.items() if p["units"] <= max(room, smallest, own["units"])}

    def cheapest(start):
        """(price per unit, varenummer) of the best pack in a period, or None."""
        return min(((price / group[v]["units"], v)
                    for v, price in by_period.get(start, {}).items() if v in fits), default=None)

    best = cheapest(now)
    if best is None:
        # Only worth a message when the person is about to need it.
        action = "buy" if left <= RUNNING_LOW_DAYS else "nothing"
        return Advice(action, left, now, own=dict(own))
    unit_price, best_vnr = best
    pack = group[best_vnr]
    advice = Advice("nothing", left, now, pack=pack, price=by_period[now][best_vnr],
                    own=dict(own), own_price=by_period[now].get(vnr))
    past = [c[0] for s in by_period if s < now and (c := cheapest(s))]
    if len(past) >= 6:
        advice.usual_price = median(past) * pack["units"]
    advice.options = sorted(((group[v], price) for v, price in by_period[now].items()),
                            key=lambda o: (o[1] / o[0]["units"], o[0]["vnr"]))
    advice.history = [(s, c[0] * pack["units"]) for s in sorted(by_period)
                      if s <= now and (c := cheapest(s))]

    upcoming = cheapest(following) if use_next else None
    if upcoming:
        advice.next_start = following
        advice.next_price = upcoming[0] * pack["units"]
        change = advice.next_price - advice.price
        days_to_next = (date.fromisoformat(following) - today).days
        if change >= MIN_SAVING_KR and left + pack["units"] / units_per_day <= MAX_STOCK_DAYS:
            advice.action, advice.saving = "buy_early", change
            return advice
        if (left <= RUNNING_LOW_DAYS and -change >= MIN_SAVING_KR
                and left >= days_to_next + WAIT_MARGIN_DAYS):
            advice.action, advice.saving = "wait", -change
            return advice
    if left <= RUNNING_LOW_DAYS:
        advice.action = "buy"
    return advice
