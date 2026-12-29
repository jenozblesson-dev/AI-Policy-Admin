"""The one-off charges of document 07: opening an account for a company or trust, a same-day payment, paper statements, and a copy of an old
statement. Each one has a request behind it. All but the same-day charge wait for the click of the Payments Manager."""
from datetime import date

from app import jobs, sums
from app.access import PAYMENTS_MANAGER
from app.charges import Charge
from app.database import NotPossible
from app.dates import in_words
from app.exact import from_pence, to_pence
from app.rules import named, rule, text
from app.sums import money
from app.suspicion import keep_out

OPENING, SAME_DAY, PAPER, OLD_COPY = "Opening an Investment Account", "Same-day payment", "Paper statements", "Copy of an old statement"
RULE_OF = {OPENING: "company_opening", SAME_DAY: "same_day_charge", PAPER: "paper_statements", OLD_COPY: "old_statement"}
NOTED, WAITING, TAKEN, REFUSED = "Noted", "Waiting", "Taken", "Refused"
LEFT_OUT = "Released, not taken"  # because the charges of the client were stopped. Only the page "Stops" may show it


def years_later(day, years):
    return day.replace(year=day.year + years, day=28 if (day.month, day.day) == (2, 29) else day.day)


def is_free_with(note):
    """If a support note of the CRM says that the client needs statements on paper or in large print. Then they are free (document 07)."""
    return any(word in note["what_we_do"].casefold() for word in ("paper", "print", "braille"))


