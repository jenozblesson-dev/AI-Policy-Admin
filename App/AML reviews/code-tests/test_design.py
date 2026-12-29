"""the finished pages. The keyboard itself is checked in a browser."""
import re
import unittest

from browser import AppTest, Browser

MADE_UP = "Made-up data. Not for checking real people."
BY_AGENT = '<span class="by-agent">Suggested by the agent</span>'
REASON = "Everything was checked against the papers."


class Design(AppTest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.store.set_automatic(False, "A test")
        for client in ("FW1003", "FW1021", "FW1022", "FW1027"):
            cls.reviewed(cls, client, "senioraml")

    def page(self, client, name="mlro"):
        return self.as_(name).get(f"/client/{client}")[1]

    def proof(self, page, words):
        """The address of the first piece of evidence with these words."""
        return next(address for address, text in re.findall(r'<a class="proof" href="([^"]+)">(.*?)</a>', page) if words in text)

    def test_the_header_is_the_one_of_all_staff_tools(self):
        for page in (self.page("FW1027"), Browser(self.address).get("/sign-in")[1]):
            header = page[page.index("<header>"):page.index("</header>")]
            for text in ('<a class="brand" href="/"><span class="logo"><svg ', 'focusable="false"', "<strong>Fernhaven Wealth</strong>", "<span>AML agent</span>"):
                self.assertIn(text, header)
            self.assertNotIn("<script", header)
            self.assertNotIn("<metadata", header)

    def test_the_order_of_the_review_page(self):  # SCR-01
        page = self.page("FW1027")
        places = [page.index(f"<h2>{title}</h2>") for title in ("Summary", "Problems first", "Full report", "Steps taken", "Decision")]
        self.assertEqual(places, sorted(places))
        problems = page[places[1]:places[2]]
        for missing in self.store.last_review("FW1027")["state"]["fixed"]["missing"]:
            self.assertIn(missing, problems)
        self.assertEqual(len(self.store.last_review("FW1027")["state"]["fixed"]["missing"]), 5)

    def test_the_panel_shows_the_paper_with_the_exact_line(self):  # SCR-02
        status, panel = self.as_("mlro").get(self.proof(self.page("FW1021"), "Simon Brackenfold 70%"))
        self.assertEqual(status, 200)
        for text in ("D2057 List of owners.pdf", '<mark>Simon Brackenfold 70%</mark>', "Ruth Brackenfold 30%"):
            self.assertIn(text, panel)

    def test_the_panel_names_the_version_of_a_rule(self):
        page = self.page("FW1021")
        address = next(a for a, text in re.findall(r'<a class="proof" href="([^"]+)">(.*?)</a>', page) if text.startswith("Document 17"))
        panel = self.as_("mlro").get(address)[1]
        self.assertIn("version 7", panel)
        self.assertIn("<mark>", panel)

    def test_every_piece_of_evidence_opens(self):
        for client in ("FW1003", "FW1027"):
            links = re.findall(r'<a class="proof" href="([^"]+)">', self.page(client))
            self.assertTrue(links)
            for address in set(links):
                status, panel = self.as_("mlro").get(address)
                self.assertEqual(status, 200, address)
                self.assertIn("<h1>", panel)

    def test_who_can_open_evidence(self):
        address = self.proof(self.page("FW1021"), "Simon Brackenfold 70%")
        self.assertEqual(self.as_("newbusiness").get(address)[0], 403)
        self.assertIn("Sign in", Browser(self.address).get(address)[1])
        self.assertEqual(self.as_("mlro").get(address.replace("FW1021", "FW1022"))[0], 404)
        self.assertEqual(self.as_("mlro").get(re.sub(r"\d+$", "9999", address))[0], 404)

    def test_the_mark_until_a_person_decides(self):  # SCR-03
        page = self.page("FW1022")
        self.assertIn(f"Suggested rating: Standard {BY_AGENT}", page)
        self.assertRegex(page, r"Source of wealth: Partly clear\. Judged by a person at the last review on 12 August 2026\.(?! <span)")
        row = self.store.last_review("FW1003")
        self.assertIn(BY_AGENT, self.page("FW1003"))
        self.as_("mlro").get("/client/FW1003/decide", {"review": row["id"], "seen": 0, "changes": 0, "choice": "approve", "reason": REASON})
        page = self.page("FW1003")
        self.assertIn("Status: Approved", page)
        self.assertNotIn(BY_AGENT, page)

    def test_the_line_about_made_up_data(self):  # SCR-04
        pages = [Browser(self.address).get("/sign-in"), self.as_("newbusiness").get("/papers"), self.as_("newbusiness").get("/papers/FW1027"), self.as_("newbusiness").get("/record")]
        pages += [self.as_("mlro").get(path) for path in ("/", "/clients", "/client/FW1022", "/client/FW1001", "/record", "/tests", "/client/FW9999", self.proof(self.page("FW1021"), "70%"))]
        for number, (_, page) in enumerate(pages):
            with self.subTest(number=number):
                self.assertEqual(page.count(MADE_UP), 1)

    def test_the_design_of_all_staff_tools(self):
        page = self.as_("mlro").get("/")[1]
        for text in ("<strong>Fernhaven Wealth</strong>", "AML agent", 'aria-current="page">Work list', "--main:#1f5b3f", 'name="viewport"'):
            self.assertIn(text, page)
        self.assertNotRegex(page, r'(?:src|href)="https?:')  # nothing comes from the internet

    def test_the_page_says_when_the_model_is_not_ready(self):
        from app import workpage
        told = "The AI model gemma4:e4b is not ready, so no review can start. Please open Ollama"
        self.assertIn(told, workpage.work_page(self.store, [], name="mlro", model_runs=False))
        self.assertNotIn(told, self.as_("mlro").get("/")[1])

    def test_everything_can_be_reached_with_the_keyboard(self):  # SCR-05
        for path in ("/", "/client/FW1022", "/clients", "/tests"):
            page = self.as_("mlro").get(path)[1]
            self.assertNotRegex(page, r'tabindex="[1-9]')
            self.assertNotRegex(page, r"<(?:div|span|td|tr|li)[^>]*onclick")
            self.assertIn(":focus-visible{outline:3px", page)


if __name__ == "__main__":
    unittest.main()
