"""The 20 practice questions about a figure: the AI answers, code checks the numbers, and a person marks."""
import json
import re
import unittest

from helpers import switched_on, words
import run_reading
from pretend_model import PretendModel
from test_reading_pages import ReadingApp

from app import practice, tests_page
from app.practice import SETS, facts


class Explains(PretendModel):
    """Answers with the figure and the document that stand in the steps. wrong: the questions in which it uses a number of its own."""
    def __init__(self, wrong=()):
        super().__init__()
        self.wrong, self.count = wrong, 0

    def answer(self, body):
        if self.stopped or len(body["messages"]) == 1:
            self.count += 1
        steps = body["messages"][0]["content"]
        counts = steps.split("What counts for this figure:")[1].split("Where the rule is from")[0] if "What counts for this figure:\n" in steps else ""
        needed = " and ".join(dict.fromkeys(re.findall(r"\d[\d,.]*%|\d+[LT]\b|BR|\d[\d,.]*\d|\d", counts)))
        self.says = {"why": f"This follows from the rule, with {needed}." if needed else "This follows from the rule.", "how": f"This is {'12345.67 pounds' if self.count in self.wrong else 'made from the steps'}.", "document": steps.split("Where the rule is from: ")[-1][:2]}
        return super().answer(body)


class SetTest(unittest.TestCase):
    def test_the_20_answers(self):
        marks = practice.run_explaining(Explains(wrong=(3,)))
        self.assertEqual([mark["item"] for mark in marks], [f"PF-{n:02}" for n in range(1, 21)])
        self.assertEqual([mark["item"] for mark in marks if mark["passed"] is False], ["PF-03"])
        self.assertEqual({mark["passed"] for mark in marks if mark["item"] != "PF-03"}, {None})
        # What the tool did not show stays apart, with the reason, so nobody takes it for an answer
        self.assertEqual({mark["item"]: mark["not_shown"] for mark in marks if mark.get("not_shown")},
                         {"PF-03": {"answer": "Why: This follows from the rule, with 0.40% and 0.30% and 0.15%. How: This is 12345.67 pounds. Document: 07", "against": 'These are not in the steps: "12345.67". Use only numbers, dates and names that stand there.'}})
        self.assertNotIn("12345.67", json.dumps([mark | {"not_shown": None} for mark in marks]))
        self.assertFalse(any(mark["broken"] for mark in marks))
        self.assertTrue(all(mark["seconds"] >= 0 for mark in marks if mark["passed"] is None))

    def test_the_answers_of_the_practice_sums_are_in_the_steps(self):
        """So each question is about the figure that it names."""
        sums = {row["ID"]: row for row in practice._rows("Sums", "practice-sums.xlsx")}
        for row, figure in practice.practice_figures():
            for number in practice.numbers_in(practice.shown(practice.right_answer(sums[row["Sum"]]["Right answer"]))):
                self.assertIn(number, practice.numbers_in(practice.steps_as_text(figure)), row["ID"])
            if row["Document"]:
                self.assertTrue(figure.sum.source.startswith(row["Document"]), (row["ID"], figure.sum.source))

    def test_a_question_goes_to_the_ai_as_it_is(self):
        model = Explains()
        practice.run_explaining(model)
        self.assertIn("Why did you take 37.49 pounds from my pension for December?", model.asked[0]["messages"][0]["content"])

    def test_a_number_that_slipped_through_breaks_the_run(self):
        self.assertTrue(practice.has_other_numbers("It is 5.00 pounds.", "4.00"))
        self.assertFalse(practice.has_other_numbers("It is 4 pounds, in 2027.", "4.00 on 4 January 2027"))

    def test_the_ai_is_not_running(self):
        model = Explains()
        model.stopped = True
        with self.assertRaises(practice.RunStopped):
            practice.run_explaining(model)


class FileTest(unittest.TestCase):
    """The file that goes to the one who marks."""
    def test_what_is_in_it(self):
        words = run_reading.to_mark(practice.run_explaining(Explains(wrong=(3,))), "gemma4:e4b", "2026-12-26 05:00")
        for text in ("Not marked yet", "PF-01", "Why did you take 37.49 pounds from my pension for December?", "99,999.00 x 0.45%", "This follows from the rule. This is made from the steps. This is in document 07, Fees and charges.", "The last sentence, with the document, is a fixed one", "one month is a twelfth of it",
                     "19 answers to mark, 1 not shown", "gemma4:e4b", "Not shown: Why: This follows from the rule, with 0.40% and 0.30% and 0.15%. How: This is 12345.67 pounds. Document: 07", 'Against it: These are not in the steps: "12345.67"'):
            self.assertIn(text, words)
        self.assertEqual(words.count("Mark: "), 20)
        self.assertEqual(words.count("Mark: Wrong, because the tool showed no sentences"), 1)


