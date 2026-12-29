"""The money book. This is the only part of the tool that writes to it, and it writes a whole movement or nothing.

Each movement is a few lines that add up to zero pounds. A line can never be changed or deleted: a mistake is put right with a new
movement. Each line also holds a fingerprint of the line before it, so a change from outside the tool is found by the daily check.
"""
import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal

from app.exact import NotExact, from_parts, from_pence, to_parts, to_pence
from app.sums import Part, Step, Sum

POTS = {
    "investments": "Client's investments",
    "cash": "Client's cash",
    "going_out": "Money going out",
    "tax": "Tax for HMRC",
    "charges": "Fernhaven's charges",
    "outside": "Outside",
}
PRINTED = ["row", "movement", "day", "kind", "cause", "account", "pot", "pounds", "units", "price"]  # what the fingerprint is made from


NEVER_OPENED = "Closed, never opened"  # taken back before any money arrived
CLOSED = ("Closed", NEVER_OPENED)


class NotRight(ValueError):
    """The movement would break a rule of the book, so nothing of it is saved."""


@dataclass(frozen=True)
class Line:
    account: str
    pot: str
    pounds: Decimal
    units: Decimal = Decimal(0)
    price: Decimal | None = None


def fingerprint(before, line):
    return hashlib.sha256(json.dumps([before] + [line[name] for name in PRINTED]).encode()).hexdigest()


