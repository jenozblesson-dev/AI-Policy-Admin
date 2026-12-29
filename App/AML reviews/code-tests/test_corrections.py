"""an approver corrects the agent, and the points, the rating and the approver follow."""
import threading
import unittest
from datetime import date, datetime

from browser import AppTest
from helpers import LISTS, PROJECT, RECORDS
from app import nightly, records

WHY = "The papers do not show where the profit came from."


class Correcting(AppTest):
    def change(self, name, client, what, to, reason=WHY, changes=None):
        row = self.store.last_review(client)
        return self.as_(name).get(f"/client/{client}/change", {"review": row["id"], "changes": len(row["state"]["changes"]) if changes is None else changes,
                                                              "what": what, "to": to, "reason": reason})[1]

    def approve(self, name, client):
        row = self.store.last_review(client)
        return self.as_(name).get(f"/client/{client}/decide", {"review": row["id"], "seen": 0, "changes": len(row["state"]["changes"]), "choice": "approve", "reason": WHY})[1]

    def fixed(self, client):
        return {k: v for k, v in self.store.last_review(client)["state"]["fixed"].items() if k in ("total", "rating", "approver")}

    def page(self, client, name="mlro"):
        return self.as_(name).get(f"/client/{client}")[1]

    def row(self, client):
        return next((r for r in self.store.work_list() if r["client"] == client), None)

    def wait(self, client):
        """The agent goes on in the background after a false match."""
        for thread in threading.enumerate():
            if thread.name.startswith("review"):
                thread.join(30)
        self.assertIsNotNone(self.store.last_review(client))

    def test_the_source_of_wealth_changes_the_points_and_the_approver(self):  # DEC-06, C16
        self.reviewed("FW1022", "senioraml")
        self.assertEqual(self.fixed("FW1022"), {"total": 8, "rating": "Standard", "approver": "AML Analyst"})
        self.change("amlanalyst", "FW1022", "wealth", "Unclear")
        self.assertEqual(self.fixed("FW1022"), {"total": 10, "rating": "High", "approver": "MLRO"})
        self.assertEqual(self.row("FW1022")["approver"], "MLRO")
        page = self.page("FW1022", "amlanalyst")
        for text in ("Source of wealth: Unclear", "Judged by a person at the last review on 12 August 2026 as Partly clear. ", f"Changed by Yara Beckford (amlanalyst) to Unclear because: {WHY}",
                     "Only the MLRO can decide on this review.", "The agent suggested Standard, with 8 points."):
            self.assertIn(text, page)
        entry = self.store.record("FW1022")[-1]
        self.assertEqual((entry["step"], entry["who"], entry["input"]), ("Changed by a person: source of wealth", "Yara Beckford (amlanalyst)", {"from": "Partly clear", "to": "Unclear", "reason": WHY}))
        self.assertIn("Only the MLRO", self.change("amlanalyst", "FW1022", "wealth", "Clear"))

    def test_who_started_the_review_cannot_change_it(self):
        self.reviewed("FW1022", "amlanalyst")
        self.assertIn("You started this review", self.change("amlanalyst", "FW1022", "wealth", "Clear"))
        self.assertEqual(self.store.record("FW1022")[-1]["step"], "Decision refused")

    def test_a_change_needs_a_reason_and_a_real_choice(self):
        self.reviewed("FW1004", "senioraml")
        self.assertIn("Write a reason of 10 to 500 characters.", self.change("amlanalyst", "FW1004", "wealth", "Unclear", "Short"))
        for what, to in (("wealth", "Partly clear"), ("wealth", "Perfect"), ("match:0", "false match"), ("finding:0", "not right"), ("points", "3")):
            self.assertIn("This choice is not possible", self.change("amlanalyst", "FW1004", what, to))
        self.assertEqual(self.store.last_review("FW1004")["state"]["changes"], [])

    def test_a_false_sanctions_match_lets_the_review_go_on(self):  # section 5
        self.reviewed("FW1008", "amlanalyst")
        self.assertIn("Only the MLRO", self.change("senioraml", "FW1008", "match:0", "false match"))
        self.assertEqual(self.fixed("FW1008")["rating"], "On hold")
        self.change("mlro", "FW1008", "match:0", "false match", "The passport shows another date of birth.")
        self.wait("FW1008")
        row = self.store.last_review("FW1008")
        self.assertEqual(row["state"]["done"], [1, 2, 3, 4, 5, 6, 7, 8])
        self.assertIn(row["state"]["fixed"]["rating"], ("Standard", "High"))
        self.assertNotEqual(self.row("FW1008")["status"], "On hold")
        steps = [e["number"] for e in self.store.record("FW1008", row["id"]) if e["number"]]
        self.assertEqual(steps, [1, 2, 3, 4, 5, 6, 7, 8, 6, 7, 8])
        page = self.page("FW1008")
        self.assertIn("The agent suggested possible match. Changed by Tobias Wren (mlro) to false match because: The passport shows another date of birth.", page)

    def test_a_confirmed_sanctions_match_stays_on_hold(self):
        self.reviewed("FW1006", "amlanalyst")
        self.change("mlro", "FW1006", "match:0", "confirmed match", "Name, birth date and nationality are the same.")
        self.assertEqual(self.fixed("FW1006")["rating"], "On hold")
        page = self.page("FW1006")
        self.assertIn("confirmed match with S-001", page)
        self.assertIn("The client stays on hold", self.approve("mlro", "FW1006"))
        self.assertEqual(self.store.decisions(self.store.last_review("FW1006")["id"]), [])

    def test_a_pep_match_is_settled_by_an_analyst_and_approved_by_the_mlro(self):
        self.reviewed("FW1010", "senioraml")
        self.assertIn("A person must first settle this", self.approve("mlro", "FW1010"))
        self.change("amlanalyst", "FW1010", "match:0", "confirmed match", "The role and the date of birth are the same.")
        self.assertEqual(self.fixed("FW1010")["approver"], "MLRO")
        self.assertIn("Extra checks apply", self.page("FW1010"))
        self.assertNotIn("must first settle", self.page("FW1010").split("<h2>Decision</h2>")[1])  # the refusal above stays in the steps

    def test_a_false_pep_match_leaves_the_points_to_decide(self):
        self.reviewed("FW1009", "senioraml")
        self.assertEqual(self.fixed("FW1009")["approver"], "MLRO")
        self.change("amlanalyst", "FW1009", "match:0", "false match", "Another person with the same name.")
        after = self.fixed("FW1009")
        self.assertEqual(after["approver"], "MLRO" if after["total"] >= 10 else "AML Analyst")

    def test_a_finding_that_is_not_right_needs_no_line(self):
        self.reviewed("FW1018", "senioraml")
        self.assertIn('name="note0"', self.page("FW1018"))
        before = self.store.last_review("FW1018")["state"]["fixed"]
        self.change("amlanalyst", "FW1018", "finding:0", "not right", "Both papers show the new address, read again.")
        self.assertEqual(self.store.last_review("FW1018")["state"]["fixed"], before)  # the points, the level of checks and the approver
        page = self.page("FW1018")
        self.assertNotIn('name="note0"', page)
        self.assertIn("88 Beacon Hill", page)
        self.assertIn("Changed by Yara Beckford (amlanalyst) to not right because: Both papers show the new address, read again.", page)
        self.assertIn("Suggested next step: Send for approval", page)
        self.assertIn("Status: Approved", self.approve("mlro", "FW1018"))

    def test_a_missing_paper_cannot_be_taken_away(self):
        self.reviewed("FW1019", "senioraml")
        self.assertIn("This choice is not possible", self.change("amlanalyst", "FW1019", "finding:0", "not right"))
        page = self.page("FW1019", "amlanalyst")
        self.assertNotIn("This finding is not right", page)
        self.assertIn('value="approve" disabled', page)

    def test_an_old_page_cannot_decide_after_a_change(self):
        self.reviewed("FW1005", "senioraml")
        self.change("amlanalyst", "FW1005", "wealth", "Partly clear")
        row = self.store.last_review("FW1005")
        page = self.as_("mlro").get("/client/FW1005/decide", {"review": row["id"], "seen": 0, "changes": 0, "choice": "reject", "reason": WHY})[1]
        self.assertIn("This review has changed since you opened it.", page)
        self.assertIn("This review has changed since you opened it.", self.change("mlro", "FW1005", "wealth", "Unclear", changes=0))
        self.assertEqual(self.store.decisions(row["id"]), [])

    def test_a_decided_review_cannot_be_changed(self):
        self.reviewed("FW1003", "senioraml")
        self.approve("mlro", "FW1003")
        self.assertIn("This review has already been decided.", self.change("mlro", "FW1003", "wealth", "Unclear"))

    def test_the_report_keeps_the_agents_sentences(self):
        self.reviewed("FW1018", "senioraml")
        before = [l["text"] for p in self.store.last_review("FW1018")["state"]["report"] for l in p["lines"] if "Beacon" in l["text"]]
        self.change("amlanalyst", "FW1018", "wealth", "Partly clear")
        after = [l["text"] for p in self.store.last_review("FW1018")["state"]["report"] for l in p["lines"] if "Beacon" in l["text"]]
        self.assertEqual(before, after)


