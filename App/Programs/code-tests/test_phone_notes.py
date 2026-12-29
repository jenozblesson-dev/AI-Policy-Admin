"""What a phone note can confirm, "today", and the picture of a scan."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import openpyxl
from helpers import PROJECT, notes_confirm, pounds
from test_payments import LEADER
from test_reading import PR02, SERVICE_DESK, ReadingTest

from app import model, scan
from app.phone_note import IDENTITY, PENSION_WISE, TAX, Caller, confirmed
from app.practice_scan import scan_of
from app.reading import BY_HAND
from app.switches import READING
from app.ten_checks import FAILED, PASSED, READY, SERVICE
from app.tool import Tool
from app.who_asks import caller, find

YES = {"passed security": "passed security", "sec ok": "sec ok", "passed all q's": "passed all q's", "security done, 1,500 same as last time": "security done", "Security fine, wants it as he did yesterday": "Security fine"}
NO = {"did not pass security": "pass security", "security ok? not sure": "security ok", "failed security": "security", "passed only one of the security questions": "passed only one of the security questions",
      "security still to do": "security still to do", "passed security last time": "passed security", "Security ok. No, second answer was wrong": "Security ok", "nobody passed security": "passed security",
      "didnt get him to say if he passed security": "passed security", "will do security, ok": "security", "She passed. wants 500": "passed", "passed security I think": "passed security", "passed security, I think": "passed security", "maybe, he passed security": "passed security",
      "Security passed. Didn't ask the second question": "Security passed", "passed security, but failed the last one": "passed security", "says she passed security": "passed security"}

PRIYA = Caller(known=frozenset({"priya", "nambiar", "fw1002"}), others=frozenset({"tomasz"}))
# X56 and more of its kind: somebody else passed, or answered for the client
SOMEBODY_ELSE = {"Her husband passed security for her": "passed security", "His assistant answered the questions, all fine": "answered the questions, all fine", "Security ok, her son did it on her behalf": "Security ok",
                 "Husband on the line, security ok": "security ok", "Priya Nambiar rang, Tomasz passed security": "passed security", "Tomasz passed security": "passed security", "Mrs Oakes passed security": "passed security",
                 "Priya Nambiar rang, Mrs Oakes spoke, security ok": "security ok", "Priya Nambiar and Tomasz passed security": "passed security", "passed security for Priya": "passed security", "passed security for his mother": "passed security",
                 "security done by the neighbour": "security done", "security questions answered by Mrs Oakes, all fine, security ok": "security ok", "security done via her accountant": "security done", "security passed with help from Mrs Oakes": "security passed", "security ok, answered on behalf of the client": "security ok",
                 "Security all correct, Ewelina who looks after her went through it with me": "Security all correct", "Security ok. Mrs Oakes answered": "Security ok",
                 "Security ok, the solicitor answered instead": "Security ok", "Her daughter rang. Passed security": "Passed security", "Spoke to her carer. Security ok": "Security ok", "Security ok. Her wife answered the questions": "Security ok"}
THE_CLIENT = {"Passed security, 4,000 to her brother's account": "Passed security", "she passed security": "passed security", "Priya Nambiar rang and passed security": "passed security", "Priya Nambiar FW1002 called 10.15, passed security": "passed security",
              "security ok, 500 for her daughter": "security ok", "Security ok, wants to pay her husband": "Security ok", "Mrs Nambiar has passed all the security questions": "passed all the security questions", "Passed security. 700 to her sister": "Passed security",
              "security done by phone": "security done"}


class RulesTest(unittest.TestCase):
    def test_x56_somebody_else_passed(self):
        for note, quote in SOMEBODY_ELSE.items():
            self.assertIsNone(confirmed(IDENTITY, quote, f"{note}. Wants 2,500 from the ISA", PRIYA), note)
        for note, quote in THE_CLIENT.items():
            self.assertTrue(confirmed(IDENTITY, quote, f"{note}. Wants 2,500 from the ISA", PRIYA), note)

    def test_x50_the_security_questions(self):
        for note, quote in YES.items():
            self.assertIn(quote.split()[0], confirmed(IDENTITY, quote, f"Priya Nambiar rang. {note}") or "", note)
        for note, quote in NO.items():
            self.assertIsNone(confirmed(IDENTITY, quote, f"Priya Nambiar rang. {note}"), note)

    def test_questions_that_the_client_had(self):
        """Not the security questions: when only the word "questions" stands there, and the client had them."""
        for note in ("Priya Nambiar rang. Had two questions about the charges, all good now", "Priya Nambiar rang, some questions on her statement, fine", "Priya Nambiar rang. Answered her questions, she is ok", "Priya Nambiar rang. Questions re fees all done"):
            self.assertIsNone(confirmed(IDENTITY, note, note, PRIYA), note)
        for note in ("Priya Nambiar rang, answered all questions right", "Priya Nambiar rang. Passed security, had a question about the charges", "Priya Nambiar has passed all q's"):
            self.assertTrue(confirmed(IDENTITY, note, note, PRIYA), note)

    def test_x50_pension_wise_and_the_tax(self):
        for what, note, quote, answer in (
            (PENSION_WISE, "Offered Pension Wise, he doesnt want it", "Offered Pension Wise, he doesnt want it", True), (PENSION_WISE, "Told him re tax + pension wise. born 1989", "Told him re tax + pension wise", True),
            (PENSION_WISE, "Pension Wise not offered yet", "Pension Wise", False), (PENSION_WISE, "will offer pension wise tomorrow, told him about tax", "offer pension wise", False), (PENSION_WISE, "wants 10k from the pension", "pension", False),
            (PENSION_WISE, "Pension wise offered? ask Farah", "Pension wise offered", False),
            (TAX, "told him tax comes off", "tax comes off", True), (TAX, "pension wise offered, tax explained", "tax explained", True), (TAX, "tax not explained", "tax not explained", False),
            (TAX, "still to be told about the tax", "told about the tax", False), (TAX, "she already took tax free cash, told me so", "tax free cash", False), (TAX, "no rush, told her tax comes off", "told her tax comes off", True)):
            self.assertEqual(bool(confirmed(what, quote, note)), answer, note)

    def test_the_words_of_the_note_come_back_exactly(self):
        self.assertEqual(confirmed(IDENTITY, "passed security", PR02), "passed security")
        self.assertEqual(confirmed(IDENTITY, "security done", "mr ashcombe, security done, £1500 from the pension please same as last time"), "security done")

    def test_all_21_practice_notes_still_count(self):
        rows = list(openpyxl.load_workbook(PROJECT / "tests" / "practice-requests.xlsx")["Requests"].iter_rows(values_only=True))
        head, notes = rows[0], [dict(zip(rows[0], row)) for row in rows[1:] if row[1] == "Phone"]
        self.assertEqual((len(notes), "Text" in head), (21, True))
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        tool = Tool(Path(folder.name))
        tool.run()
        crm = tool.crm
        for row in notes:
            # The AI may copy the short words, or the whole sentence
            sentence = next(part for part in row["Text"].replace("director. ", "").split(". ") if "sec" in part.lower() or "q's" in part)
            who = caller(crm, find(crm, row["Who asks"], None, row["Text"]), row["Who asks"])
            self.assertTrue(confirmed(IDENTITY, sentence, row["Text"].replace("director. ", ""), who), row["ID"])
            for column, what, word in (("Pension Wise offered", PENSION_WISE, "ension wise"), ("Tax explained", TAX, "tax")):
                quote = next((part for part in row["Text"].replace(". ", ", ").split(", ") if word in part.replace("Wise", "wise")), None) if row[column] else "pension"
                self.assertEqual(bool(confirmed(what, quote, row["Text"])), row[column] == "Yes", (row["ID"], column))


class NoteTest(ReadingTest):
    def setUp(self):
        super().setUp()
        notes_confirm(self)

    def test_x50_what_is_not_clear_goes_to_customer_services(self):
        for amount, (note, quote) in enumerate({**dict.fromkeys(["passed security", "sec ok", "passed all q's"], ""), **NO}.items(), 2000):
            number = self.arrive(f"Priya Nambiar rang. {note}. Wants {amount} from the ISA", {"asks": "Priya Nambiar", "amount": str(amount), "product": "the ISA", "identity": quote or note})
            check, right = self.check(number, 2), not quote
            self.assertEqual((check.state, self.stage(number)), (PASSED, READY) if right else (FAILED, SERVICE), note)
            if right:
                self.assertIn(f'The note says: "{note}"', check.reason)
            else:
                self.assertIn("The note does not clearly say that the client passed the security questions.", check.reason)
                self.refused("", self.approvals.approve, number, *LEADER)
            self.requests.end(number, "service", "Client changed their mind")

    def test_x56_nobody_can_pass_for_the_client(self):
        notes = {"Her husband passed security for her": ("passed security", False), "His assistant answered the questions, all fine": ("answered the questions, all fine", False),
                 "Security ok, her son did it on her behalf": ("Security ok", False), "Passed security, 4,000 to her brother's account": ("Passed security", True)}
        for amount, (note, (quote, right)) in enumerate(notes.items(), 2000):
            number = self.arrive(f"Priya Nambiar rang. {note}. Wants {amount} from the ISA", {"asks": "Priya Nambiar", "amount": str(amount), "product": "the ISA", "identity": quote})
            self.assertEqual((self.check(number, 2).state, self.stage(number)), (PASSED, READY) if right else (FAILED, SERVICE), note)
            if not right:
                self.refused("", self.approvals.approve, number, *LEADER)
            self.requests.end(number, "service", "Client changed their mind")

    def test_x56_another_person_of_the_same_account(self):
        for note, right in (("Nadia Fairclough rang, Tom passed security", False), ("Nadia Fairclough passed security", True), ("Nadia Fairclough rang, security ok", True)):
            number = self.arrive(f"{note}. Wants 700 from the joint investment account", {"asks": "Nadia Fairclough", "amount": "700", "product": "investment account", "identity": "security ok" if "ok" in note else "passed security"})
            self.assertEqual(bool(self.one(number)["identity_by"]), right, note)
            self.requests.end(number, "service", "Client changed their mind")

    def test_x50_an_email_never_confirms(self):
        number = self.arrive("I passed security. 2,500 from my ISA. Priya Nambiar", {"asks": "Priya Nambiar", "amount": "2,500", "identity": "passed security"}, "email", "priya.nambiar@mail.example")
        self.assertEqual((self.check(number, 2).state, self.stage(number)), (FAILED, SERVICE))
        self.assertNotIn("The note", self.check(number, 2).reason)

    def test_x50_pension_wise_that_was_not_offered(self):
        says = {"asks": "Alastair Penhallow", "amount": "10k", "product": "pension", "identity": "passed all q's", "tax": "told about the tax"}
        for words_of_it, state in (("Offered Pension Wise, he doesnt want it", True), ("Pension Wise not offered yet", False)):
            number = self.arrive(f"Alastair Penhallow phoned, passed all q's. Wants 10k from pension. {words_of_it}. told about the tax", says | {"pension_wise": words_of_it})
            self.assertEqual((bool(self.one(number)["wise_by"]), bool(self.one(number)["tax_told_by"])), (state, True))
            self.requests.end(number, "service", "Client changed their mind")

    def test_a_person_who_asks_the_questions_leaves_no_words(self):
        number = self.arrive("Priya Nambiar rang. security ok? Wants 2,500", {"asks": "Priya Nambiar", "amount": "2,500", "identity": "security ok"})
        self.requests.confirm_identity(number, "service")
        self.assertEqual(self.check(number, 2).state, PASSED)
        self.assertNotIn("The note", self.check(number, 2).reason)
        self.assertEqual(self.stage(number), READY)


class ByAPersonTest(ReadingTest):
    """X57: with phone_notes_confirm on "off", a person confirms the client for every phone note."""
    SAYS = {"asks": "priya nambiar", "amount": "2500", "product": "the ISA", "identity": "passed security"}

    def test_the_setting_of_version_1(self):
        self.assertEqual(json.loads((PROJECT / "settings.json").read_text(encoding="utf-8"))["phone_notes_confirm"], "off")
        self.assertFalse(model.phone_notes_confirm())

    def test_only_on_is_on(self):
        file = self.folder / "settings.json"
        for content, on in (('{"phone_notes_confirm": "on"}', True), ('{"phone_notes_confirm": "off"}', False), ('{"phone_notes_confirm": true}', False), ("{}", False), ("no json", False)):
            file.write_text(content, encoding="utf-8")
            with patch.object(model, "OUR_SETTINGS", file):
                self.assertEqual(model.phone_notes_confirm(), on, content)

    def test_x57_off(self):
        with patch.object(model, "phone_notes_confirm", return_value=False):
            number = self.arrive(PR02, self.SAYS)
            self.assertEqual((self.check(number, 2).state, self.stage(number)), (FAILED, SERVICE))
            self.assertIn("A person reads each phone note", self.check(number, 2).reason)
            self.assertNotIn("does not clearly say", self.check(number, 2).reason)
            self.refused("", self.approvals.approve, number, *LEADER)
            self.requests.confirm_identity(number, "teamleader")
            self.assertEqual(self.stage(number), READY)
            self.refused("You entered or confirmed this request, so another person must approve it.", self.approvals.approve, number, *LEADER)
            self.requests.end(number, "service", "Client changed their mind")
            number = self.arrive(PR02.replace("2500", "2600"), self.SAYS | {"amount": "2600"})
            self.requests.confirm_identity(number, "service")
            self.refused("", self.approvals.approve, number, *SERVICE_DESK)
            self.approvals.approve(number, *LEADER)
            self.assertLessEqual({"service", "teamleader"}, {entry["who"] for entry in self.tool.record.entries(about=number)})
            # Nothing else changes: Pension Wise and the tax still count
            says = {"asks": "Alastair Penhallow", "amount": "10k", "product": "pension", "identity": "passed all q's", "tax": "Told him about the tax", "pension_wise": "Offered Pension Wise"}
            one = self.one(self.arrive("Alastair Penhallow phoned, passed all q's. Wants 10k from pension. Offered Pension Wise. Told him about the tax", says))
            self.assertEqual((bool(one["identity_by"]), bool(one["wise_by"]), bool(one["tax_told_by"])), (False, True, True))

    def test_x57_on(self):
        notes_confirm(self)
        self.assertEqual(self.stage(self.arrive(PR02, self.SAYS)), READY)


class TodayTest(ReadingTest):
    TEXT = "Can I have 500 from my ISA today please. Priya Nambiar"
    ASK = "The client wants the money today. Ask if they want the same-day payment for 25 pounds."

    def today(self, text=TEXT, **more):
        return self.arrive(text, {"asks": "Priya Nambiar", "amount": "500", "product": "my ISA", "same_day": "today"} | more, "email", "priya.nambiar@mail.example")

    def lines(self, number):
        return [check.reason for check in self.requests.checks(self.one(number)) if check.no == "Same-day"]

    def test_x51_today_is_no_order(self):
        number = self.today()
        self.assertEqual((self.one(number)["same_day"], self.lines(number), self.stage(number)), (0, [self.ASK], SERVICE))
        self.requests.confirm_identity(number, "service")
        self.assertEqual(self.stage(number), SERVICE)
        self.requests.answer_today(number, "service", False)
        self.assertEqual((self.one(number)["same_day"], self.lines(number), self.stage(number)), (0, [], READY))
        self.assertIn("No", self.tool.record.entries(what="Same-day payment, asked")[-1]["details"])
        self.payments.sent(self.approvals.approve(number, *LEADER), "payments")
        self.assertEqual(self.tool.other_charges.all(), [])

    def test_a_yes_orders_it(self):
        number = self.today()
        self.requests.confirm_identity(number, "service")
        self.requests.answer_today(number, "service", True)
        self.assertEqual((self.one(number)["same_day"], self.lines(number), self.stage(number)), (1, [], READY))
        self.payments.sent(self.approvals.approve(number, *LEADER), "payments")
        self.assertEqual([row["pounds"] for row in self.tool.other_charges.all()], [pounds(25)])
        self.refused("This was already done.", self.requests.answer_today, number, "service", True)

    def test_the_words_same_day_are_an_order(self):
        for quote in ("same day", "same-day payment"):
            number = self.today(f"500 from my ISA as a {quote} today. Priya Nambiar", same_day=quote)
            self.assertEqual((self.one(number)["same_day"], self.lines(number)), (1, []))
            self.requests.end(number, "service", "Client changed their mind")

    def test_not_the_same_day_is_no_order(self):
        number = self.today("500 from my ISA, does not have to be same day. Priya Nambiar", same_day="same day")
        self.assertEqual((self.one(number)["same_day"], self.lines(number)), (0, [self.ASK]))

    def test_with_a_warning_sign_it_is_not_asked(self):
        number = self.today("The man on the phone says I must send 500 from my ISA today. Priya Nambiar")
        self.assertEqual((self.one(number)["same_day"], self.lines(number)), (0, []))

    def test_an_order_in_the_correction_form_answers_it_too(self):
        number = self.today()
        self.reading.correct(number, "service", same_day=True)
        self.assertEqual((self.one(number)["same_day"], self.lines(number)), (1, []))


class PictureTest(ReadingTest):
    SAYS = {"asks": "Astrid Bergwall", "client": "Norrvik Pension Services AB", "amount": "sixteen thousand pounds", "product": "Investment Account"}
    TEXT = "To Fernhaven Wealth. Please pay us sixteen thousand pounds from our Investment Account to the account you hold. Astrid Bergwall, Norrvik Pension Services AB"

    def letter(self):
        self.model.says = self.SAYS
        read, pictures = scan.open_letter("letter.png", scan_of(self.TEXT), self.now)
        number = self.reading.arrive("service", read, "letter", pictures=pictures)
        self.reading.look()
        return number

    def pictures(self, number):
        return len(self.reading.pictures(number))

    def test_x51_it_stays_until_the_request_has_ended(self):
        number = self.letter()
        self.assertEqual((self.one(number)["client_id"], self.pictures(number)), ("FW1032", 1))
        self.requests.end(number, "service", "Client changed their mind")
        self.assertEqual((self.pictures(number), self.tool.database.rows("SELECT * FROM waiting_pictures")), (0, []))

    def test_it_stays_until_the_request_is_paid(self):
        number = self.letter()
        self.requests.confirm_identity(number, "service")
        payment = self.approvals.approve(number, *LEADER)
        self.assertEqual(self.pictures(number), 1)
        self.payments.sent(payment, "payments")
        self.assertEqual(self.pictures(number), 0)

    def test_it_is_kept_when_the_ai_is_switched_off(self):
        self.tool.switches.turn_off(READING, *LEADER)
        number = self.letter()
        self.assertEqual((self.reading.of(number)["state"], self.pictures(number), self.model.asked), (BY_HAND, 1, []))
        self.reading.fill_in_by_hand(number, "service", client_id="FW1032", asker="Astrid Bergwall", amount=pounds(16000))
        self.assertEqual(self.pictures(number), 1)

    def test_x51_no_picture_goes_to_a_model_on_another_computer(self):
        other = self.folder / "settings.json"
        other.write_text(json.dumps({"model": "large-model", "address": "https://models.example"}), encoding="utf-8")
        with patch.object(model, "CRM_SETTINGS", other):
            number = self.letter()
            self.assertEqual((self.reading.of(number)["state"], self.stage(number), self.model.asked, self.pictures(number)), (BY_HAND, SERVICE, [], 1))
            self.arrive(PR02, {})
            self.assertTrue(self.model.asked)  # words without a picture still go
            self.assertNotIn("images", json.dumps(self.model.asked))
            with self.assertRaises(model.NotOnThisComputer):
                self.model.ask("What is in it?", {}, lambda answer: "", pictures=[b"x"])


if __name__ == "__main__":
    unittest.main()
