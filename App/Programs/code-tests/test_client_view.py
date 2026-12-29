"""The movements that a client may see."""
import ast
import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import PROJECT, pounds
from test_payments import HOLLIS, LEADER, PR02, PR05, PR11, PR15, PaymentTest

from app.client_view import NOT_SHOWN, is_in_the_list, words_for
from app.other_charges import RULE_OF

MONTHLY, GIVEN_BACK = "Charge: monthly charge", "Charge given back: "
WORDS = {"Money in": "Payment in", "Payment sent": "Withdrawal", "Payment came back": "Withdrawal returned", "Charge for December 2026": MONTHLY, "Same-day payment": "Charge: same-day payment",
         "Paper statements": "Charge: paper statements", "Copy of an old statement": "Charge: copy of an old statement", "Opening an Investment Account": "Charge: opening an account",
         "Charge for January 2027 given back": GIVEN_BACK + "monthly charge", "Same-day payment: charge given back": GIVEN_BACK + "same-day payment", "Paper statements: charge given back": GIVEN_BACK + "paper statements",
         "Copy of an old statement: charge given back": GIVEN_BACK + "copy of an old statement", "Opening an Investment Account: charge given back": GIVEN_BACK + "opening an account",
         "Opening value": NOT_SHOWN, "Units sold": NOT_SHOWN, "Units bought": NOT_SHOWN, "Withdrawal": NOT_SHOWN, "Withdrawal cancelled": NOT_SHOWN, "Correction": NOT_SHOWN,
         "Not paid": "Withdrawal returned", "Tax relief arrived": "Tax relief", "Tax for HMRC": NOT_SHOWN, "Charges to Fernhaven": NOT_SHOWN}
# What can stand in a kind that the code puts together
CAN_BE = {"charge.title": ["Charge for December 2026", *RULE_OF], "month_in_words(month)": ["January 2027"], "mistake['what']": list(RULE_OF)}


def kinds_in(folder):
    """Each kind of movement that the code can write into the money book. A new way to put one together must be added to CAN_BE."""
    for file in sorted(folder.glob("*.py")):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "write" and ast.unparse(node.func.value).endswith("book")):
                continue
            kind = node.args[2]
            if isinstance(kind, ast.Constant):
                yield kind.value
            elif isinstance(kind, ast.JoinedStr):
                gap, = [part for part in kind.values if isinstance(part, ast.FormattedValue)]
                for value in CAN_BE[ast.unparse(gap.value)]:
                    yield "".join(value if part is gap else part.value for part in kind.values)
            else:
                yield from CAN_BE[ast.unparse(kind)]


class ListTest(unittest.TestCase):
    def test_the_words_for_each_kind(self):
        self.assertEqual({kind: words_for(kind) for kind in WORDS}, WORDS)

    def test_x49_each_kind_that_the_code_can_write_is_in_the_list(self):
        found = set(kinds_in(PROJECT / "app"))
        self.assertEqual([kind for kind in sorted(found) if not is_in_the_list(kind)], [])
        self.assertEqual(found, set(WORDS))

    def test_x49_an_unknown_kind_is_not_shown_and_named(self):
        with tempfile.TemporaryDirectory() as place:
            copy = Path(place) / "app"
            shutil.copytree(PROJECT / "app", copy, ignore=shutil.ignore_patterns("__pycache__"))
            with (copy / "trades.py").open("a", encoding="utf-8") as file:
                file.write('\n\ndef interest(tool, db, now):\n    tool.book.write(db, now, "Interest", "A new job", [])\n')
            self.assertEqual([kind for kind in kinds_in(copy) if not is_in_the_list(kind)], ["Interest"])
        self.assertEqual(words_for("Interest"), NOT_SHOWN)

    def test_a_kind_that_only_begins_like_one_of_the_list(self):
        for kind in ("Charge for a suspicion", "Charge for December 2026 stopped", "Payment sent by HOLLIS", "Something: charge given back", "", "withdrawal"):
            self.assertEqual((words_for(kind), is_in_the_list(kind)), (NOT_SHOWN, False), kind)


