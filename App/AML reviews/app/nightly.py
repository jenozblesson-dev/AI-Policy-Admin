"""The nightly check: which clients need a review, and why. Fixed rules decide.

The points need a judgement of the source of wealth. A person makes it in a review, and the app keeps it. No AI model is used here.
"""
from datetime import time, timedelta

from app import checks, newclients, reading, records, review, rules, screening, wealth
from app.checks import NOT_READ, next_review, register_status
from app.rules import TODAY
from app.store import REJECTED

RUNS_AT = time(2, 0)


def _ended(status):
    return status not in (None, NOT_READ) and status.lower() != "active"


def look_at(client, clients, listed, judgement, permission, company, marks=(), record=None):
    """One client: the reasons for a review, and its place on the list. The list has reasons only for a client that needs a review."""
    matches = screening.settle(screening.screen(client, listed), marks, record, listed)
    found = screening.result(matches)
    fixed = review.fixed_results(client, clients, matches, judgement, None if permission == NOT_READ else permission, None if company == NOT_READ else company)
    due = next_review(client)
    late = due is not None and due < TODAY
    ended = _ended(company) or _ended(permission)
    ran_out = fixed["level"] and any(p["what"] == "photo ID" and " expired " in p["text"] for p in checks.papers(client, fixed["level"], False))
    reasons = [text for text, is_true in (
        ("New client", client["last_review"] is None),
        ("Possible match: sanctions list", found["sanctions"]),
        ("Possible match: PEP list", any(m["list"] == "PEP" and m["suggestion"] == "possible match" for m in matches)),
        ("Company closed", _ended(company)),
        ("Permission ended", _ended(permission)),
        ("Late", late),
        ("Due soon", due is not None and TODAY <= due <= TODAY + timedelta(days=rules.value("due_soon_days"))),
        ("Source of wealth not judged yet", judgement is None and client["last_review"] is not None),
        (f"Rating changed: {client['last_rating']} to {fixed['rating']}", fixed["changed"]),
        ("Photo ID ran out", ran_out)) if is_true]
    return {"client": client["id"], "name": client["name"], "reasons": reasons, "last_rating": client["last_rating"], "next_review": due,
            "approver": fixed["approver"], "place": 0 if found["sanctions"] else 1 if ended else 2 if late else 3}


KNOWN_AT_APPROVAL = ("Company closed", "Permission ended")  # not a new event when the record is still the same


def run(records_file, lists_file, folder, store, now, scheduled):
    """Looks at every client and saves the work list."""
    clients, listed = newclients.everybody(records_file, store), records.load_lists(lists_file)
    place = lambda file: store.folder_of(file, folder) / file
    rows, notes, closed, added = [], [], store.closed(), store.added_papers()
    for client in clients:
        if client.get("case", {}).get("waits"):  # its files are still on their way, and then the review starts by itself
            continue
        done = closed.get(client["id"])
        record = records.fingerprint(client)
        same = done is not None and done["record"] == record
        if same and done["status"] == REJECTED:  # it comes back only when its record changes
            continue
        client = records.after_decision(client, closed, added)
        judged = wealth.judged(client, lambda file: place(file).read_bytes(), store)["judgement"]
        permission, company = (register_status(client, kind, lambda file: reading.text_of(place(file))) for kind in ("Regulator register check", "Company register check"))
        if NOT_READ in (permission, company):
            notes.append(f"{client['id']}: the register check could not be read. A person must check it.")
        row = look_at(client, clients, listed, judged, permission, company, store.marks(client["id"]), record)
        if same:
            row["reasons"] = [reason for reason in row["reasons"] if reason not in KNOWN_AT_APPROVAL]
        rows.append(row)
    return store.save_check(now, _day(now) if scheduled else None, [row for row in rows if row["reasons"]], notes)


def _day(now):
    """The day of the last 02:00."""
    return now.date() if now.time() >= RUNS_AT else now.date() - timedelta(days=1)


def is_due(store, now):
    """True when the daily check of the last 02:00 has not run, for example because the app was closed."""
    return _day(now).isoformat() not in {check["day"] for check in store.nightly_checks()}
