"""The movements that a client may see, for the client portal. The list is closed: a kind of movement that is not in it is
not shown, and a test fails until somebody adds it. Nothing else goes with a line: no cause, no note, and no name of a member of staff."""
import re

from app.other_charges import OLD_COPY, OPENING, PAPER, SAME_DAY

NOT_SHOWN = "not shown"
WORDS = {"Money in": "Payment in", "Payment sent": "Withdrawal", "Payment came back": "Withdrawal returned", "Not paid": "Withdrawal returned", "Tax relief arrived": "Tax relief",
         # The opening value stands in another place. Units belong to another movement. The rest is the booking on the last approval, when nothing
         # has left yet, its return, and a correction that moves nothing in the account of the client
         "Opening value": NOT_SHOWN, "Units sold": NOT_SHOWN, "Units bought": NOT_SHOWN, "Withdrawal": NOT_SHOWN, "Withdrawal cancelled": NOT_SHOWN, "Correction": NOT_SHOWN,
         "Tax for HMRC": NOT_SHOWN, "Charges to Fernhaven": NOT_SHOWN}  # these two move on what the client has paid already
TAX = "Tax for HMRC"
CHARGES = {SAME_DAY: "same-day payment", PAPER: "paper statements", OLD_COPY: "copy of an old statement", OPENING: "opening an account"}
_MONTH = r"Charge for (January|February|March|April|May|June|July|August|September|October|November|December) \d{4}"


def _find(kind):
    """The words for a kind of movement, or None when the list does not have it."""
    if re.fullmatch(_MONTH, kind):
        return "Charge: monthly charge"
    if re.fullmatch(_MONTH + " given back", kind):
        return "Charge given back: monthly charge"
    if kind in CHARGES:
        return f"Charge: {CHARGES[kind]}"
    if kind.removesuffix(": charge given back") in CHARGES:
        return f'Charge given back: {CHARGES[kind.removesuffix(": charge given back")]}'
    return WORDS.get(kind)


def has_left(words):
    """If these words for the client are about money that left the account."""
    return words in ("Withdrawal", TAX, "Transfer out") or words.startswith("Charge: ")


def words_for(kind):
    return _find(kind) or NOT_SHOWN


def is_in_the_list(kind):
    return _find(kind) is not None


class ClientView:
    def __init__(self, tool):
        self.tool = tool

    def movements(self, client_id):
        """The oldest first. A line that was shown once never changes and never disappears."""
        found = []
        for account in self.tool.book.accounts(client_id=client_id):
            found += [*self._old(client_id, account["number"]), *self._in_the_book(account["number"])]
        return sorted((line for line in found if line["pounds"]), key=lambda line: line["day"])

    def _in_the_book(self, account):
        movements = {}
        for line in self.tool.book.lines(account=account):
            movements.setdefault(line["movement"], []).append(line)
        for lines in movements.values():
            first, words = lines[0], words_for(lines[0]["kind"])
            if words != NOT_SHOWN:
                payment = self.tool.payments.as_saved(first["cause"].removeprefix("Payment ")) if first["cause"].startswith("Payment ") else None
                request = payment and payment["request"]
                yield _line(first["day"], words, account, sum(line["pounds"] for line in lines if line["pounds"] > 0), request)
                if first["kind"] == "Payment sent":
                    yield _line(first["day"], TAX, account, payment["tax"], request)

    def _old(self, client_id, account):
        """The old records of 2026: the day and the amount are those of the money that really moved."""
        old = self.tool.old
        found = [_line(row["date_paid"], "Withdrawal", account, row["paid"], row["number"]) for row in old.withdrawals(client_id) if row["date_paid"]]
        found += [_line(row["date_finished"], f"Transfer {row['in_or_out'].lower()}", account, row["amount"]) for row in old.transfers(client_id) if row["date_finished"]]
        return found + [_line(row["date_taken"], words_for(row["service"]), account, row["amount"]) for row in old.charges(client_id) if words_for(row["service"]) != NOT_SHOWN]


def _line(day, words, account, pounds, request=None):
    """request is the number of the withdrawal behind it. A charge has none."""
    return {"day": day, "words": words, "account": account, "pounds": pounds, "request": request}
