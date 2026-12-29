"""Cases from New clients: the case and its files, the review that starts by itself, the 4 answers, the pass numbers, and what core admin asks."""
import copy
import json
import threading
import unittest
from datetime import datetime
from html import escape
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from helpers import client as made_up, paper
from right_details import stand_in
from test_section import KEY, SectionTest
from app import approval, compare, decisions, main, newclients, nightly, pdf, reading, rules
from app.store import REPLACED

CASES = "/aml-link/new-clients/cases"
READ = {"full_name": "Tamsin Orchardleigh", "date_of_birth": "1986-05-17", "nationality": "United Kingdom", "issue_date": "2021-05-14", "expiry_date": "2031-05-14"}
PNG = b"\x89PNG\r\n\x1a\n" + b"a picture"


def a_case(number="FW3001", passed=1, **client):
    who = f"{number}-1"
    return {"application_id": f"AP-{number}", "client_id": number, "pass_number": passed,
            "client": {"client_id": number, "client_name": "Tamsin Orchardleigh", "client_type": "Individual", "product": "Stocks and Shares ISA", "amount": 5000, "country": "United Kingdom",
                       "how_met": "Remote", "regulated": None, "source_of_wealth": "Savings from my salary."} | client,
            "people": [{"person_id": who, "role": "Client", "full_name": "Tamsin Orchardleigh", "date_of_birth": "1986-05-17", "nationality": "United Kingdom", "country": "United Kingdom",
                        "address": "12 Millbrook Close, Marlow Sands, MZ1 4RT", "share_owned": None, "job": "Optician"}],
            "papers": [{"paper_id": f"{number}-P02", "person_id": who, "type": "Passport", "issue_date": "2021-05-14", "expiry_date": "2031-05-14", "file": "02 Passport.pdf", "read": READ, "confirmed_by": None},
                       {"paper_id": f"{number}-P03", "person_id": who, "type": "Proof of address", "issue_date": "2026-12-01", "expiry_date": None, "file": "03 Proof of address.png",
                        "read": {"full_name": "Tamsin Orchardleigh", "address": "12 Millbrook Close, Marlow Sands, MZ1 4RT", "issue_date": "2026-12-01"}, "confirmed_by": "Priya Nair"}]}


def a_pdf(*lines):
    return pdf.make("Paper", [("text", line) for line in lines], "Made up")


PASSPORT = a_pdf("Passport", "Full name Tamsin Orchardleigh", "Date of birth 17 May 1986", "Nationality United Kingdom", "Issue date 14 May 2021", "Expiry date 14 May 2031")


class NewClientsTest(SectionTest):
    def send(self, path, body=None, kind="application/json", key=KEY):
        """The status, and the answer as it is written."""
        data = json.dumps(body).encode() if isinstance(body, dict) else body
        try:
            answer = urlopen(Request(self.behind + path, data, {"X-Section-Key": key, "Content-Type": kind}), timeout=30)
        except HTTPError as error:
            answer = error
        with answer:
            text = answer.read().decode("utf-8")
            return answer.status, json.loads(text) if text.startswith("{") else text

    def wait(self):
        for thread in threading.enumerate():
            if thread.name == "review":
                thread.join(60)

    def answer(self, number="FW3001"):
        return self.send(f"{CASES}/{number}/answer")[1]

    def pass_on(self, case, files=True):
        self.assertEqual(self.send(CASES, case), (200, {"taken": True}))
        for name, kind, content in ((("P02", "application/pdf", PASSPORT), ("P03", "image/png", PNG)) if files else ()):
            self.assertEqual(self.send(f"{CASES}/{case['client_id']}/papers/{case['client_id']}-{name}", content, kind)[0], 200)
        self.wait()

    def decide(self, number, choice, by="mlro", **more):
        row = self.store.last_review(number)
        self.ask(f"/aml/client/{number}/decide", by, data={"review": row["id"], "seen": len(self.store.decisions(row["id"])), "changes": len(row["state"]["changes"]), "choice": choice,
                                                         "reason": "Everything was read twice."} | {f"note{i}": "Settled." for i in range(9)} | more)

    def approve(self, number):
        row = self.store.last_review(number)
        self.ask(f"/aml/client/{number}/change", "senioraml", data={"review": row["id"], "changes": 0, "what": "wealth", "to": "Clear", "reason": "The words fit the job."})
        self.decide(number, "approve")

    def tearDown(self):
        self.wait()


