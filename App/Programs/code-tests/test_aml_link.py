"""The link to the AML part. Here a small program that really answers on this computer takes its place. The real one is checked in the joined test."""
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from helpers import AppTest, words
from test_aml_section import ADDRESSES, CONCERN, LOCKED, NO_CONCERN, SILENT, TEAM
from test_payments import LEADER, PR02

from app import aml_link, main
from app.aml_link import Link, Program
from app.stand_in import NoAnswer
from app.test_copy import TestCopy

KEY = "a key that this test made"
KNOWN = [f"FW10{no:02}" for no in range(1, 35)]


class Part:
    """The AML part: it keeps every question, and gives the answers that the test puts in."""
    def __init__(self, test):
        self.asked, self.link, self.answer = [], (200, json.dumps({"stopped": [CONCERN], "known": KNOWN})), (200, {"Content-Type": "text/html; charset=utf-8"}, b"<h1>The work list</h1>")
        part = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                part.asked.append((self.command, self.path, {name.lower(): value for name, value in self.headers.items()}, body))
                status, headers, content = (part.link[0], {"Content-Type": "application/json"}, part.link[1].encode()) if self.path == "/aml-link/stopped" else part.answer
                self.send_response(status)
                for name, value in {**headers, "Content-Length": str(len(content))}.items():
                    self.send_header(name, value)
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(content)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = answer

            def log_message(self, *words):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        test.addCleanup(self.close)

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def pages(self):
        return [one for one in self.asked if one[1] != "/aml-link/stopped"]


class LinkedTest(AppTest):
    def setUp(self):
        self.part = Part(self)
        super().setUp()

    def open(self, **parts):
        super().open(**parts, aml=Link(self.part.port, KEY))


class StopsOverTheLinkTest(LinkedTest):
    def test_the_whole_list_with_the_key_and_without_a_client(self):
        self.assertTrue(self.tool.stops.is_stopped(CONCERN))
        self.assertFalse(self.tool.stops.is_stopped(NO_CONCERN))
        for way, address, headers, body in self.part.asked:
            self.assertEqual((way, address, headers["x-section-key"], body), ("GET", "/aml-link/stopped", KEY, b""))
            self.assertNotIn("x-person", headers)

    def test_a_client_without_a_review_is_not_on_hold(self):
        self.part.link = (200, json.dumps({"stopped": [], "known": KNOWN}))
        number = self.tool.requests.enter("service", **PR02)  # FW2001, whom the AML part does not know
        self.assertEqual(self.tool.approvals.approve(number, *LEADER), "P-0001")
        self.assertIn("No AML review yet: FW2001, FW2002, FW2003, FW2004, FW2005, FW2006.", words(self.sign_in("mlro").get("/stops")))

    def test_what_is_not_a_clear_answer_is_no_answer(self):
        """Never "nobody is stopped"."""
        fine = {"stopped": [], "known": KNOWN}
        wrong = [(200, json.dumps(one)) for one in ({}, [], None, {"stopped": []}, {"known": KNOWN}, fine | {"stopped": None}, fine | {"stopped": "FW2001"}, fine | {"stopped": [1]}, fine | {"stopped": {"FW2001": True}},
                                                    fine | {"known": []}, fine | {"known": None}, fine | {"stopped": ["fw2001 "]}, fine | {"stopped": [""]})]
        wrong += [(200, "no json"), (200, ""), (200, "<h1>Sign in</h1>"), (303, json.dumps(fine)), (401, json.dumps(fine)), (403, json.dumps(fine)), (404, json.dumps(fine)), (500, json.dumps(fine))]
        for status, answer in wrong:
            with self.subTest(status=status, answer=answer):
                self.part.link = (status, answer)
                self.assertEqual(self.tool.not_answering(), SILENT)
                with self.assertRaisesRegex(NoAnswer, SILENT):
                    self.tool.stops.is_stopped(NO_CONCERN)
        self.part.link = (200, json.dumps(fine))
        self.assertIsNone(self.tool.not_answering())

    def test_a_program_that_is_not_there_or_hangs(self):
        with patch.object(self.tool.aml.link, "port", 9):
            self.assertEqual(self.tool.not_answering(), SILENT)
        hangs = threading.Event()
        self.addCleanup(hangs.set)
        with patch.object(aml_link, "WAIT_FOR_THE_LIST", 0.2), patch.object(self.part.server, "finish_request", side_effect=lambda *_: hangs.wait(5)):
            self.assertEqual(self.tool.not_answering(), SILENT)


