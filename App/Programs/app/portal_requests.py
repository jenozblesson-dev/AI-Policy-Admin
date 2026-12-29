""""Take money out" in the client portal: the sum before the client sends, and the request itself.

A request from the portal waits like every other one. The 10 checks and the same people decide about it. The answer to the portal is worked out before the checks, and nobody is asked
about a stop for it. So it is the same whatever the checks find.
"""
import json
import re
import sqlite3
from datetime import date
from decimal import Decimal

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, PlainTextResponse

from app import door, sums, ten_checks
from app.client_view import CHARGES
from app.dates import is_working_day
from app.exact import from_pence
from app.rules import RulesMissing, rule, text
from app.stand_in import NoAnswer

KEY = "FERNHAVEN_PORTAL_KEY"
WHO = "The client portal"
EVERYTHING, PENSION = "everything", "Personal Pension"
ACCOUNT, AMOUNT, TOO_YOUNG, SAME_DAY = "account", "amount", "too young", "same day"  # why something is not possible. There is no other reason
WISE, COUNTS, CALL_FIRST = ("Book it for me", "I had one", "No, thank you"), "The sign-in counts", "Call first"
MONTHLY = "monthly charge"
LARGEST = 10_000  # bytes


class WrongForm(ValueError):
    """The question has another form than the one that was agreed."""


class NotPossibleNow(Exception):
    """One of the four reasons."""


def _like(pattern):
    return lambda value: isinstance(value, str) and re.fullmatch(pattern, value, re.ASCII) is not None


_yes_or_no = lambda value: isinstance(value, bool)  # noqa: E731
ASKED = {"client": _like(r"FW\d{4,}"), "account": _like(r"AC\d{4,}-\d{1,2}"), "amount": _like(rf"\d{{1,12}}\.\d\d|{EVERYTHING}"), "same_day": _yes_or_no,
         "pension_wise": lambda value: value is None or value in WISE, "other_holder_must_agree": _yes_or_no}
FORM = {"form": lambda value: isinstance(value, str) and 0 < len(value) <= 200, "proof": lambda value: value in (COUNTS, CALL_FIRST)}


def read(given, fields):
    if not isinstance(given, dict) or set(given) != set(fields) or not all(right(given[name]) for name, right in fields.items()):
        raise WrongForm
    return given


