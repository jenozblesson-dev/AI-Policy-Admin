"""the agent prepares the facts about the source of wealth, and a person judges it."""
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from browser import AppTest
from helpers import LISTS, PROJECT, RECORDS, client, paper
from right_details import stand_in
from app import nightly, reading, records, review, testruns, wealth
from app.store import Store

DATA = PROJECT / "data"
FIRST, CANNOT = "Cannot rate yet. A person must judge the source of wealth first.", "You judged the source of wealth, so another person must decide."
NOBODY_LEFT = "You cannot judge this review, because nobody would be left to decide it. The person who started it, or the AML Analyst, can judge."
WHY = "The statement covers only half of the money."
LOAD = records.load
NOT_YET = "Source of wealth not judged yet"
SALE = """SAMPLE
SAMPLE. Made-up document.
Copy of will: summary page
D1 | Client T1, Ada Finch
Date of the will 6 February 2019
Money left to Ada
Finch
142,000 pounds
Paid on 9 October 2024
Land 12 acres of farmland"""


class Kept(unittest.TestCase):
    """Which judgement a review can use."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / "aml.db")
        self.papers = {"will.pdf": b"a will", "other.pdf": b"another paper"}

    def judged(self, **more):
        return wealth.judged(client(**{"judged": "Clear"} | more), self.papers.__getitem__, self.store)

    def test_the_judgement_of_the_last_review_has_its_date_and_no_name(self):
        self.assertEqual(self.judged(), {"judgement": "Clear", "reason": None, "by": "a person at the last review", "on": "2026-06-01", "amount": 50000, "kept": True})

    def test_an_empty_column_means_none(self):
        for held in (None, "", "Perfect"):
            self.assertIsNone(self.judged(judged=held)["judgement"])

    def test_other_words_need_a_new_judgement(self):
        self.judged()
        self.assertIsNone(self.judged(wealth="Sold a house.")["judgement"])
        self.assertEqual(self.judged()["judgement"], "Clear")  # the first words again

    def test_another_evidence_paper_needs_a_new_judgement(self):
        one, two = paper(wealth.EVIDENCE, file="will.pdf"), paper(wealth.EVIDENCE, file="other.pdf")
        self.judged(papers=[one])
        self.assertIsNone(self.judged(papers=[one, two])["judgement"])
        self.assertIsNone(self.judged(papers=[])["judgement"])
        self.assertEqual(self.judged(papers=[one, paper("Passport")])["judgement"], "Clear")  # another kind of paper changes nothing
        self.papers["will.pdf"] = b"the same name, but another will"
        self.assertIsNone(self.judged(papers=[one])["judgement"])

    def test_a_much_higher_amount_needs_a_new_judgement(self):  # section 5, point 2
        self.judged(amount=64000)
        for amount, judgement in ((1000, "Clear"), (70400, "Clear"), (70401, None), (64000, "Clear")):
            self.assertEqual(self.judged(amount=amount)["judgement"], judgement)

    def test_the_amount_of_the_judgement_stays_with_it(self):
        """Two steps of 10% are together too much."""
        self.judged(amount=64000)
        state = {"wealth": self.judged(amount=70400), "wealth_code": self.store.kept_judgement(client()["id"])["code"]}
        self.store.keep_judgement(client()["id"], wealth.to_keep(state))
        self.assertIsNone(self.judged(amount=77000)["judgement"])

    def test_nobody_is_asked_when_the_words_or_the_amount_are_missing(self):  # RSK-01
        for more in ({"wealth": "Not given yet."}, {"wealth": None}, {"amount": None}):
            found = self.judged(**more)
            self.assertEqual((found["judgement"], found["by"]), ("Not enough information", None))
            self.assertFalse(wealth.waits({"wealth": found}))

    def test_the_judgement_is_not_part_of_the_fingerprint_of_the_record(self):  # decisions from before 1.12 keep their meaning
        self.assertEqual(records.fingerprint(client()), records.fingerprint(client(judged="Clear")))
        self.assertNotEqual(records.fingerprint(client()), records.fingerprint(client(wealth="Sold a house.")))


class ReadFacts(unittest.TestCase):
    """The AI model copies every amount and every full date."""

    def answer(self, amounts=("142,000 pounds",), dates=("6 February 2019", "9 October 2024")):
        lines = {"142,000 pounds": ("Money left to Ada Finch 142,000 pounds", "Money left to Ada Finch"), "6 February 2019": ("Date of the will 6 February 2019", "Date of the will:"),
                 "9 October 2024": ("Paid on 9 October 2024", "Paid on"), "12 acres": ("Land 12 acres of farmland", "Land")}
        rows = lambda values: [{"line": lines[v][0], "label": lines[v][1], "value": v} for v in values]
        return {"title": {"line": "Copy of will: summary page", "value": "Copy of will: summary page"}, "amounts": rows(amounts), "dates": rows(dates), "orders": []}

    def read(self, *answers):
        import json
        left, self.asked = list(answers), []

        def ask(messages, schema, most_tokens):
            self.asked.append(messages[-1]["content"])
            return json.dumps(left.pop(0) if len(left) > 1 else left[0])
        return reading.read_text(SALE, wealth.EVIDENCE, ask)

    def test_every_amount_and_date_with_its_line(self):  # RSK-06
        found = self.read(self.answer())
        self.assertIsNone(found["error"], found["problems"])
        self.assertEqual(found["details"]["amounts"], [{"line": "Money left to Ada\nFinch\n142,000 pounds", "label": "Money left to Ada Finch", "value": "142,000 pounds"}])
        self.assertEqual([(d["label"], d["value"]) for d in found["details"]["dates"]], [("Date of the will", "6 February 2019"), ("Paid on", "9 October 2024")])
        self.assertEqual(len(self.asked), 1)

    def test_an_amount_or_date_that_is_left_out_is_asked_again(self):
        self.assertIsNone(self.read(self.answer(amounts=()), self.answer())["error"])
        self.assertIn("142,000", self.asked[1])
        self.assertIsNone(self.read(self.answer(dates=("9 October 2024",)), self.answer())["error"])
        self.assertIn("6 February 2019", self.asked[1])

    def test_a_number_that_is_not_money_is_refused(self):
        self.assertIsNotNone(self.read(self.answer(amounts=("142,000 pounds", "12 acres")))["error"])

    def test_the_same_amount_is_shown_once(self):
        found = self.read(self.answer(amounts=("142,000 pounds", "142,000 pounds")))
        self.assertEqual(len(found["details"]["amounts"]), 1)


class Facts(AppTest):
    def part_5(self, client):
        return self.as_("mlro").get(f"/client/{client}")[1].split("<h3>5. ")[1].split("<h3>6. ")[0]

    def test_the_facts_with_an_evidence_paper(self):  # RSK-06
        self.reviewed("FW1004", "senioraml")
        shown = self.part_5("FW1004")
        for text in ("Sale of a family caravan. Sale papers show 38,000 pounds.", "100,000 pounds", "Owen Prytherch", "Sale agreement: touring caravan", "Sale price: 38,000 pounds",
                     "“Sale price 38,000 pounds”", "Sale date: 24 January 2026", "Clear: The client names the source", "Partly clear: The client names the source", "Unclear: The client does not name",
                     "Source of wealth: Partly clear. Judged by a person at the last review on 19 February 2026."):
            self.assertIn(text, shown)
        self.assertNotIn("No evidence paper is held.", shown)

    def test_the_facts_without_an_evidence_paper(self):  # RSK-06
        self.reviewed("FW1027", "senioraml")
        self.assertIn("No evidence paper is held.", self.part_5("FW1027"))

    def test_a_paper_that_the_agent_could_not_read_is_not_left_out(self):
        def fails(messages, schema, most_tokens):
            return "?" if "amounts" in schema["properties"] else stand_in(messages, schema, most_tokens)
        self.reviewed("FW1013", "senioraml", fails)
        shown = self.part_5("FW1013")
        self.assertIn("Evidence paper D2031 could not be read by the agent. Please read it.", shown)
        self.assertNotIn("No evidence paper is held.", shown)

    def test_the_model_is_never_asked_for_a_judgement(self):
        asked = []

        def listens(messages, schema, most_tokens):
            asked.append((str(messages), set(schema["properties"])))
            return stand_in(messages, schema, most_tokens)
        self.reviewed("FW1029", "senioraml", listens)
        self.assertTrue(asked)
        self.assertFalse([fields for _, fields in asked if "judgement" in fields])
        self.assertFalse([words for words, _ in asked if "Partly clear" in words])


class Judging(AppTest):
    def last(self, client):
        return self.store.last_review(client)

    def decide(self, name, client, choice="approve", **notes):
        row = self.last(client)
        return self.as_(name).get(f"/client/{client}/decide", {"review": row["id"], "seen": len(self.store.decisions(row["id"])), "changes": len(row["state"]["changes"]),
                                                               "choice": choice, "reason": "Everything was checked against the papers."} | notes)[1]

    def on_list(self, client):
        return next(r for r in self.store.work_list() if r["client"] == client)

    def test_a_review_waits_for_a_person(self):  # RSK-01, RSK-04
        self.reviewed("FW1025", "senioraml")
        fixed = self.last("FW1025")["state"]["fixed"]
        self.assertEqual((fixed["points"], fixed["total"], fixed["rating"], fixed["approver"]), (None, None, "Cannot rate yet", None))
        self.assertEqual((self.on_list("FW1025")["status"], self.on_list("FW1025")["approver"]), ("Waiting for the source of wealth", None))
        page = self.as_("amlanalyst").get("/client/FW1025")[1]
        for text in ("Status: Waiting for the source of wealth", "Source of wealth: not judged yet", FIRST, "Judge the source of wealth", 'value="approve" disabled', 'value="reject" disabled'):
            self.assertIn(text, page)
        for text in ("Total: ", "Extra checks apply", "Extra checks do not apply", "The agent has not judged it", "Not approved automatically"):
            self.assertNotIn(text, page)
        for choice in ("approve", "reject", "ask"):
            self.assertIn(FIRST, self.decide("mlro", "FW1025", choice))
        self.assertEqual(self.store.decisions(self.last("FW1025")["id"]), [])

    def test_c26_the_starter_and_the_judge_cannot_decide(self):  # RSK-01, RSK-07, RSK-08
        self.reviewed("FW1029", "senioraml")
        self.assertIn("Write a reason of 10 to 500 characters.", self.judge("FW1029", "amlanalyst", "Partly clear", ""))
        self.assertIsNone(self.last("FW1029")["state"]["wealth"]["judgement"])
        self.judge("FW1029", "amlanalyst", "Partly clear", WHY)
        fixed = self.last("FW1029")["state"]["fixed"]
        self.assertEqual((fixed["total"], fixed["rating"], fixed["approver"]), (9, "Standard", "AML Analyst"))
        self.assertEqual(self.on_list("FW1029")["status"], "Waiting for decision")
        entry = next(e for e in reversed(self.store.record("FW1029")) if e["step"] == "Source of wealth judged by a person")
        self.assertEqual((entry["who"], entry["input"]["to"], entry["input"]["reason"]), ("Yara Beckford (amlanalyst)", "Partly clear", WHY))
        page = self.as_("mlro").get("/client/FW1029")[1]
        self.assertIn(f"Source of wealth: Partly clear. Judged by Yara Beckford (amlanalyst) on 4 January 2027: {WHY}", page)
        self.assertNotIn("The agent suggested", page)
        self.assertRegex(page, r"Not approved automatically\. These conditions were not met: [^.]*4 and 5\.")
        self.assertIn(CANNOT, self.decide("amlanalyst", "FW1029"))
        self.assertEqual((self.store.record("FW1029")[-1]["step"], self.store.record("FW1029")[-1]["result"]), ("Decision refused", CANNOT))
        self.assertIn("You started this review, so another person must decide.", self.decide("senioraml", "FW1029"))
        self.assertEqual(self.store.decisions(self.last("FW1029")["id"]), [])
        self.assertIn("Status: Approved", self.decide("mlro", "FW1029"))

    def test_the_starter_can_judge(self):  # section 5
        self.reviewed("FW1021", "amlanalyst")
        self.judge("FW1021", "amlanalyst", "Clear", "Three years of accounts cover the amount.")
        self.assertEqual(self.last("FW1021")["state"]["fixed"]["total"], 4)
        self.assertIn("You started this review", self.decide("amlanalyst", "FW1021", note0="Asked the client.", note1="Asked the client."))

    def test_somebody_is_always_left_to_decide_on_a_high_client(self):  # RSK-08
        for starter, refused in (("senioraml", "mlro"), ("mlro", "senioraml")):
            self.forget()
            self.reviewed("FW1025", starter)
            self.assertIn(NOBODY_LEFT, self.as_(refused).get("/client/FW1025")[1])
            self.assertIn(NOBODY_LEFT, self.judge("FW1025", refused, "Partly clear", WHY))
            self.assertIsNone(self.last("FW1025")["state"]["wealth"]["judgement"])
            self.assertEqual(self.store.record("FW1025")[-1]["step"], "Decision refused")
            self.judge("FW1025", starter, "Partly clear", WHY)
            self.assertEqual(self.last("FW1025")["state"]["fixed"]["approver"], "MLRO")
            self.assertIn("Only the MLRO", self.decide("amlanalyst", "FW1025", "reject"))
            self.assertIn("Status: Rejected", self.decide(refused, "FW1025", "reject"))

    def test_the_senior_analyst_decides_when_the_mlro_judged(self):  # section 5
        self.reviewed("FW1012", "amlanalyst")
        self.judge("FW1012", "mlro", "Clear", "The salary fits the job of the client.")
        self.assertEqual(self.last("FW1012")["state"]["fixed"]["rating"], "High")
        self.assertIn(CANNOT, self.decide("mlro", "FW1012", "reject"))
        self.assertIn("Status: Rejected", self.decide("senioraml", "FW1012", "reject"))

    def test_the_status_when_something_is_missing(self):  # section 5
        self.reviewed("FW1023", "senioraml")
        self.judge("FW1023", "amlanalyst", "Unclear", "The parent company has no name here.")
        fixed = self.last("FW1023")["state"]["fixed"]
        self.assertEqual((fixed["total"], fixed["rating"], fixed["approver"]), (11, "High", "MLRO"))  # RSK-07
        self.assertEqual(self.on_list("FW1023")["status"], "Waiting for papers")

    def test_a_correction_after_a_judgement_shows_both(self):  # RSK-08, DEC-06
        self.reviewed("FW1029", "senioraml")
        self.judge("FW1029", "amlanalyst", "Partly clear", WHY)
        self.judge("FW1029", "mlro", "Unclear", "The rest of the money has no source.")
        page = self.as_("mlro").get("/client/FW1029")[1]
        self.assertIn(f"Judged by Yara Beckford (amlanalyst) on 4 January 2027 as Partly clear: {WHY} Changed by Tobias Wren (mlro) to Unclear because: The rest of the money has no source.", page)
        self.assertIn("Status: Rejected", self.decide("mlro", "FW1029", "reject"))

    def test_only_a_person_who_can_decide_can_correct(self):  # section 5
        self.reviewed("FW1027", "amlanalyst")
        self.assertIn("Only the MLRO", self.judge("FW1027", "senioraml", "Clear", "I think that it is clear."))
        self.assertEqual(self.last("FW1027")["state"]["wealth"]["judgement"], "Unclear")

    def test_a_judgement_is_kept_when_the_review_is_decided(self):  # section 5
        self.reviewed("FW1005", "senioraml")
        self.judge("FW1005", "amlanalyst", "Clear", "The salary fits the job.")
        self.reviewed("FW1005", "senioraml")  # nobody decided, so a person must judge again
        self.assertIsNone(self.last("FW1005")["state"]["wealth"]["judgement"])
        self.judge("FW1005", "amlanalyst", "Clear", "The salary fits the job.")
        self.decide("mlro", "FW1005")
        self.reviewed("FW1005", "senioraml")
        found = self.last("FW1005")["state"]["wealth"]
        self.assertEqual((found["judgement"], found["by"], found["on"], found["kept"]), ("Clear", "Yara Beckford (amlanalyst)", "2027-01-04", True))

    def test_a_judgement_in_this_review_never_leads_to_an_automatic_approval(self):  # condition 5, C22
        self.store.keep_judgement("FW1001", {"code": "other words", "judgement": "Clear", "reason": None, "by": "A person", "on": "2026-02-06", "amount": 64000})
        self.reviewed("FW1001", "senioraml")
        self.judge("FW1001", "amlanalyst", "Clear", "The salary fits the job.")
        self.assertEqual(self.store.decisions(self.last("FW1001")["id"]), [])
        self.assertEqual([c["number"] for c in self.last("FW1001")["state"]["conditions"] if not c["met"]], [5])
        self.decide("mlro", "FW1001")
        self.reviewed("FW1001", "senioraml")  # the next review can use it
        self.assertEqual(self.store.decisions(self.last("FW1001")["id"])[-1]["status"], "Approved automatically")

    def test_an_undecided_correction_cannot_be_passed_by(self):
        """A kept "Clear" that an approver changed does not come back in a new review."""
        self.reviewed("FW1002", "senioraml")
        self.judge("FW1002", "amlanalyst", "Unclear", "The savings do not fit the job.")
        self.reviewed("FW1002", "senioraml")
        self.assertIsNone(self.last("FW1002")["state"]["wealth"]["judgement"])

    def test_nobody_judges_when_the_words_are_missing(self):  # RSK-01
        self.reviewed("FW1016", "senioraml")
        page = self.as_("amlanalyst").get("/client/FW1016")[1]
        self.assertIn("Source of wealth: Not enough information", page)
        self.assertNotIn("Judge the source of wealth", page)
        self.assertIn("This choice is not possible", self.judge("FW1016", "amlanalyst", "Clear", WHY))
        self.assertEqual(self.on_list("FW1016")["status"], "Waiting for decision")

    def test_new_business_cannot_judge(self):
        self.reviewed("FW1029", "senioraml")
        self.assertEqual(self.as_("newbusiness").get("/client/FW1029/change", {"what": "wealth", "to": "Clear"})[0], 403)


class OtherWords(AppTest):
    def test_c27_changed_words_need_a_person(self):
        self.changed({"wealth": "Salary, and a gift from a friend."}, [NOT_YET])
        self.reviewed("FW1001", "amlanalyst")
        self.assertEqual(self.store.decisions(self.store.last_review("FW1001")["id"]), [])
        self.assertEqual(next(r["status"] for r in self.store.work_list() if r["client"] == "FW1001"), "Waiting for the source of wealth")

    def test_c27_a_much_higher_amount_needs_a_person(self):
        self.changed({"amount": 70400}, [])
        self.changed({"amount": 70401}, [NOT_YET])
        self.reviewed("FW1001", "amlanalyst")
        self.assertEqual(self.store.decisions(self.store.last_review("FW1001")["id"]), [])
        self.assertEqual(self.store.last_review("FW1001")["state"]["fixed"]["rating"], "Cannot rate yet")

    def changed(self, change, reasons_now):
        """A nightly check with the records as they are, and one after this change of FW1001."""
        run = lambda: nightly.run(RECORDS, LISTS, DATA, self.store, datetime(2027, 1, 4, 9), False)
        reasons = lambda: next((r["reasons"] for r in self.store.work_list() if r["client"] == "FW1001"), [])
        self.addCleanup(setattr, records, "load", LOAD)
        records.load = LOAD
        run()
        self.assertEqual(reasons(), [])
        records.load = lambda file: [c | (change if c["id"] == "FW1001" else {}) for c in LOAD(file)]
        run()
        self.assertEqual(reasons(), reasons_now)


class FactsMark(unittest.TestCase):
    """The mark "Source of wealth facts"."""
    ROW = {"Document ID": "D1", "Amounts on the paper": "Profit after tax, 2022: 41,000 pounds; Salary: 9,500 pounds", "Dates on the paper": "Paid on: 9 October 2024"}

    def facts(self, amounts=("41,000 pounds", "9,500 pounds"), dates=("9 October 2024",), **more):
        rows = lambda values: [{"line": v, "label": "", "value": v} for v in values]
        return {"words": "Salary as a baker.", "amount": 1, "jobs": [], "papers": [{"paper": "D1", "file": "x.pdf", "title": None, "amounts": rows(amounts), "dates": rows(dates), "problem": None} | more]}

    def right(self, facts, rows=(ROW,), **more):
        return testruns.facts_mark(client(papers=[paper(wealth.EVIDENCE)] if rows else [], **more), facts, list(rows))[2]

    def test_right_facts(self):
        self.assertTrue(self.right(self.facts()))
        self.assertTrue(self.right(self.facts(amounts=("9,500 pounds", "41,000 pounds"))))

    def test_wrong_facts(self):
        for facts in (self.facts(amounts=("41,000 pounds",)), self.facts(amounts=("41,000 pounds", "9,500 pounds", "3 pounds")), self.facts(dates=()), self.facts(paper="D2"),
                      self.facts() | {"papers": []}, self.facts(problem="not read"), self.facts() | {"words": "Salary."}, None):
            self.assertFalse(self.right(facts))

    def test_a_client_without_an_evidence_paper(self):
        self.assertTrue(self.right(self.facts() | {"papers": []}, rows=()))
        self.assertFalse(self.right(self.facts(), rows=()))


if __name__ == "__main__":
    unittest.main()