class NextNight(AppTest):
    """NIG-04 and C15. A changed copy of the records stands in for new details; the files in data/ stay as they are."""

    def check(self, change=None, entry=None):
        load, lists = records.load, records.load_lists
        records.load = lambda file: [c | (change or {}).get(c["id"], {}) for c in load(file)]
        records.load_lists = lambda file: [e | (entry or {}).get(e["id"], {}) for e in lists(file)]
        try:
            nightly.run(RECORDS, LISTS, PROJECT / "data", self.store, datetime(2027, 1, 4, 9), False)
        finally:
            records.load, records.load_lists = load, lists
        return {row["client"]: row["reasons"] for row in self.store.work_list()}

    def test_a_false_match_comes_back_only_after_a_change(self):
        match = "Possible match: sanctions list"
        self.assertIn(match, self.check()["FW1008"])
        self.reviewed("FW1008", "amlanalyst")
        Correcting.change(self, "mlro", "FW1008", "match:0", "false match")
        Correcting.wait(self, "FW1008")
        for _ in range(2):
            self.assertNotIn(match, self.check().get("FW1008", []))
        client = next(c for c in records.load(RECORDS) if c["id"] == "FW1008")
        people = [p | {"born": p["born"] or date(1971, 5, 6)} for p in client["people"]]
        self.assertIn(match, self.check({"FW1008": {"people": people}})["FW1008"])
        self.assertNotIn(match, self.check().get("FW1008", []))
        entry = next(m["id"] for m in self.store.last_review("FW1008")["state"]["matches"])
        self.assertIn(match, self.check(entry={entry: {"nationality": "Atlantis"}})["FW1008"])
        number = self.reviewed("FW1008", "amlanalyst")  # a new review knows it too
        self.assertNotEqual(self.store.review(number)["state"]["fixed"]["rating"], "On hold")

    def test_a_corrected_source_of_wealth_is_used_again_after_the_decision(self):
        self.reviewed("FW1022", "senioraml")
        Correcting.change(self, "amlanalyst", "FW1022", "wealth", "Unclear")
        row = self.store.last_review("FW1022")
        self.as_("mlro").get("/client/FW1022/decide", {"review": row["id"], "seen": 0, "changes": 1, "choice": "reject", "reason": WHY})
        number = self.reviewed("FW1022", "senioraml")
        state = self.store.review(number)["state"]
        self.assertEqual((state["wealth"]["judgement"], state["fixed"]["total"]), ("Unclear", 10))
        self.assertIn(f"Judged by Yara Beckford (amlanalyst) on 4 January 2027: {WHY}", str(state["report"]))


if __name__ == "__main__":
    unittest.main()
