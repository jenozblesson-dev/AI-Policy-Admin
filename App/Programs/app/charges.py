"""What each account owes us: the monthly charge, and the one-off charges that wait."""
from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from fractions import Fraction

from app import sums
from app.book import Line
from app.dates import is_working_day
from app.exact import from_pence, to_pence
from app.rules import rule
from app.starting import OPENING_DAY


OPEN = ("Noted", "Waiting", "Released, not taken")  # one-off charges that the client still owes


@dataclass(frozen=True)
class Charge:
    account: str
    name: str  # "December 2026", or the kind of a one-off charge
    sum: sums.Sum
    month: str | None = None  # such as 2026-12
    other: int | None = None  # the row of a one-off charge

    @property
    def title(self):
        return f"Charge for {self.name}" if self.month else self.name


def month_in_words(month):
    return f"{date.fromisoformat(month + '-01'):%B %Y}"


def last_day(year, month):
    return date(year, month, monthrange(year, month)[1])


def last_working_day(year, month):
    day = last_day(year, month)
    while not is_working_day(day):
        day = day.replace(day=day.day - 1)
    return day


def charged_from(account):
    """An account from onboarding costs nothing before its first money is in it."""
    return date.fromisoformat(account["first_money"] or account["opened"])


class Charges:
    def __init__(self, tool):
        self.tool, self.database, self.book = tool, tool.database, tool.book
        self.database.make("""CREATE TABLE IF NOT EXISTS monthly_charges (
            account TEXT, month TEXT, pounds INTEGER, movement INTEGER, released_by TEXT, day TEXT, PRIMARY KEY (account, month))""")

    def for_month(self, number, year, month):
        """The charge of one account for one whole month, or None if it was not open then."""
        account, end = self.book.account(number), last_day(year, month)
        opened = charged_from(account)
        if account["status"] != "Open" or opened > end:
            return None
        valued = last_working_day(year, month)
        worth = self.tool.value(number, valued).result
        name = f"{year}-{month:02}"
        return Charge(number, month_in_words(name), sums.monthly_charge(worth, account["product"], valued, first=max(opened, date(year, month, 1))), name)

    @staticmethod
    def days_open(account, year, month):
        end = last_day(year, month)
        return (end - max(charged_from(account), date(year, month, 1))).days + 1, end.day

    def open(self, number, day):
        """The charges for finished months that were not taken yet, and one-off charges that wait. The book starts in December 2026."""
        taken = {row["month"] for row in self.database.rows("SELECT month FROM monthly_charges WHERE account = ?", [number])}
        found, year, month = [], OPENING_DAY.year, OPENING_DAY.month
        while (year, month) < (day.year, day.month):
            if f"{year}-{month:02}" not in taken:
                charge = self.for_month(number, year, month)
                found += [charge] if charge else []
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        return found + [self.tool.other_charges.as_charge(row) for row in self.tool.other_charges.all(account=number) if row["state"] in OPEN]

    def everything(self, number, day):
        """What the client gets who takes everything out on this day, with the steps and the charges behind it. The charge of this month counts
        from what is left after the open charges."""
        product, worth = self.book.account(number)["product"], self.tool.value(number, day).result
        first = max(charged_from(self.book.account(number)), day.replace(day=1))
        still_open = self.open(number, day)
        left = worth - sum(charge.sum.result for charge in still_open)
        this_month = Charge(number, f"{day:%B %Y}", sums.monthly_charge(left, product, day, first=first, last=day), f"{day:%Y-%m}")
        return sums.everything(worth, [(charge.name, charge.sum.result) for charge in still_open], this_month.sum.result, day), still_open, this_month

    def take(self, db, charge, cause, who):
        """Takes one charge from the client's cash first, and then from units at the price of the day. Never twice for the same month."""
        now, amount, movement = self.tool.now(), charge.sum.result, None
        if amount:
            self.tool.trades.sell(db, charge.account, amount, cause)
            movement = self.book.write(db, now, charge.title, cause, [Line(charge.account, "cash", -amount), Line(charge.account, "charges", amount)], [("Charge", charge.sum)])
        if charge.month:
            db.execute("INSERT INTO monthly_charges VALUES (?, ?, ?, ?, ?, ?)", [charge.account, charge.month, to_pence(amount), movement, who, f"{now:%Y-%m-%d}"])
        else:
            db.execute("UPDATE other_charges SET state = 'Taken', movement = ?, decided_by = ?, decided_on = ? WHERE row = ?", [movement, who, f"{now:%Y-%m-%d}", charge.other])


# The second, separate sum of the run. It uses whole pence and fractions, and another way to work out the parts of the money

def second_value(database, account, day):
    """In pounds, straight from the lines of the book and the list of prices."""
    held = database.rows("SELECT COALESCE(SUM(units), 0) AS units, COALESCE(SUM(CASE WHEN pot = 'cash' THEN pounds ELSE 0 END), 0) AS cash FROM lines WHERE account = ? AND day <= ?",
                         [account["number"], f"{day}"])[0]
    price = database.rows("SELECT price FROM prices WHERE option = ? AND day <= ? AND used ORDER BY day DESC LIMIT 1", [account["option"], f"{day}"])
    invested = (held["units"] * price[0]["price"] + 500_000) // 1_000_000 if held["units"] else 0
    return from_pence(invested + held["cash"])


def second_sum(worth, product, valued, days, all_days):
    """The last rate counts for all the money, and each earlier part costs a little more than the next one."""
    bands, pence = [(end, Fraction(percent) / 100) for end, percent in rule("yearly_charge", valued)[product]], to_pence(worth)
    year = pence * bands[-1][1] + sum(min(pence, end * 100) * (rate - later) for (end, rate), (_, later) in zip(bands, bands[1:]))
    month = year // 12
    return from_pence(int(month * days // all_days))
