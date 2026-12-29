"""The page "Calls": the Head of New Business records the call after "Phone the AML team", and New clients gets no other answer before."""
import json
import os
import re
import sqlite3
import unittest
from contextlib import closing
from html import escape
from unittest import mock

import openpyxl

from test_new_clients import NewClientsTest, a_case
from app import calls, main, rules, section
from app.store import Store

HEAD, TODAY = "headnewbusiness", rules.TODAY.isoformat()
PHONE, CHECKING = "Phone the AML team", "Being checked"
CALL = {"new_business": HEAD, "aml_team": "mlro", "day": TODAY, "time": "10:15"}


class CallsTest(NewClientsTest):
    @classmethod
    def staff_file(cls):
        """The staff file of these tests has the Head of New Business too, as the company's own list does."""
        file = cls.folder / "staff.xlsx"
        if not file.exists():
            book = openpyxl.load_workbook(main.STAFF)
            book["Staff"].append([HEAD, "Sunita Perrow", "Head of New Business", "New Business", "Active"])
            book.save(file)
        return file

    def reject(self, number):
        row = self.store.last_review(number)
        self.ask(f"/aml/client/{number}/change", "senioraml", data={"review": row["id"], "changes": 0, "what": "wealth", "to": "Unclear", "reason": "The words do not fit."})
        self.decide(number, "reject")
        self.assertEqual(self.store.decisions(row["id"])[-1]["status"], "Rejected")

    def rejected(self, number):
        self.pass_on(a_case(number))
        self.reject(number)

    def page(self, by=HEAD):
        return self.ask("/aml/calls", by)[1]

    def record_call(self, number, by=HEAD, call=None, **more):
        wanted = call or self.store.call_wanted(number)["id"]
        return self.ask(f"/aml/calls/{number}", by, data={"call": wanted} | CALL | more)


class ThePage(CallsTest):
    def test_only_the_head_of_new_business_opens_it(self):
        self.rejected("FW3101")
        for name in ("mlro", "senioraml", "amlanalyst", "newbusiness", "service"):
            status, page, _ = self.ask("/aml/calls", name)
            self.assertEqual(status, 403, name)
            self.assertNotIn("FW3101", page)
            self.assertEqual(self.record_call("FW3101", name)[0], 403, name)
        self.assertIsNotNone(self.store.call_wanted("FW3101"))
        self.assertIn("FW3101", self.page())

    def test_the_head_opens_nothing_else(self):
        for path in ("/clients", "/client/FW1001", "/record", "/tests", "/papers", "/papers/FW1001"):
            self.assertEqual(self.ask("/aml" + path, HEAD)[0], 403, path)
        status, _, headers = self.ask("/aml/", HEAD)
        self.assertEqual((status, headers["Location"]), (303, "/aml/calls"))

    def test_it_names_the_case_and_gives_no_reason(self):
        self.rejected("FW3102")
        page = self.page()
        for words in ("FW3102", "AP-FW3102", "Tamsin Orchardleigh", "4 January 2027", "extension 4310", "Do not tell the client"):
            self.assertIn(words, page)
        for words in ("reject", "Unclear", "wealth", "rating", "twice", "match", "hold"):
            self.assertNotIn(words, page.partition("<main>")[2])

    def test_a_case_without_the_answer_is_not_there(self):
        self.pass_on(a_case("FW3103"))
        self.assertNotIn("FW3103", self.page())
        status = self.ask("/aml/calls/FW3103", HEAD, data={"call": 1} | CALL)[0]
        self.assertEqual(status, 404)

    def test_everything_is_chosen_from_lists(self):
        self.rejected("FW3104")
        page = self.page()
        self.assertNotIn("<textarea", page)
        self.assertEqual(set(re.findall(r'<input[^>]*type="(\w+)"', page)), {"hidden", "date", "time"})
        self.assertEqual(set(re.findall(r'<option value="(\w+)"', page)), {"newbusiness", HEAD, "mlro", "senioraml"})