class OtherCharges:
    def __init__(self, tool):
        self.tool, self.database = tool, tool.database
        self.database.make("""CREATE TABLE IF NOT EXISTS other_charges (row INTEGER PRIMARY KEY, kind TEXT, account TEXT, pounds INTEGER, asked TEXT, request TEXT,
            noted_by TEXT, noted_on TEXT, state TEXT, movement INTEGER, decided_by TEXT, decided_on TEXT)""")

    def all(self, **which):
        where = " AND ".join(f'"{name}" = ?' for name in which) or "1"
        return [row | {"pounds": from_pence(row["pounds"])} for row in self.database.rows(f"SELECT * FROM other_charges WHERE {where} ORDER BY row", list(which.values()))]

    def waiting(self):
        return self.all(state=WAITING)

    def is_waiting(self, row):
        return self.all(row=row)[0]["state"] in (NOTED, WAITING)

    def as_charge(self, row):
        steps = (sums.Step(row["kind"], row["asked"], money(row["pounds"])),)
        return Charge(row["account"], row["kind"], sums.Sum(row["pounds"], steps, "A one-off charge from the list of other charges.", named(RULE_OF[row["kind"]])), other=row["row"])

    # What the client asked for

    def paper_statements(self, account, who, asked):
        """A charge for each year, and free for a client who needs paper or large print."""
        client_id, today = self.tool.book.account(account)["client_id"], self.tool.now().date()
        for note in self.tool.crm.support_notes(client_id):
            if is_free_with(note):
                raise NotPossible(text("paper_free" if note["confirmed"] else "paper_maybe_free", today, note=note["what_we_do"]))
        taken = [row["date_taken"] for row in self.tool.old.charges(client_id) if row["service"] == PAPER]
        taken += [row["decided_on"] or row["noted_on"] for row in self.all(account=account, kind=PAPER) if row["state"] != REFUSED]
        if taken and years_later(date.fromisoformat(max(taken)), 1) > today:
            raise NotPossible(text("paper_already_paid", today, day=in_words(date.fromisoformat(max(taken)))))
        self._note(PAPER, account, who, asked)

    def old_statement(self, account, who, statement_day, asked):
        today = self.tool.now().date()
        if years_later(statement_day, rule("old_statement_after", today)) >= today:
            raise NotPossible(text("copy_is_free", today))
        self._note(OLD_COPY, account, who, f"{asked.strip()}. Statement of {in_words(statement_day)}" if asked.strip() else "")

    def _note(self, kind, account, who, asked):
        keep_out(self.tool.now(), asked)
        if not asked.strip():
            raise NotPossible(text("charge_without_request", self.tool.now()))
        with self.database.change() as db:
            self.prepare(db, kind, account, who, asked.strip())

    # From the note to the money

    def prepare(self, db, kind, account, who, asked, request=None):
        """Saved at once. It waits for the Payments Manager as soon as the job may work."""
        state = WAITING if self.tool.jobs.may_work("ADM-3") else NOTED
        row = db.execute("INSERT INTO other_charges (kind, account, pounds, asked, request, noted_by, noted_on, state) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         [kind, account, to_pence(rule(RULE_OF[kind], self.tool.now())), asked, request, who, f"{self.tool.now():%Y-%m-%d}", state]).lastrowid
        self.tool.note(db, who, "One-off charge noted", account, f"{kind}: {asked}")
        return row

    def prepare_noted(self):
        if self.tool.jobs.may_work("ADM-3") and self.all(state=NOTED):
            with self.database.change() as db:
                db.execute("UPDATE other_charges SET state = ? WHERE state = ?", [WAITING, NOTED])

    def same_day(self, db, request, who):
        """The payment was really sent on the day of asking. The approval of the withdrawal covers the charge. Without a right price it waits for a click."""
        if self.all(kind=SAME_DAY, request=request["number"]):
            return
        pence = to_pence(rule(RULE_OF[SAME_DAY], self.tool.now()))
        row = db.execute("INSERT INTO other_charges (kind, account, pounds, asked, request, noted_by, noted_on, state) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         [SAME_DAY, request["account"], pence, f"Request {request['number']}", request["number"], who, f"{self.tool.now():%Y-%m-%d}", WAITING]).lastrowid
        account = self.tool.book.account(request["account"], db)
        if not account["units"] or not any(price["option"] == account["option"] for price in self.tool.prices.to_check(self.tool.now().date())):
            self.tool.charges.take(db, self.as_charge({"row": row, "kind": SAME_DAY, "account": request["account"], "asked": f"Request {request['number']}", "pounds": from_pence(pence)}),
                                   f"Request {request['number']}", who)

    def _decide(self, row, job):
        if job != PAYMENTS_MANAGER:
            raise NotPossible(text("only_payments_manager", self.tool.now()))
        found = self.all(row=row)
        if not found or found[0]["state"] != WAITING:
            raise NotPossible(text("already_done", self.tool.now()))
        return found[0]

    def release(self, row, who, job):
        """The charge of a client whose charges are stopped stays in the account, and nothing here says so."""
        with self.database.change() as db:
            charge = self._decide(row, job)
            problem = self.tool.money_may_not_move()
            if problem:
                raise NotPossible(problem)
            if self.tool.value(charge["account"], self.tool.now().date()).result < charge["pounds"]:
                raise NotPossible(text("charge_too_large", self.tool.now()))
            if charge["account"] in self.tool.runs.frozen():
                db.execute("UPDATE other_charges SET state = ?, decided_by = ?, decided_on = ? WHERE row = ?", [LEFT_OUT, who, f"{self.tool.now():%Y-%m-%d}", row])
            else:
                self.tool.charges.take(db, self.as_charge(charge), f"One-off charge {row}", who)
            self.tool.note(db, who, "One-off charge released", charge["account"], f"{charge['kind']}, {money(charge['pounds'])} pounds")
            self._line(db, charge, jobs.TAKEN, who)

    def refuse(self, row, who, job):
        with self.database.change() as db:
            charge = self._decide(row, job)
            db.execute("UPDATE other_charges SET state = ?, decided_by = ?, decided_on = ? WHERE row = ?", [REFUSED, who, f"{self.tool.now():%Y-%m-%d}", row])
            self.tool.note(db, who, "One-off charge refused", charge["account"], charge["kind"])
            self._line(db, charge, jobs.NOT_USED, who)

    def _line(self, db, charge, decision, who):
        self.tool.jobs.suggestion(db, "ADM-3", f"One-off charge of {charge['account']}", f"{charge['kind']}, {money(charge['pounds'])} pounds", named(RULE_OF[charge["kind"]]), decision, who, "Charges")