class MovementsTest(PaymentTest):
    def sees(self, client_id):
        return [(line["day"], line["words"], line["pounds"]) for line in self.tool.client_view.movements(client_id)]

    def test_cli05_nothing_is_shown_before_the_money_is_sent(self):
        before = self.sees("FW2001")
        _, payment = self.approved(PR02)
        self.assertEqual(self.sees("FW2001"), before)
        self.payments.cancel(payment, "teamleader", "Changed mind")
        self.assertEqual(self.sees("FW2001"), before)

    def test_x49_a_payment_that_came_back_and_was_sent_again(self):
        number, payment = self.approved(PR05)
        self.assertEqual(self.sees("FW1009"), [])
        self.payments.sent(payment, "payments")
        sent = [("2027-01-04", "Withdrawal", pounds("8047.33")), ("2027-01-04", "Tax for HMRC", pounds("1952.67"))]
        self.assertEqual(self.sees("FW1009"), sent)
        self.move(2027, 1, 5, 10)
        self.payments.came_back(payment, "payments")
        self.requests.set_new_bank_account(number, "service", "Alastair Penhallow", "ZZ-00-07", "30481234")
        self.requests.call_back(number, "service", "1234")
        self.approvals.approve(number, *LEADER)
        self.move(2027, 1, 8, 10)
        self.payments.sent("P-0002", "payments")
        self.assertEqual(self.sees("FW1009"), sent + [("2027-01-05", "Withdrawal returned", pounds("8047.33")), ("2027-01-08", "Withdrawal", pounds("8047.33"))])

    def test_everything_with_its_charges(self):
        _, payment = self.approved(PR11)
        self.payments.sent(payment, "payments")
        lines = [line for line in self.sees("FW1005") if line[0] >= "2027"]
        self.assertEqual([words for _, words, _ in lines], [MONTHLY, MONTHLY, "Withdrawal"])
        self.assertEqual(lines[-1][2], pounds("18118.38"))

    def test_the_charge_for_a_same_day_payment_and_money_in(self):
        _, payment = self.approved(PR15)
        self.payments.sent(payment, "payments")
        self.assertEqual(self.sees("FW1021")[-2:], [("2027-01-04", "Withdrawal", pounds(4000)), ("2027-01-04", "Charge: same-day payment", pounds(25))])
        self.tool.money_in.enter("AC1021-1", self.now.date(), pounds(800), self.tool.crm.client("FW1021")["client_name"], *HOLLIS)
        self.assertEqual(self.sees("FW1021")[-1], ("2027-01-04", "Payment in", pounds(800)))

    def test_the_old_records_use_the_same_words(self):
        self.assertEqual(self.sees("FW2005"), [("2026-10-05", "Charge: opening an account", pounds(150)), ("2026-10-06", "Charge: opening an account", pounds(150))])
        self.assertEqual(self.sees("FW1014"), [("2026-03-26", "Transfer in", pounds(23500))])
        self.assertEqual(self.sees("FW2006"), [("2026-12-14", "Transfer out", pounds(48000))])
        self.assertIn(pounds(8900), [amount for _, words, amount in self.sees("FW1018") if words == "Withdrawal"])
        self.assertEqual([line for line in self.sees("FW1010") if line[1] == "Withdrawal"], [])  # W014 was never paid

    def test_no_cause_note_or_name_goes_with_a_line(self):
        for client_id in self.tool.crm.clients():
            for line in self.tool.client_view.movements(client_id):
                self.assertEqual(set(line), {"day", "words", "account", "pounds", "request"})
                self.assertGreater(line["pounds"], 0)
                self.assertNotEqual(line["words"], NOT_SHOWN)

    def test_a_charge_that_was_left_out_gives_no_line(self):
        self.tool.stops.set("FW2001", "mlro", payments=True, charges=True)
        before = self.sees("FW2001")
        run, = self.tool.runs.waiting()
        self.tool.runs.release(run["row"], *HOLLIS)
        self.assertEqual(self.sees("FW2001"), before)
        self.assertIn(MONTHLY, [words for _, words, _ in self.sees("FW1001")])

    def test_a_charge_that_was_given_back(self):
        mistake = next(row for row in self.tool.mistakes.all() if row["client_id"] == "FW1001")
        self.tool.mistakes.say_yes(mistake["number"], "service")
        self.tool.mistakes.approve(mistake["number"], *LEADER)
        self.assertEqual(self.sees("FW1001")[-1], ("2027-01-04", GIVEN_BACK + "same-day payment", pounds(25)))

    def test_every_old_kind_of_charge_has_words(self):
        self.assertEqual([row["service"] for row in self.tool.old.charges() if not is_in_the_list(row["service"])], [])


if __name__ == "__main__":
    unittest.main()
