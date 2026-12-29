"""Requests for money: from the first words of the client to a result of the 10 checks."""
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from app import sums, ten_checks
from app.access import TEAM_LEADER
from app.bank import CALL_BACK, NOT_USED, WAITING
from app.charges import Charge
from app.client_words import order_to_the_ai, warning_sign
from app.database import NotPossible
from app.dates import in_words, working_days_since
from app.exact import NotExact, from_pence, to_pence
from app.figures import Figure
from app.names import is_own, may_be_own, plain
from app.rules import RulesMissing, ends, named, rule, text
from app.record import CHECKS
from app.stand_in import NoAnswer
from app.starting import day_text, sheet
from app.suspicion import keep_out
from app.who_asks import name_fits

NEW = "New"
SECOND_APPROVAL, WITH_PAYMENTS, PAID, ENDED = "Waiting for the second approval", "With Payments", "Paid", "Ended"
WHAT_WAS_APPROVED = {"client_id", "amount", "everything", "bank_account", "same_day"}
CAME_BACK = "Came back"
AMOUNT, BANK_ACCOUNT = "amount", "bank account"  # what only the client can tell us
# The word that the client may see for each stage. "Approved" and "Came back" are about the payment, see client_sees
CLIENT_SEES = {NEW: "Received", ten_checks.WAITING: "Received", ten_checks.SERVICE: "Being checked", ten_checks.READY: "Being checked", SECOND_APPROVAL: "Being checked", PAID: "Paid", ENDED: "Ended"}
# How a request came: a short name, and the words that people read. The list can grow, like CONFIRMED in ten_checks
HOW = {"phone": "Phone", "email": "Email", "letter": "Letter"}
OUR_MISTAKE, PORTAL = "our mistake", "portal"
HOW_WORDS = HOW | {OUR_MISTAKE: "Our own mistake", PORTAL: "Client portal"}  # nobody can choose the last two on a page
AGREED = {"call": "By phone, on the number that we hold", "first part": "Settled before the first part was paid"}
# What a person can put right after the AI read a request: (name in the form, what it is, column, when two values are the same)
CORRECTABLE = [("asker", "who asks", "asker", lambda value: value or None), ("same_day", "same-day payment", "same_day", bool), ("identity_passed", "security questions passed", "identity_by", bool),
               ("wise", "Pension Wise offered", "wise_by", bool), ("tax_told", "tax explained", "tax_told_by", bool), ("other_pension", "tax-free money from another pension", "other_pension", lambda value: value or None)]
EMPTY = ("client_id", "client_words", "account", "asker", "amount", "second_amount", "bank_account", "identity_by", "identity_at", "identity_how", "identity_words", "wise_by", "wise_on", "tax_told_by", "other_pension",
         "differs", "differs_by", "second_one_by")  # not a warning sign: the team leader decides about it
MONEY = {"amount", "whole_amount", "second_amount", "booked_before_tax", "booked_tax", "booked_for_client"}
COLUMNS = """number TEXT PRIMARY KEY, client_id TEXT, client_words TEXT, account TEXT, asker TEXT, how TEXT NOT NULL, sender TEXT, words TEXT NOT NULL,
    at TEXT NOT NULL, asked_on TEXT NOT NULL, amount INTEGER, everything INTEGER NOT NULL DEFAULT 0, second_amount INTEGER, same_day INTEGER NOT NULL DEFAULT 0, wants_today INTEGER NOT NULL DEFAULT 0, bank_account INTEGER,
    identity_by TEXT, identity_at TEXT, identity_how TEXT, identity_words TEXT, wise_by TEXT, wise_on TEXT, tax_told_by TEXT, other_pension TEXT,
    differs TEXT, differs_by TEXT, warning TEXT, order_to_ai TEXT, warning_by TEXT, second_one_by TEXT, entered_by TEXT, old INTEGER NOT NULL DEFAULT 0, missing_part INTEGER NOT NULL DEFAULT 0, whole_amount INTEGER,
    sent_back TEXT, sent_back_by TEXT, booked INTEGER, booked_on TEXT, booked_before_tax INTEGER, booked_tax INTEGER, booked_for_client INTEGER, tax_taken_on TEXT, ended TEXT, ended_by TEXT, ended_at TEXT,
    unread INTEGER NOT NULL DEFAULT 0"""


@dataclass(frozen=True)
class Figures:
    before_tax: Decimal
    tax: Decimal
    for_client: Decimal
    sums: tuple  # (name, sum) for each "Why?"
    open_charges: tuple = ()
    this_month: Charge | None = None




