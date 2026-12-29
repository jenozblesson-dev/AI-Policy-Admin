"""RUN-07: every page can be used with the keyboard only, and colour is never the only sign. These tests read the code of each page.
Pressing the Tab key in a real browser was done as well."""
import re
import unittest
from html.parser import HTMLParser

from helpers import PROJECT, AppTest
from test_payments import HOLLIS, LEADER, PR02, PR04, PR05, PR12

BY_ITSELF = {"a", "button", "input", "select", "textarea", "summary"}  # a browser stops at these with the Tab key


class Page(HTMLParser):
    """Collects what somebody without a mouse could not use, or could not understand."""
    def __init__(self, html):
        super().__init__()
        self.wrong, self.open, self.fields, self.labelled, self.buttons, self.marks = [], [], [], set(), 0, []
        self.feed(html)
        self.wrong += [f"no label: {name}" for name, inside, given in self.fields if not inside and given not in self.labelled]

    def handle_starttag(self, tag, given):
        given = dict(given)
        self.wrong += [f"only with a mouse: {tag} {name}" for name in given if name.startswith("on")]
        if given.get("tabindex", "0") != "0" and (tag, given["tabindex"]) != ("main", "-1"):  # "Go to the content" goes there
            self.wrong.append(f"other order of the Tab key: {tag}")
        if tag == "a" and not given.get("href"):
            self.wrong.append("a link without an address")
        if "tabindex" in given and tag not in (*BY_ITSELF, "main") and not given.get("aria-label"):
            self.wrong.append(f"a stop without a name: {tag}")
        if tag == "label" and given.get("for"):
            self.labelled.add(given["for"])
        if tag in ("input", "select", "textarea") and given.get("type") != "hidden":
            self.fields.append((given.get("name"), "label" in self.open or "aria-label" in given, given.get("id")))
        self.buttons += tag == "button"
        if "mark" in given.get("class", "").split():
            self.marks.append("")
            tag = "mark"
        if tag not in ("input", "meta", "link", "br", "img", "hr"):
            self.open.append(tag)

    def handle_endtag(self, tag):
        if self.open:
            self.open.pop()

    def handle_data(self, words):
        if "mark" in self.open:
            self.marks[-1] += words.strip()


class KeyboardTest(AppTest):
    def setUp(self):
        super().setUp()
        requests, approvals = self.tool.requests, self.tool.approvals
        self.ready, self.second = requests.enter("service", **PR02), requests.enter("service", **PR04)
        self.pension, self.new_bank = requests.enter("service", **PR05 | {"identity_passed": False}), requests.enter("service", **PR12)
        approvals.approve(self.second, *LEADER)
        paid = requests.enter("service", **PR04 | {"client_id": "FW1004", "asker": "Owen Prytherch"})
        approvals.approve(paid, *LEADER)
        self.tool.payments.sent(approvals.approve(paid, *HOLLIS), "payments")

    def pages(self):
        """(sign-in name, address, page) for everything that somebody can open from the tabs and the links."""
        for name in ("service", "teamleader", "payments", "headservice", "headcompliance", "mlro", "dpo", "complaints"):
            browser, waiting, seen = self.sign_in(name), ["/"], set()
            while waiting:
                address = waiting.pop(0)
                kind = re.sub(r"\d+", "0", address.split("?")[0])
                few = sum(re.sub(r"\d+", "0", one.split("?")[0]) == kind for one in seen) < 4  # four pages of a kind are enough
                if address in seen or not few:
                    continue
                seen.add(address)
                page = browser.get(address)
                yield name, address, page
                waiting += [one.replace("&amp;", "&") for one in re.findall(r'<a [^>]*href="(/[^"]*)"', page.text)]

    def test_run07_every_page_works_without_a_mouse(self):
        count, kinds = 0, set()
        for name, address, page in self.pages():
            with self.subTest(name=name, address=address):
                self.assertEqual(page.status_code, 403 if address == "/aml" and name != "mlro" else 200)  # locked, and still a whole page
                found = Page(page.text)
                self.assertEqual(found.wrong, [])
                self.assertEqual([mark for mark in found.marks if not mark], [])
                self.assertIn('<a class="skip" href="#main">', page.text)
            count, kinds = count + 1, kinds | {address.strip("/").split("/")[0].split("?")[0]}
        self.assertGreater(count, 60)
        self.assertLessEqual({"accounts", "requests", "approvals", "payments", "charges", "mistakes", "money-in", "stops", "done", "messages", "tests", "record"}, kinds)

    def test_the_page_approvals_has_its_buttons(self):
        found = Page(self.sign_in("teamleader").get("/approvals").text)
        self.assertEqual(found.wrong, [])
        self.assertGreaterEqual(found.buttons, 3)

    def test_the_place_of_the_keyboard_can_be_seen(self):
        looks = "".join((PROJECT / "app" / "static" / name).read_text(encoding="utf-8") for name in ("base.css", "core.css"))
        self.assertIn(":focus-visible{outline:3px solid", looks)
        self.assertNotRegex(looks, r"outline:\s*(none|0)")

    def test_what_a_mouse_needs_is_found(self):
        self.assertEqual(Page('<div onclick="x">Pay</div><a>Go</a><p tabindex="3">x</p><input name="sum"><label>Sum<input name="right"></label>').wrong,
                         ["only with a mouse: div onclick", "a link without an address", "other order of the Tab key: p", "a stop without a name: p", "no label: sum"])
        self.assertEqual(Page('<span class="mark no"></span><span class="mark yes">Passed</span>').marks, ["", "Passed"])


if __name__ == "__main__":
    unittest.main()
