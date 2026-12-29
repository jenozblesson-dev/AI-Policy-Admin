"""Small made-up clients for the code tests."""
import sys
from datetime import date
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
LIBRARY = PROJECT.parent / "Shared" / "Library"
RECORDS = PROJECT / "data" / "client-records.xlsx"
LISTS = PROJECT / "data" / "screening-lists.xlsx"


def person(name="Ada Finch", role="Client", **more):
    return {"id": "T1-1", "client": "T1", "role": role, "name": name, "born": date(1980, 1, 2),
            "nationality": "United Kingdom", "country": "United Kingdom", "address": "1 Test Road",
            "share": None, "job": "Baker"} | more


def paper(kind, person_id=None, issued=date(2026, 11, 20), expires=None, **more):
    return {"id": "D1", "client": "T1", "person": person_id, "kind": kind, "issued": issued,
            "expires": expires, "file": "none.pdf"} | more


def client(kind="Individual", people=None, papers=None, **more):
    people = [person()] if people is None else people
    if papers is None:
        papers = [p for x in people for p in (paper("Passport", x["id"], expires=date(2031, 1, 1)),
                                              paper("Proof of address", x["id"]))]
    return {"id": "T1", "name": "Ada Finch", "kind": kind, "regulated": False, "country": "United Kingdom",
            "product": "Investment Account", "amount": 50000, "met": "In person",
            "wealth": "Salary as a baker.", "since": date(2024, 1, 1), "last_review": date(2026, 6, 1),
            "last_rating": "Standard", "note": None, "people": people, "papers": papers} | more
