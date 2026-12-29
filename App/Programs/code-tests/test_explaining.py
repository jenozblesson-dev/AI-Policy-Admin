"""the AI explains a figure from the steps of its sum, and nothing else. The model is a pretend one."""
import json
import unittest
from datetime import date, datetime
from unittest.mock import patch

from helpers import pounds, switched_on
from pretend_model import PretendModel
from test_payments import HOLLIS, PR12, PaymentTest

from app import figures, sums
from app.explainer import advice_in, not_in_the_steps, steps_as_text
from app.figures import Figure
from app.rules import in_document

DECEMBER = "The yearly charge is 0.45% of the value of 99,999.00 pounds, and one month is a twelfth of it. The yearly charge of 449.9955 is divided by 12 and rounded down to a penny, which gives the charge of 37.49 pounds."
TAX = "25% of the 10,000.00 pounds is free of tax, and with the code 1257L the first 1,047.50 pounds of the rest too, so only the part that is left is taxed at 20% and 40%. We take the tax of 1,952.67 pounds from the 10,000.00 pounds, so the client gets 8,047.33 pounds."


def boxes(words, document="07"):
    """The form as the AI fills it in: the last sentence says how the figure is made, and those before it say why."""
    why, _, how = words.rpartition(". ")
    return json.dumps({"why": why and why + ".", "how": how, "document": document})


class NumbersTest(unittest.TestCase):
    """X27: which numbers, dates and names do not stand in the steps."""
    def setUp(self):
        charge = sums.monthly_charge(pounds("99999"), "Personal Pension", date(2026, 12, 31))
        self.charge = Figure("Charge for December 2026", charge, "FW1003")
        self.tax = Figure("Tax", sums.pension_tax(pounds(10000), None, date(2027, 1, 4)), "FW1009")
        self.due = Figure("Due", sums.due_date(date(2027, 1, 4), "Investment Account"), "FW2004")

    def wrong(self, words, figure=None, people=("Margaret", "Tilbrook")):
        return not_in_the_steps(words, figure or self.charge, people)

    def test_right_ones(self):
        for words, figure in ((DECEMBER, self.charge), (TAX, self.tax), ("One month is a twelfth of the year.", self.charge), ("A quarter is free of tax.", self.tax),
                              ("The charge for December 2026 is £37.49.", self.charge),
                              ("You asked on 4 January 2027, and five working days later is 11 January 2027 (document 15).", self.due), ("Asked for on 4 January. HMRC can pay it back.", self.due),
                              ("The Charge is rounded down in your favour. We take it for one month.", self.charge)):
            self.assertEqual(self.wrong(words, figure), [], words)

    def test_the_rule_has_every_part_that_made_the_figure(self):
        """The AI may use only the steps, so each reason stands there in words."""
        day = date(2027, 1, 29)
        def rule(sum):
            return sum.whole_rule
        whole = rule(sums.monthly_charge(pounds(50000), "Personal Pension", day))
        for one in ("only these days", "no money in the account", "Each part of the money"):
            self.assertNotIn(one, whole)
        self.assertIn("open on only 3 of the 31 days", rule(sums.monthly_charge(pounds(50000), "Personal Pension", day, first=day)))
        self.assertIn("no money in the account", rule(sums.monthly_charge(pounds(0), "Personal Pension", day)))
        self.assertIn("Each part of the money has its own yearly rate", rule(sums.monthly_charge(pounds(150000), "Personal Pension", day)))
        self.assertRegex(rule(sums.pension_tax(pounds(1000), "1257L", day)), "first 1,047.50 pounds of the rest.*All of the rest is below that")
        middle, high = rule(sums.pension_tax(pounds(2000), "1257L", day)), rule(sums.pension_tax(pounds(50000), "1257L", day))
        self.assertNotIn("All of the rest is below", middle)
        self.assertNotIn("higher rates", middle)
        self.assertIn("The part that is left is taxed at 20%.", middle)
        self.assertIn("The part that is left is taxed at 20%, 40% and 45%: higher parts have higher rates.", high)
        self.assertIn("The tax code is BR. This code has one rate, 20%, for all of the rest.", rule(sums.pension_tax(pounds(2000), "BR", day)))
        self.assertIn("no part of the rest is free of tax", rule(sums.pension_tax(pounds(2000), "0T", day)))
        self.assertIn("5 working days", rule(sums.due_date(day, "Investment Account")))
        self.assertIn("The day of asking does not count. We start to count on the next working day.", rule(sums.due_date(day, "Investment Account")))
        self.assertIn("Here the rates are 0.45% and 0.35%.", rule(sums.monthly_charge(pounds(150000), "Personal Pension", day)))
        self.assertRegex(rule(sums.due_date(day, "Investment Account", called_back=day)), "new bank account.*3 working days more.*8 working days")

    def test_what_counts_stands_apart(self):
        """"""
        steps = steps_as_text(Figure("Tax", sums.pension_tax(pounds(20000), "1257L", date(2027, 1, 4))))
        apart = steps.split("What counts for this figure:\n")[1].split("\nWhere the rule is from")[0]
        for part in ("25% of the money is free of tax.", "The tax code is 1257L.", "With this code, the first 1,047.50 pounds of the rest are not taxed either.", "20%, 40% and 45%"):
            self.assertIn(part, apart)
            self.assertEqual(steps.count(part), 1)
        self.assertNotIn("What counts", steps_as_text(Figure("Value", sums.value(pounds(10), pounds(2), date(2027, 1, 4)))))

    def test_what_is_taken_off_has_no_minus(self):
        """The AI wrote "take off -7.50"."""
        steps = steps_as_text(Figure("Everything", sums.everything(pounds(500), [("December 2026", pounds("7.50"))], pounds("0.97"), date(2027, 1, 4))))
        self.assertIn("Charge for December 2026: 7.50 is taken off", steps)
        self.assertNotIn("-", steps)

    def test_wrong_ones(self):
        for words, figure, found in (("The charge is 37.50 pounds.", self.charge, "37.50"), ("It is 450.00 pounds a year.", self.charge, "450.00"), ("It is 0.5% a year.", self.charge, "0.5"), ("The value was 100,000.01 pounds.", self.charge, "100,000.01"),
                                     ("It is for November 2026.", self.charge, "November 2026"), ("It is due on 12 January 2027.", self.due, "12 January 2027"), ("Due on 11 February.", self.due, "11 February"),
                                     ("Half of it is tax.", self.tax, "half"), ("It takes seven working days.", self.due, "seven"), ("It was asked for on Tuesday.", self.due, "Tuesday"),
                                     ("Hollis approved it.", self.due, None), ("Margaret has a pension.", self.charge, "Margaret"), ("We checked it with Barclays.", self.charge, "Barclays"),
                                     ("It is 2025 money.", self.charge, "2025"), ("The tax is 1952.76 pounds.", self.tax, "1952.76")):
            self.assertEqual(self.wrong(words, figure), [found] if found else [], words)

    def test_advice(self):
        for words in ("You should take the money now.", "I recommend waiting.", "It would be better to leave it.", "We advise you to wait", "Growth is the best option"):
            self.assertTrue(advice_in(words), words)
        for words in (DECEMBER, TAX, "You can ask HMRC to pay it back."):
            self.assertFalse(advice_in(words), words)


