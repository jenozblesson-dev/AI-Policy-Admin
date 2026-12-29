"""The bank accounts of our clients. The full number is in one field only, and leaves it only for the payments list."""
import re

from app.database import NotPossible
from app.rules import text
from app.starting import day_text, sheet

CALL_BACK, WAITING, CONFIRMED, NOT_USED = "Waiting for a call back", "Waiting before the first payment", "Confirmed", "Not used any more"
SHOWN = ("row, client_id, name, substr(full_number, -4) AS last_4, state, added_on, added_by, called_by, confirmed_on, usable_from, request")


class BankAccounts:
    def __init__(self, database):
        self.database = database
        database.make("""CREATE TABLE IF NOT EXISTS bank_accounts (
            row INTEGER PRIMARY KEY, client_id TEXT NOT NULL, name TEXT NOT NULL, sort_code TEXT NOT NULL, full_number TEXT NOT NULL,
            state TEXT NOT NULL, added_on TEXT, added_by TEXT, called_by TEXT, confirmed_on TEXT, usable_from TEXT, request TEXT)""")
        self._copy_once()

    def _copy_once(self):
        if self.database.rows("SELECT 1 FROM bank_accounts LIMIT 1"):
            return
        rows = sheet("Bank accounts")
        with self.database.change() as db:
            for row in rows:
                day = day_text(row["Confirmed on"])
                db.execute("""INSERT INTO bank_accounts (client_id, name, sort_code, full_number, state, added_on, confirmed_on, usable_from)
                              VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                           [row["Client ID"], row["Name on the bank account"], row["Sort code (made up)"], row["Account number (made up)"], row["Status"], day, day, day])

    def add(self, db, client_id, name, sort_code, full_number, own, who, day, request):
        """A new bank account from a request. One that is not in the client's own name is refused at once. Gives its row."""
        sort_code, full_number = sort_code.strip().upper(), re.sub(r"\s", "", full_number)
        if not re.fullmatch(r"ZZ-\d\d-\d\d", sort_code) or not re.fullmatch(r"\d{8}", full_number):
            raise NotPossible(text("practice_bank_account", day))
        return db.execute("""INSERT INTO bank_accounts (client_id, name, sort_code, full_number, state, added_on, added_by, request)
                             VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                          [client_id, name.strip(), sort_code, full_number, CALL_BACK if own else NOT_USED, f"{day}", who, request]).lastrowid

    def of(self, client_id, day):
        """Newest first, without the sort code and the full number."""
        rows = self.database.rows(f"SELECT {SHOWN} FROM bank_accounts WHERE client_id = ? ORDER BY row DESC", [client_id])
        return [self._now(row, day) for row in rows]

    def one(self, row, day):
        rows = self.database.rows(f"SELECT {SHOWN} FROM bank_accounts WHERE row = ?", [row])
        return self._now(rows[0], day) if rows else None

    def for_payments(self, row):
        """With the sort code and the full number. Only the payments list may ask for this."""
        return self.database.rows("SELECT name, sort_code, full_number, confirmed_on, usable_from FROM bank_accounts WHERE row = ?", [row])[0]

    def confirmed(self, day):
        """Every confirmed bank account with its full number, the oldest first. Only the payments tool may ask for this."""
        rows = self.database.rows("SELECT client_id, name, sort_code, full_number, state, confirmed_on, usable_from FROM bank_accounts ORDER BY row")
        return [{name: value for name, value in row.items() if name != "state"} for row in rows if self._now(row, day)["state"] == CONFIRMED]

    def are_the_same(self, row, other):
        """If two rows hold the same bank account."""
        return len(self.database.rows("SELECT DISTINCT sort_code, full_number FROM bank_accounts WHERE row IN (?, ?)", [row, other])) == 1

    def held(self, client_id, day):
        """The confirmed bank account that we use when the client names no other one: the newest."""
        return next((row for row in self.of(client_id, day) if row["state"] == CONFIRMED), None)

    @staticmethod
    def _now(row, day):
        """After its extra days (rule extra_days_new_bank_account) the account is confirmed by itself."""
        return row | {"state": CONFIRMED} if row["state"] == WAITING and f"{day}" >= row["usable_from"] else row
