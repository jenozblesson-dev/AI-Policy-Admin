"""What the payments tool reads here, and what it reports: payments that were sent, refused or came back, and money that moved on.

An event is something that happened at the bank. So it is booked also when the client was stopped in the meantime, or when all money that leaves was stopped. Each event counts once.
The payments tool sees that a payment is on hold, and never why.
"""
import json
from datetime import datetime

from app.book import CLOSED, Line, NotRight
from app.database import NotPossible
from app.exact import from_pence
from app.payments import DIED, NOT_SAID, READY, SENT
from app.rules import text
from app.runs import RELEASED
from app.stand_in import NoAnswer
from app.sums import money

WHO = "The payments tool"
SERVICE, CLIENT_CARE, PAYMENTS = TEAMS = ("Customer Services", "Client Care", "Payments")
KINDS = ("Account closed", "Number wrong", "Name does not match", "Account cannot take it", "Client sent it back", DIED, NOT_SAID)
GIVEN = ("number", "replaces", "kind", "request", "client_id", "account", "name", "sort_code", "full_number", "confirmed_on", "usable_from", "same_day", "due", "state", "approvals", "asked_on")


class Unknown(ValueError):
    """A payment or a client that we do not have."""


class NotNow(Exception):
    """Nothing was saved. The same message can come again later."""


class DoesNotFit(Exception):
    """The event does not fit our record, so nothing was booked."""


def words(pounds):
    return f"{pounds:.2f}"


