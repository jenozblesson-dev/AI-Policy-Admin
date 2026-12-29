"""REC-01, REC-02 and X34: who asked, saw, approved or changed what, with which document versions, and a warning when somebody changed the record outside the tool."""
import hashlib
import json
import re
import sqlite3
import unittest
from datetime import datetime
from unittest.mock import patch

from helpers import AppTest, words
from pypdf import PdfReader
from test_payments import HOLLIS, LEADER, PR02, PR04, PR12

from app import main
from app.test_copy import TestCopy

OWN = "headcompliance"


class RecordTest(AppTest):
    def lines(self, address="/record", name=OWN):
        """The entries on the page, the oldest first, each as its cells. Without the lines about somebody who opened the record."""
        page = self.sign_in(name).get(address)
        self.assertEqual(page.status_code, 200)
        rows = [[words(cell) for cell in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)] for row in re.findall(r"<tr[^>]*><td.*?</tr>", page.text, re.S)]
        return [row for row in reversed(rows) if row[5] != "Record"]

    def whats(self, address="/record"):
        return [row[3] for row in self.lines(address)]

    def enter(self, start, who="service"):
        return self.tool.requests.enter(who, **start)

    def pay_pr04(self):
        number = self.enter(PR04)
        self.sign_in("teamleader").get(f"/requests/{number}")
        self.tool.approvals.approve(number, *LEADER)
        self.sign_in("payments").get(f"/requests/{number}")
        self.tool.payments.sent(self.tool.approvals.approve(number, *HOLLIS), "payments")
        return number


class PageTest(RecordTest):
    def test_rec01_every_step_and_both_approvals_of_pr04(self):
        number = self.pay_pr04()
        lines = [row for row in self.lines(f"/record?about={number}")]
        self.assertEqual([row[3] for row in lines], ["New request", "The 10 checks", "Message N1 sent", "Page opened", "The 10 checks", "Approved", "Page opened", "The 10 checks", "Approved", "Payment made",
                                                     "The 10 checks", "Payment sent", "Message N4 sent"])
        first, second = (row for row in lines if row[3] == "Approved")
        self.assertIn("teamleader", first[2])
        self.assertIn("Customer Services team leader, 25,000.01 pounds before tax", first[5])
        self.assertIn("payments", second[2])
        self.assertIn("Hollis Grant", second[2])
        self.assertEqual(first[1], "4 January 2027 10:00:00")
        self.assertIn("11 (version 4)", first[6])
        self.assertIn("23 (version 1)", first[6])
        written = re.search(r"16\s+(\S+)\s+\d+ \w+ \d{4}", PdfReader(next(self.tool.library.folder.glob("16 *"))).pages[0].extract_text())[1]
        checks = next(row for row in lines if row[3] == "The 10 checks")
        self.assertIn("The tool", checks[2])
        self.assertIn(f"16 (version {written})", checks[6])

    def test_who_saw_an_account_and_who_searched(self):
        browser = self.sign_in("complaints")
        browser.get("/accounts/AC1002-1")
        browser.get("/accounts?find=Oduya")
        self.assertEqual(browser.get("/accounts/AC9999-1").status_code, 404)
        seen = [(row[4], row[5]) for row in self.lines() if row[3] == "Page opened" and "complaints" in row[2]]
        self.assertEqual(seen, [("AC1002-1", "Accounts"), ("", "Accounts, searched for: Oduya")])

    def test_the_work_of_the_tool_itself_is_there(self):
        whats = self.whats()
        self.assertIn("Prices loaded", whats)
        self.assertIn("The money book was checked", whats)

    def test_a_question_about_a_figure(self):
        browser = self.sign_in("service")
        key = re.search(r"/answers/new\?figure=([\w-]+)", browser.get("/accounts/AC1003-1").text)[1]
        browser.post("/answers/new", data={"figure": key, "question": "What is it worth?"})
        line = next(row for row in self.lines("/record?about=FW1003") if row[3] == "Question about a figure")
        self.assertIn("service", line[2])
        self.assertNotIn("What is it worth?", line[5])

    def test_only_the_head_of_compliance_opens_it(self):
        for name in ("mlro", "payments", "teamleader", "headservice", "service", "dpo", "complaints"):
            browser = self.sign_in(name)
            self.assertNotIn('href="/record"', browser.get("/").text, name)
            self.assertEqual(browser.get("/record").status_code, 404, name)
        self.assertIn('href="/record"', self.sign_in(OWN).get("/").text)

    def test_the_bank_account_stays_hidden(self):
        self.enter(PR12)
        page = self.sign_in(OWN).get("/record").text
        self.assertIn("New bank account", page)
        self.assertNotIn("1234", page)

    def test_the_filters(self):
        number, other = self.enter(PR02), self.enter(PR04)
        about = {row[4] for row in self.lines("/record?about=fw2001")}
        self.assertEqual(about, {number})
        self.assertEqual({row[4] for row in self.lines(f"/record?about={other}")}, {other})
        self.assertTrue(all("service" in row[2] for row in self.lines("/record?who=service")))
        self.assertEqual(self.lines("/record?since=2027-01-05"), [])
        self.assertGreater(len(self.lines("/record?since=2027-01-04&until=2027-01-04")), 3)
        self.assertIn("No entry fits.", words(self.sign_in(OWN).get("/record?about=FW9999")))

    def test_older_entries_have_a_page_of_their_own(self):
        with self.tool.database.change() as db:
            for no in range(250):
                self.tool.note(db, "service", "Test", "", f"line {no}")
        newest = self.lines()
        self.assertEqual(newest[-1][5], "line 249")
        page = self.sign_in(OWN).get("/record").text
        address = re.search(r'href="(/record\?[^"]*before=(\d+))"', page)
        older = self.lines(address[1].replace("&amp;", "&"))
        self.assertEqual(int(older[-1][0]), int(address[2]) - 1)
        self.assertNotIn("line 249", [row[5] for row in older])


