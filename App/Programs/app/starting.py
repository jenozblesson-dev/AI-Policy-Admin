"""Loads the starting data, once: 39 accounts, the prices up to 31 December 2026, and one opening movement for each open account.

The file is only read. The amounts are those of client-records.xlsx, so no tool of the company disagrees.
"""
from datetime import date, datetime
from decimal import Decimal
from functools import cache
from pathlib import Path

import openpyxl

from app.book import Line
from app.exact import nearest_penny
from app.prices import OPTIONS

FILE = Path(__file__).resolve().parent.parent / "data" / "starting-accounts.xlsx"
OPENING_DAY = date(2026, 12, 31)
FIRST_WORKING_DAY = date(2027, 1, 4)


def sheet(name, file=FILE):
    book = openpyxl.load_workbook(file, read_only=True, data_only=True)
    heading, *rows = book[name].iter_rows(values_only=True)
    book.close()
    return [dict(zip(heading, row)) for row in rows if row[0]]


def day_text(value):
    return f"{value:%Y-%m-%d}" if isinstance(value, datetime) else value


def _exact(number):
    return Decimal(str(number or 0))


@cache
def practice_prices(file=FILE):
    """The practice file of prices. Gives a function: a day in, the prices of that day out."""
    prices = {row["Date"].date(): {option: _exact(row[f"{option} (pounds)"]) for option in OPTIONS} for row in sheet("Prices", file)}
    return lambda day: prices.get(day, {})


def last_practice_day(file=FILE):
    return max(row["Date"].date() for row in sheet("Prices", file))


def load_once(database, book, prices, feed):
    """All or nothing."""
    if database.rows("SELECT 1 FROM accounts LIMIT 1"):
        return
    accounts = sheet("Accounts")
    with database.change() as db:
        if db.execute("SELECT 1 FROM accounts").fetchone():
            return
        for day in (date(2026, 12, 29), date(2026, 12, 30), OPENING_DAY):
            prices.load(db, day, feed(day))
        for row in accounts:
            db.execute("INSERT INTO accounts (number, client_id, product, option, status, opened) VALUES (?, ?, ?, ?, ?, ?)",
                       [row["Account number"], row["Client ID"], row["Product"], row["Investment option"], row["Status"], day_text(row["Opened"])])
            _opening_movement(db, book, row, feed(OPENING_DAY)[row["Investment option"]])


def _opening_movement(db, book, row, price):
    units, value = _exact(row["Units on 31 December 2026"]), _exact(row["Value on 31 December 2026 (pounds)"])
    cash, going_out = _exact(row["Client's cash (pounds)"]), _exact(row["Money going out (pounds)"])
    if nearest_penny(units * price) != value:
        raise ValueError(f"{row['Account number']}: units x price is not the value in the file")
    lines = [Line(row["Account number"], "investments", value, units, price)] if units else []
    lines += [Line(row["Account number"], pot, amount) for pot, amount in (("cash", cash), ("going_out", going_out)) if amount]
    if lines:
        lines.append(Line(row["Account number"], "outside", -sum(line.pounds for line in lines)))
        book.write(db, OPENING_DAY, "Opening value", "The client records on 31 December 2026", lines)