class WithAModel(PaymentTest):
    def setUp(self):
        self.model = PretendModel()
        switched_on(self)
        super().setUp()

    def start(self, **parts):
        super().start(model=self.model, **parts)
        self.explaining = self.tool.explaining

    def charge(self):
        return figures.remember(Figure("Charge for December 2026", self.tool.charges.for_month("AC1003-1", 2026, 12).sum, "FW1003"))

    def says(self, *answers, document="07"):
        self.model.asked.clear()
        self.model.instead = [boxes(answer, document) for answer in answers]

    def fills_in(self, *forms):
        self.model.asked.clear()
        self.model.instead = [json.dumps(form) for form in forms]

    def counts(self):
        return [(row["shown"], row["not_shown"]) for row in self.explaining.days()]


class ExplainingTest(WithAModel):
    def test_exp02_the_sentences(self):
        self.says(DECEMBER)
        self.assertEqual(self.explaining.words(self.charge()), DECEMBER)
        question = self.model.asked[0]["messages"][0]["content"]
        for part in ("99,999.00 x 0.45%", "37.49", "07 Fees and charges", "Charge for December 2026", "divide it by 12"):
            self.assertIn(part, question)

    def test_only_the_steps_go_to_the_model(self):
        """Section 12: the steps, the rule and the question, and nothing else."""
        self.says(DECEMBER)
        self.explaining.words(self.charge())
        sent = json.dumps(self.model.asked)
        for word in ("Tilbrook", "FW1003", "AC1003", "stopped", "hold"):
            self.assertNotIn(word, sent)

    def test_x27_a_number_that_is_not_in_the_sum(self):
        wrong = DECEMBER.replace("37.49", "38.49")
        self.says(wrong, wrong, wrong)
        self.assertIsNone(self.explaining.words(self.charge()))
        self.assertEqual((len(self.model.asked), self.counts()), (3, [(0, 1)]))
        self.assertIn('"38.49"', self.model.asked[1]["messages"][-1]["content"])

    def test_the_model_can_put_it_right(self):
        self.says(DECEMBER.replace("37.49", "38.49"), DECEMBER)
        self.assertEqual((self.explaining.words(self.charge()), self.counts()), (DECEMBER, [(1, 0)]))

    WHY, HOW = "The charge is a yearly one, and we take a twelfth of it each month.", "The yearly charge of 449.9955 is divided by 12, which gives the charge of 37.49 pounds."

    def tried(self, count=[0], **form):
        """What the page shows for one form, which the AI gives three times. Each try is about a figure of its own."""
        count[0] += 1
        self.fills_in(*[{"why": self.WHY, "how": self.HOW, "document": "07"} | form] * 3)
        return self.explaining.words(figures.remember(Figure(f"Charge for December 2026{' ' * count[0]}", self.tool.charges.for_month("AC1003-1", 2026, 12).sum, None)))

    def test_the_three_boxes(self):
        """the page shows Why and How. The number of the document is only for us."""
        self.assertEqual(self.tried(), f"{self.WHY} {self.HOW}")
        self.assertEqual(self.model.asked[0]["format"]["required"], ["why", "how", "document"])
        for part in ("Answer the question", "whole part of the rule", "from what we start", "only the numbers that are needed"):
            self.assertIn(part, self.model.asked[0]["messages"][0]["content"])

    def test_the_length(self):
        self.assertIsNotNone(self.tried(why=self.WHY + " It is rounded down."))
        for wrong in ({"why": self.WHY + " It is fair. It is small."}, {"how": self.HOW + " It is small."}, {"why": ""}, {"how": " "}, {"why": self.WHY + " You should wait."}):
            self.assertIsNone(self.tried(**wrong), wrong)

    def test_a_sentence_without_its_end_gets_one(self):
        self.assertEqual(self.tried(why=self.WHY.rstrip(".")), f"{self.WHY} {self.HOW}")

    def test_x27_a_list_a_line_break_or_a_copied_line(self):
        steps = steps_as_text(Figure("Charge for December 2026", self.tool.charges.for_month("AC1003-1", 2026, 12).sum, None)).splitlines()
        for more in ("\n37.49 pounds", "\n\n- One month", " - One month is a twelfth.", " • One month", " 1. One month is a twelfth.", " 449.9955 37.49", *(f" {line}" for line in steps)):
            for box, words in (("why", self.WHY), ("how", self.HOW)):
                self.assertIsNone(self.tried(**{box: words.rstrip(".") + more}), (box, more))
        for fine in ("The value of 99,999.00 pounds is below 100,000, so there is one rate: 0.45%.", "The charge was taken in December 2026 - one month is a twelfth of the yearly charge."):
            self.assertIsNotNone(self.tried(why=fine), fine)

    def test_x27_the_number_of_the_document(self):
        for right in ("07", "7", "07 Fees and charges", "document 07", " 07. "):
            self.assertIsNotNone(self.tried(document=right), right)
        for wrong in ("05", "", "none", "07 or 05", "Fees and charges", "107"):
            self.assertIsNone(self.tried(document=wrong), wrong)
            for one in self.model.asked:  # nobody tells the AI the right one
                self.assertNotRegex(" ".join(message["content"] for message in one["messages"][1:] if message["role"] == "user"), r"\d")

    def test_a_part_that_counts_is_missing(self):
        """The code names the kind and never the number."""
        day = date(2027, 1, 4)
        for figure, right, missing in (
                (sums.pension_tax(pounds(20000), "1257L", day), "25% is free of tax, and with the tax code 1257L the first 1,047.50 pounds of the rest too. The part that is left is taxed at 20%, 40% and 45%.",
                 {"25%": "the part that is free of tax", "1257L": "the tax code", "1,047.50 pounds": "the part that is not taxed", "40%": "the rates of the tax"}),
                (sums.pension_tax(pounds(2000), "BR", day), "25% is free of tax. The tax code BR has one rate for the rest, 20%.", {"BR": "the tax code", "20%": "the rates of the tax"}),
                (sums.monthly_charge(pounds(150000), "Personal Pension", day, first=date(2027, 1, 20)), "Each part has its own yearly rate, 0.45% and 0.35%. The account was open on 12 of the 31 days.",
                 {"0.35%": "the yearly rates", "12": "the days on which the account was open"}),
                (sums.due_date(day, "Investment Account", called_back=day), "This takes 5 working days, and 3 more for a new bank account: 8 together.", {"8": "the number of working days"})):
            document = figure.source[:2]
            for number, kind in {"": ""}.items() | missing.items():
                key = figures.remember(Figure(f"A figure {number}{right}", figure))
                self.fills_in(*[{"why": right.replace(number, "it", 1) if number else right, "how": "We start with the first step and end with the last one.", "document": document}] * 3)
                self.assertEqual(self.explaining.words(key) is None, bool(number), (number, right))
                if number:
                    asked = self.model.asked[1]["messages"][-1]["content"]
                    self.assertIn(kind, asked)
                    self.assertNotRegex(asked, r"\d")

    def test_a_quarter_is_the_same_as_its_number(self):
        for words in ("A quarter", "Twenty-five percent", "25%"):
            self.fills_in({"why": f"{words} is free of tax. The tax code BR has one rate for the rest, 20%.", "how": "We take off the tax.", "document": "05"})
            self.assertIsNotNone(self.explaining.words(figures.remember(Figure(words, sums.pension_tax(pounds(2000), "BR", date(2027, 1, 4))))), words)

    def test_amounts_stand_in_digits(self):
        self.assertIsNone(self.tried(why="We take a twelfth of the yearly charge on ninety-nine thousand pounds."))
        self.assertIn("in digits", self.model.asked[1]["messages"][-1]["content"])
        self.assertIsNone(self.tried(how="We take two charges off, which gives 37.49 pounds."))

    def test_the_instruction_of_1_21(self):
        self.tried()
        self.assertNotIn("What counts", self.model.asked[0]["messages"][0]["content"])  # this charge has only its rule
        self.fills_in(*[{}] * 3)
        self.explaining.words(figures.remember(Figure("Tax", sums.pension_tax(pounds(2000), "BR", date(2027, 1, 4)))))
        for part in ('Say all that stands under "What counts for this figure"', "answer both", "yes or no", "its name beside it", "multiplied or divided", "in digits", "Do not count"):
            self.assertIn(part, self.model.asked[0]["messages"][0]["content"])

    def test_a_saved_sum_keeps_what_counts(self):
        """The charge of a movement is explained from what was saved with it."""
        run = self.tool.runs.waiting()[0]
        self.assertTrue(run)
        self.tool.runs.release(run["row"], *HOLLIS)
        movement = self.tool.book.lines(account="AC1017-1")[-1]["movement"]
        (_, found), = self.tool.book.why(movement)
        self.assertEqual([part.kind for part in found.counts], ["the yearly rates"])
        self.assertIn("Here the rates are 0.40%, 0.30% and 0.15%.", found.whole_rule)

    def test_another_document_in_the_sentences(self):
        self.assertIsNone(self.tried(why="The charge is a yearly one, as document 12 says."))

    def test_a_figure_without_a_document_has_two_boxes(self):
        self.fills_in({"why": "The value is the units times the price of the day.", "how": "The 53,333.3333 units times the price of 1.2024 pounds are the value of 64,128.00 pounds."})
        self.assertIsNotNone(self.explaining.words(figures.remember(Figure("Value of the Personal Pension", self.tool.value("AC1001-1", date(2027, 1, 4)), None))))
        self.assertEqual(self.model.asked[0]["format"]["required"], ["why", "how"])
        self.assertNotIn('"document"', self.model.asked[0]["messages"][0]["content"])

    def test_the_fixed_sentence(self):
        for source, words in (("07 Fees and charges, version 6, Yearly charge", "This is in document 07, Fees and charges."),
                              ("05 Personal pension guide, version 7, Taking money out. HMRC rates for 2026 to 2027", "This is in document 05, Personal pension guide."), ("Program rules, Accounts, units and prices", ""), ("The money book", "")):
            self.assertEqual(in_document(source, date(2027, 1, 4)), words)

    def test_the_same_figure_is_asked_only_once(self):
        self.says(DECEMBER)
        for _ in range(3):
            self.assertEqual(self.explaining.words(self.charge()), DECEMBER)
        self.assertEqual((len(self.model.asked), self.counts()), (1, [(1, 0)]))

    def test_a_text_counts_on_the_day_it_was_written(self):
        """Also when somebody opens it again on another day."""
        self.says(DECEMBER)
        key = self.charge()
        self.explaining.words(key)
        self.now = datetime(2027, 1, 5, 10)
        self.explaining.words(key)
        self.assertEqual([(row["day"], row["shown"], row["not_shown"]) for row in self.explaining.days()], [("2027-01-04", 1, 0)])

    def test_the_model_is_stopped(self):
        """The table stays, and the next time the model is asked again."""
        self.model.stopped = True
        self.assertIsNone(self.explaining.words(self.charge()))
        self.assertEqual(self.counts(), [])
        self.model.stopped = False
        self.says(DECEMBER)
        self.assertEqual(self.explaining.words(self.charge()), DECEMBER)

    def test_run08_the_seconds_are_kept(self):
        self.says(DECEMBER)
        self.explaining.words(self.charge())
        self.assertGreaterEqual(self.tool.database.rows("SELECT seconds FROM explanations")[0]["seconds"], 0)

    def test_nobody_can_guess_a_figure(self):
        key = self.charge()
        self.assertGreaterEqual(len(key), 32)
        self.assertIsNone(self.explaining.words("not-a-key"))
        self.assertEqual(key, self.charge())

    def test_nothing_of_it_is_in_the_numbered_list(self):
        """ADM-4 is only counted for each day."""
        before = len(self.tool.jobs.lines())
        self.says(DECEMBER)
        self.explaining.words(self.charge())
        self.assertEqual(len(self.tool.jobs.lines()), before)


