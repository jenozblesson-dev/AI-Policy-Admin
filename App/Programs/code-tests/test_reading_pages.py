"""a pasted text or a scan, what the AI read beside the words of the client, the correction, and the short form."""
import unittest

from helpers import AppTest, notes_confirm, words
from pretend_model import PretendModel
from test_reading import PR02, PR12, SAYS_02, SAYS_12, ScanTest, SignsTest

from app import accounts, main
from app.practice_scan import scan_of


class ReadingApp(AppTest):
    def start(self):
        self.model = PretendModel()
        self.open(clock=lambda: self.now, model=self.model)
        self.staff = accounts.Accounts(self.folder / "accounts.sqlite", clock=lambda: self.seconds)
        self.app = main.create_app(self.tool, self.staff, seconds=lambda: self.seconds)

    def paste(self, browser, text, says, how="phone", sender="", look=True, files=None):
        self.model.says = says
        answer = browser.post("/requests/from-text", data={"how": how, "sender": sender, "words": text}, files=files, follow_redirects=False)
        self.assertEqual(answer.status_code, 303, words(answer))
        if look:
            self.tool.reading.look()
        return answer.headers["location"]


class ReadingPagesTest(ReadingApp):
    def setUp(self):
        super().setUp()
        notes_confirm(self)

    def test_a_pasted_note(self):
        browser = self.sign_in("service")
        self.assertIn("Let the AI fill it in", words(browser.get("/requests/new")))
        address = self.paste(browser, PR02, SAYS_02)
        page = words(browser.get(address))
        for text in ("What the AI read", "Amount 2500", "Who asks priya nambiar", "Client confirmed passed security", "Ready to approve", "Correct what the AI read", "Throw the reading away"):
            self.assertIn(text, page)

    def test_while_the_ai_reads(self):
        browser = self.sign_in("service")
        address = self.paste(browser, PR02, SAYS_02, look=False)
        page = words(browser.get(address))
        for text in ("New", "The AI is reading these words", "Look again", "Fill in the short form"):
            self.assertIn(text, page)
        self.assertNotIn("W022", words(browser.get("/")))
        self.assertIn("Not read yet", words(browser.get("/requests")))

    def test_the_ai_is_not_running(self):
        self.model.stopped = True
        browser = self.sign_in("service")
        address = self.paste(browser, PR02, SAYS_02)
        self.assertIn("The AI is not running. Fill in requests with the short form. Sums, checks, approvals and charges go on.", words(browser.get(address)))
        self.assertIn("The AI is not running", words(browser.get("/requests/new")))
        self.assertIn("W022 Please fill in the short form", words(browser.get("/")))
        form = browser.get(f"{address}/short-form")
        self.assertIn(PR02, words(form))
        chosen = browser.get(f"{address}/short-form", params={"client": "FW2001"})
        self.assertIn("Priya Nambiar", words(chosen))
        browser.post(f"{address}/short-form", data={"client": "FW2001", "asker": "Priya Nambiar", "amount": "2,500", "bank": "held", "identity": "yes"})
        page = words(browser.get(address))
        self.assertIn("Ready to approve", page)
        self.assertNotIn("What the AI read", page)

    def test_the_switch_is_off(self):
        self.tool.switches.turn_off("Reading requests", "teamleader", "Customer Services team leader")
        browser = self.sign_in("service")
        self.assertIn("Reading requests is switched off", words(browser.get("/requests/new")))
        address = self.paste(browser, PR02, SAYS_02)
        self.assertIn("Fill in the short form", words(browser.get(address)))

    def test_a_correction(self):
        browser = self.sign_in("service")
        address = self.paste(browser, PR02, SAYS_02)
        form = browser.get(f"{address}/short-form")
        self.assertIn('value="2,500.00"', form.text)
        self.assertRegex(form.text, r'name="identity" value="yes" checked')
        self.seconds += 40
        browser.post(f"{address}/short-form", data={"client": "FW2001", "asker": "Priya Nambiar", "amount": "2400", "bank": "as it is", "identity": "yes"})
        page = words(browser.get(address))
        self.assertIn("2,400.00", page)
        self.assertIn("Corrected by service: amount to 2,400.00.", page)

    def test_a_correction_with_nothing_changed(self):
        browser = self.sign_in("service")
        address = self.paste(browser, PR12, SAYS_12)
        browser.post(f"{address}/short-form", data={"client": "FW1013", "asker": "Peter Wanjala", "amount": "5,000.00", "bank": "as it is", "identity": "yes"})
        page = words(browser.get(address))
        self.assertNotIn("Corrected by", page)
        self.assertIn("ends in 1516", page)

    def test_the_right_client_in_the_correction(self):
        browser = self.sign_in("service")
        address = self.paste(browser, PR02, SAYS_02)
        form = browser.get(f"{address}/short-form", params={"client": "FW1002"})
        self.assertIn("Daniel Oduya", words(form))
        browser.post(f"{address}/short-form", data={"client": "FW1002", "asker": "Daniel Oduya", "amount": "2500", "bank": "as it is", "identity": "yes"})
        self.assertIn("client to FW1002, who asks to Daniel Oduya", words(browser.get(address)))

    def test_thrown_away(self):
        browser = self.sign_in("service")
        address = self.paste(browser, PR02, SAYS_02)
        browser.post(f"{address}/throw-away")
        page = words(browser.get(address))
        self.assertNotIn("What the AI read", page)
        self.assertIn("Fill in the short form", page)
        self.assertIn("Not used", words(self.sign_in("teamleader").get("/done")))

    def test_words_that_are_not_in_the_text(self):
        browser = self.sign_in("service")
        address = self.paste(browser, PR02, SAYS_02 | {"amount": "9,999"})
        self.assertIn("Left empty, because the text does not say it in these words: Amount.", words(browser.get(address)))

    def test_a_scan(self):
        browser = self.sign_in("service")
        address = self.paste(browser, "", ScanTest.SAYS, "letter", files={"letter": ("letter.png", scan_of(ScanTest.WORDS), "image/png")})
        page = words(browser.get(address))
        self.assertIn("15,000.00", page)
        self.assertIn("sixteen thousand pounds (15,000)", page)

    def test_nothing_was_pasted(self):
        browser = self.sign_in("service")
        answer = browser.post("/requests/from-text", data={"how": "email", "words": " "})
        self.assertIn("Paste the words of the client", words(answer))
        self.assertIn("extension", words(browser.post("/requests/from-text", data={"how": "phone", "words": "I think of money laundering"})))
        self.assertEqual(self.tool.requests.all(old=0), [])

    def test_req11_a_warning_sign_is_first_on_the_page_of_the_team_leader(self):
        service = self.sign_in("service")
        self.paste(service, PR02 + " hello", SAYS_02 | {"asks": None})
        address = self.paste(service, SignsTest.PR22, {"asks": "Ewa Zielony", "everything": "move everything", "warning": "He is waiting"}, "email", "ewa.zielony@mail.example")
        home = self.sign_in("teamleader").get("/").text
        self.assertIn(f'href="{address}"', home.split('class="green"')[1].split("</section>")[0])  # in the green panel, before all others
        self.assertIn("Warning sign", words(self.sign_in("teamleader").get(address)))

    def test_who_may_not_see_it(self):
        address = self.paste(self.sign_in("service"), PR12, SAYS_12 | {"warning": "a NEW account"})
        for name in ("payments", "headcompliance"):
            page = self.sign_in(name).get(address)
            self.assertNotIn("Correct what the AI read", words(page))
            self.assertIn(self.sign_in(name).get(f"{address}/short-form").status_code, (403, 404))
            self.assertIn(self.sign_in(name).post(f"{address}/throw-away").status_code, (403, 404))
            self.assertNotIn("20481516", page.text)
        self.assertIn(self.sign_in("payments").post("/requests/from-text", data={"how": "phone", "words": PR02}).status_code, (403, 404))

    def test_a_short_form_from_the_beginning_shows_no_reading(self):
        browser = self.sign_in("service")
        browser.post("/requests/new", data={"client": "FW2001", "asker": "Priya Nambiar", "how": "phone", "words": "x", "amount": "1", "bank": "held"})
        page = words(browser.get("/requests/W022"))
        self.assertNotIn("the AI", page.split("The 10 checks")[0])
        self.assertIn(browser.get("/requests/W022/short-form").status_code, (404, 409))


