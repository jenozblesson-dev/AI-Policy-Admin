"""Who asked, saw, approved or changed what, when, and with which versions of the company documents. Each entry holds a fingerprint of the one
before it, the same method as in the AML agent's record."""
import hashlib
import json

from app.rules import documents_of

CHECKS = "The 10 checks"
AML = "AML"
# The documents behind each kind of entry. The ones behind a sum come from the sum itself
BEHIND = {
    CHECKS: {"05", "09", "11", "14", "16", "22"},  # the table of the 10 checks
    "Client confirmed": {"11"},
    "Bank account confirmed by a call back": documents_of("extra_days_new_bank_account"),
    "Pension details": documents_of("earliest_pension_age"),
    "Approved": documents_of("second_approval_above", "approvers"),
    "Refused": documents_of("second_approval_above", "approvers"),
    "Message N1 sent": documents_of("days_investment"),
    "Message N1 waits": documents_of("days_investment"),
    "Statement about the lower yearly allowance sent": documents_of("yearly_allowance_after_first_withdrawal"),
    "Correction approved": documents_of("correction_approvers"),
    "Correction refused": documents_of("correction_approvers"),
    "Money in entered": documents_of("isa_year", "pension_year", "products_for"),
    "Money in checked again": documents_of("isa_year", "pension_year", "products_for"),
    "Money in: put into the account": documents_of("isa_year", "pension_year", "products_for"),
    "Monthly run prepared": documents_of("yearly_charge"),
    "Monthly run: released": documents_of("yearly_charge"),
    "One-off charge noted": documents_of("paper_statements"),
    "One-off charge released": documents_of("paper_statements"),
}

WHOLE = "CREATE TABLE IF NOT EXISTS record_end (one INTEGER PRIMARY KEY CHECK (one = 1), entries INTEGER NOT NULL, fingerprint TEXT NOT NULL)"


class Record:
    def __init__(self, database):
        self.database = database
        there = self._columns()  # none for a new record
        # Only a new record, or one that is older than the table with its end, gets an end here. Otherwise a missing end stays missing, and the warning too
        no_end_yet = not there or "only_for" not in there and not database.has("record_end")
        refuse = "BEGIN SELECT RAISE(ABORT, 'An entry of the record cannot be changed or deleted'); END"
        database.make(
            """CREATE TABLE IF NOT EXISTS record (row INTEGER PRIMARY KEY, at TEXT NOT NULL, who TEXT NOT NULL, what TEXT NOT NULL,
                about TEXT NOT NULL, details TEXT NOT NULL, fingerprint TEXT NOT NULL, documents TEXT NOT NULL DEFAULT '', only_for TEXT NOT NULL DEFAULT '')""",
            f"CREATE TRIGGER IF NOT EXISTS record_no_change BEFORE UPDATE ON record {refuse}",
            f"CREATE TRIGGER IF NOT EXISTS record_no_delete BEFORE DELETE ON record {refuse}",
            WHOLE,
            *(f"ALTER TABLE record ADD COLUMN {name} TEXT NOT NULL DEFAULT ''" for name in ("documents", "only_for") if there and name not in there),
            *(["INSERT OR IGNORE INTO record_end SELECT 1, COALESCE(MAX(row), 0), COALESCE((SELECT fingerprint FROM record ORDER BY row DESC LIMIT 1), '') FROM record"] if no_end_yet else []))

    def _columns(self):
        return {column["name"] for column in self.database.rows("PRAGMA table_info(record)")}

    def add(self, db, at, who, what, about, details="", documents="", only_for=""):
        """Inside the change that it describes, so that both are saved or neither is. It goes on from where the record ended, also when somebody
        deleted the last entries, so that the gap stays. only_for is AML for an entry that only the MLRO and the deputy read."""
        end = db.execute("SELECT entries, fingerprint FROM record_end").fetchone() or db.execute(
            "SELECT row AS entries, fingerprint FROM record ORDER BY row DESC LIMIT 1").fetchone() or {"entries": 0, "fingerprint": ""}
        entry = [end["entries"] + 1, f"{at:%Y-%m-%d %H:%M:%S}", who, what, about, details]
        code = fingerprint(end["fingerprint"], entry, documents, only_for)
        db.execute("INSERT INTO record (row, at, who, what, about, details, fingerprint, documents, only_for) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [*entry, code, documents, only_for])
        db.execute("UPDATE record_end SET entries = ?, fingerprint = ?", [entry[0], code])

    def entries(self, **which):
        where = " AND ".join(f'"{name}" = ?' for name in which) or "1"
        return self.database.rows(f"SELECT * FROM record WHERE {where} ORDER BY row", list(which.values()))

    def first_changed(self):
        """The row of the first entry that somebody changed outside the tool, or that follows a deleted one. None when the record is whole.
        It is one more than the last row when entries at the end are gone, or when the note of where the record ended is gone.
        One thing cannot be found: somebody deletes the last entries and writes a new end that fits, or works out all fingerprints again."""
        before, expected = "", 1
        for row in self.entries():
            entry = [row[name] for name in ("row", "at", "who", "what", "about", "details")]
            if row["row"] != expected or row["fingerprint"] != fingerprint(before, entry, row["documents"], row["only_for"]):
                return row["row"]
            before, expected = row["fingerprint"], expected + 1
        end = self.database.rows("SELECT * FROM record_end")
        return None if end and (end[0]["entries"], end[0]["fingerprint"]) == (expected - 1, before) else expected


def fingerprint(before, entry, documents="", only_for=""):
    """An entry without documents and for everybody has the same fingerprint as in the first versions of this tool."""
    more = [documents, only_for] if only_for else [documents] if documents else []
    return hashlib.sha256(json.dumps([before, *entry, *more]).encode()).hexdigest()