class FirstChecksTest(WithAModel):
    """EXP-06: what did not pass at first, and what was done about it."""
    WORDS = "The bank account that ends in 1516 was new, so Customer Services called the client back. It can be used from 7 January 2027."

    def test_exp06_pr12(self):
        number = self.enter(PR12)
        self.requests.call_back(number, "service", "1234")
        figure = self.requests.what_was_settled(number)
        step, = figure.sum.steps
        self.assertIn("is new", step.how)
        self.assertIn("7 January 2027", step.result)

    def test_exp06_the_sentence(self):
        number = self.enter(PR12)
        self.requests.call_back(number, "service", "1234")
        self.model.asked.clear()
        self.model.instead = [json.dumps({"sentences": self.WORDS.replace("1516", "1234")})]
        self.assertEqual(self.explaining.words(figures.remember(self.requests.what_was_settled(number))), self.WORDS.replace("1516", "1234"))
        self.assertIn("one or two sentences", self.model.asked[0]["messages"][0]["content"])

    def test_no_name_leaves_this_computer(self):
        """A check can name a person. With a model elsewhere the approver sees only the table, and nothing is counted."""
        number = self.enter(PR12)
        self.requests.call_back(number, "service", "1234")
        self.says(self.WORDS)
        with patch("app.explaining.is_on_this_computer", return_value=False):
            self.assertIsNone(self.explaining.words(figures.remember(self.requests.what_was_settled(number))))
            self.assertEqual((self.model.asked, self.counts()), ([], []))
            self.says(DECEMBER)
            self.assertEqual(self.explaining.words(self.charge()), DECEMBER)

    def test_nothing_when_all_passed(self):
        self.assertIsNone(self.requests.what_was_settled(self.enter(PR12, new_bank_account=None)))

    def test_what_is_still_open_is_not_settled(self):
        self.assertIsNone(self.requests.what_was_settled(self.enter(PR12)))

    def test_a_stop_that_is_over_is_not_named(self):
        """The approver would learn that the client was stopped."""
        self.tool.stops.set("FW1013", "mlro", payments=True, charges=False)
        number = self.enter(PR12, new_bank_account=None, identity_passed=False)
        self.requests.confirm_identity(number, "service")
        self.tool.stops.set("FW1013", "mlro", payments=False, charges=False)
        self.assertEqual([step.what for step in self.requests.what_was_settled(number).sum.steps], ["A person confirmed who the client is"])
        self.assertEqual([row["no"] for row in self.tool.database.rows("SELECT * FROM first_checks")], ["2"])


if __name__ == "__main__":
    unittest.main()