class Book:
    def __init__(self, database):
        self.database = database
        new = not database.has("lines")
        refuse = "BEGIN SELECT RAISE(ABORT, 'A line of the money book cannot be changed or deleted'); END"
        database.make(
            """CREATE TABLE IF NOT EXISTS accounts (
                number TEXT PRIMARY KEY, client_id TEXT NOT NULL, product TEXT NOT NULL, option TEXT, status TEXT NOT NULL,
                opened TEXT, closed TEXT, units INTEGER NOT NULL DEFAULT 0, cash INTEGER NOT NULL DEFAULT 0, first_money TEXT)""",
            """CREATE TABLE IF NOT EXISTS lines (
                row INTEGER PRIMARY KEY, movement INTEGER NOT NULL, day TEXT NOT NULL, kind TEXT NOT NULL, cause TEXT NOT NULL,
                account TEXT NOT NULL REFERENCES accounts, pot TEXT NOT NULL, pounds INTEGER NOT NULL, units INTEGER NOT NULL,
                price INTEGER, fingerprint TEXT NOT NULL)""",
            # Where the book ends, so that the last lines cannot disappear without being noticed
            "CREATE TABLE IF NOT EXISTS book_end (one INTEGER PRIMARY KEY CHECK (one = 1), lines INTEGER, fingerprint TEXT)",
            # When the end of an older book is missing, it stays missing, and check 5 says so
            *(["INSERT OR IGNORE INTO book_end VALUES (1, 0, '')"] if new else []),
            # The steps of the sums behind a movement, for "Why?". They explain the lines and are not part of them
            "CREATE TABLE IF NOT EXISTS reasons (movement INTEGER, place INTEGER, name TEXT, result TEXT, steps TEXT, rule TEXT, source TEXT, PRIMARY KEY (movement, place))",
            f"CREATE TRIGGER IF NOT EXISTS no_change BEFORE UPDATE ON lines {refuse}",
            f"CREATE TRIGGER IF NOT EXISTS no_delete BEFORE DELETE ON lines {refuse}",
        )
        if "counts" not in {column["name"] for column in database.rows("PRAGMA table_info(reasons)")}:  # a book from before version 1.21 has it all in the rule
            database.make("ALTER TABLE reasons ADD COLUMN counts TEXT NOT NULL DEFAULT '[]'")

    def write(self, db, when, kind, cause, lines, why=()):
        """Saves one movement inside a change that the caller has opened, so that its other steps are saved with it. Gives its number.
        why holds the sums behind it: pairs of a name and a Sum."""
        try:
            ready = [(line, to_pence(line.pounds), to_parts(line.units), None if line.price is None else to_parts(line.price)) for line in lines]
        except NotExact as problem:
            raise NotRight(str(problem)) from None
        if not ready:
            raise NotRight("A movement needs lines")
        if sum(pence for _, pence, _, _ in ready):
            raise NotRight("The lines of a movement must add up to zero")
        for line, _, units, price in ready:
            if line.pot not in POTS:
                raise NotRight(f"There is no pot {line.pot}")
            if (units or price) and line.pot != "investments":
                raise NotRight("Only the client's investments have units")
            if not db.execute("SELECT 1 FROM accounts WHERE number = ?", [line.account]).fetchone():
                raise NotRight(f"There is no account {line.account}")
        last = db.execute("SELECT row, fingerprint, movement FROM lines ORDER BY row DESC LIMIT 1").fetchone()
        movement = last["movement"] + 1 if last else 1
        # From where the book ended, also when somebody deleted the last lines, so that the gap stays
        row, print_before = db.execute("SELECT lines, fingerprint FROM book_end").fetchone() or ((last["row"], last["fingerprint"]) if last else (0, ""))
        for line, pence, units, price in ready:
            row += 1
            new = {"row": row, "movement": movement, "day": f"{when:%Y-%m-%d}", "kind": kind, "cause": cause, "account": line.account,
                   "pot": line.pot, "pounds": pence, "units": units, "price": price}
            print_before = fingerprint(print_before, new)
            db.execute("INSERT INTO lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [*new.values(), print_before])
            if line.pot == "investments":
                db.execute("UPDATE accounts SET units = units + ? WHERE number = ?", [units, line.account])
            elif line.pot == "cash":
                db.execute("UPDATE accounts SET cash = cash + ? WHERE number = ?", [pence, line.account])
        for place, (name, found) in enumerate(why):
            db.execute("INSERT INTO reasons VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       [movement, place, name, str(found.result), json.dumps([[step.what, step.how, step.result] for step in found.steps]), found.rule, found.source,
                        json.dumps([[part.words, part.kind, [str(need) for need in part.needs]] for part in found.counts])])
        db.execute("UPDATE book_end SET lines = ?, fingerprint = ?", [row, print_before])
        for number in {line.account for line in lines}:
            account = db.execute("SELECT units, cash FROM accounts WHERE number = ?", [number]).fetchone()
            going_out = db.execute("SELECT COALESCE(SUM(pounds), 0) FROM lines WHERE account = ? AND pot = 'going_out'", [number]).fetchone()[0]
            if account["units"] < 0 or account["cash"] < 0 or going_out < 0:
                raise NotRight(f"A pot of {number} would be below zero")
        return movement

    def lines(self, **which):
        """The lines in their order, for example of one account or one movement."""
        where = " AND ".join(f'"{name}" = ?' for name in which) or "1"
        rows = self.database.rows(f"SELECT * FROM lines WHERE {where} ORDER BY row", list(which.values()))
        return [row | {"pounds": from_pence(row["pounds"]), "units": from_parts(row["units"]),
                       "price": None if row["price"] is None else from_parts(row["price"])} for row in rows]

    def why(self, movement):
        """The sums behind a movement, as they were when it was written."""
        return [(row["name"], Sum(Decimal(row["result"]), tuple(Step(*step) for step in json.loads(row["steps"])), row["rule"], row["source"],
                                  counts=tuple(Part(words, kind, tuple(needs)) for words, kind, needs in json.loads(row["counts"]))))
                for row in self.database.rows("SELECT * FROM reasons WHERE movement = ? ORDER BY place", [movement])]

    def accounts(self, db=None, **which):
        """db is for a change that is still being made: it sees what this change has written so far."""
        where = " AND ".join(f'"{name}" = ?' for name in which) or "1"
        order, values = f"SELECT * FROM accounts WHERE {where} ORDER BY number", list(which.values())
        rows = map(dict, db.execute(order, values)) if db else self.database.rows(order, values)
        return [row | {"units": from_parts(row["units"]), "cash": from_pence(row["cash"])} for row in rows]

    def last_movement(self, db):
        return db.execute("SELECT COALESCE(MAX(movement), 0) FROM lines").fetchone()[0]

    def changed_since(self, account, movement):
        """If anything but the price or a charge has changed what this account holds: money in, a withdrawal, or a correction."""
        return bool(self.database.rows("""SELECT 1 FROM lines WHERE account = ? AND movement > ? AND pot IN ('cash', 'investments')
            AND (cause LIKE 'Correction%' OR movement NOT IN (SELECT movement FROM lines WHERE pot = 'charges')) GROUP BY movement HAVING SUM(pounds) <> 0 LIMIT 1""", [account, movement]))

    def account(self, number, db=None):
        return next(iter(self.accounts(db, number=number)), None)

    def held(self, number, day):
        """The units and the cash of an account at the end of a day."""
        row = self.database.rows("""SELECT COALESCE(SUM(units), 0) AS units, COALESCE(SUM(CASE pot WHEN 'cash' THEN pounds END), 0) AS cash
                                    FROM lines WHERE account = ? AND day <= ?""", [number, f"{day:%Y-%m-%d}"])[0]
        return from_parts(row["units"]), from_pence(row["cash"])

    def at_the_end_of(self, day):
        """What is in each pot at the end of a day, for all accounts together."""
        rows = {row["pot"]: row["pounds"] for row in self.database.rows("SELECT pot, SUM(pounds) AS pounds FROM lines WHERE day <= ? GROUP BY pot", [f"{day}"])}
        return {pot: from_pence(rows.get(pot, 0)) for pot in POTS}

    def oldest_in(self, db, pot, pounds):
        """(account, pounds) for this amount of a pot, the oldest money first. Below zero it is what the pot owes. None when the pot does not hold that much."""
        side, wanted, left, found = 1 if pounds > 0 else -1, abs(to_pence(pounds)), {}, []
        for row in db.execute("SELECT account, SUM(pounds) AS pounds FROM lines WHERE pot = ? GROUP BY account", [pot]):
            left[row["account"]] = max(0, side * row["pounds"])
        for line in db.execute("SELECT row, account, pounds FROM lines WHERE pot = ? ORDER BY row DESC", [pot]).fetchall():
            part = min(left[line["account"]], max(0, side * line["pounds"]))  # what is still there came last
            left[line["account"]] -= part
            found.append((line["account"], part))
        taken = {}
        for account, part in reversed(found):
            part = min(part, wanted)
            wanted -= part
            taken[account] = taken.get(account, 0) + part
        return None if wanted else [(account, from_pence(side * part)) for account, part in taken.items() if part]

    def pots(self, pot):
        """How much is in one pot, for each account that has something in it."""
        rows = self.database.rows("SELECT account, SUM(pounds) AS pounds FROM lines WHERE pot = ? GROUP BY account HAVING SUM(pounds) <> 0", [pot])
        return {row["account"]: from_pence(row["pounds"]) for row in rows}
