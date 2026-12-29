"""The record: one entry for each step. Entries can only be added, and each one is linked to the one before it.

Changed from src/kyc_assistant/agent/audit.py of the KYC assistant by 2ineddine, version e66f0b9:
https://github.com/2ineddine/kyc-document-agent
Our changes: other columns, and an entry is saved in the same transaction as the state of the review, so that a step
is never recorded twice.

MIT License

Copyright (c) 2026 2ineddine

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""
import hashlib
import json

FIRST = "0" * 64
FIELDS = ("at", "client", "review", "number", "step", "who", "details", "before")
TABLE = """
CREATE TABLE IF NOT EXISTS record (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, client TEXT NOT NULL, review INTEGER, number INTEGER,
    step TEXT NOT NULL, who TEXT NOT NULL, details TEXT NOT NULL, before TEXT NOT NULL, code TEXT NOT NULL UNIQUE);
CREATE INDEX IF NOT EXISTS record_client ON record (client);
CREATE TRIGGER IF NOT EXISTS record_no_change BEFORE UPDATE ON record BEGIN SELECT RAISE(ABORT, 'an entry cannot be changed'); END;
CREATE TRIGGER IF NOT EXISTS record_no_delete BEFORE DELETE ON record BEGIN SELECT RAISE(ABORT, 'an entry cannot be deleted'); END;
"""


def _code(entry):
    return hashlib.sha256(json.dumps([entry[f] for f in FIELDS], ensure_ascii=False).encode()).hexdigest()


def add(db, at, client, review, number, step, who, details):
    """Adds one entry. db is a connection with an open transaction that nobody else can write in."""
    last = db.execute("SELECT code FROM record ORDER BY id DESC LIMIT 1").fetchone()
    entry = {"at": at, "client": client, "review": review, "number": number, "step": step, "who": who,
             "details": json.dumps(details, ensure_ascii=False, sort_keys=True, default=str), "before": last[0] if last else FIRST}
    db.execute("INSERT INTO record (at, client, review, number, step, who, details, before, code) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
               (*(entry[f] for f in FIELDS), _code(entry)))


def entries(db, client=None, review=None):
    rows = db.execute("SELECT * FROM record WHERE (? IS NULL OR client = ?) AND (? IS NULL OR review = ?) ORDER BY id", (client, client, review, review))
    return [{k: row[k] for k in ("id", "at", "client", "review", "number", "step", "who")} | json.loads(row["details"]) for row in rows]


def first_changed(db):
    """The number of the first entry that was changed, or that follows a deleted one. None when the record is whole."""
    before, last = FIRST, 0
    for row in db.execute("SELECT * FROM record ORDER BY id"):
        if row["id"] != last + 1 or row["before"] != before or _code(row) != row["code"]:
            return row["id"]
        before, last = row["code"], row["id"]
    kept = db.execute("SELECT seq FROM sqlite_sequence WHERE name = 'record'").fetchone()
    return last + 1 if kept and kept[0] != last else None  # entries at the end were deleted
