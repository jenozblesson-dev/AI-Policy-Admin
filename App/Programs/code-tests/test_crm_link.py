"""The client records of the CRM itself, over its link. A small program that really answers on this computer takes the CRM's place."""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from helpers import AppTest, words
from test_payments import LEADER, PR02, PaymentTest

from app import crm_link, who_asks
from app.crm_link import Link
from app.messages import SENT, WAITS
from app.stand_in import NoAnswer

KEY = "a key that this test made, for the CRM's link"
SILENT = "The CRM cannot be reached. Nothing is approved or sent until it is back."


class PretendCrm:
    """It gives the practice records in the agreed form, with the changes of a test."""
    def __init__(self, test, crm):
        day = {"email_changed_on", "phone_changed_on", "letters_paused_until", "email_before", "phone_before"}
        self.records = [{name: row[name] for name in ("client_id", "client_name", "client_type", "product", "main_contact", "email", "phone", *sorted(day))} | {
            "open_complaint": bool(row["open_complaint"]), "people": [{name: who[name] for name in ("person_id", "role", "full_name", "date_of_birth")} for who in crm.people(row["client_id"])],
            "support_notes": [{"what_we_do": note["what_we_do"], "confirmed": bool(note["confirmed"])} for note in crm.support_notes(row["client_id"])], "permissions": []} for row in crm.clients().values()]
        self.status, self.text, self.asked = 200, None, []
        pretend = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                pretend.asked.append((self.path, self.headers.get("Authorization")))
                content = (json.dumps({"clients": pretend.records}) if pretend.text is None else pretend.text).encode()
                self.send_response(pretend.status)
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def log_message(self, *more):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        test.addCleanup(self.close)

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def of(self, client_id):
        return next(one for one in self.records if one["client_id"] == client_id)


class LinkedTest(AppTest, PaymentTest):
    crm = None

    def open(self, **parts):
        if not self.crm:
            super().open(**parts)
            self.stand_in = self.tool.crm
            self.crm = PretendCrm(self, self.stand_in)
        self.time = 0.0
        super().open(**parts, crm=Link(self.crm.port, KEY, seconds=lambda: self.time))

    def start(self):
        super().start()
        self.requests, self.approvals, self.payments = self.tool.requests, self.tool.approvals, self.tool.payments

    def later(self):
        self.time += crm_link.KEEP + 1


class ReadingTest(LinkedTest):
    def test_it_gives_the_same_as_the_stand_in(self):
        joined = self.tool.crm
        self.assertEqual(set(joined.clients()), set(self.stand_in.clients()))
        for number, row in self.stand_in.clients().items():
            self.assertEqual(joined.client(number), row)
            keep = ("person_id", "client_id", "role", "full_name", "date_of_birth")
            self.assertEqual(joined.people(number), [{name: who[name] for name in keep} for who in self.stand_in.people(number)])
        self.assertEqual(sorted(joined.names()), sorted(self.stand_in.names()))
        self.assertEqual([note["what_we_do"] for note in joined.support_notes("FW2002")], ["Letters in large print"])
        self.assertIsNone(joined.client("FW9999"))

    def test_the_question_names_no_client_and_carries_the_key(self):
        self.tool.crm.client("FW2001")
        self.assertEqual(set(self.crm.asked), {("/link/core-admin", f"Bearer {KEY}")})

    def test_a_change_in_the_crm_counts_a_few_seconds_later(self):
        self.tool.crm.client("FW2001")
        self.crm.of("FW2001").update(email="priya.new@mail.example", email_before="priya.nambiar@mail.example", email_changed_on="2027-01-04")
        self.later()
        self.assertEqual(self.tool.crm.client("FW2001")["email"], "priya.new@mail.example")
        self.assertEqual(self.one_message("N1")["state"], WAITS)  # contact details that are new are not trusted

    def one_message(self, kind, start=PR02):
        found, = self.tool.messages.all(request=self.enter(start), kind=kind)
        return found

    def test_a_support_need_in_the_crm_holds_a_message_back(self):
        self.assertEqual(self.one_message("N1")["state"], SENT)
        self.crm.of("FW2001")["support_notes"] = [{"what_we_do": "Always phone first", "confirmed": False}]
        self.later()
        self.assertEqual(self.one_message("N1", PR02 | {"amount": 100})["state"], WAITS)

    def test_an_empty_email_address_is_no_address(self):
        self.crm.of("FW2001")["email"] = ""
        self.later()
        self.assertIsNone(self.tool.crm.client("FW2001")["email"])

    def test_permissions(self):
        self.crm.of("FW2001")["permissions"] = [{"full_name": "Ravi Nambiar", "kind": "Power of attorney", "confirmed": True}, {"full_name": "Tara Nambiar", "kind": "Signed permission form", "confirmed": False}, {"full_name": None, "kind": "Power of attorney", "confirmed": False}]
        joined = self.tool.crm
        self.assertEqual(joined.permission("FW2001", "Ravi Nambiar")["kind"], "Power of attorney")
        self.assertIsNone(joined.permission("FW2001", "Tara Nambiar"))
        self.assertEqual([len(found("FW2001")) for found in (joined.permissions, joined.waiting_permissions)], [3, 2])

    def test_a_paper_whose_name_nobody_could_read_holds_the_message_back(self):
        self.crm.of("FW2001")["permissions"] = [{"full_name": None, "kind": "Power of attorney", "confirmed": False}]
        self.later()
        self.assertEqual(self.one_message("N1", PR02 | {"asker": "Somebody Else"})["state"], WAITS)
        self.assertEqual(self.one_message("N1", PR02 | {"amount": 100})["state"], WAITS)
        for row in self.requests.all(old=0):
            self.assertEqual(self.sign_in("service").get(f"/requests/{row['number']}").status_code, 200)
        self.assertNotIn(None, who_asks._names(self.tool.crm, self.tool.crm.client("FW2001")))

    def test_nothing_of_it_is_saved(self):
        self.crm.of("FW2001")["main_contact"] = "Zebedee Quillfeather"
        self.later()
        self.assertEqual(self.tool.crm.client("FW2001")["main_contact"], "Zebedee Quillfeather")
        for file in self.folder.rglob("*"):
            if file.is_file():
                self.assertNotIn(b"Quillfeather", file.read_bytes(), file.name)
                self.assertNotIn(KEY.encode(), file.read_bytes(), file.name)


