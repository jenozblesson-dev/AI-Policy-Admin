"""The check of the money book: six questions, on each working day (rule daily_check_time) and after each run of charges."""
import json
from decimal import Decimal

from app.book import fingerprint
from app.exact import from_parts, from_pence
from app.prices import OPTIONS
from app.rules import text
from app.sums import money

STOPS_ALL = {1, 2, 3, 5}


class DailyChecks:
    def __init__(self, database, not_sent, note=lambda *_: None):
        """note writes a line in the record. not_sent gives the payments that were approved and not sent yet, as pounds for each account."""
        self.database = database
        self.not_sent, self.note = not_sent, note
        database.make("CREATE TABLE IF NOT EXISTS daily_checks (row INTEGER PRIMARY KEY, at TEXT, why TEXT, results TEXT, money_may_move INTEGER)")

    def run(self, now, why="Every working day"):
        with self.database.change() as db:
            self.run_inside(db, now, why)
        return self.last()

    def run_inside(self, db, now, why):
        found = {1: self._not_zero(db, now), 2: self._not_the_sum(db, now), 3: self._below_zero(db, now), 4: self._going_out(db, now),
                 5: self._changed(db, now), 6: self._no_price(db, now)}
        results = [{"no": no, "check": text(f"daily_check_{no}", now), "passed": not wrong, "found": wrong} for no, wrong in found.items()]
        may_move = not any(found[no] for no in STOPS_ALL)
        db.execute("INSERT INTO daily_checks (at, why, results, money_may_move) VALUES (?, ?, ?, ?)",
                   [f"{now:%Y-%m-%d %H:%M}", why, json.dumps(results), may_move])
        wrong = " ".join(words for no in sorted(found) for words in found[no])
        self.note(db, "The tool", "The money book was checked", "", f"{why}. {wrong or 'Nothing was found.'}")

    def all(self):
        return [row | {"results": json.loads(row["results"]), "money_may_move": bool(row["money_may_move"])}
                for row in self.database.rows("SELECT * FROM daily_checks ORDER BY row")]

    def last(self):
        return next(iter(self.all()[-1:]), None)

    def stopped(self, now):
        """The message when no money may move, or None."""
        last = self.last()
        return None if last and last["money_may_move"] else text("book_does_not_add_up", now)

    @staticmethod
    def _not_zero(db, now):
        rows = db.execute("SELECT movement, SUM(pounds) AS pounds FROM lines GROUP BY movement HAVING SUM(pounds) <> 0")
        return [text("daily_not_zero", now, movement=row["movement"], pounds=money(from_pence(row["pounds"]))) for row in rows]

    @staticmethod
    def _not_the_sum(db, now):
        rows = db.execute("""SELECT number, accounts.units, cash, COALESCE(SUM(lines.units), 0) AS line_units,
                                    COALESCE(SUM(CASE pot WHEN 'cash' THEN pounds END), 0) AS line_cash
                             FROM accounts LEFT JOIN lines ON account = number GROUP BY number""").fetchall()
        return [text("daily_units", now, account=row["number"], units=f"{from_parts(row['units']):,.4f}", lines=f"{from_parts(row['line_units']):,.4f}")
                for row in rows if row["units"] != row["line_units"]] + \
               [text("daily_cash", now, account=row["number"], pounds=money(from_pence(row["cash"])), lines=money(from_pence(row["line_cash"])))
                for row in rows if row["cash"] != row["line_cash"]]

    @staticmethod
    def _below_zero(db, now):
        accounts = db.execute("SELECT number FROM accounts WHERE units < 0 OR cash < 0").fetchall()
        going_out = db.execute("SELECT account AS number FROM lines WHERE pot = 'going_out' GROUP BY account HAVING SUM(pounds) < 0").fetchall()
        return [text("daily_below_zero", now, account=row["number"]) for row in [*accounts, *going_out]]

    def _going_out(self, db, now):
        booked = {row["account"]: from_pence(row["pounds"]) for row in
                  db.execute("SELECT account, SUM(pounds) AS pounds FROM lines WHERE pot = 'going_out' GROUP BY account")}
        waiting = self.not_sent(db)
        wrong = []
        for number in sorted(booked.keys() | waiting.keys()):
            in_pot, open_payments = booked.get(number, Decimal(0)), waiting.get(number, Decimal(0))
            if in_pot != open_payments:
                wrong.append(text("daily_going_out", now, account=number, pounds=money(in_pot), payments=money(open_payments)))
        return wrong

    @staticmethod
    def _changed(db, now):
        """The first line that does not fit. All later fingerprints depend on it. One thing cannot be found here: somebody deletes the last lines
        and writes a new end that fits. Then check 2 still finds it, unless the accounts were changed as well."""
        before, expected = "", 1
        for line in db.execute("SELECT * FROM lines ORDER BY row"):
            if line["row"] != expected:
                return [text("daily_line_missing", now, line=expected)]
            if line["fingerprint"] != fingerprint(before, line):
                return [text("daily_line_changed", now, line=line["row"], movement=line["movement"], account=line["account"])]
            before, expected = line["fingerprint"], expected + 1
        end = db.execute("SELECT lines, fingerprint FROM book_end").fetchone()
        if not end:
            return [text("daily_end_missing", now)]
        if (expected - 1, before) != (end["lines"], end["fingerprint"]):
            return [text("daily_lines_lost", now, expected=end["lines"], lines=expected - 1)]
        return []

    @staticmethod
    def _no_price(db, now):
        with_price = {row["option"] for row in db.execute("SELECT option FROM prices WHERE day = ? AND used", [f"{now:%Y-%m-%d}"])}
        wrong = [text("daily_no_price", now, option=option) for option in OPTIONS if option not in with_price]
        # Money that only waits as cash needs no price
        rows = db.execute("SELECT number FROM accounts WHERE status = 'Open' AND option IS NULL AND units <> 0")
        return wrong + [text("daily_no_option", now, account=row["number"]) for row in rows]