class TheCase(NewClientsTest):
    def test_the_files_are_wanted_and_then_the_review_starts_by_itself(self):
        self.pass_on(a_case(), files=False)
        self.assertEqual(self.answer(), {"files_wanted": ["FW3001-P02", "FW3001-P03"]})
        self.assertIsNone(self.store.last_review("FW3001", finished=False))
        self.assertIn(newclients.WAITS, self.ask("/aml/client/FW3001")[1])
        self.ask("/aml/client/FW3001/review", data={})  # nobody can start it too early
        self.assertIsNone(self.store.last_review("FW3001", finished=False))
        self.send(f"{CASES}/FW3001/papers/FW3001-P03", PNG, "image/png")
        self.assertEqual(self.answer(), {"files_wanted": ["FW3001-P02"]})
        self.send(f"{CASES}/FW3001/papers/FW3001-P02", PASSPORT, "application/pdf")
        self.wait()
        row = self.store.last_review("FW3001")
        self.assertEqual((row["started_by"], row["state"]["client"]), ("New clients", "FW3001"))
        self.assertEqual(self.answer(), {"answer": "Being checked", "pass_number": 1})
        self.assertIn("FW3001", [r["client"] for r in self.store.work_list()])

    def test_a_scan_shows_what_was_read_and_who_confirmed_it(self):
        self.pass_on(a_case("FW3002"))
        page = self.ask("/aml/client/FW3002")[1]
        self.assertIn("this is a scan. New clients read: name Tamsin Orchardleigh, address 12 Millbrook Close, Marlow Sands, MZ1 4RT, issue date 1 December 2026. Confirmed by Priya Nair.", page)
        self.assertIn("the case from New clients", page)
        self.assertNotIn("client-records.xlsx", page)
        self.assertEqual(self.store.last_review("FW3002")["state"]["differences"], [])

    def test_the_same_and_a_lower_number_change_nothing(self):
        self.pass_on(a_case("FW3003", 2))
        before, entries = self.store.last_review("FW3003")["id"], len(self.store.record("FW3003"))
        for number in (2, 1):
            self.pass_on(a_case("FW3003", number, amount=9999))
        self.assertEqual((self.store.last_review("FW3003")["id"], len(self.store.record("FW3003")), self.store.case("FW3003")["body"]["client"]["amount"]), (before, entries, 5000))
        self.assertEqual(self.answer("FW3003")["pass_number"], 2)

    def test_a_known_client_gets_the_new_details(self):
        self.pass_on(a_case("FW1016"))
        clients = [c for c in newclients.everybody(self.source.records, self.store) if c["id"] == "FW1016"]
        self.assertEqual([(c["name"], len(c["papers"])) for c in clients], [("Tamsin Orchardleigh", 2)])

    def test_a_case_in_another_form_is_refused_and_not_kept(self):
        def changed(do):
            case = a_case("FW3090")
            do(case)
            return case
        for do in (lambda c: c.pop("people"), lambda c: c.update(pass_number=0), lambda c: c.update(pass_number="1"), lambda c: c["client"].update(ni_number="x"), lambda c: c["client"].update(client_id="FW1001"),
                   lambda c: c["papers"][0].update(type="Application form"), lambda c: c["papers"][0].update(paper_id="../../x"), lambda c: c["papers"][0].update(person_id="FW1001-1"),
                   lambda c: c["client"].update(source_of_wealth="My number is AB123456C"), lambda c: c["client"].update(source_of_wealth="My number is QQ 12 34 56 C"), lambda c: c["papers"][1].update(paper_id="FW3090-P02")):
            status, text = self.send(CASES, changed(do))
            self.assertEqual(status, 422)
            self.assertNotIn("123456", str(text))
        self.assertEqual(self.send(CASES, b"no case")[0], 422)
        self.assertEqual(self.send(f"{CASES}/FW3090/answer")[0], 404)
        self.assertIsNone(self.store.case("FW3090"))

    def test_files_that_are_refused(self):
        self.pass_on(a_case("FW3004"), files=False)
        place = f"{CASES}/FW3004/papers/FW3004-P02"
        for path, content, kind, status in ((place, b"hello", "application/pdf", 415), (place, PASSPORT, "text/html", 415), (f"{CASES}/FW3004/papers/FW3004-P09", PASSPORT, "application/pdf", 404),
                                            (f"{CASES}/FW3999/papers/FW3004-P02", PASSPORT, "application/pdf", 404), (place, b"%PDF-" + b"x" * newclients.MOST_BYTES, "application/pdf", 413)):
            self.assertEqual(self.send(path, content, kind)[0], status)
        for number in ("AB 12 34 56 C", "AB123456C", "QQ 12 34 56 C", "QQ123456C", "qq 123456 c"):  # the made-up company uses QQ, which no real person has
            self.assertEqual(self.send(place, a_pdf("National Insurance number", number), "application/pdf")[0], 422, number)
        self.assertEqual([e["step"] for e in self.store.record("FW3004")].count("File refused"), 1)
        self.assertNotIn("34 56", json.dumps(self.store.record("FW3004")))
        self.assertFalse((self.folder / "new-client-papers" / "FW3004").exists())
        self.assertEqual(self.send(place, PASSPORT, "application/pdf")[0], 200)
        self.assertEqual(self.send(place, PASSPORT, "application/pdf")[0], 200)
        self.assertEqual(self.send(place, PASSPORT + b" ", "application/pdf")[0], 409)

    def test_without_the_key_nothing_is_taken(self):
        for path, body in ((CASES, a_case("FW3091")), (f"{CASES}/FW3001/answer", None), ("/aml-link/approved", None)):
            self.assertEqual(self.send(path, body, key="wrong")[0], 403)
        self.assertIsNone(self.store.case("FW3091"))


