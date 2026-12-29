"""This tool's part of what a client may see in the client portal: one file for each client, written anew every minute.

A file holds only the agreed fields. What is empty is null and never left out. Nothing in it says, or shows by a gap, that a client is stopped: the step of a request
is worked out without the stop, and nobody is asked about one here.
"""
import json
import os
from datetime import date
from decimal import Decimal

from app import refusals, sums
from app.client_view import has_left
from app.mistakes import WAITS_APPROVAL
from app.money_in import FIRST_MONEY
from app.rules import RULES, RulesMissing, rule
from app.stand_in import NoAnswer
from app.starting import OPENING_DAY

FORMAT, FOLDER = 1, "core-admin"
PENSION = "Personal Pension"
STILL_OPEN = ("Received", "Being checked", "Approved")  # the steps in which a request can be late


def birthday(born, age):
    """The day on which somebody reaches this age. Somebody born on 29 February reaches it on 1 March in a year without that day, as in check 6."""
    try:
        return born.replace(year=born.year + age)
    except ValueError:
        return date(born.year + age, 3, 1)


def can_take_from(born):
    """The first day on which this person is old enough for a pension. The age goes up on a day that rules.json knows."""
    values = sorted(RULES["earliest_pension_age"]["values"], key=lambda one: one["from"] or "")
    days = [max(birthday(born, one["value"]), date.fromisoformat(one["from"] or "1900-01-01")) for one in values]
    return next(day for day, one in zip(days, values) if rule("earliest_pension_age", day) == one["value"])


def words(amount):
    return f"{amount:.2f}"


