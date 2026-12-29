"""What we know about the tax of each pension: the code from HMRC, the first withdrawal, and the tax-free money that the client took from us."""
from datetime import timedelta

from app.database import NotPossible
from app.exact import from_pence, to_pence
from app.rules import rule, text
from app.starting import _exact, day_text, sheet


class Pensions:
    def __init__(self, database, old, note):
        self.database, self.old, self.note = database, old, note
        database.make("""CREATE TABLE IF NOT EXISTS pensions (account TEXT PRIMARY KEY, tax_code TEXT, first_taken_on TEXT, tax_free_taken INTEGER NOT NULL DEFAULT 0,
            statement_due TEXT, statement_sent_by TEXT)""")
        if not database.rows("SELECT 1 FROM pensions LIMIT 1"):
            rows = [row for row in sheet("Accounts") if row["Product"] == "Personal Pension"]
            with database.change() as db:
                for row in rows:
                    db.execute("INSERT INTO pensions (account, tax_code, first_taken_on, tax_free_taken) VALUES (?, ?, ?, ?)",
                               [row["Account number"], row["Pension: tax code"], day_text(row["Pension: first money taken on"]),
                                to_pence(_exact(row["Pension: tax-free money taken from us (pounds)"]))])

    def of(self, account):
        rows = self.database.rows("SELECT * FROM pensions WHERE account = ?", [account])
        if not rows:
            return {"account": account, "tax_code": None, "first_taken_on": None, "tax_free_taken": from_pence(0), "statement_due": None, "statement_sent_by": None}
        return rows[0] | {"tax_free_taken": from_pence(rows[0]["tax_free_taken"])}

    def first_money_or_more(self, db, account, day, tax_free):
        """A pension withdrawal was sent. After the first one the client gets a statement (rule statement_within_days), and the day itself counts."""
        db.execute("UPDATE pensions SET tax_free_taken = tax_free_taken + ? WHERE account = ?", [to_pence(tax_free), account])
        db.execute("UPDATE pensions SET first_taken_on = ?, statement_due = ? WHERE account = ? AND first_taken_on IS NULL",
                   [f"{day}", f"{day + timedelta(rule('statement_within_days', day) - 1)}", account])

    def statements_to_send(self):
        return self.database.rows("SELECT * FROM pensions WHERE statement_due IS NOT NULL AND statement_sent_by IS NULL ORDER BY statement_due")

    def statement_sent(self, account, who, day):
        with self.database.change() as db:
            if not db.execute("UPDATE pensions SET statement_sent_by = ? WHERE account = ? AND statement_due IS NOT NULL AND statement_sent_by IS NULL", [who, account]).rowcount:
                raise NotPossible(text("already_done", day))
            self.note(db, who, "Statement about the lower yearly allowance sent", account)

    def taken_between(self, account, first, last, except_request):
        """If money was taken from this pension in these days, in the old records or here."""
        client = self.database.rows("SELECT client_id FROM accounts WHERE number = ?", [account])[0]["client_id"]
        first, last = f"{first}", f"{last}"
        if any(row["date_paid"] and first <= row["date_paid"] <= last for row in self.old.withdrawals(client)):
            return True
        return bool(self.database.rows("SELECT 1 FROM requests WHERE account = ? AND number <> ? AND tax_taken_on BETWEEN ? AND ?", [account, except_request, first, last]))