class TheAnswers(NewClientsTest):
    def approved(self):
        return [c["client_id"] for c in self.send("/aml-link/approved")[1]["approved"]]

    def test_a_person_approves_and_opening_it_again_stops_it_at_once(self):
        self.pass_on(a_case("FW3010"))
        self.approve("FW3010")
        found = self.answer("FW3010")
        self.assertEqual(set(found), {"answer", "pass_number", "approval_number"})
        self.assertEqual(found["answer"], "Approved")
        self.assertIn({"application_id": "AP-FW3010", "client_id": "FW3010"}, self.send("/aml-link/approved")[1]["approved"])
        self.ask("/aml/client/FW3010/review", "amlanalyst", data={})
        self.assertEqual(self.answer("FW3010"), {"answer": "Being checked", "pass_number": 1})
        self.assertNotIn("FW3010", self.approved())
        self.wait()
        self.assertEqual(self.answer("FW3010")["answer"], "Being checked")  # not approved by the fixed rules either, although the source of wealth is clear now
        self.assertEqual(self.store.decisions(self.store.last_review("FW3010")["id"]), [])
        self.no_rule_approves("FW3010")  # also not when a person started this review

    def no_rule_approves(self, client):
        row = self.store.last_review(client)
        state = row["state"] | {"automatic": True, "conditions": [{"met": True}] * 7}
        with self.store._open() as db:
            db.execute("UPDATE reviews SET state = ? WHERE id = ?", (json.dumps(state), row["id"]))
        db.close()
        with mock.patch.object(approval.decisions, "cannot_approve", return_value=None), mock.patch.object(approval.decisions, "to_settle", return_value=[]):
            self.assertFalse(approval.finish(row["id"], self.store))
        self.assertEqual(self.store.decisions(row["id"]), [])

    def test_no_fixed_rule_approves_a_case(self):
        self.pass_on(a_case("FW3011"))
        self.no_rule_approves("FW3011")

    def test_a_new_pass_makes_the_approval_worthless(self):
        self.pass_on(a_case("FW3012"))
        self.approve("FW3012")
        old = self.store.last_review("FW3012")["id"]
        self.pass_on(a_case("FW3012", 2), files=False)  # the same papers are here already
        self.assertEqual(self.answer("FW3012"), {"answer": "Being checked", "pass_number": 2})
        self.assertNotIn("FW3012", self.approved())
        self.assertNotIn("FW3012", self.store.closed())
        self.assertGreater(self.store.last_review("FW3012")["id"], old)
        self.assertEqual(self.store.review(old)["finished"], REPLACED)
        page = self.ask("/aml/client/FW3012")[1]
        self.assertIn("Passed on again by New clients", page)
        self.assertIsNone(self.store.closed().get("FW3012"))

    def test_a_decision_on_the_page_of_an_old_pass_is_refused(self):
        self.pass_on(a_case("FW3013"))
        row, case = self.store.last_review("FW3013"), a_case("FW3013", 2)
        case["papers"][0]["paper_id"] = "FW3013-P04"
        self.pass_on(case, files=False)
        self.assertEqual(self.answer("FW3013"), {"files_wanted": ["FW3013-P04"]})
        status = self.ask("/aml/client/FW3013/decide", data={"review": row["id"], "seen": 0, "changes": 0, "choice": "reject", "reason": "Everything was read twice."})[0]
        self.assertEqual((status, self.store.decisions(row["id"])), (200, []))

    def test_a_pass_in_the_middle_of_a_review_ends_it(self):
        case, second, asked = a_case("FW3014"), a_case("FW3014", 2), []
        second["papers"][1]["paper_id"] = "FW3014-P04"

        def slow(*question):
            if not asked:
                asked.append(1)
                self.store.take_case(second, rules.TODAY)
            return stand_in(*question)
        self.store.take_case(case, rules.TODAY)
        for name, content in (("P02", PASSPORT), ("P03", PNG)):
            newclients.take_file(self.store, "FW3014", f"FW3014-{name}", "application/pdf" if name == "P02" else "image/png", content)
        first = self.store.last_review("FW3014", finished=False)["id"]
        main.do_reviews(self.source, self.store, slow)
        self.assertEqual(self.store.review(first)["finished"], REPLACED)
        self.assertIsNone(self.store.last_review("FW3014", finished=False))
        newclients.take_file(self.store, "FW3014", "FW3014-P04", "image/png", PNG)
        main.do_reviews(self.source, self.store, stand_in)
        self.assertEqual(self.store.last_review("FW3014")["finished"], 1)

    def test_rejected_stays_until_a_person_opens_it_again(self):
        self.pass_on(a_case("FW3015"))
        self.decide("FW3015", "reject")
        self.assertEqual(self.answer("FW3015")["answer"], "Being checked")  # the source of wealth is not judged, so nobody can decide yet
        row = self.store.last_review("FW3015")
        self.ask("/aml/client/FW3015/change", "senioraml", data={"review": row["id"], "changes": 0, "what": "wealth", "to": "Unclear", "reason": "The words do not fit."})
        self.decide("FW3015", "reject")
        self.assertEqual(self.answer("FW3015"), {"answer": "Phone the AML team", "pass_number": 1})
        self.pass_on(a_case("FW3015", 2), files=False)
        self.assertEqual(self.answer("FW3015"), {"answer": "Phone the AML team", "pass_number": 2})
        self.assertEqual([r["reasons"] for r in self.store.work_list() if r["client"] == "FW3015"], [["Passed on again by New clients"]])
        self.ask("/aml/client/FW3015/review", data={})
        self.assertEqual(self.answer("FW3015"), {"answer": "Phone the AML team", "pass_number": 2})  # until the call is recorded (test_calls.py)
        self.store.save_call("FW3015", self.store.call_wanted("FW3015")["id"], {"new_business": "A", "aml_team": "B", "called": "2027-01-04 10:00"}, "A")
        self.assertEqual(self.answer("FW3015"), {"answer": "Being checked", "pass_number": 2})
        self.wait()
        self.pass_on(a_case("FW3015", 3), files=False)  # the rejection has ended, so it does not come back
        self.assertEqual(self.answer("FW3015"), {"answer": "Being checked", "pass_number": 3})

    def test_more_papers(self):
        self.pass_on(a_case("FW3016", amount=None))
        page = self.ask("/aml/client/FW3016")[1]
        self.assertRegex(page, r'name="need7" value="yes" checked[^>]*> Total amount')
        self.assertNotRegex(page, r'name="need0" value="yes" checked')
        self.decide("FW3016", "ask")
        self.assertEqual(self.answer("FW3016")["answer"], "Being checked")  # nothing was chosen
        self.decide("FW3016", "ask", need2="yes", need7="yes")
        self.assertEqual(self.answer("FW3016"), {"answer": "More papers needed", "pass_number": 1, "papers": ["Source of wealth evidence", "Total amount"]})
        self.assertIn("Asked for: Source of wealth evidence; Total amount", self.ask("/aml/client/FW3016")[1])

    def test_on_hold_looks_like_every_other_case(self):
        listed = next(c for c in main.records.load(self.source.records) if c["id"] == "FW1006")
        case = a_case("FW3017", client_name=listed["name"])
        case["people"][0] |= {"full_name": listed["people"][0]["name"], "date_of_birth": str(listed["people"][0]["born"]), "nationality": listed["people"][0]["nationality"]}
        self.pass_on(case)
        self.assertEqual(self.store.last_review("FW3017")["state"]["fixed"]["rating"], "On hold")
        self.assertEqual(self.answer("FW3017"), {"answer": "Being checked", "pass_number": 1})
        found = self.send("/aml-link/stopped")[1]
        self.assertIn("FW3017", found["stopped"])

    def a_company(self, number, status):
        case = a_case(number, client_type="Company", client_name="Tidewell Pumps Ltd", product="Investment Account", regulated="No")
        case["papers"].append(case["papers"][0] | {"paper_id": f"{number}-P05", "person_id": None, "type": "Company register check", "issue_date": "2026-12-20", "expiry_date": None, "read": {}})
        self.pass_on(case)
        self.send(f"{CASES}/{number}/papers/{number}-P05", a_pdf("Company register check", "Company Tidewell Pumps Ltd", "Country United Kingdom", f"Status {status}", "Checked on 20 December 2026"), "application/pdf")
        self.wait()
        row = self.store.last_review(number)
        self.ask(f"/aml/client/{number}/change", "senioraml", data={"review": row["id"], "changes": 0, "what": "wealth", "to": "Clear", "reason": "The words fit the job."})

    def test_a_closed_company_cannot_become_a_client(self):
        self.a_company("FW3021", "Closed on 3 November 2026")
        self.assertIn("FW3021", self.send("/aml-link/stopped")[1]["stopped"])
        page = self.ask("/aml/client/FW3021")[1]
        self.assertIn(escape(decisions.CLOSED_COMPANY), page)
        self.assertRegex(page, r'value="approve" disabled')
        self.assertNotRegex(page, r'value="(reject|ask)" disabled')
        self.decide("FW3021", "approve")
        self.assertEqual(self.answer("FW3021")["answer"], "Being checked")
        self.assertIn(decisions.CLOSED_COMPANY, json.dumps(self.store.record("FW3021")))
        self.decide("FW3021", "ask", need3="yes")
        self.assertEqual(self.answer("FW3021")["answer"], "More papers needed")
        self.decide("FW3021", "reject")
        self.assertEqual(self.answer("FW3021")["answer"], "Phone the AML team")

    def test_an_active_company_does_not_get_that_sentence(self):
        self.a_company("FW3022", "Active")
        self.assertNotIn(escape(decisions.CLOSED_COMPANY), self.ask("/aml/client/FW3022")[1])

    def test_a_client_of_the_records_with_a_closed_company_is_decided_as_before(self):
        self.reviewed("FW1034", "amlanalyst")
        self.assertNotIn(escape(decisions.CLOSED_COMPANY), self.ask("/aml/client/FW1034")[1])

    def test_known_from_the_first_moment_also_without_files(self):
        case = a_case("FW3018", client_type="Company")
        case["papers"].append(case["papers"][1] | {"paper_id": "FW3018-P05", "person_id": None, "type": "Company register check", "read": {"company": "Tamsin Orchardleigh"}})
        self.pass_on(case, files=False)
        self.assertIn("FW3018", self.send("/aml-link/stopped")[1]["known"])
        self.send(f"{CASES}/FW3018/papers/FW3018-P05", b"%PDF-broken", "application/pdf")
        status, found = self.send("/aml-link/stopped")
        self.assertEqual((status, "FW3018" in found["known"], "FW3018" in found["stopped"]), (200, True, False))

    def test_new_business_sees_nothing_of_a_case(self):
        self.pass_on(a_case("FW3019", amount=None))
        self.assertNotIn("FW3019", self.ask("/aml/papers", "newbusiness")[1])
        self.assertNotIn("total amount", self.ask("/aml/papers/FW3019", "newbusiness")[1].lower())

    def test_the_nightly_check_and_the_reset(self):
        self.pass_on(a_case("FW3020"), files=False)
        nightly.run(self.source.records, self.source.lists, self.source.folder, self.store, datetime.now(), False)
        self.assertNotIn("FW3020", [r["client"] for r in self.store.work_list()])
        for path in ("/aml/", "/aml/clients", "/aml/record", "/aml/client/FW3020"):
            self.assertEqual(self.ask(path)[0], 200)


