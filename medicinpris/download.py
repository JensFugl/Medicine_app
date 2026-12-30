"""Finds and imports the newest free price spreadsheet from Sundhedsdatabanken."""
import html
import os
import re
import shutil
import tempfile
from urllib.parse import urljoin
from urllib.request import Request, urlopen

from . import store

PAGE = "https://sundhedsdatabank.dk/medicin/medicinpriser-menu/medicinpriser"
_LINK = re.compile(r'href="([^"]*/medicinpriser-[^"/]*\.xlsx)[^"]*"', re.I)


def _open(url):
    return urlopen(Request(url, headers={"User-Agent": "medicinpris/1.0"}), timeout=60)


def find_link(page):
    links = {urljoin(PAGE, html.unescape(link)) for link in _LINK.findall(page)}
    if len(links) != 1:
        raise ValueError(f"Expected one price file on {PAGE}, found {len(links)}. "
                         "Download it by hand and use the import command.")
    link = links.pop()
    if not link.startswith("https://"):
        raise ValueError(f"Refusing to download over an insecure link: {link}")
    return link


def update(db):
    """Import the newest file. Returns None if it has been imported already."""
    with _open(PAGE) as response:
        link = find_link(response.read().decode("utf-8", "replace"))
    if db.execute("SELECT 1 FROM imported WHERE url = ?", (link,)).fetchone():
        return None
    handle, path = tempfile.mkstemp(suffix=".xlsx")
    try:
        with os.fdopen(handle, "wb") as out, _open(link) as response:
            shutil.copyfileobj(response, out)
        result = store.import_excel(db, path)
    finally:
        os.remove(path)
    with db:
        db.execute("INSERT INTO imported VALUES (?)", (link,))
    return result
