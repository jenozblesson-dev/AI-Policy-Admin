"""the sentences above the table, the sentence for the approver, and an answer to a client that only a person sends."""
import json
import re
import unittest
from datetime import datetime

from helpers import switched_on, words
from test_explaining import DECEMBER, TAX, boxes
from test_payments import PR02, PR05, PR12
from test_reading_pages import ReadingApp

from app import figures
from app.explainer import steps_as_text
from app.pages import STATIC


def keys(page):
    return re.findall(r'data-explain="(\w+)"', page.text)


class ExplainApp(ReadingApp):
    def setUp(self):
        switched_on(self)
        super().setUp()

    def says(self, *answers, document="05"):
        self.model.instead = [boxes(answer, document) for answer in answers]

    def key(self, page, name):
        return next(key for key in keys(page) if name in figures.get(key).name)


class ExplainPagesTest(ExplainApp):
    def test_the_sentences_come_after_the_table(self):
        """The page has the table at once and asks nothing. The small script gets the sentences when "Why?" is opened."""
        browser = self.sign_in("handler1")
        page = browser.get("/accounts/AC1003-1")
        self.assertEqual(self.model.asked, [])
        self.assertIn('<script src="/static/explain.js" defer></script>', page.text)
        self.assertIn("dataset.explain", (STATIC / "explain.js").read_text(encoding="utf-8"))
        self.says(DECEMBER, document="07")
        self.assertEqual(browser.get(f"/explain/{self.key(page, 'December 2026')}").json(), {"sentences": DECEMBER})

    def test_x27_the_fixed_sentence_names_the_document(self):
        """It stands on the page before the AI is asked, so it is there whatever the AI does. The AI's words come above it."""
        browser = self.sign_in("handler1")
        page = browser.get("/accounts/AC1003-1")
        self.assertIn('<summary>Why?</summary><p>This is in document 07, Fees and charges.</p>', page.text)
        self.says(*[DECEMBER] * 3, document="05")
        self.assertEqual(browser.get(f"/explain/{self.key(page, 'December 2026')}").json(), {"sentences": None})
        self.assertNotIn("This is in document", words(browser.get("/accounts/AC1001-1")).split("Client")[0])  # the value has no document

    def test_x27_on_the_page(self):
        browser = self.sign_in("handler1")
        page = browser.get("/accounts/AC1003-1")
        self.says(*[DECEMBER.replace("37.49", "38.49")] * 3, document="07")
        answer = browser.get(f"/explain/{self.key(page, 'December 2026')}")
        self.assertEqual(answer.json(), {"sentences": None})
        self.assertNotIn("38.49", answer.text)
        self.assertIn("37.49", words(page))

    def test_only_for_people_who_may_see_accounts(self):
        key = self.key(self.sign_in("handler1").get("/accounts/AC1003-1"), "December 2026")
        self.assertNotEqual(self.browser().get(f"/explain/{key}", follow_redirects=False).status_code, 200)
        self.assertEqual(self.sign_in("handler1").get("/explain/something").json(), {"sentences": None})

    def test_no_name_or_number_of_a_client_goes_to_the_ai(self):
        """Every figure on every account page and on the page of each request."""
        browser, seen = self.sign_in("service"), 0
        self.tool.requests.enter("service", **PR05)
        people = {row["full_name"] for row in self.tool.crm.database.rows("SELECT full_name FROM people")}
        for address in [f"/accounts/{row['number']}" for row in self.book.accounts()] + [f"/requests/{row['number']}" for row in self.tool.requests.open()]:
            for key in keys(browser.get(address)):
                steps, seen = steps_as_text(figures.get(key)), seen + 1
                self.assertEqual([name for name in people if name in steps] + re.findall(r"FW\d{4}|AC\d{4}", steps), [], address)
        self.assertGreater(seen, 80)

    def test_exp06_for_the_approver(self):
        number = self.tool.requests.enter("service", **PR12)
        self.assertNotIn("What did not pass at first", words(self.sign_in("teamleader").get(f"/requests/{number}")))
        self.tool.requests.call_back(number, "service", "1234")
        page = self.sign_in("teamleader").get(f"/requests/{number}")
        self.assertIn("What did not pass at first", words(page))
        self.assertIn("7 January 2027", words(page))
        sentence = "The new bank account that ends in 1234 had to be confirmed. It can be used from 7 January 2027."
        self.model.instead = [json.dumps({"sentences": sentence})]
        self.assertEqual(self.sign_in("teamleader").get(f"/explain/{re.search(r'data-now data-explain="(\w+)"', page.text)[1]}").json(), {"sentences": sentence})
        self.assertNotIn("What did not pass at first", words(self.sign_in("service").get(f"/requests/{number}")))

    def test_the_counts_of_adm4(self):
        browser = self.sign_in("handler1")
        key = self.key(browser.get("/accounts/AC1003-1"), "December 2026")
        self.says(DECEMBER, document="07")
        browser.get(f"/explain/{key}")
        page = words(self.sign_in("teamleader").get("/done"))
        self.assertIn("Figures explained", page)
        self.assertIn("4 January 2027 1 0", page)


