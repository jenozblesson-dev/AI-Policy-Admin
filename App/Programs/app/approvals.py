"""Who approves a request, and who may not. One approval up to the limit (rule second_approval_above), and two different people above it."""
from datetime import date

from app import ten_checks
from app.access import HEAD_OF_SERVICE
from app.dates import working_days_since
from app.exact import from_pence, to_pence
from app.database import NotPossible
from app.requests import SECOND_APPROVAL, amount_that_counts, approvals_needed
from app.sums import DoesNotFit, money
from app.rules import RulesMissing, rule, text
from app.suspicion import keep_out

APPROVED, REFUSED = "Approved", "Refused"
# Whoever did one of these things with a request cannot approve it as well
WORKED_ON_IT = {"New request", "Client chosen", "Client confirmed", "Agreed", "Amount set", "Bank account changed", "New bank account", "Bank account confirmed by a call back",
                "Pension details", "Difference settled", "This is a second one", "Request filled in", "Reading corrected", "Reading thrown away", "The client agreed to a normal payment"}


class Approvals:
    def __init__(self, tool):
        self.tool, self.database = tool, tool.database
        self.database.make(
            """CREATE TABLE IF NOT EXISTS approvals (row INTEGER PRIMARY KEY, request TEXT, decision TEXT, who TEXT, job TEXT, opened_at TEXT, at TEXT, why TEXT,
                everything INTEGER, before_tax INTEGER, tax INTEGER, for_client INTEGER, bank_account INTEGER, same_day INTEGER,
                fallen INTEGER NOT NULL DEFAULT 0, payment TEXT,
                after_movement INTEGER)""")

    def decisions(self, number):
        return [row | {name: from_pence(row[name]) for name in ("before_tax", "tax", "for_client") if row[name] is not None}
                for row in self.database.rows("SELECT * FROM approvals WHERE request = ? ORDER BY row", [number])]

    def for_payment(self, payment):
        return self.database.rows("SELECT who, job AS role, substr(at, 1, 16) AS at FROM approvals WHERE payment = ? ORDER BY row", [payment])

    def valid(self, request, figures=None):
        """The approvals that count now. Each one counts for exactly these figures and this bank account. The amount of a request for
        everything moves with the price, so there the approval is for "everything", until something else than the price or a charge changes the account."""
        given = [row for row in self.decisions(request["number"]) if row["decision"] == APPROVED and not row["fallen"] and not row["payment"]]
        if not given:
            return []
        try:
            now = self._as_approved(request, figures or self.tool.requests.figures(request))
        except (DoesNotFit, RulesMissing):
            return []
        return [row for row in given if all(row[name] == value for name, value in now.items())
                and not (request["everything"] and not request["booked"] and self.tool.book.changed_since(request["account"], row["after_movement"]))]

    @staticmethod
    def _as_approved(request, figures):
        same = {"everything": request["everything"], "bank_account": request["bank_account"], "same_day": request["same_day"]}
        return same if request["everything"] else same | {"before_tax": figures.before_tax, "tax": figures.tax, "for_client": figures.for_client}

    def seen(self, request):
        """What the approver sees on the page, as one short text. The approval counts only when it is still the same."""
        if request["everything"] and not request["booked"]:
            return f"everything {request['bank_account']} {request['same_day']}"
        figures = self.tool.requests.figures(request)
        return f"{figures.before_tax} {figures.tax} {figures.for_client} {request['bank_account']} {request['same_day']}"

    def opened(self, number, who):
        """This person is looking at the request now, before deciding."""
        self.tool.looks.opened(number, who)

    def worked_on(self, number):
        return {row["who"] for row in self.tool.record.entries(about=number) if row["what"] in WORKED_ON_IT}

    def problem(self, request, who, job, stands_in=False):
        """Why this person cannot decide about this request now, or None. stands_in: the team leader is away, or worked on the request."""
        given, people = self.valid(request), rule("approvers", self.tool.now())
        if self.tool.payments.live(request["number"]) or request["ended"]:
            return text("already_done", self.tool.now())
        if given and job != people["second"]:
            return text("gives_second_approval", self.tool.now(), job=people["second"])
        if not given and job != people["first"] and not (job == people["instead"] and stands_in):
            return text("gives_first_approval", self.tool.now(), job=people["first"]) + (" " + text("gives_it_instead", self.tool.now(), job=people["instead"])
                                                                                   if job == people["instead"] else "")
        if who in self.worked_on(request["number"]):
            return text("you_worked_on_it", self.tool.now())
        if who in {row["who"] for row in given}:
            return text("you_gave_the_first", self.tool.now())
        return None

    def not_ready(self, request):
        """Why nobody can approve this request now, or None."""
        stage = self.tool.requests.stage(request)
        if stage == ten_checks.HOLD:
            return text("on_hold", self.tool.now())
        if stage not in (ten_checks.READY, SECOND_APPROVAL):
            return request["sent_back"] or " ".join(check.reason for check in self.tool.requests.checks(request) if check.state != ten_checks.PASSED and check.reason)
        stopped = self.tool.money_may_not_move()
        if stopped or request["booked"]:
            return stopped
        option = self.tool.book.account(request["account"])["option"]
        if option:
            try:
                self.tool.prices.today(option, self.tool.now().date())
            except NotPossible as problem:
                return str(problem)
        return None

    def approve(self, number, who, job, stands_in=False, seen=None):
        """Gives the number of the payment when this was the last approval. All checks run again, and everything is saved together."""
        def work(db, request):
            problem = self.not_ready(request)
            if problem:
                raise NotPossible(problem)
            if seen is not None and seen != self.seen(request):
                raise NotPossible(text("changed_meanwhile", self.tool.now()))
            figures = self.tool.requests.figures(request)
            given = self.valid(request, figures)
            self.tool.requests.note_the_checks(db, request)
            self._save(db, request, APPROVED, who, job, figures, "the team leader worked on it or is away" if stands_in and job == HEAD_OF_SERVICE else "")
            if given or approvals_needed(amount_that_counts(request, figures.before_tax), request["asked_on"]) == 1:
                return self.tool.payments.make(db, request, figures, who)
            return None
        return self._decide(number, who, job, stands_in, work)

    def refuse(self, number, who, job, why, stands_in=False):
        """The request goes back to Customer Services."""
        keep_out(self.tool.now(), why)

        def work(db, request):
            if not why.strip():
                raise NotPossible(text("write_why", self.tool.now()))
            self._save(db, request, REFUSED, who, job, None, why.strip())
            self.fall_away(db, number)
            db.execute("UPDATE requests SET sent_back = ?, sent_back_by = ? WHERE number = ?", [why.strip(), who, number])
        self._decide(number, who, job, stands_in, work)

    def _decide(self, number, who, job, stands_in, work):
        try:
            with self.database.change() as db:
                request = self.tool.requests.one(number)
                problem = self.problem(request, who, job, stands_in)
                if problem:
                    raise NotPossible(problem)
                return work(db, request)
        except NotPossible as problem:
            with self.database.change() as db:
                on_hold = str(problem) == text("on_hold", self.tool.now())
                self.tool.note(db, who, "Approval not possible" + (", on hold" if on_hold else ""), number, str(problem))
            raise

    def _save(self, db, request, decision, who, job, figures, why):
        opened = self.tool.looks.at(db, request["number"], who)
        row = {"request": request["number"], "decision": decision, "who": who, "job": job, "opened_at": opened, "at": f"{self.tool.now():%Y-%m-%d %H:%M:%S}", "why": why,
               "everything": request["everything"], "bank_account": request["bank_account"], "same_day": request["same_day"],
               "after_movement": self.tool.book.last_movement(db)}
        if figures:
            row |= {"before_tax": to_pence(figures.before_tax), "tax": to_pence(figures.tax), "for_client": to_pence(figures.for_client)}
        db.execute(f"INSERT INTO approvals ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))
        amounts = f"{money(figures.before_tax)} pounds before tax, {money(figures.for_client)} for the client" if figures else ""
        self.tool.note(db, who, decision, request["number"], ", ".join(part for part in (job, amounts, why, f"page opened {opened}" if opened else "") if part), sums=[found for _, found in figures.sums] if figures else ())

    def fall_away(self, db, number):
        """Something that was approved has changed, so both approvals are needed again."""
        if db.execute("UPDATE approvals SET fallen = 1 WHERE request = ? AND decision = ? AND payment IS NULL AND NOT fallen", [number, APPROVED]).rowcount:
            self.tool.note(db, "The tool", "The approval fell away", number)

    def waiting_too_long(self):
        """Requests that have waited too long for the second approval (rule second_approval_waits)."""
        found, today = [], self.tool.now().date()
        for request in self.tool.requests.open():
            if self.tool.requests.stage(request) == SECOND_APPROVAL:
                since = date.fromisoformat(self.valid(request)[0]["at"][:10])
                if working_days_since(since, today) > rule("second_approval_waits", since):
                    found.append(request)
        return found