class SilentTest(LinkedTest):
    def silent(self):
        self.later()
        with self.assertRaisesRegex(NoAnswer, "cannot be reached"):
            self.tool.crm.client("FW2001")
        self.assertEqual(self.tool.crm.problem(), SILENT)

    def test_what_is_not_a_clear_answer_is_no_answer(self):
        fine = json.dumps({"clients": self.crm.records})
        self.crm.text = fine
        self.assertIsNone(self.tool.crm.problem())
        for status, text in ((401, fine), (404, "{}"), (500, fine), (503, fine), (200, ""), (200, "[]"), (200, "null"), (200, "{}"), (200, '{"clients": null}'), (200, '{"clients": [1]}'), (200, '{"clients": []}')):
            with self.subTest(status=status, text=text[:20]):
                self.crm.status, self.crm.text = status, text
                self.silent()

    def test_a_record_in_another_form_is_no_answer(self):
        for name, value in (("client_id", 7), ("email", 7), ("email_changed_on", "yesterday"), ("open_complaint", None), ("open_complaint", "No"), ("people", None), ("people", [{}]),
                            ("support_notes", [{"what_we_do": "x"}]), ("support_notes", [{"what_we_do": "x", "confirmed": "No"}]), ("permissions", {}), ("product", None), ("permissions", [{"full_name": None, "kind": "Power of attorney", "confirmed": True}])):
            with self.subTest(name=name, value=value):
                before = self.crm.of("FW2001")[name]
                record = self.crm.of("FW2001")
                record[name] = value
                self.silent()
                record[name] = before
        del self.crm.of("FW2001")["support_notes"]
        self.silent()

    def test_a_list_without_one_of_our_clients_is_no_answer(self):
        """Otherwise a support need or a new phone number would be missed without a word."""
        self.crm.records.remove(self.crm.of("FW1005"))
        self.silent()

    def test_nothing_is_approved_or_sent(self):
        number = self.enter(PR02)
        self.crm.close()
        self.later()
        with self.assertRaises(NoAnswer):
            self.approvals.approve(number, *LEADER)
        self.assertEqual(self.tool.payments.ready_for_payments(), [])
        self.assertIn(SILENT, words(self.sign_in("service").get("/")))


class NewClientTest(LinkedTest):
    def test_the_details_of_the_application_count_until_the_crm_shows_the_client(self):
        client = {"client_name": "Greyfold Pumps Ltd", "client_type": "Company", "main_contact": "Anselm Greyfold", "email": "a@mail.example", "phone": "07700 900405"}
        people = [{"person_id": "FW3001-1", "role": "Director", "full_name": "Anselm Greyfold", "date_of_birth": "1968-03-09"}]
        self.tool.crm.take_new_client("FW3001", "Investment Account", client, people)
        with self.tool.database.change() as db:
            self.tool.money_in.make_account(db, "AC3001-1", "FW3001", "Investment Account", "Steady", "2027-01-04", "from a test")
        self.later()
        self.assertEqual(self.tool.crm.client("FW3001")["email"], "a@mail.example")
        self.assertEqual(self.tool.crm.people("FW3001")[0]["full_name"], "Anselm Greyfold")
        self.assertIn("FW3001", self.tool.crm.clients())
        self.crm.records.append({"client_id": "FW3001", "product": "Investment Account", **client, "email": "b@mail.example", "email_changed_on": None, "email_before": None, "phone_changed_on": None, "phone_before": None,
                                 "letters_paused_until": None, "open_complaint": False, "people": people, "support_notes": [], "permissions": []})
        self.later()
        self.assertEqual(self.tool.crm.client("FW3001")["email"], "b@mail.example")


class SettingTest(unittest.TestCase):
    def test_on_github_the_setting_is_off(self):
        from app import model
        self.assertFalse(model.crm_link())


if __name__ == "__main__":
    unittest.main()