class TalkTest(unittest.TestCase):
    def test_every_answer_of_the_model_is_written_down(self):
        """Also one that the tool did not show. Without it, nobody can find out why. It is a file of the run, and never on a page."""
        model, talk = Explains(wrong=(3,)), []
        model.send = run_reading.written_down(model.answer, talk)
        practice.run_explaining(model)
        self.assertEqual(len(talk), 22)  # question 3 was asked three times
        self.assertIn("12345.67", talk[3]["answer"])
        self.assertIn("These are not in the steps", talk[3]["asked"])
        self.assertNotIn("images", json.dumps(talk))


class MarkingTest(ReadingApp):
    def setUp(self):
        switched_on(self)
        super().setUp()

    def start(self):
        super().start()
        self.model = self.tool.explaining.explainer.model = self.tool.reading.reader.model = Explains(wrong=(3,))

    def run_it(self):
        browser = self.sign_in("payments")
        browser.post("/tests/run", data={"set": "explaining"})
        tests_page.wait_for_the_run(self.tool)
        return browser, self.tool.test_runs.last("explaining")

    def marks(self, run, wrong=()):
        return {"run": run["row"]} | {row["item"]: "Wrong" if row["item"] in wrong else "Right" for row in run["results"] if row["passed"] is None}

    def test_the_target(self):
        self.assertEqual((SETS["explaining"].target, SETS["explaining"].total), (18, 20))

    def test_not_marked_yet(self):
        browser, run = self.run_it()
        self.assertEqual({name: facts(run)[name] for name in ("right", "of", "passed", "finished", "pretend_model")}, {"right": None, "of": 20, "passed": None, "finished": True, "pretend_model": True})
        page = words(browser.get("/tests"))
        for text in ("Not marked yet", "Pass mark: 18 of 20", "Why did you take 37.49 pounds", "Save the marks", "Time for one answer"):
            self.assertIn(text, page)

    def test_a_person_marks(self):
        browser, run = self.run_it()
        self.tool.database.make("UPDATE test_runs SET pretend = 0")
        browser.post("/tests/marks", data=self.marks(run))
        run = self.tool.test_runs.last("explaining")
        self.assertEqual((run["rights"], run["passed"]), (19, 1))
        self.assertEqual(run["marked_by"], "payments")
        page = words(browser.get("/tests"))
        self.assertIn("19 of 20 right", page)
        self.assertNotIn("Save the marks", page)

    def test_too_many_wrong_ones(self):
        browser, run = self.run_it()
        self.tool.database.make("UPDATE test_runs SET pretend = 0")
        browser.post("/tests/marks", data=self.marks(run, wrong=("PF-01", "PF-02")))
        run = self.tool.test_runs.last("explaining")
        self.assertEqual((run["rights"], run["passed"]), (17, 0))

    def test_every_answer_needs_a_mark(self):
        browser, run = self.run_it()
        marks = self.marks(run)
        marks.pop("PF-07")
        self.assertIn("Mark every answer", words(browser.post("/tests/marks", data=marks)))
        self.assertIsNone(self.tool.test_runs.last("explaining")["rights"])

    def test_marks_are_given_once_and_only_on_the_tests_page(self):
        browser, run = self.run_it()
        self.assertEqual(self.sign_in("teamleader").post("/tests/marks", data=self.marks(run)).status_code, 404)
        browser.post("/tests/marks", data=self.marks(run))
        self.assertIn("already done", words(browser.post("/tests/marks", data=self.marks(run, wrong=("PF-01",)))))
        self.assertEqual(self.tool.test_runs.last("explaining")["rights"], 19)

    def test_a_pretend_model_never_passes(self):
        browser, run = self.run_it()
        browser.post("/tests/marks", data=self.marks(run))
        self.assertEqual(self.tool.test_runs.last("explaining")["passed"], 0)


if __name__ == "__main__":
    unittest.main()
