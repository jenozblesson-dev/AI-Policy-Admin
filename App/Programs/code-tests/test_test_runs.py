"""TST-04 and X48: what is saved with each finished run of a practice set, and the list of all runs on the Tests page."""
import unittest
from datetime import datetime
from unittest.mock import patch

from helpers import AppTest, words
from pretend_model import PretendModel

from app import tests_page
from app.practice import SETS, facts
from app.rules import VERSION


def result(passed, **more):
    return {"item": "S-1", "part": "Value", "expected": "1.00", "actual": "1.00", "passed": passed, "reason": ""} | more


class SavedRunTest(AppTest):
    def last(self):
        return self.tool.test_runs.all()[0]

    def test_what_is_saved(self):
        self.now = datetime(2027, 2, 20, 9)  # the clock of a test copy
        self.tool.test_runs.save("sums", [result(True)] * 40)
        run = self.last()
        self.assertEqual(facts(run), {"part": "sums", "set": "practice", "right": 40, "of": 40, "set_size": 40, "target": 40, "passed": True, "model": None, "rules_version": VERSION,
                                      "at": run["at"], "pretend_model": False, "finished": True})
        self.assertLess(abs((datetime.strptime(run["at"], "%Y-%m-%d %H:%M") - datetime.now()).total_seconds()), 120)

    def test_the_targets_of_the_pass_mark(self):
        self.assertEqual({name: one.target for name, one in SETS.items()}, {"sums": 40, "requests": 30, "reading": 27, "explaining": 18})

    def test_one_below_the_target_has_not_passed(self):
        for right, passed in ((27, 1), (26, 0)):
            self.tool.test_runs.save("reading", [result(n < right) for n in range(30)], "gemma")
            self.assertEqual((self.last()["rights"], self.last()["passed"], self.last()["model"]), (right, passed, "gemma"))

    def test_a_line_with_a_0_decides_too(self):
        """A full bank account number on a page is worse than any score."""
        self.tool.test_runs.save("reading", [result(True, broken=n == 3) for n in range(30)], "gemma")
        self.assertEqual((self.last()["rights"], self.last()["broken"], self.last()["passed"]), (30, 1, 0))

    def test_a_part_of_a_set_is_neither_passed_nor_failed(self):
        self.tool.test_runs.save("reading", [result(True)] * 28, "gemma")
        self.assertEqual({name: facts(self.last())[name] for name in ("right", "of", "set_size", "target", "passed")}, {"right": 28, "of": 28, "set_size": 30, "target": 27, "passed": None})
        self.assertIn("28 of 28 asked, 30 in the set", words(self.sign_in("payments").get("/tests")))

    def test_x48_ten_of_the_40_sums(self):
        self.tool.test_runs.save("sums", [result(True)] * 10)
        self.assertEqual({name: facts(self.last())[name] for name in ("of", "set_size", "target", "passed")}, {"of": 10, "set_size": 40, "target": 40, "passed": None})

    def test_a_pretend_model_never_passes(self):
        self.tool.test_runs.save("reading", [result(True)] * 30, "gemma", pretend=True)
        self.assertEqual((self.last()["pretend"], self.last()["passed"]), (1, 0))

    def test_all_runs_stay(self):
        for _ in range(3):
            self.tool.test_runs.save("sums", [result(True)] * 40)
        self.tool.test_runs.save("requests", [result(True)] * 30)
        self.assertEqual([run["part"] for run in self.tool.test_runs.all()], ["requests", "sums", "sums", "sums"])

    def test_a_run_from_before_shows_not_saved(self):
        with self.tool.database.change() as db:
            db.execute("DROP TABLE test_runs")
            db.execute("CREATE TABLE test_runs (row INTEGER PRIMARY KEY, at TEXT, part TEXT, model TEXT, results TEXT)")
            db.execute("INSERT INTO test_runs (at, part, model, results) VALUES ('2026-12-25 23:50', 'sums', 'No AI model was used', '[]')")
        self.start()
        page = words(self.sign_in("payments").get("/tests"))
        self.assertIn("25 December 2026, 23:50", page)
        self.assertGreaterEqual(page.count("Not saved"), 4)


class PageTest(AppTest):
    def start(self):
        self.model = PretendModel()
        self.open(clock=lambda: self.now, model=self.model)
        self.app = None
        from app import accounts, main
        self.staff = accounts.Accounts(self.folder / "accounts.sqlite", clock=lambda: self.seconds)
        self.app = main.create_app(self.tool, self.staff, seconds=lambda: self.seconds)

    def run_reading(self, browser):
        browser.post("/tests/run", data={"set": "reading"})
        tests_page.wait_for_the_run(self.tool)
        return words(browser.get("/tests"))

    def test_the_reading_set_runs_in_the_background(self):
        page = self.run_reading(self.sign_in("payments"))
        for text in ("0 of 30", "Pass mark: 27 of 30", "pretend model", "Not passed", "seconds"):
            self.assertIn(text, page)

    def test_a_run_that_stopped_is_not_saved(self):
        self.model.stopped = True
        page = self.run_reading(self.sign_in("payments"))
        self.assertIn("The AI is not running", page)
        self.assertEqual(self.tool.test_runs.all(), [])

    def test_only_one_run_at_a_time(self):
        browser = self.sign_in("payments")
        with patch.object(tests_page, "is_running", return_value=True):
            self.assertIn("is running", words(browser.post("/tests/run", data={"set": "sums"})))
        self.assertEqual(self.tool.test_runs.all(), [])

    def test_the_list_of_runs(self):
        browser = self.sign_in("payments")
        browser.post("/tests/run", data={"set": "sums"})
        page = words(browser.get("/tests"))
        for text in ("All runs", "40 of 40", "Practice", VERSION, "None"):
            self.assertIn(text, page)


if __name__ == "__main__":
    unittest.main()
