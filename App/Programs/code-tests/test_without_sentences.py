"""Version 1 has no sentences of the AI about figures: X27 with the setting on "off". The steps, the rule, what counts and
the document are fixed words, and no question goes to the model."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from helpers import PROJECT, words
from test_payments import PR05, PR12
from test_reading_pages import ReadingApp

from app import figures, model
from app.explainer import steps_as_text
from app.practice import SETS


class SettingTest(unittest.TestCase):
    def test_the_setting_of_version_1(self):
        self.assertEqual(json.loads((PROJECT / "settings.json").read_text(encoding="utf-8"))["ai_sentences"], "off")
        self.assertFalse(model.ai_sentences())

    def test_only_on_is_on(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "settings.json"
            for content, on in (('{"ai_sentences": "on"}', True), ('{"ai_sentences": "off"}', False), ('{"ai_sentences": true}', False), ("{}", False), ("[]", False), ("no json", False), (None, False)):
                file.unlink(missing_ok=True)
                if content is not None:
                    file.write_text(content, encoding="utf-8")
                with patch("app.model.OUR_SETTINGS", file):
                    self.assertEqual(model.ai_sentences(), on, content)


class PagesTest(ReadingApp):
    def setUp(self):
        super().setUp()
        self.model.stopped = False
        self.service = self.sign_in("service")
        self.number = self.tool.requests.enter("service", **PR05)

    def tearDown(self):
        self.assertEqual(self.model.asked, [])  # nothing on these pages asks the AI
        super().tearDown()

    def draft(self, question, page, name):
        found = next(key for key in list(figures._seen) if name in figures.get(key).name) if not page else None
        found = found or self.key(page, name)
        address = self.service.post("/answers/new", data={"figure": found, "question": question}, follow_redirects=False).headers["location"]
        return address, self.tool.answers.all()[-1]["draft"]

    def key(self, page, name):
        import re
        return next(key for key in re.findall(r"/answers/new\?figure=(\w+)", self.service.get(page).text) if name in figures.get(key).name)

    def test_x27_why(self):
        page = self.service.get("/accounts/AC1017-1")
        for part in ("100,000.00 x 0.40%", "134.58", "What counts for this figure", "Here the rates are 0.40%, 0.30% and 0.15%.", "This is in document 07, Fees and charges."):
            self.assertIn(part, words(page))
        self.assertNotIn("data-explain", page.text)
        self.assertNotIn("explain.js", page.text)
        for part in ("The AI", "no sentences", "missing"):
            self.assertNotIn(part, words(page))

    def test_a_figure_without_a_special_part_has_no_empty_heading(self):
        """The charge for December of this account has one rate, so only its rule counts."""
        page = words(self.service.get("/accounts/AC1002-1"))
        self.assertIn("divide it by 12", page)
        self.assertNotIn("What counts for this figure", page)

    def test_x27_the_address_of_the_sentences(self):
        key = self.key("/accounts/AC1017-1", "December 2026")
        self.assertEqual(self.service.get(f"/explain/{key}").json(), {"sentences": None})
        self.assertEqual(self.tool.explaining.days(), [])

    def test_x27_a_draft(self):
        address, draft = self.draft("Why did I get only 8,047.33?", f"/requests/{self.number}", "after tax")
        for part in ("Dear Alastair Penhallow,", "What you get after tax, 8,047.33 pounds", "Taxed part: 10,000.00 - 2,500.00 = 7,500.00", "For you: 10,000.00 - 1,952.67 = 8,047.33", "25% of the money is free of tax.",
                     "The tax code is 1257L.", "The part that is left is taxed at 20% and 40%", "This is in document 05, Personal pension guide.", "You can ask HMRC to pay the difference back", "To speak to a person, call Customer Services."):
            self.assertIn(part, draft)
        for part in ("the client", "The client", "personal advice", "Where the rule is from"):
            self.assertNotIn(part, draft)
        page = words(self.service.get(address))
        self.assertIn("Read the draft, change it, and send it", page)
        for part in ("The AI wrote", "no sentences"):
            self.assertNotIn(part, page)
        self.service.post(f"{address}/sent", data={"words": draft})
        self.assertIn("Sent by a person", words(self.service.get(address)))
        self.assertEqual(self.tool.jobs.lines(job="ADM-5"), [])  # the AI suggested nothing

    def test_x27_the_client_asks_what_to_do(self):
        self.assertIn("We do not give personal advice", self.draft("Should I take it all now?", f"/requests/{self.number}", "after tax")[1])

    def test_a_draft_about_a_value_has_no_document(self):
        draft = self.draft("How do you know this?", "/accounts/AC1017-1", "Value of")[1]
        self.assertIn("units x 1.4940 pounds", draft)
        self.assertNotIn("document", draft)

    def test_the_page_before_a_draft(self):
        page = words(self.service.get(f"/answers/new?figure={self.key('/accounts/AC1017-1', 'December 2026')}"))
        self.assertIn("Draft an answer", page)
        self.assertNotIn("The AI", page)

    def test_x27_the_approver(self):
        number = self.tool.requests.enter("service", **PR12)
        self.tool.requests.call_back(number, "service", "1234")
        page = self.sign_in("teamleader").get(f"/requests/{number}")
        self.assertIn("What did not pass at first", words(page))
        self.assertIn("7 January 2027", words(page))
        self.assertNotIn("data-now", page.text)

    def test_the_list_of_what_the_ai_did(self):
        self.assertNotIn("Figures explained", words(self.sign_in("teamleader").get("/done")))

    def test_the_report_says_it(self):
        """Section 10: "not in version 1", with both results. Nobody can start the set."""
        browser = self.sign_in("payments")
        page = browser.get("/tests")
        for part in ("Explaining a figure", "Not in version 1", "12 and 6 of 20", "18 were needed", "Marked by an AI, not by a person"):
            self.assertIn(part, words(page))
        self.assertNotIn('value="explaining"', page.text)
        self.assertEqual(browser.post("/tests/run", data={"set": "explaining"}).status_code, 404)
        self.assertEqual(self.tool.test_runs.all(), [])
        self.assertIn("explaining", SETS)

    def test_no_word_for_the_client_speaks_about_the_client(self):
        """Every figure on every account page, as a draft shows it."""
        from app.answers import fixed_words
        for row in self.book.accounts():
            self.service.get(f"/accounts/{row['number']}")
        self.assertGreater(len(figures._seen), 80)
        for figure in [one for one in figures._seen.values() if one.client_id and not one.checks]:
            self.assertNotRegex("\n".join(fixed_words(figure, self.now)), r"(?i)\bthe client", steps_as_text(figure))


if __name__ == "__main__":
    unittest.main()