class PagesBehindTheSectionTest(LinkedTest):
    def test_the_page_comes_with_the_person_and_the_key(self):
        for name in TEAM:
            browser, self.part.asked[:] = self.sign_in(name), []
            page = browser.get("/aml/clients?find=FW1001&b=%26", headers={"X-Person": "mlro", "X-Section-Key": "stolen"})
            self.assertEqual((page.status_code, page.text), (200, "<h1>The work list</h1>"))
            (way, address, headers, _), = self.part.pages()
            self.assertEqual((way, address, headers["x-person"], headers["x-section-key"]), ("GET", "/aml/clients?find=FW1001&b=%26", name, KEY))
            self.assertNotIn("cookie", headers)
            self.assertNotIn("authorization", headers)

    def test_forms_files_and_ways_go_through_unchanged(self):
        browser = self.sign_in("newbusiness")
        browser.post("/aml/papers/FW1001", data={"paper": "Passport"}, files={"file": ("a b.pdf", b"%PDF \x00\xff", "application/pdf")})
        way, address, headers, body = self.part.pages()[-1]
        self.assertEqual((way, address, headers["x-person"]), ("POST", "/aml/papers/FW1001", "newbusiness"))
        self.assertIn(b"%PDF \x00\xff", body)
        self.assertTrue(headers["content-type"].startswith("multipart/form-data; boundary="))

    def test_what_comes_back(self):
        """Its cookies stay behind, and a redirect works only inside the section."""
        browser = self.sign_in("mlro")
        self.part.answer = (200, {"Content-Type": "application/pdf", "Content-Disposition": 'inline; filename="Report.pdf"', "Set-Cookie": "aml_signed_in=1", "X-Section-Key": KEY, "Content-Security-Policy": "default-src 'none'; script-src 'sha256-x'"}, b"%PDF")
        answer = browser.get("/aml/record/1/pdf")
        self.assertEqual((answer.headers["content-type"], answer.headers["content-disposition"], answer.content), ("application/pdf", 'inline; filename="Report.pdf"', b"%PDF"))
        self.assertEqual(answer.headers["content-security-policy"], "default-src 'none'; script-src 'sha256-x'")
        self.assertNotIn("set-cookie", answer.headers)
        self.assertNotIn("x-section-key", answer.headers)
        self.assertEqual(answer.headers["cache-control"], "no-store")
        for place, passed in (("/aml", True), ("/aml/client/FW1001?a=1", True), ("/sign-in", False), ("https://example.com/", False), ("//example.com/aml", False), ("/amlx", False), ("/aml/../stops", False)):
            self.part.answer = (303, {"Location": place}, b"")
            answer = browser.post("/aml/client/FW1001/review", follow_redirects=False)
            self.assertEqual((answer.status_code, answer.headers.get("location")), (303, place) if passed else (503, None), place)
        self.part.answer = (404, {"Content-Type": "text/html"}, b"This client was not found")
        self.assertEqual(browser.get("/aml/client/FW9999").status_code, 404)

    def test_an_address_never_leaves_the_section(self):
        browser, self.part.asked[:] = self.sign_in("amlanalyst"), []
        for address in ("/aml/%2E%2E/aml-link/stopped", "/aml/x/%2e%2e/%2e%2e/aml-link/stopped", "/aml/%2E/x"):
            self.assertEqual(browser.get(address).status_code, 404, address)
        browser.get("/aml//aml-link/stopped")
        browser.get("/aml/a%0D%0AX-Person:%20mlro")
        self.assertEqual([address for _, address, _, _ in self.part.pages()], ["/aml//aml-link/stopped", "/aml/a%0D%0AX-Person%3A%20mlro"])

    def test_a_broken_or_silent_part_shows_one_message(self):
        browser = self.sign_in("mlro")
        self.part.answer = (500, {"Content-Type": "text/plain"}, b"Internal Server Error with FW1001")
        page = browser.get("/aml")
        self.assertEqual(page.status_code, 503)
        self.assertIn("The AML part cannot be reached.", words(page))
        self.assertNotIn("FW1001", page.text)
        with patch.object(self.tool.aml.link, "port", 9):
            self.assertIn("The AML part cannot be reached.", words(browser.get("/aml")))

    def test_who_may_not_open_it_never_reaches_the_part(self):
        for name in ("service", "newbusiness", "headcompliance", "admin"):
            browser, self.part.asked[:] = self.sign_in(name), []
            for address in ADDRESSES if name != "newbusiness" else ADDRESSES[2:]:
                for way in ("GET", "POST", "DELETE"):
                    answer = browser.request(way, address, content=b"client=FW2001")
                    self.assertEqual(answer.status_code, 403)
                    self.assertIn(LOCKED, words(answer))
            self.assertEqual(self.part.asked, [])

    def test_the_record_and_the_files_of_this_tool_hold_nothing_of_it(self):
        self.part.answer = (200, {"Content-Type": "text/html"}, b"<h1>Possible sanctions match for FW1027 Zebediah</h1>")
        browser = self.sign_in("mlro")
        before = len(self.tool.record.entries())
        browser.get("/aml/client/FW1027?find=Zebediah")
        browser.post("/aml/client/FW1027/decide", data={"reason": "Zebediah"})
        self.part.answer = (200, {"Content-Type": "text/css"}, b"")
        browser.get("/aml/static/base.css")
        self.assertEqual([(row["what"], row["about"], row["details"]) for row in self.tool.record.entries()[before:]], [("Page opened", "", "AML reviews")])
        self.tool.database.rows("PRAGMA wal_checkpoint")
        for file in self.folder.rglob("*"):
            self.assertFalse(file.is_file() and (b"Zebediah" in file.read_bytes() or KEY.encode() in file.read_bytes()), file)

    def test_the_window_of_this_tool_names_only_the_section(self):
        """The web server writes a line for each page into the black window."""
        with self.assertLogs("uvicorn.access", "INFO") as seen:
            for address in ("/aml/client/FW1027?find=Zebediah", "/aml", "/accounts/AC1002-1", "/amlx/1"):
                logging.getLogger("uvicorn.access").info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:1", "GET", address, "1.1", 200)
        self.assertEqual([line.split('"')[1].split()[1] for line in seen.output], ["/aml", "/aml", "/accounts/AC1002-1", "/amlx/1"])

    def test_the_test_copy_never_talks_to_it(self):
        copy = TestCopy(self.folder / "test-copy")
        self.app = main.create_app(self.tool, self.staff, seconds=lambda: self.seconds, copy=copy)
        browser = self.sign_in("mlro")
        copy.start_again()
        browser.post("/test-copy")
        self.part.asked.clear()
        page = browser.get("/aml/client/FW1001")
        self.assertIn("Test copy.", words(page))
        self.assertIn("The test copy has no AML reviews.", words(page))
        browser.get("/stops")
        self.assertEqual(self.part.asked, [])