class PaymentsLink:
    def __init__(self, tool):
        self.tool, self.database = tool, tool.database
        self.database.make("CREATE TABLE IF NOT EXISTS payment_events (id TEXT PRIMARY KEY, event TEXT NOT NULL, at TEXT NOT NULL)",
                           """CREATE TABLE IF NOT EXISTS tasks (row INTEGER PRIMARY KEY, key TEXT UNIQUE, at TEXT NOT NULL, team TEXT NOT NULL, client_id TEXT, payment TEXT, text TEXT NOT NULL,
                               done_by TEXT, done_at TEXT)""")

    # What it reads

    def now(self):
        """Everything of this moment."""
        tool, today = self.tool, self.tool.now().date()
        pots = tool.book.pots("going_out")
        payments = [{name: row[name] for name in GIVEN} | {name: words(row[name]) for name in ("before_tax", "tax", "for_client")} | {"held": words(tool.payments.held(row, pots))}
                    for row in tool.payments.ready_for_payments()]
        clients = tool.crm.clients().values()
        return {
            "payments": payments,
            "clients": [{"client_id": row["client_id"], "name": row["client_name"], "type": row["client_type"], "product": row["product"]} for row in clients],
            "people": [{"client_id": row["client_id"], "role": who["role"], "name": who["full_name"]} for row in clients for who in tool.crm.people(row["client_id"])],
            "bank_accounts": tool.bank.confirmed(today),
            "accounts": [{"number": row["number"], "client_id": row["client_id"], "product": row["product"], "status": row["status"], "monthly": False,  # we do not know who pays each month
                          "took_money": self._took_money(row)} for row in tool.book.accounts()],
            "typed_in": [{"number": row["row"], "arrived": row["arrived"], "amount": words(row["pounds"]), "sender": row["sender"], "client_id": tool.book.account(row["account"])["client_id"], "state": row["state"]}
                         for row in tool.money_in.all(line=None)],
            "book_is_right": tool.checks.stopped(tool.now()) is None,
            "sending_stopped": tool.switches.money_is_stopped()}

    def _took_money(self, account):
        return account["product"] == "Personal Pension" and bool(self.tool.pensions.of(account["number"])["first_taken_on"])

    def day(self, day):
        """The end of a day, for the comparison with the balance of the bank."""
        pots = self.tool.book.at_the_end_of(day)
        units = self.database.rows("SELECT COALESCE(SUM(pounds), 0) AS pounds FROM lines WHERE pot = 'investments' AND day = ? AND kind IN ('Units sold', 'Units bought')", [f"{day}"])[0]["pounds"]
        charges = self.database.rows("SELECT kind, SUM(pounds) AS pounds FROM lines WHERE pot = 'charges' AND day <= ? GROUP BY kind HAVING SUM(pounds) <> 0 ORDER BY MIN(row)", [f"{day}"])
        return {"pots": {name: words(pots[name]) for name in ("cash", "going_out", "tax", "charges")}, "fund_net": words(from_pence(-units)),
                "charges_released": any((run["decided_at"] or "")[:10] == f"{day}" for run in self.tool.runs.all(state=RELEASED)),
                "charges": [[row["kind"], words(from_pence(row["pounds"]))] for row in charges]}

    # What it reports

    def take(self, event):
        """event is in the agreed form (payments_door.py). It is booked with its number in one step, so the same one again changes nothing."""
        body = json.dumps({name: f"{value}" for name, value in event.items()}, sort_keys=True)
        try:
            with self.database.change() as db:
                before = db.execute("SELECT event FROM payment_events WHERE id = ?", [event["id"]]).fetchone()
                if before:
                    if before["event"] != body:
                        raise NotPossible(text("already_done", self.tool.now()))
                    return
                row = self._payment(event["payment"]) if "payment" in event and event["event"] != "moved" else None
                getattr(self, f"_{event['event']}")(db, event, row)
                db.execute("INSERT INTO payment_events VALUES (?, ?, ?)", [event["id"], body, f"{self.tool.now():%Y-%m-%d %H:%M:%S}"])
        except (NotPossible, NotRight) as problem:
            raise DoesNotFit(self._does_not_fit(event, str(problem))) from None
        self._afterwards(event)

    def _payment(self, number):
        row = self.tool.payments.as_saved(number)
        if not row:
            raise Unknown
        return row

    def _must_be(self, row, state):
        if row["state"] != state:
            raise NotPossible(row["state"])

    def _does_not_fit(self, event, problem):
        """A person of Payments looks at it, once for each event. Without the release nothing left, so there is nothing to look at."""
        if event["event"] == "released":
            return problem
        about = event.get("payment") or event.get("line") or event["event"]
        said = text("bank_does_not_fit", self.tool.now(), about=about, state=problem.rstrip("."))
        with self.database.change() as db:
            self.add_task(db, PAYMENTS, said, key=f"does not fit {event['id']}")
        return said

    def _afterwards(self, event):
        """What follows from it. When a tool does not answer now, the next run of every minute or the look of the next morning does it."""
        try:
            if event["event"] == "sent":
                self.tool.messages.about(self._payment(event["payment"])["request"])
            elif event["event"] == "not_paid" and self.tool.jobs.may_work("ADM-3"):
                self.tool.mistakes.look()
        except NoAnswer:
            return

    def _released(self, db, event, row):
        """Just before it goes to the bank. From now on nobody can cancel it here."""
        problem = None if row["state"] == READY else row["state"]
        problem = problem or self.tool.payments.why_not(row)
        if problem:
            raise NotPossible(problem)
        db.execute("UPDATE payments SET released_at = ? WHERE number = ?", [f"{event['at']:%Y-%m-%d %H:%M}", row["number"]])

    def _sent(self, db, event, row):
        self._must_be(row, READY)
        self.tool.payments.has_left(db, row, event["at"], WHO)

    def _refused(self, db, event, row):
        self._must_be(row, READY)
        self.tool.payments.was_refused(db, row, event["at"], WHO)

    def _came_back(self, db, event, row):
        self._must_be(row, SENT)
        if self.tool.payments.not_paid(payment=row["number"]):
            raise NotPossible(text("not_paid_before", self.tool.now()))
        self.tool.payments.is_back(db, row, event["at"], WHO, event["kind"])
        self._look_first(db, row, event["kind"])

    def _return_reason(self, db, event, row):
        if not row["came_back_on"]:
            raise NotPossible(row["state"])
        db.execute("UPDATE payments SET return_kind = ?, passed_on_by = NULL WHERE number = ?", [event["kind"], row["number"]])
        self._look_first(db, row, event["kind"])

    def _look_first(self, db, row, kind):
        """After a death only Client Care gets a task. When the bank meant something else, that task goes away again."""
        key = f"died {row['number']}"
        db.execute("DELETE FROM tasks WHERE key = ?", [key])
        if kind == DIED:
            self.add_task(db, CLIENT_CARE, text("may_have_died", self.tool.now(), payment=row["number"]), row["client_id"], row["number"], key)

    def _not_paid(self, db, event, row):
        self._must_be(row, SENT)
        before = next(iter(self.tool.payments.not_paid(difference=event["difference"])), None)
        if before and (before["payment"], before["pounds"]) == (row["number"], event["amount"]):
            return
        if before or event["amount"] > self.tool.payments.really_paid(row):
            raise NotPossible(text("not_paid_too_much", self.tool.now(), pounds=money(self.tool.payments.really_paid(row))))
        self.tool.payments.was_not_paid(db, row, event["amount"], event["difference"], event["at"], WHO)

    def _moved(self, db, event, _):
        """Our charges went to Fernhaven's own account, or the tax to HMRC."""
        parts = self.tool.book.oldest_in(db, event["pot"], event["amount"])
        if parts is None:
            raise NotPossible(text("pot_holds_less", self.tool.now(), pounds=money(event["amount"])))
        lines, cause = [line for account, part in parts for line in (Line(account, event["pot"], -part), Line(account, "outside", part))], f"Own payment {event['payment']}"
        if event["pot"] == "charges":
            self.tool.book.write(db, event["at"], "Charges to Fernhaven", cause, lines)
        else:
            self.tool.book.write(db, event["at"], "Tax for HMRC", cause, lines)
        self.tool.note(db, WHO, "Charges to Fernhaven" if event["pot"] == "charges" else "Tax for HMRC", event["payment"], f"{money(event['amount'])} pounds")

    def _relief(self, db, event, _):
        """HMRC paid the tax relief. It goes into each pension at the price of today."""
        problem = self.tool.money_may_not_move()
        if problem:
            raise NotNow(problem)
        now, cause = self.tool.now(), f"Bank line {event['line']}"
        for client_id, pounds in event["parts"]:
            number = self.tool.money_in.account_of(client_id)
            if not number:
                raise Unknown
            self.tool.book.write(db, now, "Tax relief arrived", cause, [Line(number, "outside", -pounds), Line(number, "cash", pounds)])
            self.tool.money_in.relief_arrived(db, number, pounds)
            self.tool.note(db, WHO, "Tax relief arrived", number, f"{money(pounds)} pounds")
            if self.tool.book.account(number, db)["status"] in CLOSED:
                self.add_task(db, SERVICE, text("relief_for_a_closed_account", now, pounds=money(pounds), account=number), client_id)
                continue
            try:
                self.tool.trades.buy(db, number, pounds, cause)
            except NotPossible as problem:  # no right price today
                raise NotNow(str(problem)) from None

    def _task(self, db, event, _):
        if event["client_id"] and not self.tool.crm.client(event["client_id"]):
            raise Unknown
        self.add_task(db, event["team"], event["text"], event["client_id"])

    def book_money(self, given):
        if not self.tool.money_in.account_of(given["client_id"]):
            return self.tool.money_in.check(None, given["amount"], given["arrived"])
        problem = self.tool.money_may_not_move()
        if problem:
            raise NotNow(problem)
        try:
            return self.tool.money_in.from_the_bank(given["line"], given["client_id"], given["amount"], given["arrived"], given["sender"], WHO)
        except NotPossible as problem:  # no right price today
            raise NotNow(str(problem)) from None

    def check_money(self, given):
        return self.tool.money_in.check(self.tool.money_in.account_of(given["client_id"]), given["amount"], given["arrived"], line=given["line"])

    # The tasks that come from there

    def tasks(self, **which):
        where = " AND ".join(f'"{name}" IS ?' for name in which) or "1"
        return self.database.rows(f"SELECT * FROM tasks WHERE {where} ORDER BY row", list(which.values()))

    def add_task(self, db, team, said, client_id=None, payment=None, key=None):
        db.execute("INSERT OR IGNORE INTO tasks (key, at, team, client_id, payment, text) VALUES (?, ?, ?, ?, ?, ?)", [key, f"{self.tool.now():%Y-%m-%d %H:%M}", team, client_id, payment, said])

    def done(self, row, who, pass_on=False):
        """pass_on: the client is alive, so Customer Services can ask for another bank account."""
        with self.database.change() as db:
            task = db.execute("SELECT * FROM tasks WHERE row = ? AND done_by IS NULL", [row]).fetchone()
            if not task or pass_on and not task["payment"]:
                raise NotPossible(text("already_done", self.tool.now()))
            db.execute("UPDATE tasks SET done_by = ?, done_at = ? WHERE row = ?", [who, f"{self.tool.now():%Y-%m-%d %H:%M}", row])
            if pass_on:
                db.execute("UPDATE payments SET passed_on_by = ? WHERE number = ?", [who, task["payment"]])
            self.tool.note(db, who, "Task passed on" if pass_on else "Task done", f"Task {row}", task["payment"] or "")


def moment(value):
    return datetime.strptime(value, "%Y-%m-%d %H:%M")