class PortalFiles:
    def __init__(self, tool):
        self.tool = tool

    def all(self):
        """{client: file}. This tool does not know who may register, so every client with an account has one."""
        now = self.tool.now()
        clients = {}
        for account in self.tool.book.accounts():
            clients.setdefault(account["client_id"], []).append(account)
        return {client: {"format": FORMAT, "client": client, "made_at": f"{now:%Y-%m-%dT%H:%M}"} | self._of(client, accounts, now.date()) for client, accounts in clients.items()}

    def write(self, inbox):
        """Writes all files, or none when something is not known now. Then the last ones stay, and grow old together. True when all were written."""
        try:
            files = self.all()
            folder = inbox / FOLDER
            folder.mkdir(parents=True, exist_ok=True)
            for client, file in files.items():
                new = folder / f"{client}.new"  # so that the portal never reads half a file
                new.write_text(json.dumps(file, ensure_ascii=False), encoding="utf-8")
                try:
                    os.replace(new, folder / f"{client}.json")
                finally:
                    new.unlink(missing_ok=True)
        except (NoAnswer, RulesMissing, OSError) as problem:
            if isinstance(problem, OSError):
                refusals.note(refusals.FILE, problem)
            return False
        return True

    def _of(self, client, accounts, day):
        shown = [account for account in accounts if account["status"] in ("Open", FIRST_MONEY)]
        movements = [_movement(line) for line in reversed(self.tool.client_view.movements(client))]
        bank = self.tool.bank.held(client, day)
        return {"accounts": [self._account(account, day) for account in shown], "movements": movements, "requests": self._requests(client, day),
                "bank": {"name": bank["name"], "last4": bank["last_4"]} if bank else None, "pension": self._pension(client, shown, day), "checking": self._checking(client, movements)}

    def _account(self, account, day):
        number, waits = account["number"], account["status"] == FIRST_MONEY
        units, cash = self.tool.book.held(number, day)
        price_day, price = self.tool.prices.last(account["option"], day)
        value = self.tool.value(number, day).result
        ready = sum(row["for_client"] for row in self.tool.payments.not_sent_yet() if row["account"] == number)
        waiting = self._waits_with_us(number, day) - ready  # what was approved is on its way, and the request says so
        there = not waits and account["opened"] <= f"{OPENING_DAY}"
        return {"account": number, "product": account["product"], "option": account["option"], "opened": None if waits else account["opened"], "units": f"{units:.4f}", "price": price and f"{price:.4f}", "price_day": price_day,
                "invested": words(value - cash), "cash": words(cash + waiting), "total": words(value + waiting),
                "values": [{"day": f"{OPENING_DAY}", "total": words(self.tool.value(number, OPENING_DAY).result + self._waits_with_us(number, OPENING_DAY))}] if there else []}

    def _waits_with_us(self, number, day):
        """The client's money in "Money going out", such as the missing part of a withdrawal or a payment that came back. For the client it is cash that is not invested."""
        return sum((line["pounds"] for line in self.tool.book.lines(account=number, pot="going_out") if line["day"] <= f"{day}"), Decimal(0))

    # The requests

    def _requests(self, client, day):
        ours = self.tool.requests.all(client_id=client)
        known = {row["number"] for row in ours}
        old = [self._old(row) for row in self.tool.old.withdrawals(client) if row["number"] not in known]
        found = [self._request(row, day) for row in ours if row["account"] and self._amount_is_known(row) and not self.tool.requests.due_is_not_known(row)]
        return sorted(old + found, key=lambda one: one["number"], reverse=True)

    @staticmethod
    def _amount_is_known(row):
        return (row["amount"] is not None or row["everything"]) and row["second_amount"] is None

    def _request(self, row, day):
        step, sent = self.tool.requests.client_sees(row["number"]), None
        if step == "Paid":
            sent = self.tool.payments.live(row["number"])
            if not self.tool.payments.really_paid(sent):
                sent = self.tool.payments.live(self.tool.mistakes.request_for_the_rest(sent["number"]))
        return {"number": row["number"], "account": row["account"], "asked": words(self._asked(row, day)), "asked_on": row["at"][:10], "same_day": bool(row["same_day"]), "step": step,
                "aim": f"{self.tool.requests.due(row).result}", "paid_on": sent and sent["sent_on"], "paid": sent and words(self.tool.payments.really_paid(sent)), "tax": words(row["booked_tax"]) if sent and row["booked_tax"] else None,
                "late": step in STILL_OPEN and self.tool.requests.days_late(row, day) > 0, "needed": self.tool.requests.needed(row)}

    def _asked(self, row, day):
        """Before tax. For everything in the account it is what is left after the open charges and the earlier requests, until it is booked."""
        if row["booked"]:
            return row["booked_before_tax"]
        if not row["everything"]:
            return row["amount"]
        if row["ended"]:
            return self.tool.charges.everything(row["account"], date.fromisoformat(row["ended_at"][:10]))[0].result
        return self.tool.charges.everything(row["account"], day)[0].result - self.tool.portal_requests.asked_before(row["account"], row["number"])

    def _old(self, row):
        """A withdrawal of 2026 from the old records. No tax was noted there."""
        asked = date.fromisoformat(row["date_asked"])
        aim = sums.due_date(asked, row["product"]).result
        account = next(account["number"] for account in self.tool.book.accounts(client_id=row["client_id"]))
        return {"number": row["number"], "account": account, "asked": words(row["asked"]), "asked_on": row["date_asked"], "same_day": row["same_day"] == "Yes", "step": "Paid", "aim": f"{aim}",
                "paid_on": row["date_paid"], "paid": words(row["paid"]), "tax": None, "late": False, "needed": []}

    # The pension, and our own mistakes

    def _pension(self, client, accounts, day):
        account = next((account for account in accounts if account["product"] == PENSION), None)
        owner = account and next((person for person in self.tool.crm.people(client) if person["role"] == "Client" and person["date_of_birth"]), None)
        if not owner:
            return None
        first = can_take_from(date.fromisoformat(owner["date_of_birth"]))
        return {"old_enough": day >= first, "can_take_from": f"{first}", "first_money_taken_on": self.tool.pensions.of(account["number"])["first_taken_on"]}

    def _checking(self, client, movements):
        """The lines with a mistake that Customer Services confirmed and that is not put right yet. Money that waits without a line has none."""
        lines = [self.tool.mistakes.line_of(row) for row in self.tool.mistakes.all(client_id=client, state=WAITS_APPROVAL)]
        shown = [{name: move[name] for name in ("day", "account", "kind", "amount")} for move in movements]
        return [line for line in (line and _movement(line | {"request": None}, short=True) for line in lines) if line in shown]


def _movement(line, short=False):
    """A line of the money book in the words for the client, with a minus for what left the account."""
    found = {"day": line["day"], "kind": line["words"], "account": line["account"], "amount": words(-line["pounds"] if has_left(line["words"]) else line["pounds"])}
    return found if short else found | {"request": line["request"]}