class PortalRequests:
    def __init__(self, tool):
        self.tool, self.database = tool, tool.database
        self.database.make("CREATE TABLE IF NOT EXISTS portal_forms (client TEXT, form TEXT, request TEXT, aim TEXT, PRIMARY KEY (client, form))")

    def asked_before(self, account, number=None):
        """What the other open requests of this account will still take out of it. With a number, only those before it."""
        rows = [row for row in self.tool.requests.all(account=account, ended=None, booked=None) if number is None or row["number"] < number]
        return sum((self.tool.value(account, self.tool.now().date()).result if row["everything"] else row["amount"] or Decimal(0) for row in rows), Decimal(0))

    def estimate(self, given):
        """The sum and the day, or why it is not possible. Nothing is saved."""
        try:
            return self._work_out(read(given, ASKED))
        except NotPossibleNow as reason:
            return {"not_possible": str(reason)}

    def take(self, given):
        """The number of the new request, and the day that we aim for. The same form again gives the first answer again."""
        asked = read(given, ASKED | FORM)
        if known := self._known(asked):
            return known
        found = self.estimate({name: asked[name] for name in ASKED})
        if "not_possible" in found:
            return found
        everything, pension = asked["amount"] == EVERYTHING, self.tool.book.account(asked["account"])["product"] == PENSION
        words = text("portal_request", self.tool.now(), amount="Everything" if everything else f"{sums.money(Decimal(asked['amount']))} pounds", account=asked["account"])
        try:
            self.tool.requests.from_the_portal(
                WHO, words + (f" Pension Wise: {asked['pension_wise']}." if asked["pension_wise"] else ""),
                lambda db, number: db.execute("INSERT INTO portal_forms VALUES (?, ?, ?, ?)", [asked["client"], asked["form"], number, found["aim"]]),
                client_id=asked["client"], account=asked["account"], asker=self.tool.crm.client(asked["client"])["main_contact"], amount=None if everything else Decimal(asked["amount"]), everything=everything,
                same_day=asked["same_day"], identity_passed=asked["proof"] == COUNTS, wise=bool(asked["pension_wise"]), tax_told=pension and found["tax"] is not None)
        except sqlite3.IntegrityError:
            pass  # the same form came twice at the same moment, and the other one was first
        except NoAnswer:
            if not self._known(asked):
                raise
        return self._known(asked)

    def _known(self, asked):
        rows = self.database.rows("SELECT request, aim FROM portal_forms WHERE client = ? AND form = ?", [asked["client"], asked["form"]])
        return {"number": rows[0]["request"], "aim": rows[0]["aim"]} if rows else None

    def _work_out(self, asked):
        now, account = self.tool.now(), self.tool.book.account(asked["account"])
        if not account or account["client_id"] != asked["client"] or account["status"] != "Open":
            raise NotPossibleNow(ACCOUNT)
        day, number, everything = now.date(), account["number"], asked["amount"] == EVERYTHING
        if account["product"] == PENSION and not self._is_old_enough(asked["client"], day):
            raise NotPossibleNow(TOO_YOUNG)
        before, charges = self.asked_before(number), []
        if everything:
            total, still_open, this_month = self.tool.charges.everything(number, day)
            amount = most = total.result - before
            charges = self._lines([*still_open, this_month], day)
        else:
            amount = Decimal(asked["amount"])
            most = self.tool.value(number, day).result - before - sum(charge.sum.result for charge in self.tool.charges.open(number, day))
        if not 0 < amount <= most:
            raise NotPossibleNow(AMOUNT)
        held = self.tool.bank.held(asked["client"], day)
        request = {"account": number, "at": f"{now:%Y-%m-%d %H:%M}", "asked_on": f"{day}", "same_day": asked["same_day"], "wants_today": False, "everything": everything, "bank_account": held and held["row"],
                   "number": ""}
        if asked["same_day"]:
            cost = from_pence(100 * rule("same_day_charge", day))
            if not is_working_day(day) or ten_checks.same_day_problem(self.tool, request, now) or amount + cost > most:
                raise NotPossibleNow(SAME_DAY)
            charges.append({"kind": "same-day payment", "until": None, "amount": f"{cost:.2f}"})
        tax = self._tax(account, amount, day)
        return {"before_tax": f"{amount:.2f}", "charges": charges, "tax": None if tax is None else f"{tax:.2f}", "for_client": None if tax is None else f"{amount - tax:.2f}",
                "aim": f"{self.tool.requests.due(request).result}"}

    def _is_old_enough(self, client, day):
        owner = next((person for person in self.tool.crm.people(client) if person["role"] == "Client"), None)
        return bool(owner and owner["date_of_birth"]) and ten_checks.age(date.fromisoformat(owner["date_of_birth"]), day) >= rule("earliest_pension_age", day)

    def _tax(self, account, amount, day):
        """None when the simple rule does not fit. Then a person works it out, as check 6 says."""
        if account["product"] != PENSION:
            return Decimal(0)
        if self.tool.pensions.taken_between(account["number"], *sums.tax_month(day), ""):
            return None
        try:
            return sums.pension_tax(amount, self.tool.pensions.of(account["number"])["tax_code"], day).tax
        except (sums.DoesNotFit, RulesMissing):
            return None

    @staticmethod
    def _lines(open_ones, day):
        """All monthly charges in one line, because two lines could show that an older one was not taken."""
        monthly = sum((charge.sum.result for charge in open_ones if charge.month), Decimal(0))
        return [{"kind": MONTHLY, "until": f"{day}", "amount": f"{monthly:.2f}"}] + [{"kind": CHARGES[charge.name], "until": None, "amount": f"{charge.sum.result:.2f}"} for charge in open_ones if not charge.month]


def add(app, tool, key):
    async def answer(request, work):
        if not door.fits(request, key):
            return JSONResponse({"error": "not allowed"}, 401)
        body = b""
        async for part in request.stream():
            body += part
            if len(body) > LARGEST:
                return PlainTextResponse("", 413)
        try:
            return JSONResponse(await run_in_threadpool(lambda: work(json.loads(body))))
        except ValueError:  # also WrongForm, and what is not JSON
            return PlainTextResponse("", 422)
        except (NoAnswer, RulesMissing):
            return PlainTextResponse("", 503)

    @app.post("/estimate")
    async def estimate(request: Request):
        return await answer(request, tool.portal_requests.estimate)

    @app.post("/requests")
    async def take(request: Request):
        return await answer(request, tool.portal_requests.take)


