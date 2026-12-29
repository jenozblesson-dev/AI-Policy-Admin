"""who can sign in, and which pages each person can open."""
import unittest

from browser import AppTest, Browser

NO_ACCESS, NOT_THIS_PAGE = "You do not have access to the AML agent.", "You do not have access to this page."
WRONG = "The sign-in name or password is not correct."
AML = {"/", "/clients", "/client/FW1001"}
OPENS = {"amlanalyst": AML, "senioraml": AML | {"/record"}, "mlro": AML | {"/record", "/tests"}, "newbusiness": {"/papers"}}
PAGES = AML | {"/record", "/tests", "/papers"}


class SignIn(AppTest):
    def test_each_person_opens_only_their_own_pages(self):  # ACC-01, C19
        for name in self.passwords:
            if name == "leaver":
                continue
            for path in sorted(PAGES - {"/"} if name == "newbusiness" else PAGES):
                with self.subTest(name=name, page=path):
                    status, page = self.as_(name).get(path)
                    self.assertEqual(status, 200 if path in OPENS.get(name, ()) else 403)
                    if status == 403:
                        self.assertIn(NOT_THIS_PAGE if name in OPENS else NO_ACCESS, page)

    def test_new_business_lands_on_papers_needed(self):
        status, page = self.as_("newbusiness").get("/")
        self.assertEqual(status, 200)
        self.assertIn("<h1>Papers needed</h1>", page)

    def test_nobody_opens_a_page_or_sends_a_form_without_signing_in(self):
        for path in sorted(PAGES):
            self.assertIn("<h1>Sign in</h1>", Browser(self.address).get(path)[1])
        for path in ("/nightly", "/client/FW1001/review", "/client/FW1001/decide", "/away", "/tests"):
            self.assertIn("<h1>Sign in</h1>", Browser(self.address).get(path, {"folder": "data", "answers": "x"})[1])
        self.assertIsNone(self.store.last_review("FW1001", finished=False))

    def test_forms_have_the_same_limits(self):
        for name, path in (("newbusiness", "/nightly"), ("newbusiness", "/client/FW1001/review"), ("newbusiness", "/client/FW1001/decide"), ("analyst", "/nightly"),
                           ("amlanalyst", "/tests"), ("senioraml", "/tests/x/decide"), ("amlanalyst", "/away")):
            with self.subTest(name=name, path=path):
                self.assertEqual(self.as_(name).get(path, {"folder": "data", "answers": "x"})[0], 403)

    def test_the_passwords_are_not_in_any_file(self):  # ACC-02
        self.assertEqual(len(self.passwords), 10)
        kept = b"".join(f.read_bytes() for f in self.folder.rglob("*") if f.is_file())
        self.assertIn(b"amlanalyst", kept)
        for password in self.passwords.values():
            self.assertNotIn(password.encode(), kept)

    def test_the_passwords_are_shown_once(self):
        page = Browser(self.address).get("/set-up", {})[1]
        self.assertIn("<h1>Sign in</h1>", page)
        self.assertNotIn("<code>", page)

    def test_a_closed_account_gets_the_same_message_as_a_wrong_password(self):
        for name, password in (("leaver", self.passwords["leaver"]), ("mlro", "wrong"), ("nobody", "wrong")):
            self.assertIn(WRONG, Browser(self.address).sign_in(name, password)[1])

    def test_five_wrong_passwords_lock_the_account_for_15_minutes(self):  # ACC-05
        browser = Browser(self.address)
        for _ in range(5):
            browser.sign_in("service", "wrong")
        self.assertIn(WRONG, browser.sign_in("service", self.passwords["service"])[1])
        self.clock.now += 15 * 60 + 1
        self.assertIn(NO_ACCESS, browser.sign_in("service", self.passwords["service"])[1])

    def test_30_minutes_without_activity_sign_a_person_out(self):  # ACC-05
        browser = Browser(self.address)
        browser.sign_in("mlro", self.passwords["mlro"])
        self.clock.now += 29 * 60
        self.assertIn("<h1>Work list</h1>", browser.get("/")[1])
        self.clock.now += 29 * 60
        self.assertIn("<h1>Work list</h1>", browser.get("/?refresh=1")[1])  # a page that looks again by itself is not activity
        self.clock.now += 2 * 60
        self.assertIn("<h1>Sign in</h1>", browser.get("/")[1])

    def test_sign_out(self):
        browser = Browser(self.address)
        browser.sign_in("mlro", self.passwords["mlro"])
        browser.get("/sign-out", {})
        self.assertIn("<h1>Sign in</h1>", browser.get("/")[1])


if __name__ == "__main__":
    unittest.main()