class ScansWithFewValues(unittest.TestCase):
    def read(self, kind, values, person="T1-1"):
        held = paper(kind, person, file="new-client-papers/T1/D1.png", scan={"values": values, "confirmed_by": None})
        found = reading.read(held, Path())
        return found, compare.differences(made_up(papers=[held]), [found])

    def test_a_person_checks_a_scan_that_does_not_say_enough(self):
        self.assertEqual(self.read("Passport", {"full_name": "Ada Finch"})[0]["error"], reading.PERSON_CHECKS)
        self.assertEqual(self.read("Trust deed", {"trust": "Ada Finch"}, None)[0]["error"], reading.PERSON_CHECKS)

    def test_only_a_licence_is_enough_without_a_nationality(self):
        values = {"full_name": "Ada Finch", "date_of_birth": "1980-01-02", "expiry_date": "2031-01-01"}
        self.assertIsNone(self.read("Driving licence", values)[0]["error"])
        self.assertEqual(self.read("Passport", values)[0]["error"], reading.PERSON_CHECKS)
        self.assertEqual(self.read("Driving licence", {"full_name": "Ada Finch", "date_of_birth": "1980-01-02"})[0]["error"], reading.PERSON_CHECKS)

    def test_a_difference_is_found(self):
        found, differences = self.read("Passport", {"full_name": "Bea Finch", "date_of_birth": "1981-01-02", "nationality": "United Kingdom", "expiry_date": "2031-01-01"})
        self.assertIsNone(found["error"])
        self.assertEqual([d["what"] for d in differences][-2:], ["name", "date of birth"])
        self.assertEqual(found["scan"]["by"], "Two reading tools agreed")


if __name__ == "__main__":
    unittest.main()
