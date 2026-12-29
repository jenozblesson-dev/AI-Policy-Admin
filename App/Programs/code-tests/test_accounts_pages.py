"""each person signs in and opens an account page."""
import unittest

from helpers import AppTest, words

NO_CLIENTS = ("analyst", "marketing", "admin", "headfinance")
ALL = ("newjoiner", "service", "newbusiness", "amlanalyst", "senioraml", "mlro", "handler1", "handler2", "teamleader", "complaints",
       "headservice", "headcompliance", "dpo", "clientcare", "headnewbusiness", "payments")
SEE_BANK_ACCOUNTS = {"newjoiner", "service", "teamleader", "clientcare", "headservice", "payments", "amlanalyst", "senioraml", "mlro", "dpo"}


class AccountPagesTest(AppTest):
    def test_the_list_has_all_39_accounts_with_their_value(self):
        page = self.sign_in("service").get("/accounts")
        self.assertEqual(page.text.count('href="/accounts/AC'), 39)
        self.assertIn("AC1001-1 Harriet Colwell Personal Pension Steady 64,128.00", words(page))
        self.assertIn("Closed", words(page))

    def test_a_person_can_find_an_account_by_name_client_or_number(self):
        browser = self.sign_in("service")
        for find, numbers in {"colwell": ["AC1001-1"], "FW1018": ["AC1018-1"], "ac2003-1": ["AC2003-1"], "HOLLINSHEAD": ["AC1014-1", "AC1015-1"], "  ": None, "nobody": []}.items():
            page = browser.get("/accounts", params={"find": find}).text
            with self.subTest(find):
                self.assertEqual(page.count('href="/accounts/AC'), 39 if numbers is None else len(numbers))
                self.assertTrue(all(f"/accounts/{number}" in page for number in numbers or []))

    def test_the_account_page_shows_what_it_is_worth_and_the_day_of_the_price(self):
        page = words(self.sign_in("service").get("/accounts/AC1001-1"))
        for text in ("Harriet Colwell", "64,128.00 pounds", "4 January 2027", "Steady", "Personal Pension", "Made-up company and data. Personal project."):
            self.assertIn(text, page)

    def test_old_records_are_shown_and_not_worked_out_again(self):
        """W011 was asked for as 12,000 and paid as 8,900."""
        page = words(self.sign_in("service").get("/accounts/AC1018-1"))
        self.assertIn("From the old record. Not worked out again.", page)
        self.assertIn("W011", page)
        self.assertIn("8,900.00 pounds paid on 9 November 2026. 12,000.00 pounds asked for on 2 November 2026.", page)

    def test_the_opening_value_is_the_one_of_the_client_records(self):
        page = words(self.sign_in("service").get("/accounts/AC1018-1"))
        self.assertIn("Opening value, 120,000.00 pounds. 3,100.00 pounds more were waiting to go out.", page)

    def test_all_old_records_of_2026_were_copied(self):
        old = self.tool.old
        self.assertEqual((len(old.withdrawals()), len(old.transfers()), len(old.charges())), (21, 3, 6))
        browser, seen = self.sign_in("service"), ""
        for account in self.book.accounts():
            seen += words(browser.get(f"/accounts/{account['number']}"))
        for number in [f"W{n:03}" for n in range(1, 22) if n not in (14, 20)] + ["T001", "T002", "T003"] + [f"C{n:03}" for n in range(1, 7)]:
            self.assertIn(number, seen)

    def test_who_may_see_accounts(self):
        for name in ALL + NO_CLIENTS:
            browser = self.sign_in(name)
            with self.subTest(name):
                self.assertEqual(browser.get("/accounts/AC1001-1").status_code, 403 if name in NO_CLIENTS else 200)
                self.assertEqual("Colwell" in browser.get("/accounts", params={"find": "colwell"}).text, name not in NO_CLIENTS)
                self.assertEqual("64,128" in browser.get("/accounts/AC1001-1").text, name not in NO_CLIENTS)

    def test_the_data_protection_officer_looks_at_one_person_at_a_time(self):
        browser = self.sign_in("dpo")
        for find in ("", "a", "hollinshead"):
            page = browser.get("/accounts", params={"find": find}).text
            self.assertNotIn('href="/accounts/AC', page)
            self.assertIn("one client at a time", page)
        self.assertNotIn("9,247,848", browser.get("/").text)
        self.assertIn('href="/accounts/AC1001-1"', browser.get("/accounts", params={"find": "colwell"}).text)

    def test_only_the_last_4_digits_and_only_for_those_who_may_see_them(self):
        """AC1002-1 is paid to 10007919."""
        for name in ALL:
            browser = self.sign_in(name)
            page = browser.get("/accounts/AC1002-1").text
            with self.subTest(name):
                self.assertEqual("7919" in page, name in SEE_BANK_ACCOUNTS)
                self.assertNotIn("10007919", page)
                self.assertNotIn("ZZ-00-02", page)

    def test_an_account_that_does_not_exist(self):
        answer = self.sign_in("service").get("/accounts/AC9999-1")
        self.assertEqual(answer.status_code, 404)

    def test_home_shows_the_total_and_that_the_book_was_checked(self):
        page = words(self.sign_in("service").get("/"))
        self.assertIn("38 open accounts, worth 9,247,848.00 pounds.", page)
        self.assertIn("Checked today at 07:30.", page)

    def test_words_from_a_record_cannot_become_code(self):
        with self.tool.crm.database.change() as db:
            db.execute("UPDATE clients SET client_name = '<script>alert(1)</script>' WHERE client_id = 'FW1001'")
        browser = self.sign_in("service")
        for address in ("/accounts", "/accounts/AC1001-1"):
            self.assertNotIn("<script>alert", browser.get(address).text)

    def test_nothing_comes_from_the_internet(self):
        browser = self.sign_in("service")
        for address in ("/", "/accounts", "/accounts/AC1001-1", "/static/base.css", "/static/core.css"):
            answer = browser.get(address)
            self.assertNotRegex(answer.text, r"https?://|//cdn")
            self.assertIn("default-src 'none'", answer.headers["content-security-policy"])


if __name__ == "__main__":
    unittest.main()
