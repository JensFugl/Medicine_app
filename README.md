# Medicine_app
App for keeping patients up to date with medicine prices

In DK the price of medicine you buy at the pharmacy change every 14 days. The reason is that the state wants medicine companys to compete as much as possible on the price.

While this is a good thing it also results in patients from time to time ending up in the situation where they need to buy medicine, but when standing at the pharmacy the price i suddenly higher than expected.

While medicine prices are publicly available and are updated every 14 days as the price changes - patients will rarely spend time keeping track of the price.

The idea with this project is to create an automated system that will notify a patient when it would be a good idea to buy medicine and also if they should buy
a large or small quantity on that particular day.



## Using it

Needs Python 3.11 or newer.

    pip install -r requirements.txt
    python -m medicinpris serve

The page opens in your browser. Press "Hent nye priser" to download the prices, then add your
medicines. Everything is stored in `medicinpris.db` on your own computer.

### The home screen app

The same page can run as a web app on a phone. There, the medicine list is kept on the phone
only. A calendar reminder tells the web host (or Google) its date, but never the medicine. It works offline with the last prices it fetched.

`.github/workflows/publish.yml` publishes it on GitHub Pages and refreshes the prices every week.
To turn it on: merge to `main`, choose "GitHub Actions" as the source under Settings > Pages,
and run "Publish the app" from the Actions tab. GitHub pauses scheduled runs after 60 days
without activity in the repository; press "Enable workflow" on the Actions tab to resume.

To host it elsewhere, run `python -m medicinpris build FOLDER` and upload the folder.
It does not send reminders itself, but "Påmind mig" adds one to the phone's calendar.

The upgrade page (`plus.html`) describes a Friday evening alert before a price rise, for 29 kr. a
year. That alert does not exist yet, so signing up leads to a waiting list (`waitlist.html`) and
nobody pays. Put the link to the sign-up form in `WAITING_LIST` in `medicinpris/site.py`.

### Reminders by mail

    python -m medicinpris update          # download the newest prices
    python -m medicinpris check           # show the messages
    python -m medicinpris check --send    # mail them

Mail goes to the address saved with each medicine. It is sent through Gmail unless `SMTP_HOST` is
set. Set `SMTP_USER` and `SMTP_PASSWORD` (for Gmail, an app password) as environment variables,
never in a file in this repository.

### When a message is sent
- **Buy now:** three weeks or less left.
- **Buy early:** the next price period is at least 50 kr. dearer for the pack.
- **Wait:** the next period is at least 50 kr. cheaper, and there is enough left to wait.

The last two need prices for a period that has not started. The free spreadsheet does not have
them; the Medicines Agency's paid price files do, but there is no importer for those yet.
Run `update` and then `check` every second Monday, when a price period starts. If the new file is
not out yet, `check` stops with an error saying the prices have expired; try again later that day.
`import FILE` loads a spreadsheet you downloaded yourself.

### Limits
- Prices are before reimbursement (tilskud). They include the 10 kr. dispensing fee, like the
  prices on medicinpriser.dk.
- Another brand is only suggested when the Medicines Agency's API (https://api.medicinpriser.dk)
  lists it as a substitute for the person's product in the current price period. If the API gave
  no answer, only the person's own brand is suggested. The app may suggest another pack size than
  usual, so the pharmacy must still confirm.
- Only packs counted in pieces or doses are supported, not ml or g.
- The page from `serve` has no login and only answers on its own computer. Do not put that version
  online; publish the home screen app instead.
- The database holds health data and stays out of git. This repository is public, so do not run `check` in GitHub Actions either: the logs would be public too.

Tests: `pip install httpx`, then `python -m unittest discover -s tests`
