"""Sells and buys units at the price of the day."""
from app import sums
from app.book import Line
from app.exact import units_for


class Trades:
    def __init__(self, tool):
        self.tool = tool

    def sell(self, db, number, pounds, cause, everything=False):
        """Makes sure that this amount is there as cash. The client's own cash is used first. When everything is sold, no rest of a unit stays."""
        account, now = self.tool.book.account(number, db), self.tool.now()
        pounds -= account["cash"]
        if not account["units"] or (pounds <= 0 and not everything):
            return
        price = self.tool.prices.today(account["option"], now.date())
        worth = sums.value(account["units"], price, now.date()).result
        everything = everything or pounds == worth
        count = account["units"] if everything else min(units_for(pounds, price), account["units"])
        pounds = worth if everything else pounds
        why = sums.value(count, price, now.date()) if everything else sums.units(pounds, price, count, now.date())
        self.tool.book.write(db, now, "Units sold", cause, [Line(number, "investments", -pounds, -count, price), Line(number, "cash", pounds)], [("Units", why)])

    def buy(self, db, number, pounds, cause):
        """Puts cash into the account's option. Without an option it stays as cash."""
        option, now = self.tool.book.account(number, db)["option"], self.tool.now()
        if not option or not pounds:
            return
        price = self.tool.prices.today(option, now.date())
        count = units_for(pounds, price)
        self.tool.book.write(db, now, "Units bought", cause, [Line(number, "cash", -pounds), Line(number, "investments", pounds, count, price)], [("Units", sums.units(pounds, price, count, now.date()))])