ALWAYS = "Nobody can change or delete an entry in this tool. Some entries can be read only by the Money Laundering Reporting Officer and the deputy."


class NoSignOfAStopTest(RecordTest):
    """REC-05 and X55."""
    def kept_apart(self, name="mlro", address="/stops"):
        """The list below the others on the page Stops, the oldest entry first, or None."""
        page = self.sign_in(name).get(address).text
        if "others do not see</h2>" not in page:
            return None
        part = page.split("others do not see</h2>")[1]
        return [[words(cell) for cell in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)] for row in re.findall(r"<tr[^>]*><td.*?</tr>", part, re.S)][::-1]

    def handle_pr02(self, with_a_stop):
        number, mlro = self.enter(PR02), self.sign_in("mlro")
        if with_a_stop:
            for address in ("/accounts?find=FW2001", "/accounts/AC2001-1", f"/requests/{number}"):
                self.assertEqual(mlro.get(address).status_code, 200)
            mlro.post("/stops", data={"client": "FW2001", "payments": "stopped"})
            self.assertEqual(self.sign_in("teamleader").post(f"/requests/{number}/approve").status_code, 409)
            mlro.post("/stops", data={"client": "FW2001", "payments": "released"})
        self.tool.payments.sent(self.tool.approvals.approve(number, *LEADER), "payments")
        return number

    def seen(self):
        page = self.sign_in(OWN).get("/record").text
        rows = [[words(cell) for cell in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)] for row in re.findall(r"<tr[^>]*><td.*?</tr>", page, re.S)]
        return rows, words(re.search(r"<p>[\d,]+ entries.*?</p>", page)[0]), re.findall(r"<option[^>]*>[^<]*", page)

    def test_x55_the_page_is_the_same_with_and_without_a_stop(self):
        self.handle_pr02(with_a_stop=False)
        without = self.seen()
        self.setUp()
        number = self.handle_pr02(with_a_stop=True)
        self.assertEqual(self.seen(), without)
        self.assertIn("Approved", [row[3] for row in without[0]])
        self.assertFalse([name for name in without[2] if "mlro" in name])
        kept = [(row[3], row[4]) for row in self.kept_apart()]
        for one in (("Page opened", ""), ("Page opened", "AC2001-1"), ("Page opened", number), ("Stop changed", "FW2001"), ("Approval not possible, on hold", number)):
            self.assertIn(one, kept)
        self.assertEqual(kept.count(("Stop changed", "FW2001")), 2)
        self.assertIsNone(self.kept_apart("amlanalyst"))

    def test_every_other_page_too(self):
        """A filter, a search for a name that is not in the list, and the older pages."""
        self.handle_pr02(with_a_stop=True)
        for address in ("/record?who=mlro", "/record?about=AC2001-1", "/record?who=amlanalyst"):
            page = words(self.sign_in(OWN).get(address))
            self.assertIn("No entry fits.", page)

    def test_rec05_the_deputy_reads_them_with_their_real_numbers(self):
        self.sign_in("mlro").get("/accounts/AC2001-1")
        self.sign_in("amlanalyst").get("/accounts/AC1002-1")
        rows = {(row["about"], row["who"]): row["row"] for row in self.tool.record.entries()}
        kept = {row[4]: row for row in self.kept_apart("senioraml")}
        self.assertEqual(kept["AC2001-1"][0], str(rows["AC2001-1", "mlro"]))
        self.assertEqual(kept["AC1002-1"][0], str(rows["AC1002-1", "amlanalyst"]))
        self.assertNotIn("AC2001-1", [row[4] for row in self.lines()])

    def test_the_job_at_the_moment_of_writing_decides(self):
        self.sign_in("mlro").get("/accounts/AC2001-1")
        self.sign_in("service").get("/accounts/AC1002-1")
        with patch.object(self.staff, "get", lambda name, get=self.staff.get: (account := get(name)) and account | {"job": {"mlro": "Customer Services adviser", "service": "AML Analyst"}.get(name, account["job"])}):
            about = [row[4] for row in self.lines()]
            self.assertNotIn("AC2001-1", about)
            self.assertIn("AC1002-1", about)

    def test_the_test_copy_keeps_them_apart_as_well(self):
        copy = TestCopy(self.folder / "test-copy")
        copy.start_again()
        self.app = main.create_app(self.tool, self.staff, seconds=lambda: self.seconds, copy=copy)
        copy.start_again()
        browser = self.sign_in("mlro")
        browser.post("/test-copy")
        browser.get("/accounts/AC2001-1")
        entry, = (row for row in copy.tool.record.entries() if row["about"] == "AC2001-1")
        self.assertEqual(entry["only_for"], "AML")

    def test_older_ones_have_a_page_of_their_own(self):
        self.sign_in("mlro")
        with self.tool.database.change() as db:
            for no in range(250):
                self.tool.note(db, "mlro", "Test", "", f"line {no}")
        self.assertEqual(self.kept_apart()[-1][5], "line 249")
        address = re.search(r'href="(/stops\?before=(\d+))"', self.sign_in("mlro").get("/stops").text)
        older = self.kept_apart(address=address[1])
        self.assertLess(int(older[-1][0]), int(address[2]))
        self.assertNotIn("line 249", [row[5] for row in older])

    def test_the_line_about_what_is_not_shown_is_always_there(self):
        self.assertIn(ALWAYS, words(self.sign_in(OWN).get("/record")))


