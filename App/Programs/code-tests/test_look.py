"""The one look of all staff tools: the white bar with the search, the menu at the left, one green panel at most, and the steps of a request."""
import re
import unittest

from helpers import AppTest, words
from test_payments import LEADER, PR02, PR05

STYLE_OR_CODE = re.compile(r"\sstyle=|\son\w+=|<style|<script(?! src=)", re.I)


def steps(page):
    """(class, words) of each step of a request."""
    way = re.search(r'<ol class="way">(.*?)</ol>', page, re.S)
    return [(kind, re.sub(r"<[^>]+>", "", line)) for kind, line in re.findall(r'<li(?: class="(\w+)"[^>]*)?>(.*?)</li>', way[1], re.S)] if way else []


class LookTest(AppTest):
    def setUp(self):
        super().setUp()
        self.set_up()

    def request(self, number, name="service"):
        return self.sign_in(name).get(f"/requests/{number}").text

    def test_the_frame(self):
        page = self.sign_in("service").get("/requests").text
        for part in ('<a class="brand" href="/">', '<form class="find" action="/accounts"', '<nav class="menu" id="pages" aria-label="Pages">', '<a href="/requests" aria-current="page">Requests</a>',
                     '<div class="who">Farah Linton<span>Customer Services adviser</span></div>', 'id="open"', '<main id="main" tabindex="-1">'):
            self.assertIn(part, page)
        self.assertRegex(page, r'base\.css"><link rel="stylesheet" href="/static/staff\.css"><link rel="stylesheet" href="/static/core\.css">')

    def test_a_person_without_client_data_has_no_search(self):
        page = self.sign_in("marketing").get("/").text
        self.assertNotIn('class="find"', page)
        self.assertIn('class="menu"', page)

    def test_the_search_finds_a_request_too(self):
        number = self.tool.requests.enter("service", **PR05)
        browser = self.sign_in("service")
        for typed in (number, f" {number.lower()} "):
            answer = browser.get("/accounts", params={"find": typed}, follow_redirects=False)
            self.assertEqual((answer.status_code, answer.headers["location"]), (303, f"/requests/{number}"))
        self.assertIn("I can't find this", words(browser.get("/accounts?find=W999")))
        self.assertIn('value="Colwell"', browser.get("/accounts?find=Colwell").text)

    def test_home_greets_and_shows_the_first_thing_in_the_panel(self):
        self.tool.requests.enter("service", **PR05)
        page = self.sign_in("teamleader").get("/").text
        self.assertIn('<h1>Good day, Maren</h1>\n<p class="note">Monday 4 January 2027</p>', page)
        panel = re.search(r'<section class="green">(.*?)</section>', page, re.S)[1]
        self.assertIn("Needs you", panel)
        self.assertEqual(panel.count('class="button"'), 1)

    def test_home_without_anything_to_do_has_no_panel(self):
        for name, said in (("complaints", "Nothing at the moment."), ("dpo", "one client at a time")):
            page = self.sign_in(name).get("/")
            self.assertNotIn('class="green"', page.text)
            self.assertIn(said, words(page))

    def test_the_steps_of_a_request(self):
        number = self.tool.requests.enter("service", **PR05)
        first = steps(self.request(number))
        self.assertEqual([kind for kind, _ in first], ["done", "now", "", ""])
        self.assertIn("4 January 2027", first[0][1])
        self.assertEqual([line for _, line in first[1:]], ["Ready to approve", "Approved", "Paid to the account ending 3352"])
        self.tool.approvals.approve(number, *LEADER)
        self.assertEqual([(kind, line.split(",")[0]) for kind, line in steps(self.request(number))][1:],
                         [("done", "Approved by the Customer Services team leader"), ("now", "With Payments"), ("", "Paid to the account ending 3352")])

    def test_the_panel_of_a_request_names_the_client_the_amount_and_the_stage(self):
        number = self.tool.requests.enter("service", **PR05)
        page = self.request(number)
        panel = words(re.search(r'<section class="green">(.*?)</section>', page, re.S)[1])
        for part in (f"Request {number}", "Sir Alastair Penhallow", "10,000.00 pounds", "Ready to approve", "18 January 2027"):
            self.assertIn(part, panel)
        self.assertEqual(page.count("<h1"), 1)

    def test_a_request_on_hold_has_the_same_look_and_only_the_known_words(self):
        number = self.tool.requests.enter("service", **PR05)
        before = self.request(number)
        self.tool.stops.set("FW1009", "mlro", payments=True, charges=True)
        page = self.request(number)
        self.assertEqual([kind for kind, _ in steps(page)], [kind for kind, _ in steps(before)])
        self.assertEqual(steps(page)[1][1], "On hold")
        kinds = lambda html: set(re.findall(r'class="([^"]+)"', html))
        self.assertLessEqual(kinds(page) - kinds(before), {"mark no", "mark wait"})

    def test_one_panel_at_most_and_no_look_or_code_inside_a_page(self):
        self.tool.approvals.approve(self.tool.requests.enter("service", **PR05), *LEADER)
        self.tool.requests.enter("service", **PR02)
        for name in ("service", "teamleader", "payments", "headcompliance"):
            browser = self.sign_in(name)
            links = {"/", "/approvals", *re.findall(r'<a href="(/[^"]*)"', browser.get("/").text), "/requests/W022", "/requests/W023", "/accounts/AC1009-1"}
            for address in sorted(links):
                page = browser.get(address)
                with self.subTest(name=name, address=address):
                    self.assertLessEqual(page.text.count('class="green"'), 1)
                    self.assertNotRegex(page.text, STYLE_OR_CODE)
                    self.assertEqual(page.text.count("<h1"), 1)

    def test_the_sign_in_page_says_what_the_tool_is_for(self):
        self.assertIn('<div class="hello"><h2>Every account, request and charge in one place</h2></div>', self.browser().get("/sign-in").text)


if __name__ == "__main__":
    unittest.main()
