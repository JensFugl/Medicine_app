"""The Danish text of the messages."""
from datetime import date

from .advice import MIN_SAVING_KR


def kr(amount):
    return f"{amount:,.2f}".replace(",", " ").replace(".", ",") + " kr."


def day(iso):
    d = date.fromisoformat(iso)
    return f"{d.day}.{d.month}.{d.year}"


def describe(pack):
    return (f"{pack['name']} {pack['strength']}, {pack['pack']} {pack['form']} "
            f"(varenr. {pack['vnr']})")


def write(advice):
    """(subject, body) for an advice that calls for a message."""
    a, own = advice, advice.own
    title = f"{own['name']} {own['strength']}".strip()
    supply = f"Du har medicin til ca. {a.days_left} dage."
    if a.pack is None:
        return (f"Du er ved at løbe tør: {title}",
                f"{supply}\n\nVi har ingen aktuel pris på medicinen. "
                "Spørg på apoteket i god tid.\n\n" + FOOTER)

    lines = []
    if a.action == "buy_early":
        subject = f"Køb inden {day(a.next_start)}: {title} stiger i pris"
        lines.append(f"Prisen stiger fra {kr(a.price)} til ca. {kr(a.next_price)} den "
                     f"{day(a.next_start)}. Køber du inden da, sparer du ca. {kr(a.saving)}")
    elif a.action == "wait":
        subject = f"Vent til {day(a.next_start)}: {title} bliver billigere"
        lines.append(f"Prisen falder fra {kr(a.price)} til ca. {kr(a.next_price)} den "
                     f"{day(a.next_start)}. Du har nok til at vente og spare ca. {kr(a.saving)}")
    else:
        subject = f"Tid til at købe: {title}"
    lines.append(supply)
    if a.action != "wait":
        lines.append(f"Billigste pakning lige nu:\n  {describe(a.pack)}\n  {kr(a.price)}")
        if a.own_price and a.pack["vnr"] != own["vnr"]:
            extra = a.own_price / own["units"] * a.pack["units"] - a.price
            if extra >= 1:
                lines.append(f"Din sædvanlige pakning koster {kr(a.own_price)} For samme "
                             f"mængde er det {kr(extra)} dyrere.")
        if a.action == "buy" and a.next_price and a.price - a.next_price >= MIN_SAVING_KR:
            lines.append(f"Prisen falder til ca. {kr(a.next_price)} den {day(a.next_start)}, men "
                         "du har ikke nok til at vente. Køb eventuelt en mindre pakning nu.")
        elif a.high:
            lines.append(f"Prisen er høj for tiden. Den har typisk været ca. {kr(a.usual_price)} "
                         "det seneste år, så køb eventuelt en mindre pakning denne gang.")
    return subject, "\n\n".join(lines) + "\n\n" + FOOTER


FOOTER = ("Priserne er før tilskud. Spørg altid apoteket, om pakningen kan erstatte din "
          "sædvanlige medicin og er på lager. Spring aldrig medicin over, og ændr aldrig "
          "dosis, på grund af prisen.")
