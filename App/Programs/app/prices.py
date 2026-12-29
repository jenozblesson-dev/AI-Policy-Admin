"""One made-up price a day for each investment option. A price that is missing or moved too much is not used until Payments has checked it."""
from decimal import Decimal

from app.database import NotPossible
from app.exact import NotExact, from_parts, to_parts
from app.rules import rule, text

OPTIONS = ("Steady", "Balanced", "Growth")


class NoPrice(NotPossible):
    def __init__(self, option, day):
        super().__init__(text("price_not_right", day, option=option))


class Prices:
    def __init__(self, database, note=lambda *_: None):
        """note(db, who, what, about, details) writes a line in the record."""
        self.database, self.note = database, note
        database.make("""CREATE TABLE IF NOT EXISTS prices (
            option TEXT, day TEXT, price INTEGER, used INTEGER NOT NULL, reason TEXT, checked_by TEXT, PRIMARY KEY (option, day))""")

    def load(self, db, day, new):
        """The prices of this day. Each one is compared with the last price that was used."""
        for option in OPTIONS:
            price, last = new.get(option), self._last(db, option, day)
            reason = self._problem(price, last, day)
            db.execute("INSERT INTO prices (option, day, price, used, reason) VALUES (?, ?, ?, ?, ?)",
                       [option, f"{day:%Y-%m-%d}", None if price is None else to_parts(price), not reason, reason])
        wrong = [f"{row['option']}: {row['reason']}" for row in db.execute("SELECT * FROM prices WHERE day = ? AND NOT used ORDER BY option", [f"{day:%Y-%m-%d}"])]
        self.note(db, "The tool", "Prices loaded", "", f"For {day:%Y-%m-%d}. " + (" ".join(wrong) or "All of them are used."))

    @staticmethod
    def _problem(price, last, day):
        if price is None:
            return text("price_missing", day)
        if price <= 0:
            return text("price_not_above_zero", day)
        moved = abs(price - last) / last * 100 if last else Decimal(0)
        if moved > rule("biggest_price_move_percent", day):
            return text("price_moved", day, percent=f"{moved:.1f}", last=last)
        return None

    @staticmethod
    def _last(db, option, day):
        row = db.execute("SELECT price FROM prices WHERE option = ? AND day < ? AND used ORDER BY day DESC LIMIT 1", [option, f"{day:%Y-%m-%d}"]).fetchone()
        return from_parts(row["price"]) if row else None

    def today(self, option, day):
        """The price for a movement of money. It must be the one of this very day."""
        rows = self.database.rows("SELECT price FROM prices WHERE option = ? AND day = ? AND used", [option, f"{day:%Y-%m-%d}"])
        if not rows:
            raise NoPrice(option, day)
        return from_parts(rows[0]["price"])

    def last(self, option, day):
        """The day and the price for showing a value: the last one that was right."""
        rows = self.database.rows("SELECT day, price FROM prices WHERE option = ? AND day <= ? AND used ORDER BY day DESC LIMIT 1",
                                  [option, f"{day:%Y-%m-%d}"])
        return (rows[0]["day"], from_parts(rows[0]["price"])) if rows else (None, None)

    def to_check(self, day):
        """The prices of this day that Payments has to look at."""
        return self.database.rows("SELECT * FROM prices WHERE day = ? AND NOT used ORDER BY option", [f"{day:%Y-%m-%d}"])

    def settle(self, option, day, who, price=None):
        """Payments has checked a price: it was right after all, or this is the right one."""
        with self.database.change() as db:
            row = db.execute("SELECT * FROM prices WHERE option = ? AND day = ? AND NOT used", [option, f"{day:%Y-%m-%d}"]).fetchone()
            if not row:
                raise NotPossible(text("price_was_checked", day))
            if price is None and (row["price"] is None or row["price"] <= 0):
                raise NotPossible(text("type_the_price", day))
            try:
                parts = row["price"] if price is None else to_parts(price)
            except NotExact:
                raise NotPossible(text("price_too_long", day)) from None
            if parts <= 0:
                raise NotPossible(text("price_above_zero", day))
            db.execute("UPDATE prices SET price = ?, used = 1, checked_by = ? WHERE option = ? AND day = ?", [parts, who, option, f"{day:%Y-%m-%d}"])
            self.note(db, who, "Price checked", option, f"{from_parts(parts)} pounds for {day:%Y-%m-%d}")
