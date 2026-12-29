"""Every sum of the tool, each as one small piece of code. It gives the result and its steps. The same steps feed the page, the
AI's explanation and the tests. The AI never does a sum."""
import re
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from app.dates import in_words, is_working_day
from app.exact import down_to_a_penny, nearest_penny
from app.rules import named, rule, text

PRICES = "Program rules, Accounts, units and prices"
DAYS = {"Stocks and Shares ISA": "days_isa", "Investment Account": "days_investment", "Personal Pension": "days_pension"}  # the rule of each product

TAX_RATES, WORKING_DAYS = "the rates of the tax", "the number of working days"  # kinds of numbers that count


class DoesNotFit(Exception):
    """The simple tax rule does not fit, so a person has to look at it."""


@dataclass(frozen=True)
class Step:
    what: str
    how: str
    result: str


@dataclass(frozen=True)
class Part:
    """A part of the rule that was used for this one figure."""
    words: str
    kind: str = ""  # what its numbers are, such as "the tax code"
    needs: tuple = ()  # the numbers that an explanation may not leave out


@dataclass(frozen=True)
class Sum:
    result: Decimal | date
    steps: tuple
    rule: str
    source: str  # the document behind the rule
    counts: tuple = field(default=(), kw_only=True)

    @property
    def whole_rule(self):
        return " ".join([self.rule, *(part.words for part in self.counts)])


@dataclass(frozen=True)
class PensionTax(Sum):
    tax_free: Decimal
    taxed: Decimal
    tax: Decimal


def _listed(percents):
    """The percents in one line, with "and" before the last one."""
    names = [f"{percent}%" for percent in percents]
    return " and ".join(filter(None, [", ".join(names[:-1]), names[-1]]))


def money(amount):
    return f"{amount:,.2f}"


def exactly(amount):
    """All decimal places that are there, but at least 2."""
    digits = f"{amount:,f}"
    if "." in digits:
        digits = digits.rstrip("0")
    whole, _, part = digits.partition(".")
    return f"{whole}.{part:0<2}"


def value(units, price, day, cash=Decimal(0)):
    invested = nearest_penny(units * price) if units else Decimal("0.00")
    steps = [Step("Investments", f"{units:,.4f} units x {price} pounds" if units else "No units", money(invested))]
    if cash:
        steps += [Step("Cash that is not invested", "", money(cash)), Step("Value", f"{money(invested)} + {money(cash)}", money(invested + cash))]
    return Sum(invested + cash, tuple(steps), text("sum_value", day), PRICES)


def units(pounds, price, count, day):
    """How many units are sold or bought for an amount."""
    return Sum(pounds, (Step("Units", f"{money(pounds)} / {price} pounds", f"{count:,.4f}"),), text("sum_units", day), PRICES)


# Charges

def _parts_of_the_charge(amount, product, day):
    """Each part of the money has its own rate, like income tax. Gives the exact charge for a year, the steps, and the rates that were used."""
    total, steps, start, rates = Decimal(0), [], 0, []
    for end, percent in rule("yearly_charge", day)[product]:
        part = max(Decimal(0), (min(amount, end) if end else amount) - start)
        if part or not steps:
            what = f"Part of the money up to {end:,}" if not start else f"Part from {start:,} to {end:,}" if end else f"Part above {start:,}"
            steps.append(Step(what, f"{money(part)} x {percent}%", exactly(part * Decimal(percent) / 100)))
            rates.append(percent)
        total += part * Decimal(percent) / 100
        start = end
    if len(steps) > 1:
        steps.append(Step("One year", " + ".join(step.result for step in steps), exactly(total)))
    return total, steps, rates


def yearly_charge(amount, product, day):
    total, steps, _ = _parts_of_the_charge(amount, product, day)
    return Sum(nearest_penny(total), tuple(steps), text("sum_yearly_charge", day), named("yearly_charge"))


def monthly_charge(amount, product, day, first=None, last=None):
    """amount is the value on this day, and the rates of this day count. first and last are the days when the account was open in this
    month, if it was not the whole month."""
    total, steps, rates = _parts_of_the_charge(amount, product, day)
    result = down_to_a_penny(total / 12)
    steps.append(Step("One month", f"{exactly(total)} / 12 = {total / 12:,.4f}, rounded down to a penny", money(result)))
    days, counts = monthrange(day.year, day.month)[1], []
    if not amount:
        counts.append(Part(text("sum_no_money", day)))
    if len(rates) > 1:
        counts.append(Part(text("sum_rates", day, rates=_listed(rates)), "the yearly rates", tuple(rates)))
    first, last = first or day.replace(day=1), last or day.replace(day=days)
    counted = (last - first).days + 1
    if counted < days:
        part = result * counted / days
        steps.append(Step("Only the days when the account was open", f"{money(result)} x {counted} / {days} days = {part:,.4f}, rounded down to a penny",
                          money(down_to_a_penny(part))))
        result = down_to_a_penny(part)
        counts.append(Part(text("sum_open_days", day, counted=counted, days=days), "the days on which the account was open", (counted, days)))
    return Sum(result, tuple(steps), text("sum_monthly_charge", day), named("yearly_charge"), counts=tuple(counts))


# Tax on a pension withdrawal

def _allowance(code, single_rates, day):
    """What is free of tax in one month, and one single rate for codes that have one."""
    if code in single_rates:
        return Decimal(0), single_rates[code]
    if code == "0T":
        return Decimal(0), None
    if re.fullmatch(r"\d{1,4}L", code):
        return nearest_penny(Decimal(code[:-1]) * 10 / 12), None
    raise DoesNotFit(text("unknown_tax_code", day, code=code))