class TheCall(CallsTest):
    def test_it_is_saved_and_leaves_the_page(self):
        self.rejected("FW3111")
        status, _, headers = self.record_call("FW3111")
        self.assertEqual((status, headers["Location"]), (303, "/aml/calls"))
        self.assertNotIn("FW3111", self.page())
        entry = self.store.record("FW3111")[-1]
        self.assertEqual((entry["step"], entry["who"]), ("Call recorded", f"Sunita Perrow ({HEAD})"))
        for words in ("Sunita Perrow", TODAY, "10:15"):
            self.assertIn(words, json.dumps(entry))
        self.assertIsNone(self.store.first_changed_entry())

    def test_what_is_missing_or_wrong_is_refused(self):
        self.rejected("FW3112")
        for wrong in ({"new_business": ""}, {"new_business": "mlro"}, {"aml_team": "amlanalyst"}, {"aml_team": HEAD}, {"day": ""}, {"day": "soon"}, {"time": ""}, {"time": "25:00"}):
            page = self.record_call("FW3112", **wrong)[1]
            self.assertIn(escape(calls.MISSING), page, wrong)
        for day in ("2027-01-03", "2027-01-05"):
            self.assertIn(escape(calls.WRONG_DAY), self.record_call("FW3112", day=day)[1], day)
        self.assertIsNotNone(self.store.call_wanted("FW3112"))

    def test_it_counts_once(self):
        self.rejected("FW3113")
        wanted = self.store.call_wanted("FW3113")["id"]
        self.record_call("FW3113")
        before = len(self.store.record("FW3113"))
        self.assertEqual(self.record_call("FW3113", call=wanted)[0], 404)
        self.assertEqual(len(self.store.record("FW3113")), before)

    def test_a_call_for_an_older_pass_does_not_count_for_a_newer_one(self):
        self.rejected("FW3114")
        seen = self.store.call_wanted("FW3114")["id"]
        self.pass_on(a_case("FW3114", 2), files=False)
        self.assertIn(escape(calls.CHANGED), self.record_call("FW3114", call=seen)[1])
        self.assertIsNotNone(self.store.call_wanted("FW3114"))
        self.record_call("FW3114")  # one call after both passes settles both
        self.assertIsNone(self.store.call_wanted("FW3114"))
        self.pass_on(a_case("FW3114", 3), files=False)
        self.assertIsNotNone(self.store.call_wanted("FW3114"))

    def test_the_aml_team_sees_on_the_page_of_the_client_whether_there_was_a_call(self):
        self.rejected("FW3115")
        self.assertIn(calls.NOT_YET, self.ask("/aml/client/FW3115")[1])
        self.record_call("FW3115")
        page = self.ask("/aml/client/FW3115")[1]
        self.assertNotIn(calls.NOT_YET, page)
        self.assertIn("Call with New Business: 4 January 2027 at 10:15, Sunita Perrow (headnewbusiness) and ", page)


class TheAnswer(CallsTest):
    def approved_again(self, number):
        """A person in the AML team opens the rejected case again, and it is approved."""
        self.ask(f"/aml/client/{number}/review", "amlanalyst", data={})
        self.wait()
        self.approve(number)
        self.assertEqual(self.store.last_choice(number)["status"], "Approved")

    def applications(self):
        return [one["client_id"] for one in self.send("/aml-link/approved")[1]["approved"]]

    def test_an_approval_waits_for_the_call(self):
        self.rejected("FW3121")
        self.approved_again("FW3121")
        self.assertEqual(self.answer("FW3121"), {"answer": PHONE, "pass_number": 1})
        self.assertNotIn("FW3121", self.applications())
        self.record_call("FW3121")
        self.assertEqual(self.answer("FW3121")["answer"], "Approved")
        self.assertIn("FW3121", self.applications())

    def test_the_call_alone_changes_no_rejection(self):
        self.rejected("FW3122")
        self.record_call("FW3122")
        self.assertEqual(self.answer("FW3122"), {"answer": PHONE, "pass_number": 1})

    def test_a_second_rejection_needs_a_call_of_its_own(self):
        self.rejected("FW3123")
        self.record_call("FW3123")
        self.ask("/aml/client/FW3123/review", "amlanalyst", data={})
        self.wait()
        self.assertEqual(self.answer("FW3123")["answer"], CHECKING)
        self.reject("FW3123")
        self.assertIsNotNone(self.store.call_wanted("FW3123"))

    def test_files_are_asked_for_while_the_call_is_missing(self):
        self.rejected("FW3124")
        case = a_case("FW3124", 2)
        case["papers"][0]["paper_id"] = "FW3124-P04"
        self.pass_on(case, files=False)
        self.assertEqual(self.answer("FW3124"), {"files_wanted": ["FW3124-P04"]})

    def test_a_rejected_client_of_the_records_needs_no_call(self):
        self.reviewed("FW1005", "amlanalyst")
        self.reject("FW1005")
        self.assertIsNone(self.store.call_wanted("FW1005"))

    def test_a_rejection_from_before_this_page_needs_a_call_too(self):
        self.rejected("FW3125")
        with closing(sqlite3.connect(self.store.file)) as db, db:
            db.execute("DROP TABLE new_calls")
        Store(self.store.file)
        self.assertIsNotNone(self.store.call_wanted("FW3125"))
        self.record_call("FW3125")
        Store(self.store.file)  # the next start asks for nothing again
        self.assertIsNone(self.store.call_wanted("FW3125"))


class TheStaffFile(unittest.TestCase):
    def test_the_policy_admin_system_can_name_the_companys_list(self):
        with mock.patch.dict(os.environ, {section.STAFF_NAME: "C:/list.xlsx"}):
            self.assertEqual(str(section.staff_file()).replace("\\", "/"), "C:/list.xlsx")
        with mock.patch.dict(os.environ):
            os.environ.pop(section.STAFF_NAME, None)
            self.assertEqual(section.staff_file(), main.STAFF)


if __name__ == "__main__":
    unittest.main()
