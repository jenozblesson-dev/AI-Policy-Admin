"""Working days in England. The same rules as in the complaints agent."""
from datetime import timedelta

from app.rules import RulesMissing, rule


def is_working_day(day):
    return f"{day}" not in rule("bank_holidays_england", day) and day.weekday() < 5


def working_days_since(first, last):
    """How many working days have passed: the first day is day 0. A day does not count as long as nobody has entered the bank holidays of its year.
    So people can still read every page then, and only what needs an exact date waits."""
    return sum(map(_is_a_known_working_day, days_between(first, last)[1:]))


def _is_a_known_working_day(day):
    try:
        return is_working_day(day)
    except RulesMissing:
        return False


def in_words(day):
    return f"{day.day} {day:%B %Y}"


def days_between(first, last):
    """Every day from the first to the last, both included."""
    return [first + timedelta(n) for n in range((last - first).days + 1)]