class NotePagesTest(ReadingApp):
    """X50 and X51 on the pages."""
    TODAY = "Can I have 500 from my ISA today please. Priya Nambiar"
    TICK = "On the phone: the client gave the full name"

    def test_x57_the_click_is_the_only_way(self):
        """A person confirms a phone note with one click. That is no correction of the AI, so the page that corrects a reading has no tick for it, and a tick that is sent anyway does nothing."""
        browser = self.sign_in("service")
        address = self.paste(browser, PR02, SAYS_02)
        page = words(browser.get(address))
        self.assertIn("A person reads each phone note and confirms the client.", page)
        self.assertNotIn("Client confirmed", page)
        self.assertNotIn(self.TICK, words(browser.get(f"{address}/short-form")))
        form = {"client": "FW2001", "asker": "Priya Nambiar", "amount": "2,500", "bank": "as it is"}
        browser.post(f"{address}/short-form", data=form | {"identity": "yes"})
        number = address.split("/")[-1]
        self.assertEqual((self.tool.requests.one(number)["identity_by"], self.tool.reading.corrected(number)), (None, {}))
        browser.post(f"{address}/identity")
        self.assertIn("Ready to approve", words(browser.get(address)))
        browser.post(f"{address}/short-form", data=form | {"amount": "2,400"})  # another correction leaves the click as it is
        self.assertEqual((self.tool.requests.one(number)["identity_by"], list(self.tool.reading.corrected(number))), ("service", ["amount"]))

    def test_the_short_form_without_the_ai_keeps_its_tick(self):
        browser = self.sign_in("service")
        self.model.stopped = True
        address = self.paste(browser, PR02, SAYS_02)
        self.assertIn(self.TICK, words(browser.get(f"{address}/short-form", params={"client": "FW2001"})))
        self.assertIn(self.TICK, words(browser.get("/requests/new", params={"client": "FW2001"})))

    def test_x51_who_can_open_the_picture(self):
        browser = self.sign_in("service")
        letter = {"asks": "Astrid Bergwall", "client": "Norrvik Pension Services AB", "amount": "sixteen thousand pounds"}
        number = self.paste(browser, "", letter, "letter", files={"letter": ("letter.png", scan_of("Please pay us sixteen thousand pounds. Astrid Bergwall, Norrvik Pension Services AB"), "image/png")}).split("/")[-1]
        address = f"/requests/{number}/scan/1"
        for name, allowed in (("teamleader", True), ("service", True), ("payments", True), ("newbusiness", False), ("headcompliance", False)):
            browser = self.sign_in(name)
            answer = browser.get(address)
            self.assertEqual(answer.status_code, 200 if allowed else 404, name)
            self.assertEqual(address in browser.get(f"/requests/{number}").text, allowed, name)
        answer = self.sign_in("teamleader").get(address)
        self.assertEqual((answer.headers["content-type"], answer.headers["cache-control"]), ("image/jpeg", "no-store"))
        self.tool.requests.end(number, "service", "Client changed their mind")
        self.assertEqual(self.sign_in("teamleader").get(address).status_code, 404)
        self.assertNotIn(address, self.sign_in("teamleader").get(f"/requests/{number}").text)

    def test_the_approver_sees_the_words_and_who_typed_them(self):
        notes_confirm(self)
        number = self.paste(self.sign_in("service"), PR02, SAYS_02).split("/")[-1]
        page = words(self.sign_in("teamleader").get(f"/requests/{number}"))
        self.assertIn('The note says: "passed security". Typed by Farah Linton on 4 January 2027.', page)

    def test_no_way_is_chosen_beforehand(self):
        browser = self.sign_in("service")
        for address in ("/requests/new", "/requests/new?client=FW2001"):
            self.assertRegex(browser.get(address).text, r'<select name="how" required><option value="">Choose</option>')
        self.assertIn("Choose how the request came", words(browser.post("/requests/from-text", data={"words": PR02})))

    def test_the_question_about_today(self):
        browser = self.sign_in("service")
        number = self.paste(browser, self.TODAY, {"asks": "Priya Nambiar", "amount": "500", "same_day": "today"}, "email", "priya.nambiar@mail.example").split("/")[-1]
        self.assertIn("The client wants the money today. Ask if they want the same-day payment for 25 pounds.", words(browser.get(f"/requests/{number}")))
        self.assertIn(self.sign_in("payments").post(f"/requests/{number}/today", data={"answer": "yes"}).status_code, (403, 404))
        browser.post(f"/requests/{number}/today", data={"answer": "yes"})
        self.assertEqual(self.tool.requests.one(number)["same_day"], 1)


if __name__ == "__main__":
    unittest.main()
