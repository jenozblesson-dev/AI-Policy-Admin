"""The AML part behind the section "AML reviews" of the policy admin system: the key, who asks, the addresses under /aml, and "payments stopped: yes or no"."""
import json
import logging
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from base64 import b64encode
from contextlib import closing
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

import uvicorn

from browser import AppTest
from helpers import PROJECT
from right_details import stand_in
from app import main, reset, section

KEY = "a-key-for-the-code-tests"
LOCKED = "AML information is not shown here. If you need it, phone the Money Laundering Reporting Officer on extension 4310."
MATCH = "FW1006"  # a possible sanctions match
CLOSED_COMPANY = "FW1034"


class _Stay(HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


class SectionTest(AppTest):
    """The same app as in the other tests, with the section in front of it, on a port of its own."""

    @classmethod
    def staff_file(cls):
        return main.STAFF

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        app = section.create(KEY, cls.source, cls.folder / "aml.db", cls.folder / "tests", cls.staff_file(), ask=stand_in, is_running=lambda: True, clock=cls.clock)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        while not server.started:
            time.sleep(0.02)
        cls.behind = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
        cls.addClassCleanup(thread.join, 10)
        cls.addClassCleanup(setattr, server, "should_exit", True)

    def ask(self, path, person="mlro", key=KEY, data=None, frame=None):
        """The status, the text and the headers of one answer. A redirect is not followed."""
        headers = {name: value for name, value in (("X-Section-Key", key), ("X-Person", person)) if value is not None}
        if frame is not None:
            headers["X-Frame"] = b64encode(json.dumps(frame).encode()).decode()
        try:
            answer = build_opener(_Stay).open(Request(self.behind + path, urlencode(data).encode() if data is not None else None, headers), timeout=30)
        except HTTPError as error:
            answer = error
        with answer:
            return answer.status, answer.read().decode("utf-8"), answer.headers


class TheKey(SectionTest):
    PATHS = ("/aml/", "/aml/clients", "/aml/client/FW1006", "/aml/papers", "/aml/record", "/aml/tests", "/aml-link/stopped", "/aml/nothing", "/", "/sign-in", "/aml/sign-in", "/aml/set-up")

    def test_without_the_right_key_every_address_gives_the_same_answer(self):
        answers = {self.ask(path, key=key)[:2] for path in self.PATHS for key in (None, "", "wrong", KEY + "x", KEY[:-1])}
        self.assertEqual(answers, {(403, LOCKED)})

    def test_a_form_without_the_key_changes_nothing(self):
        self.assertEqual(self.ask("/aml/client/FW1001/review", key="wrong", data={})[0], 403)
        self.assertIsNone(self.store.last_review("FW1001", finished=False))

    def test_there_is_no_sign_in_of_its_own(self):
        for path in ("/aml/sign-in", "/aml/set-up", "/aml/sign-out"):
            self.assertEqual(self.ask(path)[0], 404, path)
            self.assertEqual(self.ask(path, data={"name": "mlro", "password": "x"})[0], 404, path)

    def test_the_program_does_not_start_without_a_key(self):
        surroundings = {name: value for name, value in os.environ.items() if name != "AML_SECTION_KEY"}
        for key in (None, "", "short"):
            done = subprocess.run([sys.executable, "-X", "utf8", "-m", "app.section"], cwd=PROJECT, env=surroundings | ({"AML_SECTION_KEY": key} if key is not None else {}), capture_output=True, text=True, timeout=60)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("AML_SECTION_KEY", done.stderr)


class WhoAsks(SectionTest):
    def test_each_person_opens_only_their_own_pages(self):
        aml = {"/", "/clients", "/client/FW1001"}
        opens = {"amlanalyst": aml, "senioraml": aml | {"/record"}, "mlro": aml | {"/record", "/tests"}, "newbusiness": {"/papers"}}
        for name in [*self.passwords, "nobody", "", None]:
            for path in sorted(aml | {"/record", "/tests", "/papers"}):
                with self.subTest(name=name, page=path):
                    status, page, _ = self.ask("/aml" + path, name)
                    if name == "newbusiness" and path == "/":
                        self.assertEqual(status, 303)
                    else:
                        self.assertEqual(status, 200 if path in opens.get(name, ()) else 403)
                    if name not in opens:
                        self.assertEqual(page, LOCKED)

    def test_a_cookie_of_the_old_sign_in_does_not_count(self):
        self.as_("mlro")
        self.assertEqual(self.ask("/aml/", person=None)[:2], (403, LOCKED))

    def test_a_decision_is_saved_under_the_person_who_asks(self):
        self.reviewed("FW1005", "senioraml")
        self.assertEqual(self.ask("/aml/away", "mlro", data={"away": "yes"})[0], 303)
        self.addCleanup(self.store.set_mlro_away, False, "test")
        self.assertIn("(mlro)", str(self.store.record()[-1]))


class TheAddresses(SectionTest):
    def test_every_link_and_form_stays_in_the_section(self):
        self.reviewed("FW1005", "amlanalyst")
        for path in ("/aml/", "/aml/clients", "/aml/client/FW1005", "/aml/record", "/aml/tests"):
            page = self.ask(path)[1]
            addresses = set(re.findall(r'(?:href|action|src)="(/[^"]*)"', page)) - {"/", "/aml"}  # the policy admin system, and the section
            self.assertTrue(addresses, path)
            self.assertEqual({a for a in addresses if not a.startswith("/aml/")}, set(), path)

    def test_a_form_leads_back_into_the_section(self):
        status, _, headers = self.ask("/aml/nightly", data={})
        self.assertEqual((status, headers["Location"]), (303, "/aml/"))

    def test_the_page_says_where_the_person_is_and_leads_back(self):
        page = self.ask("/aml/")[1]
        self.assertIn('<a href="/">Policy admin</a>', page)
        self.assertNotIn("AML agent", page.split("<body>")[1])
        self.assertNotIn("Sign out", page)  # a person signs out there

    def test_the_page_stands_in_the_frame_of_the_policy_admin_system(self):
        """Its header and its menu come with the question, and our own pages stand below "AML reviews"."""
        header = '<header><a class="brand" href="/">Their header</a><form method="post" action="/sign-out"></form></header>'
        menu = '<nav class="menu"><a href="/">Home</a><a href="/aml" aria-current="page">AML reviews</a><a href="/done">Done</a></nav>'
        page = self.ask("/aml/clients", frame={"header": header, "menu": menu})[1]
        self.assertEqual(page.count("<header>"), 1)
        self.assertIn(header, page)
        self.assertIn('<a href="/">Home</a><a href="/aml" aria-current="true">AML reviews</a><div class="under"><a href="/aml/">Work list</a><a href="/aml/clients" aria-current="page">Find a client</a>', page)
        self.assertIn('</div><a href="/done">Done</a></nav>', page)

    def test_the_page_of_one_client_marks_its_line_in_the_menu(self):
        for person, path, line in (("mlro", "/aml/client/FW1006", '<a href="/aml/clients" aria-current="page">Find a client'), ("newbusiness", "/aml/papers/FW1002", '<a href="/aml/papers" aria-current="page">Papers needed')):
            self.assertIn(line, self.ask(path, person)[1])

    def test_a_frame_that_is_not_clear_is_left_out(self):
        for given in ("no code", {}, {"header": "x"}, []):
            status, page, _ = self.ask("/aml/", frame=given)
            self.assertEqual(status, 200)
            self.assertIn('<a href="/">Policy admin</a>', page)

    def test_no_page_is_kept_by_the_browser(self):
        for path in ("/aml/", "/aml/client/FW1006", "/aml/nothing", "/aml-link/stopped"):
            self.assertEqual(self.ask(path)[2]["Cache-Control"], "no-store", path)

    def test_the_app_alone_is_as_before(self):
        page = self.as_("mlro").get("/")[1]
        self.assertNotIn("/aml", page)
        self.assertIn("<span>AML agent</span>", page)


class PaymentsStopped(SectionTest):
    def answer(self):
        status, text, _ = self.ask("/aml-link/stopped", person=None)
        self.assertEqual(status, 200)
        return json.loads(text)

    def stopped(self, client):
        answer = self.answer()
        self.assertIn(client, answer["known"])
        return client in answer["stopped"]

    def test_the_answer_has_only_client_numbers(self):
        answer = self.answer()
        self.assertEqual(list(answer), ["stopped", "known"])  # no reason, name or date
        self.assertEqual(answer["known"], [f"FW{1000 + n}" for n in range(1, 35)])
        self.assertEqual(answer["stopped"], ["FW1006", "FW1008", "FW1024", "FW1034"])

    def test_when_one_client_cannot_be_read_there_is_an_error_and_never_a_shorter_list(self):
        first = section.checks.register_status
        self.addCleanup(setattr, section.checks, "register_status", first)

        def broken(client, *more):
            if client["id"] == "FW1020":
                raise OSError("The file cannot be read")
            return first(client, *more)
        section.checks.register_status = broken
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        status, text, _ = self.ask("/aml-link/stopped", person=None)
        self.assertEqual(status, 500)
        self.assertNotIn("FW", text)

    def test_a_possible_sanctions_match_stops_before_anybody_reviewed_it(self):
        self.assertIs(self.stopped(MATCH), True)

    def test_a_client_without_a_match_is_not_stopped(self):
        self.assertIs(self.stopped("FW1001"), False)

    def test_a_possible_match_with_the_list_of_politicians_does_not_stop(self):
        self.assertIs(self.stopped("FW1009"), False)

    def test_a_closed_company_is_stopped(self):
        self.assertIs(self.stopped(CLOSED_COMPANY), True)

    def test_the_answer_takes_no_form(self):
        self.assertEqual(self.ask("/aml-link/stopped", person=None, data={})[0], 405)

    def test_only_the_marking_of_the_mlro_ends_the_stop(self):
        number = self.reviewed(MATCH, "amlanalyst")
        form = {"review": number, "changes": 0, "what": "match:0", "to": "false match", "reason": "Another date of birth on the passport."}
        self.ask(f"/aml/client/{MATCH}/change", "senioraml", data=form)
        self.assertIs(self.stopped(MATCH), True)
        self.ask(f"/aml/client/{MATCH}/decide", "mlro", data={"review": number, "changes": 0, "seen": 0, "choice": "ask", "reason": "Please send the passport again."})
        self.assertIs(self.stopped(MATCH), True)  # asking for more does not end it
        self.ask(f"/aml/client/{MATCH}/change", "mlro", data=form)
        self.assertIs(self.stopped(MATCH), False)

    def tearDown(self):
        """The marks of one test do not count in the next one."""
        with closing(sqlite3.connect(self.store.file)) as db, db:
            db.execute("DELETE FROM match_marks")


class OnlyOneAtATime(unittest.TestCase):
    """The app alone and the section use the same data file, so only one of them may run. The reset waits for both."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.database = Path(temp.name) / "aml.db"
        for patch in (mock.patch.object(main, "DATABASE", self.database), mock.patch("uvicorn.run", self.runs), mock.patch.object(main, "_every_day"), mock.patch.dict(os.environ, AML_SECTION_KEY=KEY)):
            patch.start()
            self.addCleanup(patch.stop)
        self.ran = []

    def runs(self, app, **more):
        """In place of the real server: while one runs, neither of the two can start, and the reset does nothing."""
        self.ran.append(more["port"])
        self.assertNotIn("AML_SECTION_KEY", os.environ if more["port"] == section.PORT else {})
        for start_it in (main.serve, section.serve):
            with mock.patch.dict(os.environ, AML_SECTION_KEY=KEY), self.assertRaises(SystemExit) as why:
                start_it()
            self.assertIn("already open", str(why.exception))
        said = []
        reset.main(lambda: False, lambda question: self.fail("the reset went on"), said.append)
        self.assertEqual(said, [reset.OPEN])

    def test_the_app_alone(self):
        main.serve()
        main.serve()  # after it ended, it can start again
        self.assertEqual(self.ran, [main.PORT, main.PORT])

    def test_the_section(self):
        section.serve()
        main.serve()
        self.assertEqual(self.ran, [section.PORT, main.PORT])


if __name__ == "__main__":
    unittest.main()
