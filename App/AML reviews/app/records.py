"""Reads the client records. Nothing here can change them."""
import hashlib
import json
from datetime import date, datetime

import openpyxl


def _rows(book, sheet):
    rows = book[sheet].iter_rows(values_only=True)
    headings = next(rows)
    for row in rows:
        if row[0]:
            yield {h: v.date() if isinstance(v, datetime) else v for h, v in zip(headings, row)}


def load(file):
    book = openpyxl.load_workbook(file, read_only=True)
    try:
        people = [{"id": r["Person ID"], "client": r["Client ID"], "role": r["Role"], "name": r["Full name"],
                   "born": r["Date of birth"], "nationality": r["Nationality"], "country": r["Country"],
                   "address": r["Address"], "share": r["Share owned (%)"], "job": r["Job"]} for r in _rows(book, "People")]
        papers = [{"id": r["Document ID"], "client": r["Client ID"], "person": r["Person ID"], "kind": r["Document"],
                   "issued": r["Issue date"], "expires": r["Expiry date"], "file": r["File"]} for r in _rows(book, "Documents")]
        return [{"id": r["Client ID"], "name": r["Client name"], "kind": r["Client type"],
                 "regulated": r["Regulated firm?"] == "Yes", "country": r["Country"], "product": r["Product"],
                 "amount": r["Amount (pounds)"], "met": r["How we met"], "wealth": r["Source of wealth (as told by the client)"],
                 "since": r["Client since"], "last_review": r["Last review"], "last_rating": r["Last rating"],
                 "note": r["Staff note"], "judged": r.get("Source of wealth judged at the last review"), "people": [p for p in people if p["client"] == r["Client ID"]],
                 "papers": [p for p in papers if p["client"] == r["Client ID"]]} for r in _rows(book, "Clients")]
    finally:
        book.close()


def load_lists(file):
    """Both screening lists as one: S numbers are sanctions, P numbers are politically exposed persons (PEPs)."""
    book = openpyxl.load_workbook(file, read_only=True)
    try:
        listed = []
        for sheet, nationality in (("Sanctions", "Country or nationality"), ("PEP", "Nationality")):
            for r in _rows(book, sheet):
                listed.append({"id": r["List ID"], "list": sheet, "name": r["Name"],
                               "others": [n.strip() for n in (r["Other names"] or "").split(";") if n.strip()],
                               "born": r["Date of birth"], "nationality": r[nationality], "outside_uk": r.get("UK or outside") == "Outside the UK",
                               "role": r.get("Role"), "link": r.get("Link")})
        return listed
    finally:
        book.close()


def fingerprint(client):
    """A code that changes when anything in the client's record changes. The judgement of the last review and the number of the pass are not details of the client."""
    return hashlib.sha256(json.dumps({name: value for name, value in client.items() if name not in ("judged", "case")}, sort_keys=True, default=str).encode()).hexdigest()


def after_decision(client, closed, added):
    """The client as this app knows it: with the papers that New Business added, and the last review and rating from an approval here.

    closed and added come from the store. The files in data/ stay as they are."""
    if client["id"] in added:
        client = client | {"papers": client["papers"] + added[client["id"]]}
    done = closed.get(client["id"])
    if not done or done["status"] not in ("Approved", "Approved automatically"):
        return client
    return client | {"last_review": date.fromisoformat(done["day"]), "last_rating": done["rating"], "from": "the approval in this app"}