def pension_tax(amount, code, day):
    """The simplest way to take money out: one part is free of tax (rule tax_free_percent), and the rest is taxed on a month 1 basis. day is the
    day of booking."""
    emergency, percent_free, year = code is None, rule("tax_free_percent", day), rule("income_tax_for_one_month", day)
    code = rule("emergency_tax_code", day) if emergency else code
    free, flat = _allowance(code, year["single_rates"], day)
    bands = [[None, flat]] if flat else year["bands"]
    tax_free = nearest_penny(amount * percent_free / 100)
    taxed = amount - tax_free
    steps = [Step("Free of tax", f"{percent_free}% of {money(amount)}", money(tax_free)), Step("Taxed part", f"{money(amount)} - {money(tax_free)}", money(taxed))]
    left, tax, rates = taxed, Decimal(0), []
    if free:
        part = min(left, free)
        steps.append(Step(f"Tax on the first part, up to {money(free)}", f"{money(part)} x 0%", "0.00"))
        left -= part
    for size, percent in bands:
        part = min(left, Decimal(size)) if size else left
        if part:
            steps.append(Step("Tax on all of it" if flat else "Tax on the next part" if free or tax else "Tax on the first part", f"{money(part)} x {percent}%", exactly(part * percent / 100)))
            tax += part * percent / 100
            left -= part
            rates.append(percent)
    steps.append(Step("Tax", f"{exactly(tax)}, to the nearest penny", money(nearest_penny(tax))))
    tax = nearest_penny(tax)
    steps.append(Step("For the client", f"{money(amount)} - {money(tax)}", money(amount - tax)))
    counts = [Part(text("tax_free_part", day), "the part that is free of tax", (percent_free,)), Part(text("tax_code_used", day, code=code), "the tax code", (code,))]
    if flat:
        counts.append(Part(text("tax_one_rate", day, percent=flat), TAX_RATES, (flat,)))
    else:
        counts.append(Part(text("tax_free_first", day, free=money(free)), "the part that is not taxed", (money(free),)) if free else Part(text("tax_nothing_free", day)))
        counts.append(Part(text("tax_higher_rates" if len(rates) > 1 else "tax_rate_left", day, rates=_listed(rates)), TAX_RATES, tuple(rates)) if rates else Part(text("tax_all_below", day)))
    if emergency:
        counts.append(Part(text("emergency_code", day)))
    return PensionTax(amount - tax, tuple(steps), text("tax_rule", day), f"{named('tax_free_percent')}. HMRC rates for {tax_year(day)}", tax_free, taxed, tax, counts=tuple(counts))


def tax_year_starts(day):
    start = date(day.year, 4, 6)
    return start if day >= start else start.replace(year=day.year - 1)


def tax_year(day):
    start = tax_year_starts(day).year
    return f"{start} to {start + 1}"


def tax_month(day):
    """The first and the last day of the tax month, from the 6th to the 5th."""
    first = day.replace(day=6) if day.day >= 6 else (day.replace(day=1) - timedelta(1)).replace(day=6)
    return first, (first + timedelta(31)).replace(day=5)


# Dates

def working_days_later(day, count):
    """The day a number of working days later, and the bank holidays on the way. The first day is day 0."""
    holidays = []
    while count:
        day += timedelta(1)
        if is_working_day(day):
            count -= 1
        elif day.weekday() < 5:
            holidays.append(day)
    return day, holidays


def due_date(asked, product, first_asked=None, called_back=None):
    """first_asked is the day of the client's first request, when this is a later part of it: its rules count. called_back is the day of the
    call back about a new bank account."""
    limit = DAYS[product]
    days = rule(limit, first_asked or asked)
    extra = rule("extra_days_new_bank_account", called_back) if called_back else 0
    due, holidays = working_days_later(asked, days + extra)
    steps = [Step("Asked for", "This day does not count", in_words(asked)), Step("Time for this product", named(limit), f"{days} working days")]
    if extra:
        steps.append(Step("New bank account", named("extra_days_new_bank_account"), f"{extra} working days more"))
        steps.append(Step("Together", f"{days} + {extra}", f"{days + extra} working days"))
    no_count = "Saturdays and Sundays" + (f", {' and '.join(in_words(day) for day in holidays)} (bank holiday{'s' if len(holidays) > 1 else ''})" if holidays else "")
    steps.append(Step("Due", f"{no_count} do not count", in_words(due)))
    counts = [Part(text("sum_day_of_asking", asked)), Part(text("sum_days_of_product", asked, days=days), WORKING_DAYS, (days,))]
    if extra:
        counts.append(Part(text("sum_days_new_account", asked, extra=extra, together=days + extra), WORKING_DAYS, (extra, days + extra)))
    return Sum(due, tuple(steps), text("sum_due_date", asked), named(limit), counts=tuple(counts))


def everything(worth, open_charges, this_month, day):
    """What a client gets who takes everything out. open_charges are pairs of a month in words and its charge."""
    steps, left = [Step("Value today", "", money(worth))], worth
    for name, charge in [*open_charges, (f"this month, up to {in_words(day)}", this_month)]:
        steps.append(Step(f"Charge for {name}", "", f"-{money(charge)}"))
        left -= charge
    steps.append(Step("For the client, before tax", "", money(left)))
    return Sum(left, tuple(steps), text("sum_everything", day), named("yearly_charge"))