class ProgramTest(unittest.TestCase):
    """This tool starts the AML part, with a key that is new each time and stands in no file."""
    PART = "import os, sys, time\nopen('started', 'a').write(os.environ['AML_SECTION_KEY'] + chr(10))\nopen('staff', 'w').write(os.environ.get('AML_STAFF_FILE', ''))\ntime.sleep(60)\n"

    def setUp(self):

        place = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(place.cleanup)
        self.folder = Path(place.name)
        (self.folder / "app").mkdir()
        (self.folder / "app" / "__init__.py").write_text("")
        (self.folder / "app" / "section.py").write_text(self.PART)

    def program(self):
        program = Program(self.folder, sys.executable)
        self.addCleanup(program.stop)
        return program

    def keys(self, count):

        file = self.folder / "started"
        for _ in range(200):
            found = file.read_text().split() if file.exists() else []
            if len(found) >= count:
                return found
            time.sleep(0.05)
        self.fail("It did not start")

    def test_it_starts_with_a_new_key_each_time(self):
        first, second = self.program(), self.program()
        first.look()
        self.assertEqual(self.keys(1), [first.key])
        first.look()  # it runs already
        second.look()
        self.assertEqual(self.keys(2), [first.key, second.key])
        self.assertNotEqual(first.key, second.key)
        self.assertGreaterEqual(len(first.key), 40)
        self.assertNotIn("AML_SECTION_KEY", os.environ)
        self.assertNotIn(first.key, repr(first) + repr(vars(first.running).get("args")))

    def test_it_names_the_list_of_staff(self):
        program = Program(self.folder, sys.executable, staff=self.folder / "list.xlsx")
        self.addCleanup(program.stop)
        program.look()
        self.keys(1)
        for _ in range(100):
            if (self.folder / "staff").exists() and (self.folder / "staff").read_text():
                break
            time.sleep(0.05)
        self.assertEqual((self.folder / "staff").read_text(), str(self.folder / "list.xlsx"))

    def test_it_starts_again_after_it_ended_and_stops_with_this_tool(self):
        program = self.program()
        program.look()
        self.keys(1)
        program.running.kill()
        program.running.wait()
        program.look()
        self.assertEqual(len(self.keys(2)), 2)
        program.stop()
        self.assertIsNotNone(program.running.poll())

    def test_a_folder_that_is_not_there_is_no_end_of_this_tool(self):
        Program(self.folder / "nothing", sys.executable).look()
        Program(self.folder, str(self.folder / "no-python")).look()


class WhenThisToolIsGoneTest(unittest.TestCase):
    def test_the_aml_part_ends_with_it(self):
        """Also when this tool is stopped at once, from outside. Otherwise the old part keeps its port, and the next start gets no answer."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as place:
            folder = Path(place)
            (folder / "part.py").write_text("import os, pathlib, time\npathlib.Path('started').write_text(str(os.getpid()))\nwhile True:\n    pathlib.Path('alive').write_text(str(time.time()))\n    time.sleep(0.05)\n", encoding="utf-8")
            code = f"import sys, time\nsys.path.insert(0, {str(Path(aml_link.__file__).parent.parent)!r})\nfrom app.aml_link import Program\npart = Program({place!r}, module='part')\npart.look()\ntime.sleep(60)"
            tool = subprocess.Popen([sys.executable, "-c", code])
            for _ in range(200):
                if (folder / "started").exists() and (folder / "started").read_text():
                    break
                time.sleep(0.05)
            self.assertTrue((folder / "alive").exists())
            tool.kill()
            tool.wait()
            time.sleep(0.5)
            last = (folder / "alive").stat().st_mtime_ns
            time.sleep(0.5)
            self.assertEqual((folder / "alive").stat().st_mtime_ns, last)


if __name__ == "__main__":
    unittest.main()
