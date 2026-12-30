"""The local web page and the JSON API behind it."""
import threading
import webbrowser
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import download, store, substitutes
from .advice import PERIOD_DAYS, RUNNING_LOW_DAYS, StaleData, advise, current_period
from .advice import days_left, remaining
from .site import reminder

STATIC = Path(__file__).parent / "static"


class Stock(BaseModel):
    per_day: float = Field(gt=0, le=1000)
    left: float = Field(ge=0, le=100000)
    email: str = Field("", max_length=200, pattern=r"^$|^[^@\s]+@[^@\s]+$")


class NewMedicine(Stock):
    vnr: str


class Purchase(BaseModel):
    vnr: str
    packs: int = Field(1, ge=1, le=20)


def _pack(row, price=None):
    return {k: row[k] for k in ("vnr", "name", "strength", "form", "firm", "pack", "units")} | {
        "price": price}


def _medicine(db, m, today):
    counted = date.fromisoformat(m["counted_on"])
    stock = (m["units_left"], counted, m["per_day"], today)
    left = days_left(*stock)
    own = db.execute("SELECT * FROM packs WHERE vnr = ?", (m["vnr"],)).fetchone()
    out = {"id": m["id"], "per_day": m["per_day"], "left": round(remaining(*stock), 2),
           "email": m["email"], "days_left": left, "own": _pack(own), "advice": None,
           "buy_from": (today + timedelta(days=max(0, left - RUNNING_LOW_DAYS))).isoformat()}
    try:
        a = advise(db, m["vnr"], m["per_day"], m["units_left"], counted, today)
    except StaleData:
        return out
    out["own"]["price"] = a.own_price
    out["advice"] = {
        "action": a.action, "saving": a.saving, "high": a.high, "usual_price": a.usual_price,
        "next_start": a.next_start, "next_price": a.next_price,
        "best": _pack(a.pack, a.price) if a.pack else None,
        "options": [_pack(p, price) for p, price in a.options],
        "history": [{"start": s, "price": round(p, 2)} for s, p in a.history]}
    return out


def create_app(db_path, today=date.today):
    app = FastAPI(title="Medicinpris")
    # The page has no login, so only this computer's own browser page may use it.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    updating, substituting = threading.Lock(), threading.Lock()

    def update_substitutes():
        # Takes minutes, so it runs beside the page. What is missing is fetched next time.
        if substituting.acquire(blocking=False):
            try:
                with connect() as db:
                    substitutes.update(db)
            finally:
                substituting.release()

    @app.middleware("http")
    async def same_origin(request: Request, call_next):
        origin = request.headers.get("origin")
        if (request.method != "GET" and origin
                and urlsplit(origin).netloc != request.headers.get("host")):
            return JSONResponse({"detail": "Afvist"}, status_code=403)
        return await call_next(request)

    def connect():
        return closing(store.connect(db_path))

    def find(db, medicine_id):
        row = db.execute("SELECT * FROM medicines WHERE id = ?", (medicine_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Medicinen findes ikke længere på listen.")
        return row

    def countable(db, vnr):
        row = db.execute("SELECT * FROM packs WHERE vnr = ? AND units IS NOT NULL",
                         (vnr,)).fetchone()
        if row is None:
            raise HTTPException(400, "Pakningen kendes ikke.")
        return row

    @app.get("/api/status")
    def status():
        with connect() as db:
            newest = db.execute("SELECT MAX(start) AS s FROM periods").fetchone()["s"]
            try:
                start = current_period(db, today())
            except StaleData:
                return {"valid": False, "newest": newest, "until": None}
            last_day = date.fromisoformat(start) + timedelta(days=PERIOD_DAYS - 1)
            return {"valid": True, "newest": newest, "until": last_day.isoformat()}

    @app.post("/api/update")
    def update():
        if not updating.acquire(blocking=False):
            raise HTTPException(409, "Priserne er allerede ved at blive hentet.")
        try:
            with connect() as db:
                new = download.update(db) is not None
            threading.Thread(target=update_substitutes, daemon=True).start()
            return {"new": new}
        except (OSError, ValueError) as err:
            raise HTTPException(502, f"Priserne kunne ikke hentes: {err}") from err
        finally:
            updating.release()

    @app.get("/api/search")
    def search(q: str):
        if len(q.strip()) < 2:
            return []
        with connect() as db:
            return [_pack(r, r["price"]) for r in store.search(db, q)]

    @app.get("/api/medicines")
    def medicines():
        with connect() as db:
            rows = db.execute("SELECT * FROM medicines ORDER BY id").fetchall()
            return [_medicine(db, m, today()) for m in rows]

    @app.post("/api/medicines", status_code=201)
    def add(new: NewMedicine):
        with connect() as db, db:
            countable(db, new.vnr)
            db.execute("""INSERT INTO medicines (vnr, per_day, units_left, counted_on, email)
                          VALUES (?,?,?,?,?)""",
                       (new.vnr, new.per_day, new.left, today().isoformat(), new.email))

    @app.put("/api/medicines/{medicine_id}", status_code=204)
    def change(medicine_id: int, stock: Stock):
        with connect() as db, db:
            find(db, medicine_id)
            db.execute("""UPDATE medicines SET per_day = ?, units_left = ?, counted_on = ?,
                          email = ? WHERE id = ?""",
                       (stock.per_day, stock.left, today().isoformat(), stock.email, medicine_id))

    @app.post("/api/medicines/{medicine_id}/bought", status_code=204)
    def bought(medicine_id: int, purchase: Purchase):
        with connect() as db, db:
            m = find(db, medicine_id)
            units = countable(db, purchase.vnr)["units"] * purchase.packs
            left = remaining(m["units_left"], date.fromisoformat(m["counted_on"]),
                             m["per_day"], today())
            db.execute("UPDATE medicines SET units_left = ?, counted_on = ? WHERE id = ?",
                       (left + units, today().isoformat(), medicine_id))

    @app.delete("/api/medicines/{medicine_id}", status_code=204)
    def remove(medicine_id: int):
        with connect() as db, db:
            find(db, medicine_id)
            db.execute("DELETE FROM medicines WHERE id = ?", (medicine_id,))

    @app.get("/calendar/{day}.ics")
    def calendar(day: date):
        return Response(reminder(day), media_type="text/calendar")

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
    return app


def serve(db_path, port, open_browser):
    import uvicorn

    url = f"http://127.0.0.1:{port}"
    print(f"Open {url} (stop with Ctrl+C)")
    if open_browser:
        threading.Timer(1, webbrowser.open, [url]).start()
    uvicorn.run(create_app(db_path), host="127.0.0.1", port=port, log_level="warning")
    return 0
