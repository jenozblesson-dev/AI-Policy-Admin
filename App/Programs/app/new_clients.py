"""The accounts of new clients. The section "New clients" of the CRM asks for an account when an application is approved, and this tool makes it first. Only then the client is "Open" in the
CRM. The approval is asked here again, from the AML part itself. It is never saved, shown or logged, and nobody learns why there is a "no".

An account is never deleted. One that was taken back before any money arrived is "Closed, never opened".
"""
import re
from datetime import date

from app import model
from app.book import NEVER_OPENED
from app.exact import to_pence
from app.money_in import DOCUMENT, FIRST_MONEY, WAS_SENT_BACK
from app.prices import OPTIONS
from app.rules import text
from app.stand_in import NoAnswer, StandIn

LINE = {"application_id", "opening", "client_id", "product", "opened_on", "first_kind", "first_amount", "option", "transfer_wanted", "opening_charge", "client", "people"}
CLIENT = {"client_name", "client_type", "country", "main_contact", "email", "phone", "prefers"}
PERSON = {"person_id", "role", "full_name", "date_of_birth", "nationality", "country", "address"}
KEPT, KEPT_OF_A_PERSON = ("client_name", "client_type", "main_contact", "email", "phone"), ("person_id", "role", "full_name", "date_of_birth")  # the rest is the CRM's
APPLICATION, NEW_CLIENT = re.compile(r"AP-\d{4,}"), re.compile(r"FW\d{4,}")


class WrongForm(ValueError):
    """The question has another form than the one that was agreed."""


def _need(right):
    if not right:
        raise WrongForm


def _is_text(value):
    return isinstance(value, str) and bool(value.strip())


def _opening(given):
    _need(isinstance(given["application_id"], str) and APPLICATION.fullmatch(given["application_id"]) and type(given["opening"]) is int and given["opening"] >= 1)


def read_line(given, today):
    """Checks the whole line before anything of it is used. A detail that nobody agreed on is refused, so nothing about the checks can come in."""
    _need(isinstance(given, dict) and set(given) == LINE)
    _opening(given)
    _need(isinstance(given["client_id"], str) and NEW_CLIENT.fullmatch(given["client_id"]))
    _need(given["product"] in DOCUMENT if isinstance(given["product"], str) else False)
    _need(given["option"] is None or given["option"] in OPTIONS)
    try:
        _need(date.fromisoformat(given["opened_on"]) <= today)
    except (TypeError, ValueError):
        raise WrongForm from None
    _need(given["opening_charge"] is None or type(given["opening_charge"]) is int and given["opening_charge"] >= 0)
    client, people = given["client"], given["people"]
    _need(isinstance(client, dict) and set(client) == CLIENT and all(_is_text(client[name]) for name in ("client_name", "client_type", "main_contact")))
    _need(all(client[name] is None or isinstance(client[name], str) for name in CLIENT))
    _need(isinstance(people, list) and people)
    for who in people:
        _need(isinstance(who, dict) and set(who) == PERSON and all(_is_text(who[name]) for name in ("person_id", "role", "full_name")) and all(who[name] is None or isinstance(who[name], str) for name in PERSON))
    return given


def read_opening(given):
    _need(isinstance(given, dict) and set(given) == {"application_id", "opening"})
    _opening(given)
    return given["application_id"], given["opening"]