class Requests:
    def __init__(self, tool):
        self.tool, self.database = tool, tool.database
        self.database.make(f"CREATE TABLE IF NOT EXISTS requests ({COLUMNS})",
                           "CREATE TABLE IF NOT EXISTS first_checks (request TEXT, no TEXT, name TEXT, reason TEXT, PRIMARY KEY (request, no))",
                           "CREATE TABLE IF NOT EXISTS agreements (request TEXT, person TEXT, how TEXT, by TEXT, at TEXT, amount INTEGER, everything INTEGER, bank_account INTEGER)")

        self._take_over_old_ones()

    def _take_over_old_ones(self):
        """Two requests of 2026 are still open: W014, which is on hold, and W020, which waits for its second approval."""
        if self.database.rows("SELECT 1 FROM requests LIMIT 1"):
            return
        with self.database.change() as db:
            for row in self.tool.old.withdrawals():
                if row["date_paid"]:
                    continue
                client_id = row["client_id"]
                account, held = self.tool.book.accounts(client_id=client_id)[0], self.tool.bank.held(client_id, self.tool.now().date())
                values = {"number": row["number"], "client_id": client_id, "client_words": client_id, "account": account["number"], "how": "phone", "words": text("confirmed_in_old_record", self.tool.now()),
                          "asker": self.tool.crm.client(client_id)["main_contact"], "at": f"{row['date_asked']} 09:00", "asked_on": row["date_asked"], "amount": to_pence(row["asked"]), "bank_account": held["row"],
                          "identity_by": "The old record", "identity_how": "old record", "entered_by": "The old record", "old": 1}
                db.execute(f"INSERT INTO requests ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})", list(values.values()))
            for given in sheet("Approvals so far"):
                if given["First approval by"]:
                    request = db.execute("SELECT * FROM requests WHERE number = ?", [given["Withdrawal ID"]]).fetchone()
                    db.execute("""INSERT INTO approvals (request, decision, who, job, at, everything, before_tax, tax, for_client, bank_account, same_day)
                                  VALUES (?, 'Approved', ?, ?, ?, 0, ?, 0, ?, ?, 0)""",
                               [request["number"], given["First approval by"], TEAM_LEADER, day_text(given["First approval on"]), request["amount"], request["amount"], request["bank_account"]])

    # Reading

    def _row(self, row):
        return row | {name: from_pence(row[name]) for name in MONEY if row[name] is not None}

    def one(self, number):
        rows = self.database.rows("SELECT * FROM requests WHERE number = ?", [number])
        return self._row(rows[0]) if rows else None

    def all(self, **which):
        where = " AND ".join(f'"{name}" IS ?' for name in which) or "1"
        return [self._row(row) for row in self.database.rows(f"SELECT * FROM requests WHERE {where} ORDER BY number", list(which.values()))]

    def open(self, **which):
        return [row for row in self.all(**which) if self.stage(row, ignore=8) not in (PAID, ENDED)]

    def agreements(self, request):
        """Those that count now. Each one counts for exactly one amount and one bank account."""
        return self.database.rows("SELECT * FROM agreements WHERE request = ? AND amount IS ? AND everything = ? AND bank_account IS ? ORDER BY at",
                                  [request["number"], None if request["amount"] is None else to_pence(request["amount"]), request["everything"], request["bank_account"]])

    def client_sees(self, number):
        """The one word that the client may see. A stop never changes it, so it never goes back because of one."""
        request = self.one(number)
        payments = [row for row in self.tool.payments.of_request(number) if row["state"] != "Cancelled"]
        if payments and not request["ended"]:
            if payments[-1]["state"] != "Sent":
                return CAME_BACK if payments[-1]["state"] in ("Came back", "Refused by the bank") else "Approved"
            if not self.tool.payments.really_paid(payments[-1]):  # the bank paid nothing of it, so the word goes with the missing part
                missing = self.tool.mistakes.request_for_the_rest(payments[-1]["number"])
                return self.client_sees(missing) if missing else CLIENT_SEES[ten_checks.SERVICE]
        return CLIENT_SEES[self.stage(request, ignore=8)]

    def needed(self, request):
        """What only the client can tell us, while the request waits for exactly that. It is worked out without a stop, like the word for the client."""
        missing = [AMOUNT] * ((request["amount"] is None and not request["everything"]) or request["second_amount"] is not None) + [BANK_ACCOUNT] * (not self.bank_of(request))
        return missing if missing and self.stage(request, ignore=8) == ten_checks.WAITING else []

    def clients_that_fit(self, words):
        """Clients whose number or name is in these words."""
        words = plain(words or "")
        clients = self.tool.crm.clients().values()
        by_number = [client for client in clients if plain(client["client_id"]) in words.split()]
        return by_number or [client for client in clients if words and (
            words in (plain(client["client_name"]), plain(client["main_contact"]))
            or any(name_fits(words, person["full_name"]) for person in self.tool.crm.people(client["client_id"]))
            or set(words.split()) <= set(plain(client["client_name"]).split()))]

    def checks(self, request, now=None, ready=None, ignore=None):
        return ten_checks.run(self.tool, request, now or self.tool.now(), {} if ready is None else ready, ignore)

    def stage(self, request, ignore=None, ready=None):
        """Where the request stands. ignore leaves out one of the 10 checks."""
        if request["ended"]:
            return ENDED
        if request["unread"] and self.tool.reading.may_read():
            return NEW
        payment = self.tool.payments.live(request["number"])
        if payment and payment["sent_on"]:
            return PAID
        result = ten_checks.result([check for check in self.checks(request, ready=ready, ignore=ignore) if check.no != ignore])
        if result != ten_checks.READY:
            return result
        if payment:
            return WITH_PAYMENTS
        if request["sent_back"]:
            return ten_checks.SERVICE
        return SECOND_APPROVAL if self.tool.approvals.valid(request) else result

    def still_to_agree(self, request, client, people):
        """Joint clients and trusts: everyone else must agree ."""
        role = {"Joint clients": "client", "Trust": "trustee"}.get(client["client_type"])
        if not role:
            return []
        agreed = {row["person"] for row in self.agreements(request)} | {request["asker"]}
        return [person["full_name"] for person in people if role in person["role"].lower() and person["full_name"] not in agreed]

    def promised(self, account, except_request, ready):
        """What other requests of this account will still take out of it: those with a first approval, and earlier ones that can go ahead.
        A request for everything promises the whole value. ready keeps which earlier ones can go ahead, so that each is worked out only once."""
        total = Decimal(0)
        for row in self.all(account=account, ended=None, booked=None):
            if row["number"] == except_request or (row["amount"] is None and not row["everything"]):
                continue
            if row["number"] < except_request and row["number"] not in ready:
                ready[row["number"]] = self.stage(row, ignore=8, ready=ready) == ten_checks.READY  # a stop must not change another request
            if self.tool.approvals.valid(row) or (row["number"] < except_request and ready[row["number"]]):
                total += self.tool.value(account, self.tool.now().date()).result if row["everything"] else row["amount"]
        return total

    def same_before(self, request):
        """An earlier request of this client for the same amount a short time ago (rule same_amount_within_working_days). Never the request itself."""
        rows = [row for row in self.all(client_id=request["client_id"]) if row["number"] < request["number"]
                and (row["amount"], row["everything"]) == (request["amount"], request["everything"]) and (row["amount"] is not None or row["everything"])]
        return next((row for row in reversed(rows) if ten_checks.within_working_days(row["at"], request["at"], rule("same_amount_within_working_days", request["asked_on"]))), None)

    def _remember_checks(self, number):
        """What does not pass now, just before a person settles something, for the one who approves it later. Never check 8, because that would name a stop, and not a due date that nobody can settle.
        Not when the request is entered: its number comes before its checks."""
        checks = [check for check in self.checks(self.one(number)) if check.state in (ten_checks.FAILED, ten_checks.MISSING) and check.no not in (8, ten_checks.DUE)]
        with self.database.change() as db:
            for check in checks:
                db.execute("INSERT OR IGNORE INTO first_checks VALUES (?, ?, ?, ?)", [number, str(check.no), check.name, check.reason])

    def what_was_settled(self, number):
        """The checks that did not pass at first, as steps for the AI: what was wrong, and what was done. None when nothing was settled."""
        request, first = self.one(number), self.database.rows("SELECT * FROM first_checks WHERE request = ? ORDER BY CAST(no AS INTEGER)", [number])
        now = {str(check.no): check for check in self.checks(request)}
        steps = [sums.Step(row["name"], row["reason"], self._what_was_done(row["no"], request, now.get(row["no"]))) for row in first if row["no"] not in now or now[row["no"]].state == ten_checks.PASSED]
        return Figure("Checks that did not pass at first", sums.Sum(None, tuple(steps), "", "The 10 checks"), checks=True) if steps else None

    def _what_was_done(self, no, request, check):
        bank = self.bank_of(request)
        done = {"1": "A person settled it", "3": " and ".join(row["person"] for row in self.agreements(request)) + " agreed", "4": "The amount is now " + ("everything" if request["everything"] else sums.money(request["amount"]) if request["amount"] is not None else "not known"),
                "5": f"Customer Services called the client back on {sums.in_words(date.fromisoformat(bank['confirmed_on']))}" if bank and bank["confirmed_on"] else "The bank account on our record is used",
                "6": "A person settled it with the client", "9": "The team leader decided that it can go on", "Same-day": "Same-day payment" if request["same_day"] else "The client agreed to a normal payment"}.get(no, "")
        return ". ".join(filter(None, [done, check.reason.rstrip(".") if check else ""])) + "."

    def figures(self, request, now=None):
        """The amounts, with the steps of each sum. After the last approval they are those that were booked, and never change again."""
        if request["booked"]:
            return Figures(request["booked_before_tax"], request["booked_tax"], request["booked_for_client"], tuple(self.tool.book.why(request["booked"])))
        day, account = (now or self.tool.now()).date(), self.tool.book.account(request["account"])
        why, still_open, this_month, amount = [], (), None, request["amount"]
        if request["everything"]:
            total, still_open, this_month = self.tool.charges.everything(account["number"], day)
            amount = total.result
            why.append(("Everything in the account", total))
        if account["product"] == "Personal Pension":
            tax = sums.pension_tax(amount, self.tool.pensions.of(account["number"])["tax_code"], day)
            return Figures(amount, tax.tax, tax.result, (*why, ("Tax", tax)), tuple(still_open), this_month)
        return Figures(amount, Decimal("0.00"), amount, tuple(why), tuple(still_open), this_month)

    def due(self, request):
        """The day by which the money should be paid. None as long as the account is not known."""
        if not request["account"]:
            return None
        asked = date.fromisoformat(request["at"][:10])
        if request["same_day"]:
            return sums.Sum(asked, (sums.Step("Same-day payment", f"The client pays {rule('same_day_charge', asked)} pounds for it", sums.in_words(asked)),), text("sum_same_day", asked),
                            named("same_day_payment_approved_before"))
        bank = self.database.rows("SELECT request, confirmed_on FROM bank_accounts WHERE row = ?", [request["bank_account"]]) if request["bank_account"] else []
        # As long as nobody called back about a new bank account, today's rule is shown
        called_back = (bank[0]["confirmed_on"] or self.tool.now()) if bank and bank[0]["request"] == request["number"] else None
        return sums.due_date(asked, self.tool.book.account(request["account"])["product"], request["asked_on"], called_back)

    def due_is_not_known(self, request):
        """The reason when nobody can work out the due date, because it falls after the end of the list of bank holidays. Otherwise None."""
        try:
            self.due(request)
        except RulesMissing as problem:
            if problem.name != "bank_holidays_england":
                return str(problem)
            end = date.fromisoformat(ends(problem.name, request["asked_on"]))
            return text("due_not_known", request["asked_on"], day=in_words(end - timedelta(days=1)))
        return None

    def days_late(self, request, day):
        due = None if self.due_is_not_known(request) else self.due(request)
        return working_days_since(due.result, day) if due and due.result < day else 0

    # Writing

    def look_again(self, number):
        """After each change: the 10 checks run and are written into the record, and a message goes out if one is due now."""
        request = self.one(number)
        if not request["ended"]:
            with self.database.change() as db:
                self.note_the_checks(db, request)
        self.tool.messages.about(number)

    def note_the_checks(self, db, request):
        """Every line has the same remark about check 8, with and without a stop. So nobody learns from the record who was stopped."""
        now = self.tool.now()
        try:
            checks = self.checks(request)
        except (RulesMissing, NoAnswer) as problem:  # the next change, or the approval, runs them again
            self.tool.note(db, "The tool", CHECKS, request["number"], text("record_checks_not_run", now, problem=problem))
            return
        open_ones = [f"{check.no} {check.name}: {check.state.lower()}" for check in checks if check.no != 8 and check.state != ten_checks.PASSED]
        found = text("record_checks_open", now, checks=". ".join(open_ones)) if open_ones else text("record_checks_passed", now)
        self.tool.note(db, "The tool", CHECKS, request["number"], found)

    def enter(self, who, at=None, *, how="phone", sender=None, words="", new_bank_account=None, **values):
        """Saves a new request that a person typed into the short form. values are those of _filled. new_bank_account is (name, sort code, number), or
        an empty one when the client named a new account but did not give it."""
        if how not in HOW:
            raise NotPossible(text("choose_how_it_came", self.tool.now()))
        return self._save_a_new_one(who, at or self.tool.now(), how, sender, words, new_bank_account, values)

    def from_the_portal(self, who, words, with_it, **values):
        """A request that a client sent in the portal. with_it(db, number) is saved together with it, or neither is."""
        return self._save_a_new_one(who, self.tool.now(), PORTAL, None, words, None, values, with_it)

    def _save_a_new_one(self, who, at, how, sender, words, new_bank_account, values, with_it=None):
        keep_out(at, words, values.get("differs"), values.get("warning"))
        filled = self._filled(who, f"{at:%Y-%m-%d %H:%M}", how, words, **values)
        with self.database.change() as db:
            number = self._next_number(db)
            self._insert(db, {"number": number, "how": how, "sender": sender, "words": without_numbers(words), "at": f"{at:%Y-%m-%d %H:%M}", "asked_on": f"{at:%Y-%m-%d}", "entered_by": who} | filled)
            self.tool.note(db, who, "New request", number, f"From {filled['client_id'] or filled['client_words']}, by {how}", at=at)
            self._bank_account_of_a_new_one(db, number, filled["client_id"], new_bank_account, who, at)
            if with_it:
                with_it(db, number)
        self.look_again(number)
        return number

    @staticmethod
    def _insert(db, row):
        db.execute(f"INSERT INTO requests ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))

    def _filled(self, who, at, how, words, *, client_id=None, client_words="", account=None, asker="", amount=None, everything=False, second_amount=None, same_day=False, wants_today=False, identity_passed=False, identity_words=None, wise=False,
                tax_told=False, other_pension=None, differs=None, warning=None, order_to_ai=None):
        """The values of a request, from the short form or from the AI. The fixed words for a warning sign and for an order to the AI count in both."""
        try:
            amounts = [None if value is None else to_pence(value) for value in (amount, second_amount)]
        except NotExact:
            raise NotPossible(text("type_the_amount", self.tool.now())) from None
        if not client_id:
            fits = self.clients_that_fit(client_words)
            client_id = fits[0]["client_id"] if len(fits) == 1 else None
        accounts = self.tool.book.accounts(client_id=client_id) if client_id else []
        warning, order_to_ai = warning or warning_sign(words), order_to_ai or order_to_the_ai(words)
        by_questions = identity_passed and how == "phone"
        confirmed = "questions" if by_questions else "portal sign-in" if identity_passed and how == PORTAL else None
        return {"client_id": client_id, "client_words": client_words or client_id, "account": account or (accounts[0]["number"] if accounts else None), "asker": asker, "amount": amounts[0], "everything": int(everything),
                "second_amount": amounts[1], "same_day": int(same_day), "wants_today": int(wants_today), "differs": differs and without_numbers(differs), "warning": warning and without_numbers(warning), "order_to_ai": order_to_ai and without_numbers(order_to_ai),
                "identity_by": who if confirmed else None, "identity_at": at if confirmed else None, "identity_how": confirmed,
                "identity_words": identity_words if by_questions else None,
                "wise_by": who if wise else None, "wise_on": at[:10] if wise else None, "tax_told_by": who if tax_told else None, "other_pension": other_pension}

    def _bank_account_of_a_new_one(self, db, number, client_id, new_bank_account, who, at):
        if client_id and new_bank_account is None:
            held = self.tool.bank.held(client_id, at.date())
            db.execute("UPDATE requests SET bank_account = ? WHERE number = ?", [held["row"] if held else None, number])
        if client_id and new_bank_account and any(new_bank_account):
            self._new_bank_account(db, number, client_id, new_bank_account, who, at)

    # A request that came in as a text. The AI or a person fills it in (reading.py)

    def arrive(self, db, who, at, words, how, sender, unread):
        """words has no bank account number any more."""
        if how not in HOW:
            raise NotPossible(text("choose_how_it_came", self.tool.now()))
        if not words:
            raise NotPossible(text("paste_the_words", self.tool.now()))
        number = self._next_number(db)
        self._insert(db, {"number": number, "how": how, "sender": sender, "words": words, "at": f"{at:%Y-%m-%d %H:%M}", "asked_on": f"{at:%Y-%m-%d}", "entered_by": who, "unread": int(unread)})
        self.tool.note(db, who, "New request", number, f"By {how}", at=at)
        return number

    def fill_in(self, db, number, who, by, *, new_bank_account=None, **values):
        """who typed the note, and answers for what it says. by is the AI model or a person."""
        request = self.one(number)
        if request["ended"]:
            return
        filled = self._filled(who, request["at"], request["how"], request["words"], **values) | {"unread": 0}
        # A warning sign that is there already stays
        filled |= {name: " ".join(dict.fromkeys(filter(None, [request[name], filled[name]]))) or None for name in ("warning", "order_to_ai")}
        db.execute(f"UPDATE requests SET {', '.join(f'{name} = ?' for name in filled)} WHERE number = ?", [*filled.values(), number])
        self.tool.note(db, by, "Request filled in", number, f"From {filled['client_id'] or filled['client_words']}")
        self._bank_account_of_a_new_one(db, number, filled["client_id"], new_bank_account, who, self.tool.now())

    def empty(self, db, number, who):
        """Takes out everything that was read from the client's words. The words stay."""
        self._change(db, number, who, "Reading thrown away", "", dict.fromkeys(EMPTY) | {"everything": 0, "same_day": 0, "wants_today": 0})

    def correct(self, db, number, who, values):
        """Puts right what the AI read. Gives {what: the new value} of everything that is really different, without the words of the client."""
        request, columns, changed = self.one(number), {}, {}
        client_id, bank = values.get("client_id", request["client_id"]), values.get("new_bank_account")
        if client_id != request["client_id"]:
            columns, bank = self._of_another_client(request, client_id, bank)
            changed["client"] = client_id
        elif values.get("held_bank_account") and self.bank_of(request) != self.tool.bank.held(client_id, self.tool.now().date()):
            columns["bank_account"] = self._held(client_id)
            changed["bank account"] = "the one that we hold"
        if values.get("new_bank_account") is not None:
            changed["bank account"] = "a new one"
        if "amount" in values or "everything" in values:
            everything = bool(values.get("everything", request["everything"]))
            amount = None if everything else values.get("amount", request["amount"])
            if (amount, everything, None) != (request["amount"], bool(request["everything"]), request["second_amount"]):
                try:
                    columns |= {"amount": None if amount is None else to_pence(amount), "everything": int(everything), "second_amount": None}
                except NotExact:
                    raise NotPossible(text("type_the_amount", self.tool.now())) from None
                changed["amount"] = "everything" if everything else "not known" if amount is None else sums.money(amount)
        for name, what, column, stands_for in CORRECTABLE:
            if name in values and stands_for(values[name]) != stands_for(request[column]) and not (name == "identity_passed" and request["how"] != "phone"):
                yes = values[name]
                columns |= {column: values[name] if name in ("asker", "other_pension") else int(yes) if name == "same_day" else who if yes else None}
                columns |= {"identity_at": f"{self.tool.now():%Y-%m-%d %H:%M}" if yes else None, "identity_how": "questions" if yes else None, "identity_words": None} if name == "identity_passed" else {}
                columns |= {"wants_today": 0} if name == "same_day" else {}
                columns |= {"wise_on": request["at"][:10] if yes else None} if name == "wise" else {}
                changed[what] = values[name] if name in ("asker", "other_pension") else "yes" if yes else "no"
        if "differs" in values and (values["differs"] or None) != request["differs"]:
            columns |= {"differs": values["differs"] and without_numbers(values["differs"]), "differs_by": None}
            changed["what differs from our record"] = "other words" if values["differs"] else "nothing"
        if values.get("warning"):
            columns |= {"warning": " ".join(filter(None, [request["warning"], without_numbers(values["warning"])])), "warning_by": None}
            changed["warning sign"] = "one more"
        if changed:
            self._change(db, number, who, "Reading corrected", ", ".join(changed), columns)
            if bank and any(bank):
                self._new_bank_account(db, number, client_id, bank, who, self.tool.now())
        return changed

    def _held(self, client_id):
        held = self.tool.bank.held(client_id, self.tool.now().date())
        return held and held["row"]

    def _of_another_client(self, request, client_id, bank):
        """The columns for the right client. A new bank account from the words of the request is compared again, with the right names."""
        if not self.tool.crm.client(client_id or ""):
            raise NotPossible(text("no_such_client", self.tool.now()))
        now = self.bank_of(request)
        if bank is None and now and now["request"] == request["number"]:
            given = self.tool.bank.for_payments(now["row"])
            bank = (given["name"], given["sort_code"], given["full_number"])
        accounts = self.tool.book.accounts(client_id=client_id)
        return {"client_id": client_id, "account": accounts[0]["number"] if accounts else None, "bank_account": self._held(client_id) if bank is None else None}, bank

    def missing_part(self, db, mistake, who):
        """The missing part of an old withdrawal becomes a request of its own. Its money already waits in "Money going out", so nothing is taken
        from the account again. It goes through the checks and the approvals like every withdrawal."""
        number, now, account = self._next_number(db), self.tool.now(), mistake["account"]
        waits = db.execute("SELECT MIN(movement) FROM lines WHERE account = ? AND pot = 'going_out'", [account]).fetchone()[0]
        old = self._first_request(mistake)
        held, pence = self.tool.bank.held(mistake["client_id"], now.date()), to_pence(mistake["pounds"])
        row = {"number": number, "client_id": mistake["client_id"], "client_words": mistake["client_id"], "account": account, "asker": self.tool.crm.client(mistake["client_id"])["main_contact"],
               "how": OUR_MISTAKE, "words": f"{mistake['what']}. {text('money_already_waits', now)}", "at": f"{now:%Y-%m-%d %H:%M}", "asked_on": old["date_asked"] if old else f"{now:%Y-%m-%d}", "whole_amount": to_pence(old["asked"]) if old else None, "amount": pence, "bank_account": held["row"] if held else None,
               "identity_by": "The old record", "identity_how": "first part", "entered_by": who, "missing_part": 1,
               "booked": waits, "booked_on": f"{now:%Y-%m-%d}", "booked_before_tax": pence, "booked_tax": 0, "booked_for_client": pence}
        self._insert(db, row)
        self.tool.note(db, who, "New request", number, f"From {mistake['number']}, our own mistake")
        request = self._row(dict(db.execute("SELECT * FROM requests WHERE number = ?", [number]).fetchone()))
        for person in self.still_to_agree(request, self.tool.crm.client(request["client_id"]), self.tool.crm.people(request["client_id"])):
            self._agreed(db, request, "The old record", person, "first part")
        return number

    def _first_request(self, mistake):
        """The client's own request: its day and its whole amount count for the missing part too. None for money that waits without a request."""
        for part in self.tool.payments.not_paid():
            if mistake["key"] == f"E3 {part['difference']}":
                first = self.one(self.tool.payments.as_saved(part["payment"])["request"])
                return {"date_asked": first["asked_on"], "asked": first["whole_amount"] or first["booked_before_tax"]}
        return next((row for row in self.tool.old.withdrawals(mistake["client_id"]) if mistake["key"] == f"E3 {row['number']}"), None)

    def _next_number(self, db):
        last = db.execute("SELECT MAX(number) FROM (SELECT number FROM requests UNION SELECT number FROM old_withdrawals)").fetchone()[0]
        return f"W{int(last[1:]) + 1:03}"

    def _new_bank_account(self, db, number, client_id, given, who, at):
        client, people = self.tool.crm.client(client_id), self.tool.crm.people(client_id)
        own, maybe = is_own(given[0], client, people), may_be_own(given[0], client, people)
        row = self.tool.bank.add(db, client_id, *given, own or maybe, who, at.date(), number)
        db.execute("UPDATE requests SET bank_account = ? WHERE number = ?", [row, number])
        self.tool.note(db, who, "New bank account" if own or maybe else "Bank account refused", number, f"Ends in {given[2].strip()[-4:]}", at=at)
        if not own and not maybe:
            sign = text("sign_other_name", self.tool.now(), name=given[0].strip())
            db.execute("UPDATE requests SET warning = CASE WHEN warning IS NULL THEN ? ELSE warning || ' ' || ? END, warning_by = NULL WHERE number = ?", [sign, sign, number])

    def change(self, number, who, what, about="", **values):
        """One step of a person on a request that does not have its last approval yet, together with its line in the record."""
        self._remember_checks(number)
        with self.database.change() as db:
            self._change(db, number, who, what, about, values)
        self.look_again(number)

    def _change(self, db, number, who, what, about, values):
        row = db.execute("SELECT * FROM requests WHERE number = ?", [number]).fetchone()
        if row["ended"] or self.tool.payments.live(number):
            raise NotPossible(text("request_is_closed", self.tool.now()) + ("" if row["ended"] else " " + text("leader_can_cancel", self.tool.now())))
        if row["booked"] and values.keys() & {"amount", "everything", "client_id"}:
            raise NotPossible(text("amount_stays", self.tool.now()))
        if row["booked"] and "ended" in values:
            raise NotPossible(text("cannot_end_here", self.tool.now()))
        for name, value in values.items():
            db.execute(f'UPDATE requests SET "{name}" = ? WHERE number = ?', [value, number])
        self.tool.note(db, who, what, number, about)
        if any(name in WHAT_WAS_APPROVED and row[name] != value for name, value in values.items()):
            self.tool.approvals.fall_away(db, number)

    def choose_client(self, number, who, client_id):
        self._remember_checks(number)
        if not self.tool.crm.client(client_id):
            raise NotPossible(text("no_such_client", self.tool.now()))
        accounts = self.tool.book.accounts(client_id=client_id)
        with self.database.change() as db:
            bank, differs = self.tool.reading.after_the_client_was_chosen(db, self.one(number), client_id)
            self._change(db, number, who, "Client chosen", client_id, {"client_id": client_id, "account": accounts[0]["number"] if accounts else None,
                                                                       "bank_account": self._held(client_id) if bank is None else None, "differs": differs})
            if bank:
                self._new_bank_account(db, number, client_id, bank, who, self.tool.now())
        self.look_again(number)

    def confirm_identity(self, number, who, how=None):
        """how is a name from ten_checks.CONFIRMED. Without it, the way in which the request came decides."""
        request = self.one(number)
        how = how or ("questions" if request["how"] == "phone" else "call back")
        self.change(number, who, "Client confirmed", text(ten_checks.CONFIRMED[how], self.tool.now()), identity_by=who, identity_at=f"{self.tool.now():%Y-%m-%d %H:%M}", identity_how=how, identity_words=None)

    def answer_today(self, number, who, yes):
        """The client wanted the money today, and a person asked about the same-day payment and its price."""
        self._remember_checks(number)
        with self.database.change() as db:
            if not self.one(number)["wants_today"]:
                raise NotPossible(text("already_done", self.tool.now()))
            self._change(db, number, who, "Same-day payment, asked", "Yes" if yes else "No", {"wants_today": 0, "same_day": int(yes)})

    def agree(self, number, who, person):
        """For exactly this amount and this bank account. If one of them changes later, the others must agree again."""
        self._remember_checks(number)
        with self.database.change() as db:
            request = self.one(number)
            client = self.tool.crm.client(request["client_id"])
            if person not in self.still_to_agree(request, client, self.tool.crm.people(client["client_id"])):
                raise NotPossible(text("need_not_agree", self.tool.now(), name=person))
            if not self.can_be_agreed(request):
                raise NotPossible(text("agree_later", self.tool.now()))
            self._agreed(db, request, who, person, "call")
            self.tool.note(db, who, "Agreed", number, person)

    @staticmethod
    def can_be_agreed(request):
        return bool((request["amount"] is not None or request["everything"]) and request["second_amount"] is None and request["bank_account"])

    def _agreed(self, db, request, who, person, how):
        db.execute("INSERT INTO agreements VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [request["number"], person, how, who, f"{self.tool.now():%Y-%m-%d %H:%M}",
                                                                             None if request["amount"] is None else to_pence(request["amount"]), request["everything"], request["bank_account"]])

    def set_amount(self, number, who, amount, everything=False):
        try:
            pence = None if everything else to_pence(amount)
        except NotExact:
            raise NotPossible(text("type_the_amount", self.tool.now())) from None
        self.change(number, who, "Amount set", "Everything" if everything else sums.money(amount), amount=pence, everything=int(everything), second_amount=None)

    def set_new_bank_account(self, number, who, name, sort_code, full_number):
        self._remember_checks(number)
        with self.database.change() as db:
            self._change(db, number, who, "Bank account changed", "", {"bank_account": None})
            self._new_bank_account(db, number, self.one(number)["client_id"], (name, sort_code, full_number), who, self.tool.now())
        self.look_again(number)

    def use_held_bank_account(self, number, who):
        held = self.tool.bank.held(self.one(number)["client_id"], self.tool.now().date())
        if not held:
            raise NotPossible(text("no_confirmed_account", self.tool.now()))
        self.change(number, who, "Bank account changed", f"Ends in {held['last_4']}", bank_account=held["row"])

    def bank_of(self, request, now=None):
        return self.tool.bank.one(request["bank_account"], (now or self.tool.now()).date()) if request["bank_account"] else None

    def call_back(self, number, who, last_4, team_leader=False, full_name_fits=False):
        """A person called the client on the number that we hold, and the client read out the last 4 digits (document 11). When the name on the
        account is not complete, this person also asked for the full name and decided that it is the client's own."""
        self._remember_checks(number)
        request, now = self.one(number), self.tool.now()
        bank, client = self.bank_of(request), self.tool.crm.client(request["client_id"])
        if not bank or bank["state"] != CALL_BACK:
            raise NotPossible(text("already_done", self.tool.now()))
        if self.tool.crm.changed_lately(client["phone_changed_on"], now.date()) and not team_leader:
            raise NotPossible(text("phone_is_new", now, changed=sums.in_words(date.fromisoformat(client["phone_changed_on"]))))
        if last_4.strip() != bank["last_4"]:
            raise NotPossible(text("wrong_last_4", self.tool.now()))
        if not full_name_fits and self.name_is_not_complete(request):
            raise NotPossible(text("ask_whose_account", self.tool.now(), name=bank["name"]))
        usable = sums.working_days_later(now.date(), rule("extra_days_new_bank_account", now))[0]
        with self.database.change() as db:
            done = db.execute("UPDATE bank_accounts SET state = ?, called_by = ?, confirmed_on = ?, usable_from = ? WHERE row = ? AND state = ?",
                              [WAITING, who, f"{now:%Y-%m-%d}", f"{usable}", bank["row"], CALL_BACK]).rowcount
            if not done:
                raise NotPossible(text("already_done", self.tool.now()))
            self.tool.note(db, who, "Bank account confirmed by a call back", number, f"Ends in {bank['last_4']}, can be used from {sums.in_words(usable)}")

    def name_is_not_complete(self, request):
        """Only an initial, or a middle name is missing. A person has to ask the client."""
        bank, client = self.bank_of(request), self.tool.crm.client(request["client_id"])
        return bool(bank and bank["state"] == CALL_BACK and may_be_own(bank["name"], client, self.tool.crm.people(client["client_id"])))

    def not_the_clients_name(self, number, who):
        """In the call back it turned out that the account belongs to somebody else."""
        self._remember_checks(number)
        request = self.one(number)
        if not self.name_is_not_complete(request):
            raise NotPossible(text("already_done", self.tool.now()))
        with self.database.change() as db:
            self._change(db, number, who, "Bank account refused", "It belongs to somebody else", {"warning": " ".join(filter(None, [
                request["warning"], f"The bank account in the name {self.bank_of(request)['name']} belongs to somebody else."])), "warning_by": None})
            db.execute("UPDATE bank_accounts SET state = ? WHERE row = ?", [NOT_USED, request["bank_account"]])

    def ask_again(self, number, who):
        """Customer Services has settled what the approver asked for."""
        if not self.one(number)["sent_back"]:
            raise NotPossible(text("already_done", self.tool.now()))
        self.change(number, who, "Ready for approval again", sent_back=None, sent_back_by=None)

    def end(self, number, who, reason):
        with self.database.change() as db:
            self.tool.reading.decided(db, self.one(number), who, booked=False)
            self._change(db, number, who, "Request ended", reason, {"ended": reason, "ended_by": who, "ended_at": f"{self.tool.now():%Y-%m-%d %H:%M}"})
            self.tool.reading.forget_the_scan(db, number)


def amount_that_counts(request, before_tax):
    """The amount that decides how many people approve. For a missing part it is the whole withdrawal that the client asked for."""
    return max(before_tax, request["whole_amount"] or 0)


def approvals_needed(amount, asked_on):
    """Two different people above the limit (rule second_approval_above), for the amount before tax. The limit is the one of the day on which the client asked."""
    return 2 if amount > rule("second_approval_above", asked_on) else 1


def without_numbers(text):
    """The client's words without a full bank account number. That number is kept in one field only."""
    return re.sub(r"(?<!\d)\d{4}[ -]?(\d{4})(?!\d)", r"(account ending \1)", text)


def read_amount(typed, day):
    """1,234 or 1234.50 or £1,234 as an exact amount. None when nothing was typed."""
    typed = (typed or "").replace("£", "").replace(",", "").strip()
    if not typed:
        return None
    try:
        amount = Decimal(typed)
    except ArithmeticError:
        raise NotPossible(text("type_the_amount", day)) from None
    if not amount.is_finite():
        raise NotPossible(text("type_the_amount", day))
    return amount


def read_time(text):
    return datetime.strptime(text, "%d %B %Y, %H:%M")