class AnswersTest(ExplainApp):
    """EXP-04, EXP-05 and ADM-5."""
    def setUp(self):
        super().setUp()
        self.service = self.sign_in("service")
        self.number = self.tool.requests.enter("service", **PR05)

    def ask(self, question, *says, name="after tax", page=None):
        self.key_used = self.key(self.service.get(page or f"/requests/{self.number}"), name)
        self.says(*says)
        return self.service.post("/answers/new", data={"figure": self.key_used, "question": question}, follow_redirects=False)

    def draft(self, *args, **more):
        answer = self.ask(*args, **more)
        self.assertEqual(answer.status_code, 303, words(answer))
        return answer.headers["location"]

    def lines(self):
        return [line["lines"] for line in self.tool.jobs.lines(job="ADM-5")]

    def test_exp04_why_only_8047(self):
        page = self.service.get(f"/requests/{self.number}")
        self.assertIn("Answer a client about this figure", words(page))
        address = self.draft("Why did I get only 8,047.33?", TAX)
        page = words(self.service.get(address))
        for part in ("Dear Alastair Penhallow,", "8,047.33", "1,952.67 pounds", "so the client gets 8,047.33 pounds. This is in document 05, Personal pension guide.", "You can ask HMRC to pay the difference back", "To speak to a person, call Customer Services."):
            self.assertIn(part, page)
        self.assertNotIn("This message was sent automatically", page)
        self.assertEqual(self.lines(), [])
        self.assertIn("An answer to Alastair Penhallow waits for you", words(self.service.get("/")))

    def test_only_the_steps_and_the_question_go_to_the_ai(self):
        self.draft("Why did I get only 8,047.33?", TAX)
        sent = json.dumps(self.model.asked[-1]["messages"])
        self.assertIn("Why did I get only 8,047.33?", sent)
        for word in ("Penhallow", "FW1009", "AC1009"):
            self.assertNotIn(word, sent)

    def test_exp05_no_advice(self):
        for question in ("Should I take it all now?", "is it a good idea to take out the rest", "What would you do?", "Which is best for me?"):
            self.assertIn("We do not give personal advice", words(self.service.get(self.draft(question, TAX))), question)
        self.assertNotIn("personal advice", words(self.service.get(self.draft("Why is it 1,952.67?", TAX))))

    def test_advice_of_the_ai_is_not_shown(self):
        page = words(self.service.get(self.draft("Should I take it all now?", *[TAX + " You should wait."] * 3)))
        self.assertNotIn("You should wait", page)
        self.assertIn("The AI wrote no sentences", page)
        self.assertIn("We do not give personal advice", page)

    def test_sent_as_it_was(self):
        address = self.draft("Why did I get only 8,047.33?", TAX)
        draft = self.tool.answers.one(1)["draft"]
        self.seconds += 40
        self.service.post(f"{address}/sent", data={"words": draft.replace("\n", "\r\n")})
        page = words(self.service.get(address))
        self.assertIn("Sent by a person", page)
        line, = self.lines()
        self.assertEqual((line["What the person decided"], line["What it suggested"]), ("Taken", "An answer about: What the client gets after tax"))
        self.assertNotIn("Why did I get only", json.dumps(line))
        self.assertNotIn("waits for you", words(self.service.get("/")))

    def test_sent_with_other_words(self):
        address = self.draft("Why did I get only 8,047.33?", TAX)
        self.service.post(f"{address}/sent", data={"words": "Dear Alastair, please call me."})
        self.assertIn("Dear Alastair, please call me.", words(self.service.get(address)))
        self.assertEqual([line["What the person decided"] for line in self.lines()], ["Changed: sent with other words"])

    def test_not_sent(self):
        address = self.draft("Why did I get only 8,047.33?", TAX)
        self.service.post(f"{address}/not-sent")
        self.assertIn("Not sent", words(self.service.get(address)))
        self.assertEqual([line["What the person decided"] for line in self.lines()], ["Not used"])
        self.service.post(f"{address}/sent", data={"words": "again"})
        self.assertEqual(len(self.lines()), 1)

    def test_without_the_ai_a_person_writes(self):
        """Nothing was suggested, so there is no line about a suggestion."""
        self.model.stopped = True
        address = self.draft("Why did I get only 8,047.33?")
        page = words(self.service.get(address))
        self.assertIn("The AI wrote no sentences", page)
        self.assertIn("1,952.67 pounds", page)
        self.service.post(f"{address}/sent", data={"words": "Dear Alastair, the tax was 1,952.67 pounds."})
        self.assertEqual(self.lines(), [])

    def test_a_question_about_a_late_or_stopped_payment(self):
        """The same page for every client, also for one who is stopped."""
        pages = []
        for stopped in (False, True):
            self.tool.stops.set("FW2001", "mlro", payments=stopped, charges=False)
            for question in ("Why is my payment on hold?", "Has somebody blocked my money?", "where is my money, it is late"):
                answer = self.ask(question, name="", page="/accounts/AC2001-1")
                self.assertNotEqual(answer.status_code, 303)
                pages.append(words(answer))
        self.assertEqual(self.model.asked, [])
        self.assertIn("Open the request before you talk to the client about it", pages[0])
        self.assertEqual(len(set(pages)), 1)

    def test_no_suspicion_is_saved(self):
        self.assertNotEqual(self.ask("Why? I think this is money laundering", TAX).status_code, 303)
        address = self.draft("Why did I get only 8,047.33?", TAX)
        self.service.post(f"{address}/sent", data={"words": "We suspect money laundering"})
        self.assertIn("Send this answer", words(self.service.get(address)))
        self.assertEqual(self.tool.answers.one(1)["sent_words"], None)

    def test_empty_words(self):
        self.assertNotEqual(self.ask("  ", TAX).status_code, 303)
        address = self.draft("Why did I get only 8,047.33?", TAX)
        self.service.post(f"{address}/sent", data={"words": " "})
        self.assertIn("Send this answer", words(self.service.get(address)))

    def test_send_checks_2_and_3_are_shown(self):
        self.tool.crm.database.make("UPDATE clients SET phone_changed_on = '2027-01-02' WHERE client_id = 'FW1009'")
        self.assertIn("2 January 2027", words(self.service.get(self.draft("Why did I get only 8,047.33?", TAX))))

    def test_who_may_do_it(self):
        address = self.draft("Why did I get only 8,047.33?", TAX)
        for name in ("payments", "mlro", "handler1"):
            browser = self.sign_in(name)
            self.assertEqual(browser.get(address).status_code, 404, name)
            self.assertEqual(browser.post("/answers/new", data={"figure": self.key_used, "question": "Why?"}).status_code, 404)
            self.assertEqual(browser.post(f"{address}/sent", data={"words": "x"}).status_code, 404)
        self.assertNotIn("Answer a client", words(self.sign_in("handler1").get("/accounts/AC1003-1")))

    def test_a_key_that_nobody_saw(self):
        self.assertEqual(self.service.get("/answers/new?figure=abc").status_code, 404)
        self.assertEqual(self.service.post("/answers/new", data={"figure": "abc", "question": "Why?"}).status_code, 404)

    def test_nothing_goes_out_alone(self):
        self.draft("Why did I get only 8,047.33?", TAX)
        for day in (5, 6, 7):
            self.now = datetime(2027, 1, day, 10)
            self.tool.run()
        self.assertEqual(self.tool.answers.one(1)["state"], "Not sent yet")

    def test_the_other_request_has_no_tax_sentence(self):
        number = self.tool.requests.enter("service", **PR02)
        self.model.asked.clear()
        due = "The day of asking does not count. We aim for 5 working days."
        page = self.service.get(f"/requests/{number}")
        name = next(figures.get(key).name for key in keys(page))
        self.key_used = self.key(page, name)
        self.says(due, document="15")
        address = self.service.post("/answers/new", data={"figure": self.key_used, "question": "When?"}, follow_redirects=False).headers["location"]
        self.assertNotIn("HMRC", self.tool.answers.one(1)["draft"], address)


if __name__ == "__main__":
    unittest.main()