class NewClients:
    def __init__(self, tool, file):
        """file holds the prepared answers, while the AML part does not give them."""
        self.tool, self.database = tool, tool.database
        self.approvals = AmlApprovals(tool.aml) if model.new_clients() == "on" else PracticeApprovals(StandIn(file, silent=lambda: text("check_silent", tool.now())))
        # account is empty when an opening was taken back before its line came. Then a late line makes nothing
        self.database.make("""CREATE TABLE IF NOT EXISTS new_accounts (application_id TEXT, opening INTEGER, account TEXT UNIQUE, opening_charge INTEGER, taken_back INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (application_id, opening))""")

    @staticmethod
    def _of(db, application, opening):
        return db.execute("SELECT * FROM new_accounts WHERE application_id = ? AND opening = ?", [application, opening]).fetchone()

    def _may_open(self, application, client_id):
        try:
            return self.approvals.is_approved(application, client_id) and not self.tool.stops.is_stopped(client_id)
        except NoAnswer:
            return False

    def make(self, given):
        """{"made": True} when the account is there. The same line again makes nothing twice."""
        line = read_line(given, self.tool.now().date())
        yes = self._may_open(line["application_id"], line["client_id"])  # asked before the change, so that a slow answer holds nobody up
        with self.database.change() as db:
            known = self._of(db, line["application_id"], line["opening"])
            if known and known["account"] and self.tool.book.account(known["account"], db)["client_id"] != line["client_id"]:
                return {"made": False, "taken_back": False}  # one of the two tools started with fresh data, and counts from 1 again
            if known:
                return {"made": False, "taken_back": True} if known["taken_back"] else {"made": True}
            before = self.tool.book.accounts(db, client_id=line["client_id"])
            if not yes or any(account["status"] != NEVER_OPENED for account in before):
                return {"made": False, "taken_back": False}
            number, charge = f"AC{line['client_id'][2:]}-{len(before) + 1}", line["opening_charge"]
            self.tool.money_in.make_account(db, number, line["client_id"], line["product"], line["option"], line["opened_on"], "from the section New clients")
            db.execute("INSERT INTO new_accounts (application_id, opening, account, opening_charge) VALUES (?, ?, ?, ?)", [line["application_id"], line["opening"], number, to_pence(charge) if charge else None])
            # Last. If the file of the CRM is refused, the account is not made either, and the same line comes again
            self.tool.crm.take_new_client(line["client_id"], line["product"], {name: line["client"][name] for name in KEPT}, [{name: who[name] for name in KEPT_OF_A_PERSON} for who in line["people"]])
        return {"made": True}

    def take_back(self, given):
        """True when no account of this opening is left. False when money has arrived, also when it still waits or has to go back."""
        application, opening = read_opening(given)
        with self.database.change() as db:
            known = self._of(db, application, opening)
            if not known:
                db.execute("INSERT INTO new_accounts (application_id, opening, taken_back) VALUES (?, ?, 1)", [application, opening])
            elif not known["taken_back"]:
                number = known["account"]
                money = db.execute("SELECT 1 FROM money_in WHERE account = ? AND state <> ?", [number, WAS_SENT_BACK]).fetchone()
                if money or self.tool.book.account(number, db)["status"] != FIRST_MONEY:
                    return False
                db.execute("UPDATE accounts SET status = ?, closed = ? WHERE number = ?", [NEVER_OPENED, f"{self.tool.now():%Y-%m-%d}", number])
                db.execute("UPDATE new_accounts SET taken_back = 1 WHERE account = ?", [number])
                self.tool.note(db, "The tool", "Account closed, never opened", number, "Taken back in the section New clients")
        return True


class PracticeApprovals:
    """Prepared answers, in the place of the AML part, until that part can take new clients. A file of its own, and it starts empty, so nothing opens by accident."""
    def __init__(self, database):
        self.database = database
        self.database.make("CREATE TABLE IF NOT EXISTS approved (application_id TEXT, client_id TEXT, PRIMARY KEY (application_id, client_id))")

    def approve(self, application, client_id):
        with self.database.change() as db:
            db.execute("INSERT OR IGNORE INTO approved VALUES (?, ?)", [application, client_id])

    def is_approved(self, application, client_id):
        return bool(self.database.rows("SELECT 1 FROM approved WHERE application_id = ? AND client_id = ?", [application, client_id]))


class AmlApprovals:
    """The AML part itself. Only a clear yes for this application and this client counts, and only when the AML part watches this client from now on. No answer is a no."""
    def __init__(self, aml):
        self.aml = aml

    def is_approved(self, application, client_id):
        return (application, client_id) in self.aml.approved() and client_id in self.aml.clients()[1]
