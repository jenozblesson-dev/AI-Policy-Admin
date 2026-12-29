"""Payments: from the last approval to "Sent". The list ready-for-payments is read by the Payments Manager, or by the payments tool
when it is joined (payments_link.py). While switches.money_is_stopped() is true, nothing may go.

A payment number never changes its meaning. When an amount, the bank account or the same-day choice has to change, the old number is
"Cancelled" and the next approval makes a new one. The same is true after a payment came back.
"""
from datetime import date

from app import sums, ten_checks
from app.bank import CONFIRMED, NOT_USED
from app.book import Line
from app.charges import month_in_words
from app.dates import in_words
from app.database import NotPossible
from app.exact import from_pence, to_pence
from app.rules import text
from app.sums import money
from app.suspicion import keep_out

READY, ON_HOLD, CANCELLED, SENT, CAME_BACK, REFUSED = "Ready", "On hold", "Cancelled", "Sent", "Came back", "Refused by the bank"
WITHDRAWAL, MISSING_PART = "Withdrawal", "Missing part of a withdrawal"
MONEY = ("before_tax", "tax", "for_client")
DIED, NOT_SAID = "Client may have died", "Not said"  # two of the reasons why a payment came back. Customer Services does not ask the client for another account then


class Payments:
    def __init__(self, tool):
        self.tool, self.database, self.book = tool, tool.database, tool.book
        self.database.make("""CREATE TABLE IF NOT EXISTS payments (number TEXT PRIMARY KEY, replaces TEXT, kind TEXT, request TEXT, client_id TEXT, account TEXT,
            bank_account INTEGER, before_tax INTEGER, tax INTEGER, for_client INTEGER, same_day INTEGER, due TEXT, state TEXT, made_at TEXT,
            sent_on TEXT, sent_by TEXT, came_back_on TEXT, cancelled_on TEXT, cancelled_by TEXT)""",
                           "CREATE TABLE IF NOT EXISTS not_paid (difference TEXT PRIMARY KEY, payment TEXT NOT NULL, pounds INTEGER NOT NULL, day TEXT NOT NULL)")
        there = {column["name"] for column in self.database.rows("PRAGMA table_info(payments)")}  # a file from before the payments tool was joined has four columns less
        self.database.make(*(f"ALTER TABLE payments ADD COLUMN {name} TEXT" for name in ("released_at", "refused_on", "return_kind", "passed_on_by") if name not in there))

    # Reading

    def _saved(self, **which):
        """As they are in the file. If a payment is on hold is not saved, but worked out each time."""
        where = " AND ".join(f'"{name}" IS ?' for name in which) or "1"
        return [row | {name: from_pence(row[name]) for name in MONEY} | {"same_day": bool(row["same_day"])}
                for row in self.database.rows(f"SELECT * FROM payments WHERE {where} ORDER BY number", list(which.values()))]

    def of_request(self, request):
        return self._saved(request=request)

    def not_sent_yet(self):
        return self._saved(state=READY)

    def live(self, request):
        """The payment of this request that will be sent or was sent, if there is one."""
        return next((row for row in self.of_request(request) if row["state"] in (READY, SENT)), None)

    def _with_state(self, row):
        """With the state of this moment, the bank account, the approvals, and the day on which the client asked: every field that the payments
        tool gets. asked_on stays the day of the first request, also for the next try and for a missing part. It decides which limit counts."""
        bank = self.tool.bank.for_payments(row["bank_account"])
        state = ON_HOLD if row["state"] == READY and self.on_hold(row) else row["state"]
        return row | bank | {"state": state, "approvals": self.tool.approvals.for_payment(row["number"]), "asked_on": self.tool.requests.one(row["request"])["asked_on"]}

    def as_saved(self, number):
        """Without the state of this moment, so nobody is asked about a stop."""
        return next(iter(self._saved(number=number)), None)

    def one(self, number):
        rows = self._saved(number=number)
        return self._with_state(rows[0]) if rows else None

    def ready_for_payments(self):
        """The list. A payment to a new bank account comes onto it on the first day when that account can be used.
        Read the state again just before anything is sent: only "Ready" may go."""
        today = f"{self.tool.now():%Y-%m-%d}"
        return [row for row in map(self._with_state, self._saved()) if row["state"] == CANCELLED or row["usable_from"] <= today]

    def why_not(self, row):
        """Why nobody may send this payment now, or None."""
        return self.on_hold(row) or (text("money_is_stopped", self.tool.now()) if self.tool.switches.money_is_stopped() else None)

    def on_hold(self, row):
        """Why this one payment, with all its approvals, cannot be sent, or None. The checks run again here. The emergency switch is not
        a reason: it stops the sending of all payments, and they stay "Ready"."""
        request = self.tool.requests.one(row["request"])
        failed = [check for check in self.tool.requests.checks(request) if check.state != ten_checks.PASSED]
        if any(check.no == 8 for check in failed):
            return text("on_hold", self.tool.now())
        if failed:
            return " ".join(check.reason for check in failed)
        return None

    def not_sent(self, db):
        """Pounds for each account that wait in "Money going out". A payment that came back counts until its next try was sent."""
        rows = db.execute("""SELECT account, SUM(booked_for_client) AS pounds FROM requests WHERE booked IS NOT NULL
                             AND NOT EXISTS (SELECT 1 FROM payments WHERE request = requests.number AND state = ?) GROUP BY account""", [SENT])
        return {row["account"]: from_pence(row["pounds"]) for row in rows}

    # The last approval

    def make(self, db, request, figures, who):
        """Everything of the last approval, inside its change. Gives the number of the payment."""
        earlier = self.of_request(request["number"])
        if not request["booked"]:
            self._take_from_the_account(db, request, figures)
            self.tool.reading.decided(db, request, who, booked=True)
        # The tax stands on the first number that was sent, so that HMRC is not paid twice
        tax = from_pence(0) if any(row["sent_on"] for row in earlier) else figures.tax
        last = db.execute("SELECT MAX(number) AS number FROM payments").fetchone()["number"]
        number = f"P-{int(last[2:]) + 1 if last else 1:04}"
        row = {"number": number, "replaces": earlier[-1]["number"] if earlier else None, "kind": MISSING_PART if request["missing_part"] else WITHDRAWAL, "request": request["number"], "client_id": request["client_id"],
               "account": request["account"], "bank_account": request["bank_account"], "before_tax": to_pence(figures.before_tax), "tax": to_pence(tax), "for_client": to_pence(figures.for_client),
               "same_day": request["same_day"], "due": f"{self.tool.requests.due(request).result}", "state": READY, "made_at": f"{self.tool.now():%Y-%m-%d %H:%M}"}
        db.execute(f"INSERT INTO payments ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))
        db.execute("UPDATE approvals SET payment = ? WHERE request = ? AND decision = 'Approved' AND payment IS NULL AND NOT fallen", [number, request["number"]])
        self.tool.note(db, "The tool", "Payment made", request["number"], f"{number}, {money(figures.for_client)} pounds for the client" + (f", takes the place of {row['replaces']}" if row["replaces"] else ""), sums=[*(found for _, found in figures.sums), self.tool.requests.due(request)])
        return number

    def _take_from_the_account(self, db, request, figures):
        """Units become cash at the price of the day. Then the open charges are taken, if the client takes everything, and the withdrawal is prepared."""
        now, account, cause = self.tool.now(), self.book.account(request["account"]), f"Request {request['number']}"
        number, day = account["number"], now.date()
        self.tool.trades.sell(db, number, figures.before_tax, cause, everything=bool(request["everything"]))
        for charge in [*figures.open_charges, *([figures.this_month] if figures.this_month else [])]:
            self.tool.charges.take(db, charge, cause, cause)
        # These charges are paid now, so they are not in a monthly run any more
        db.execute("DELETE FROM run_lines WHERE account = ? AND run IN (SELECT runs.row FROM runs JOIN monthly_charges ON runs.month = monthly_charges.month WHERE account = ? AND state = 'Waiting')",
                   [number, number])
        lines = [Line(number, "cash", -figures.before_tax), Line(number, "going_out", figures.for_client)] + ([Line(number, "tax", figures.tax)] if figures.tax else [])
        movement = self.book.write(db, now, "Withdrawal", cause, lines, figures.sums)
        db.execute("UPDATE requests SET booked = ?, booked_on = ?, booked_before_tax = ?, booked_tax = ?, booked_for_client = ?, tax_taken_on = ? WHERE number = ?",
                   [movement, f"{day}", to_pence(figures.before_tax), to_pence(figures.tax), to_pence(figures.for_client), f"{day}" if account["product"] == "Personal Pension" else None, request["number"]])

    # What happens to a payment

    def _still(self, number, *states):
        """The payment, if it is still in one of these states. It is called inside a change, so a second window waits and then finds it done."""
        rows = self._saved(number=number)
        if not rows:
            raise NotPossible(text("no_such_payment", self.tool.now()))
        if rows[0]["state"] not in states:
            raise NotPossible(text("already_done", self.tool.now()))
        return rows[0]

    def sent(self, number, who):
        """The money has left the bank."""
        now = self.tool.now()
        with self.database.change() as db:
            row = self._still(number, READY)
            problem = self.why_not(row)
            if problem:
                raise NotPossible(problem)
            bank = self.tool.bank.one(row["bank_account"], now.date())
            if bank["state"] != CONFIRMED:
                raise NotPossible(text("bank_account_usable_from", self.tool.now(), day=in_words(date.fromisoformat(bank["usable_from"]))))
            self.has_left(db, row, now, who)
        self.tool.messages.about(row["request"])

    def has_left(self, db, row, now, who):
        """The bank has paid it out. now is the moment when that happened."""
        number, account = row["number"], row["account"]
        self.book.write(db, now, "Payment sent", f"Payment {number}", [Line(account, "going_out", -row["for_client"]), Line(account, "outside", row["for_client"])])
        db.execute("UPDATE payments SET state = ?, sent_on = ?, sent_by = ? WHERE number = ?", [SENT, f"{now:%Y-%m-%d}", who, number])
        self.tool.requests.note_the_checks(db, self.tool.requests.one(row["request"]))
        self.tool.note(db, who, "Payment sent", row["request"], number)
        self.tool.reading.forget_the_scan(db, row["request"])
        request = self.tool.requests.one(row["request"])
        if row["same_day"] and request["at"][:10] == f"{now:%Y-%m-%d}":
            self.tool.other_charges.same_day(db, request, who)
        self._after_the_first_sending(db, row, now)

    def _after_the_first_sending(self, db, row, now):
        request, account = self.tool.requests.one(row["request"]), self.book.account(row["account"])
        if request["missing_part"]:
            return self.tool.mistakes.paid(db, request["number"])
        if any(other["sent_on"] for other in self.of_request(row["request"])):
            return
        if account["product"] == "Personal Pension":
            tax_free = sums.pension_tax(request["booked_before_tax"], self.tool.pensions.of(account["number"])["tax_code"], date.fromisoformat(request["tax_taken_on"])).tax_free
            self.tool.pensions.first_money_or_more(db, account["number"], now.date(), tax_free)
        if request["everything"] and not account["units"] and not account["cash"]:
            db.execute("UPDATE accounts SET status = 'Closed', closed = ? WHERE number = ?", [f"{now:%Y-%m-%d}", account["number"]])
            self.tool.note(db, "The tool", "Account closed", account["number"], f"Everything was paid out with {row['number']}")

    def came_back(self, number, who):
        """The bank did not pay it out. The money waits with us again, and Customer Services asks the client for another bank account."""
        now = self.tool.now()
        with self.database.change() as db:
            self.is_back(db, self._still(number, READY, SENT), now, who)

    def is_back(self, db, row, now, who, kind=None):
        """kind is the reason, when the payments tool says it."""
        number = row["number"]
        if row["state"] == SENT:
            self.book.write(db, now, "Payment came back", f"Payment {number}", [Line(row["account"], "outside", -row["for_client"]), Line(row["account"], "going_out", row["for_client"])])
        db.execute("UPDATE payments SET state = ?, came_back_on = ?, return_kind = ? WHERE number = ?", [CAME_BACK, f"{now:%Y-%m-%d}", kind, number])
        self._never_again(db, row)
        self.tool.note(db, who, "Payment came back", row["request"], number)

    def was_refused(self, db, row, now, who):
        """The bank never sent it, so the money still waits in "Money going out"."""
        db.execute("UPDATE payments SET state = ?, refused_on = ? WHERE number = ?", [REFUSED, f"{now:%Y-%m-%d}", row["number"]])
        self._never_again(db, row)
        self.tool.note(db, who, "Payment refused by the bank", row["request"], row["number"])

    @staticmethod
    def _never_again(db, row):
        db.execute("UPDATE bank_accounts SET state = ? WHERE row = ?", [NOT_USED, row["bank_account"]])

    def was_not_paid(self, db, row, pounds, difference, now, who):
        """The bank paid less than we sent. The payment stays "Sent", and this part waits with us again until rule E3 makes a missing part of it."""
        db.execute("INSERT INTO not_paid VALUES (?, ?, ?, ?)", [difference, row["number"], to_pence(pounds), f"{now:%Y-%m-%d}"])
        self.book.write(db, now, "Not paid", f"Payment {row['number']}", [Line(row["account"], "outside", -pounds), Line(row["account"], "going_out", pounds)])
        self.tool.note(db, who, "Payment not paid in full", row["request"], f"{row['number']}, {money(pounds)} pounds")

    def not_paid(self, **which):
        """The parts that the bank did not pay, with their payment."""
        where = " AND ".join(f'"{name}" = ?' for name in which) or "1"
        return [row | {"pounds": from_pence(row["pounds"])} for row in self.database.rows(f"SELECT * FROM not_paid WHERE {where} ORDER BY day, difference", list(which.values()))]

    def really_paid(self, row):
        """What the client got of a payment that was sent."""
        return row["for_client"] - sum(part["pounds"] for part in self.not_paid(payment=row["number"]))

    @staticmethod
    def waits_for_the_reason(row):
        """If Customer Services leaves the client alone for now: nobody knows yet why it came back, or Client Care looks at it first."""
        return row["state"] == CAME_BACK and row["return_kind"] in (NOT_SAID, DIED) and not row["passed_on_by"]

    def held(self, row, pots):
        """How much of "Money going out" is there for this payment. pots is what each account has in it."""
        waits = row["state"] in (READY, ON_HOLD) or row["state"] in (CAME_BACK, REFUSED) and self.of_request(row["request"])[-1]["number"] == row["number"]
        return min(row["for_client"], pots.get(row["account"], from_pence(0))) if waits else from_pence(0)

    def cancel(self, number, who, why):
        """Until a payment was sent, the team leader can cancel it. The request goes back to Customer Services."""
        keep_out(self.tool.now(), why)
        now = self.tool.now()
        if not why.strip():
            raise NotPossible(text("write_why", self.tool.now()))
        with self.database.change() as db:
            if self._still(number, READY, SENT)["state"] == SENT:
                raise NotPossible(text("payment_was_sent", self.tool.now()))
            row = self._still(number, READY)
            if row["released_at"]:
                raise NotPossible(text("payment_is_with_the_bank", self.tool.now()))
            db.execute("UPDATE payments SET state = ?, cancelled_on = ?, cancelled_by = ? WHERE number = ?", [CANCELLED, f"{now:%Y-%m-%d}", who, number])
            db.execute("UPDATE requests SET sent_back = ?, sent_back_by = ? WHERE number = ?", [why.strip(), who, row["request"]])
            self.tool.note(db, who, "Payment cancelled", row["request"], f"{number}: {why.strip()}")
            if not any(other["state"] in (CAME_BACK, REFUSED) for other in self.of_request(row["request"])) and not self.tool.requests.one(row["request"])["missing_part"]:
                self._back_into_the_account(db, row["request"], f"Payment {number} was cancelled")

    def may_give_up(self, request):
        """If the client can give up now: the money of this request waits with us, and no payment is on the list or was paid."""
        return bool(request["booked"] and not request["ended"] and not self.live(request["number"]) and self.of_request(request["number"]))

    def give_up(self, number, who):
        """A payment came back, and the client no longer wants the money at all. It goes back into the account, if no tax was sent."""
        with self.database.change() as db:
            request = self.tool.requests.one(number)
            if self.live(number):
                raise NotPossible(text("cancel_payment_first", self.tool.now()))
            if not self.may_give_up(request):
                raise NotPossible(text("already_done", self.tool.now()))
            if self.book.account(request["account"])["status"] != "Open" or any(row["sent_on"] and row["tax"] for row in self.of_request(number)):
                raise NotPossible(text("give_up_needs_a_person", self.tool.now()))
            self._back_into_the_account(db, number, f"The client gave up request {number}")
            db.execute("UPDATE requests SET ended = 'Client changed their mind', ended_by = ?, ended_at = ? WHERE number = ?", [who, f"{self.tool.now():%Y-%m-%d %H:%M}", number])
            self.tool.note(db, who, "Request ended", number, "The client no longer wants the money")
            self.tool.reading.forget_the_scan(db, number)

    def _back_into_the_account(self, db, number, cause):
        """The money and the tax go back into the option at the price of the day. After a first payment came back this is not done: the tax may
        be with HMRC already, so the money waits for a right bank account."""
        request, now = self.tool.requests.one(number), self.tool.now()
        number = request["account"]
        back = request["booked_before_tax"]
        lines = [Line(number, "going_out", -request["booked_for_client"]), Line(number, "cash", back)] + ([Line(number, "tax", -request["booked_tax"])] if request["booked_tax"] else [])
        self.book.write(db, now, "Withdrawal cancelled", cause, lines)
        if request["everything"]:
            # The account goes on, so the month in which everything was taken out is charged as usual at its end
            month = request["booked_on"][:7]
            part = db.execute("SELECT pounds FROM monthly_charges WHERE account = ? AND month = ?", [number, month]).fetchone()
            if part and part["pounds"]:
                given = from_pence(part["pounds"])
                self.book.write(db, now, f"Charge for {month_in_words(month)} given back", cause, [Line(number, "charges", -given), Line(number, "cash", given)])
                back += given
            db.execute("DELETE FROM monthly_charges WHERE account = ? AND month = ?", [number, month])
        self.tool.trades.buy(db, number, back, cause)
        db.execute("""UPDATE requests SET booked = NULL, booked_on = NULL, booked_before_tax = NULL, booked_tax = NULL, booked_for_client = NULL, tax_taken_on = NULL
                      WHERE number = ?""", [request["number"]])
