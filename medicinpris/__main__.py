import argparse
import os
import smtplib
import sys
from datetime import date
from email.message import EmailMessage

from . import download, site, store, substitutes
from .advice import StaleData, advise
from .message import kr, write


def send_mail(to, subject, body):
    user = os.environ["SMTP_USER"]
    mail = EmailMessage()
    mail["From"], mail["To"], mail["Subject"] = os.environ.get("MAIL_FROM", user), to, subject
    mail.set_content(body)
    with smtplib.SMTP_SSL(os.environ.get("SMTP_HOST", "smtp.gmail.com"), 465, timeout=30) as s:
        s.login(user, os.environ["SMTP_PASSWORD"])
        s.send_message(mail)


def check(db, args):
    if args.send and not {"SMTP_USER", "SMTP_PASSWORD"} <= os.environ.keys():
        raise ValueError("Set SMTP_USER and SMTP_PASSWORD to send mail")
    failed = False
    medicines = db.execute("SELECT * FROM medicines ORDER BY id").fetchall()
    if not medicines:
        print("No medicines yet. Add them on the page: python -m medicinpris serve")
    for m in medicines:
        n = m["id"]
        try:
            a = advise(db, m["vnr"], m["per_day"], m["units_left"],
                       date.fromisoformat(m["counted_on"]), args.date, use_next=not args.no_next)
            if a.action == "nothing":
                print(f"[{n}] nothing to do, {a.days_left} days left")
                continue
            subject, body = write(a)
            if not args.send:
                print(f"[{n}] PREVIEW\n{subject}\n\n{body}\n{'-' * 60}")
                continue
            if not m["email"]:
                print(f"[{n}] no email address")
                continue
            key = f"{m['email']}|{m['vnr']}|{a.period}|{a.action}"
            if db.execute("SELECT 1 FROM sent WHERE key = ?", (key,)).fetchone():
                print(f"[{n}] already sent for this price period")
                continue
            send_mail(m["email"], subject, body)
            with db:
                db.execute("INSERT INTO sent VALUES (?)", (key,))
            print(f"[{n}] sent")
        except (ValueError, OSError, smtplib.SMTPException) as err:
            # One bad entry must not stop everybody else's message.
            failed = True
            print(f"[{n}] FAILED: {err}", file=sys.stderr)
    return int(failed)


def main(argv=None):
    p = argparse.ArgumentParser(prog="medicinpris", description="Medicine purchase alerts")
    p.add_argument("--db", default="medicinpris.db")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("update", help="download and load the newest price spreadsheet")
    c = sub.add_parser("import", help="load a price spreadsheet you have")
    c.add_argument("file")
    c = sub.add_parser("search", help="find a varenummer, e.g. search gabapentin 800")
    c.add_argument("text", nargs="+")
    c = sub.add_parser("check", help="show the messages, or mail them with --send")
    c.add_argument("--date", type=date.fromisoformat, default=date.today())
    c.add_argument("--no-next", action="store_true", help="ignore prices that have not started")
    c.add_argument("--send", action="store_true")
    c = sub.add_parser("build", help="write the home screen app, ready for web hosting")
    c.add_argument("folder")
    c = sub.add_parser("serve", help="open the page in your browser")
    c.add_argument("--port", type=int, default=8000)
    c.add_argument("--no-browser", action="store_true")
    args = p.parse_args(argv)
    if args.command == "serve":
        from .web import serve
        return serve(args.db, args.port, not args.no_browser)
    db = store.connect(args.db)
    try:
        if args.command in ("import", "update"):
            result = (download.update(db) if args.command == "update"
                      else store.import_excel(db, args.file))
            if result is None:
                print("Already up to date")
            else:
                packs, first, last = result
                print(f"Imported {packs} packs, price periods {first} to {last}")
            if args.command == "update":
                print("Fetching the official substitutes. The first time takes some minutes.",
                      flush=True)
                if left := substitutes.update(db):
                    print(f"No answer for {left} packs. Only their own brand is suggested for now.")
        elif args.command == "build":
            print(f"Built {args.folder} with prices from {site.build(db, args.folder)}")
        elif args.command == "search":
            for r in store.search(db, " ".join(args.text)):
                price = kr(r["price"]) if r["price"] else "-"
                print(f"{r['vnr']}  {r['name']} {r['strength']}, {r['form']}, {r['pack']}  {price}")
        else:
            return check(db, args)
    except (StaleData, ValueError, OSError) as err:
        print(f"Error: {err}", file=sys.stderr)
        return 1
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