class ChangedOutsideTest(RecordTest):
    def outside(self, *work):
        """Somebody opens the file with another program."""
        file = sqlite3.connect(self.folder / "core-admin.sqlite")
        for trigger in ("record_no_change", "record_no_delete"):
            file.execute(f"DROP TRIGGER {trigger}")
        for one in work:
            file.execute(one)
        file.commit()
        file.close()

    def alert(self):
        page = self.sign_in(OWN).get("/record").text
        found = re.search(r'<p class="message" role="alert">(.*?)</p>', page)
        return found and words(found[1])

    @staticmethod
    def warning(number):
        return f"The record was changed outside the tool. The change is at entry number {number} or just before it."

    def exact(self, name="mlro"):
        return re.search(r"The first entry affected is number (\d+) in the record.", words(self.sign_in(name).get("/stops")))

    def test_x34_the_page_names_the_first_entry_affected(self):
        number = self.enter(PR02)
        self.assertIsNone(self.alert())
        entry = next(row[0] for row in self.lines() if row[4] == number)
        self.outside(f"UPDATE record SET who = 'clientcare' WHERE what = 'New request' AND about = '{number}'")
        self.assertEqual(self.alert(), self.warning(entry))

    def test_a_deleted_entry(self):
        number = self.enter(PR02)
        entry = next(int(row[0]) for row in self.lines() if row[4] == number)
        self.outside(f"DELETE FROM record WHERE what = 'New request' AND about = '{number}'")
        self.assertEqual(self.alert(), self.warning(entry))

    def test_entries_deleted_at_the_end(self):
        self.enter(PR02)
        self.outside("DELETE FROM record WHERE row = (SELECT MAX(row) FROM record)")
        last = self.tool.record.first_changed()
        self.assertEqual(last, self.tool.record.entries()[-1]["row"] + 1)
        self.assertEqual(self.alert(), self.warning(last))
        self.sign_in("service").get("/accounts/AC1002-1")
        self.assertEqual(self.tool.record.first_changed(), last + 1)  # it stays visible when new entries follow

    GONE = "DELETE FROM record WHERE row > (SELECT MAX(row) FROM record) - {}"

    def still_seen(self, restart):
        """The warning is there at once, after a restart, and after the tool wrote again."""
        self.assertIsNotNone(self.tool.record.first_changed())
        for _ in range(2):
            if restart:
                self.start()
            self.assertIsNotNone(self.tool.record.first_changed())
            self.sign_in("service").get("/accounts/AC1002-1")
            self.assertRegex(self.alert(), r"The change is at entry number \d+ or just before it.")

    def test_entries_at_the_end_are_gone_and_the_tool_goes_on(self):
        for case, work in {"three": [self.GONE.format(3)], "one": [self.GONE.format(1)],
                           "one, and where the record ended": [self.GONE.format(1), "DELETE FROM record_end"],
                           "one, and the whole table that remembers the end": [self.GONE.format(1), "DROP TABLE record_end"],
                           "everything, and where the record ended": ["DELETE FROM record", "DELETE FROM record_end"]}.items():
            for restart in (False, True):
                if not restart and "DROP" in work[-1]:
                    continue  # the running tool stops with an error, and nothing is written
                with self.subTest(case, restart=restart):
                    self.setUp()
                    self.enter(PR02)
                    self.outside(*work)
                    if "DROP" in work[-1]:
                        self.start()
                    self.still_seen(restart)

    def test_a_changed_line_about_a_stop_does_not_give_the_stop_away(self):
        self.tool.stops.set("FW1022", "mlro", payments=True, charges=False)
        number = self.enter(PR02)
        entry = next(row[0] for row in self.lines() if row[4] == number)
        self.outside("UPDATE record SET who = 'payments' WHERE what = 'Stop changed'")
        row = self.tool.record.entries(what="Stop changed")[0]["row"]
        self.assertEqual(self.alert(), self.warning(entry))
        self.assertEqual(int(self.exact()[1]), row)
        self.assertIsNone(self.exact("amlanalyst"))

    def test_an_entry_cannot_be_put_among_the_others(self):
        """The mark that keeps an entry apart is in its fingerprint."""
        self.tool.stops.set("FW1022", "mlro", payments=True, charges=False)
        self.outside("UPDATE record SET only_for = '' WHERE what = 'Stop changed'")
        self.assertEqual(self.tool.record.first_changed(), self.tool.record.entries(what="Stop changed")[0]["row"])

    @staticmethod
    def older():
        """Two entries as the first versions of this tool wrote them, with their fingerprints."""
        before = ""
        for entry in ([1, "2027-01-04 10:00", "service", "New request", "W022", "From FW2001, by phone"], [2, "2027-01-04 10:05", "teamleader", "Approved", "W022", ""]):
            before = hashlib.sha256(json.dumps([before, *entry]).encode()).hexdigest()
            yield entry, before

    def test_an_old_record_without_documents_opens_and_is_whole(self):
        """The record of a version before this one has no column for the documents, and no last fingerprint beside it."""
        self.enter(PR02)
        self.outside("ALTER TABLE record RENAME TO newer", "CREATE TABLE record (row INTEGER PRIMARY KEY, at TEXT NOT NULL, who TEXT NOT NULL, what TEXT NOT NULL, about TEXT NOT NULL, details TEXT NOT NULL, fingerprint TEXT NOT NULL)",
                     *(f"INSERT INTO record VALUES ({', '.join(repr(one) for one in [*entry, code])})" for entry, code in self.older()), "DROP TABLE newer", "DROP TABLE record_end")
        self.now = datetime(2027, 1, 4, 11)
        self.start()
        self.enter(PR04)
        self.assertEqual([row["who"] for row in self.tool.record.entries()][:2], ["service", "teamleader"])
        self.assertIsNone(self.tool.record.first_changed())
        self.assertIsNone(self.alert())
        self.outside("UPDATE record SET documents = '11 (version 5)' WHERE row = 2")
        self.assertEqual(self.tool.record.first_changed(), 2)


if __name__ == "__main__":
    unittest.main()
