"""signing in follows the same rules as in the CRM."""
import re
import unittest

from easy_passwords import make_easy
from helpers import PROJECT, AppTest

from app.main import staff_file
from app.accounts import staff_list

SIGNED_IN = "Sign out"
REFUSED = "The sign-in name or password is not correct."


class SignInTest(AppTest):
    def test_the_21_accounts_can_sign_in_except_the_closed_one(self):
        self.set_up()
        staff = staff_list(staff_file())
        self.assertEqual(len(staff), 21)
        for name, _, _, _, status in staff:
            page = self.browser().post("/sign-in", data={"name": name, "password": self.passwords[name]}).text
            with self.subTest(name):
                self.assertEqual((SIGNED_IN in page, REFUSED in page), (status == "Active", status != "Active"))

    def test_the_message_does_not_say_what_was_wrong(self):
        self.set_up()
        wrong = [("leaver", self.passwords["leaver"]), ("service", "wrong"), ("nobody", "wrong"), ("", "")]
        pages = {self.browser().post("/sign-in", data={"name": n, "password": p}).text for n, p in wrong}
        self.assertEqual(len(pages), 1)
        self.assertIn("The sign-in name or password is not correct.", pages.pop())

    def test_nothing_opens_without_signing_in(self):
        self.set_up()
        for address in ("/", "/accounts", "/accounts/AC1001-1"):
            answer = self.browser().get(address, follow_redirects=False)
            self.assertEqual((answer.status_code, answer.headers["location"]), (303, "/sign-in"), address)

    def test_five_wrong_passwords_lock_the_account_for_15_minutes(self):
        self.set_up()
        right = {"name": "service", "password": self.passwords["service"]}
        for _ in range(5):
            self.browser().post("/sign-in", data=right | {"password": "wrong"})
        self.assertIn(REFUSED, self.browser().post("/sign-in", data=right).text)
        self.seconds += 15 * 60 - 1
        self.assertIn(REFUSED, self.browser().post("/sign-in", data=right).text)
        self.seconds += 2
        self.assertIn(SIGNED_IN, self.browser().post("/sign-in", data=right).text)

    def test_30_minutes_without_activity_signs_the_person_out(self):
        browser = self.sign_in("service")
        self.seconds += 30 * 60
        self.assertIn(SIGNED_IN, browser.get("/").text)
        self.seconds += 30 * 60 + 1
        self.assertNotIn(SIGNED_IN, browser.get("/").text)

    def test_sign_out_ends_it_at_once(self):
        browser = self.sign_in("service")
        browser.post("/sign-out")
        self.assertNotIn(SIGNED_IN, browser.get("/accounts").text)

    def test_passwords_are_shown_once_and_no_file_holds_one(self):
        self.set_up()
        self.assertNotIn("<code>", self.browser().post("/set-up").text)
        files = [file.read_bytes() for file in self.folder.rglob("*") if file.is_file()]
        for name, password in self.passwords.items():
            self.assertFalse(any(password.encode() in file for file in files), name)

    def test_easy_passwords_for_the_made_up_accounts(self):
        """The same in all apps. A closed account still cannot sign in."""
        for _ in range(2):  # without accounts, and with them
            self.assertEqual(len(make_easy(self.staff)), 21)
            self.assertEqual(self.staff.sign_in("service", "service")["name"], "service")
        self.assertIsNone(self.staff.sign_in("leaver", "leaver"))
        self.assertIn(REFUSED, self.browser().post("/sign-in", data={"name": "leaver", "password": "leaver"}).text)
        self.assertIn(SIGNED_IN, self.browser().post("/sign-in", data={"name": "service", "password": "service"}).text)

class SignInPageTest(AppTest):
    """The one sign-in page of all tools."""
    def setUp(self):
        super().setUp()
        self.set_up()

    def test_the_page_has_the_name_of_the_tool_and_loads_only_its_own_look(self):
        answer = self.browser().get("/sign-in")
        page = answer.text
        self.assertIn("<title>Sign in - Policy admin</title>", page)
        self.assertIn("<h1>Policy admin</h1>", page)
        self.assertEqual(re.findall(r'(?:href|src)="([^"]+)"', page), ["/static/sign-in.css", "/static/logo-green.svg", "/static/sign-in.js"])
        for address in ("/static/sign-in.css", "/static/logo-green.svg", "/static/sign-in.js"):
            self.assertEqual(self.browser().get(address).status_code, 200)
        self.assertNotRegex(page, r"(?i)TOOL NAME|staff|client|\bstyle=|<!--|\{")
        self.assertNotIn('role="alert"', page)
        self.assertIn('<form class="leaf" method="post" action="/sign-in">', page)

    def test_the_same_name_stands_in_the_header_of_every_page(self):
        page = self.sign_in("service").get("/").text
        self.assertIn("<strong>Fernhaven Wealth</strong><span>Policy admin</span>", page)

    def test_a_wrong_try_shows_the_orange_message_above_the_fields(self):
        page = self.browser().post("/sign-in", data={"name": "<b>service", "password": "wrong"}).text
        self.assertIn(f'<p class="wrong" role="alert">{REFUSED}', page)
        self.assertLess(page.index("wrong"), page.index('name="name"'))
        self.assertNotIn("<b>", page)


if __name__ == "__main__":
    unittest.main()
