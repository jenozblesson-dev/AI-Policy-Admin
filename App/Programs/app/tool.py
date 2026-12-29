"""The whole tool without its pages: the parts, and the jobs that run by the clock."""
from datetime import datetime, time, timedelta

from app import starting, sums
from app.access import sees_stops
from app.aml import Aml
from app.approvals import Approvals
from app.bank import BankAccounts
from app.book import Book
from app.charges import Charges
from app.client_view import ClientView
from app.crm import Crm
from app.crm_link import JoinedCrm
from app.daily import DailyChecks
from app.database import Database
from app.dates import days_between, is_working_day
from app.answers import Answers
from app.documents import Documents
from app.explaining import Explaining
from app.jobs import Jobs
from app.library import Library
from app.looks import Looks
from app.messages import Messages
from app.mistakes import Mistakes
from app.money_in import MoneyIn
from app.old import OldRecords
from app.new_clients import NewClients
from app.onboarding import Onboarding
from app.other_charges import OtherCharges
from app.payments import Payments
from app.payments_link import PaymentsLink
from app.pensions import Pensions
from app.portal_files import PortalFiles
from app.portal_requests import PortalRequests
from app.practice import TestRuns
from app.prices import Prices
from app.reading import Reading
from app.record import AML, BEHIND, Record
from app.requests import Requests
from app.rules import RulesMissing, number_of_the_document, rule, text
from app.runs import Runs
from app.stand_in import NoAnswer
from app.stops import SHOW_A_STOP, Stops
from app.switches import Switches
from app.trades import Trades
from app.updates import Updates

FIRST_DAY = starting.OPENING_DAY + timedelta(1)


class Tool:
    def __init__(self, folder, clock=None, feed=None, library=None, model=None, job_of=None, aml=None, crm=None, payments_joined=False):
        """job_of gives the job of a person by sign-in name. The web pages set it, because they know the accounts. aml and crm are the links to the AML part and to the CRM.
        payments_joined: the payments tool sends the payments, so nobody marks them here or types in money."""
        self.payments_joined = payments_joined
        self.job_of = job_of or (lambda name: None)
        folder.mkdir(parents=True, exist_ok=True)
        self.now = clock or (lambda: datetime.combine(starting.FIRST_WORKING_DAY, time(10)))
        self.database = Database(folder / "core-admin.sqlite")
        self.feed = feed or starting.practice_prices()
        self.library = Library(library)
        self.book = Book(self.database)
        self.record = Record(self.database)
        self.prices = Prices(self.database, self.note)
        self.checks = DailyChecks(self.database, not_sent=lambda db: self.payments.not_sent(db), note=self.note)
        self.database.make("CREATE TABLE IF NOT EXISTS jobs (day TEXT, job TEXT, PRIMARY KEY (day, job))")
        starting.load_once(self.database, self.book, self.prices, self.feed)
        crm_silent = lambda: text("crm_silent", self.now())  # noqa: E731
        self.crm = (JoinedCrm(crm, folder / "crm-new-clients.sqlite", crm_silent, ours=lambda: {row["client_id"] for row in self.database.rows("SELECT DISTINCT client_id FROM accounts")}) if crm
                    else Crm(folder / "crm-stand-in.sqlite", silent=crm_silent))
        self.aml = Aml(folder / "aml-stand-in.sqlite", silent=lambda: text("check_silent", self.now()), link=aml)
        self.onboarding = Onboarding(folder / "onboarding-stand-in.sqlite")
        self.old = OldRecords(self.database)
        self.bank = BankAccounts(self.database)
        self.looks = Looks(self)
        self.jobs = Jobs(self)
        self.trades = Trades(self)
        self.charges = Charges(self)
        self.other_charges = OtherCharges(self)
        self.runs = Runs(self)
        self.pensions = Pensions(self.database, self.old, self.note)
        self.stops = Stops(self)
        self.switches = Switches(self)
        self.approvals = Approvals(self)
        self.payments = Payments(self)
        self.requests = Requests(self)
        self.mistakes = Mistakes(self)
        self.client_view = ClientView(self)
        self.money_in = MoneyIn(self)
        self.new_clients = NewClients(self, folder / "approvals-stand-in.sqlite")
        self.messages = Messages(self)
        self.documents = Documents(self)
        self.updates = Updates(self)
        self.portal_files, self.portal_requests = PortalFiles(self), PortalRequests(self)
        self.payments_link = PaymentsLink(self)
        self.reading = Reading(self, model)
        self.answers = Answers(self)
        self.explaining = Explaining(self, self.reading.reader.model)
        self.test_runs = TestRuns(self.database)

    def run(self, now=None):
        """Does every job that is due and was not done yet, in the order of the clock. Safe to repeat: a job and the note
        that it was done are saved together."""
        now = now or self.now()
        if self.no_calendar(now):
            return
        done = {(row["day"], row["job"]) for row in self.database.rows("SELECT * FROM jobs")}
        for day in days_between(FIRST_DAY, now.date()):
            if not is_working_day(day):
                continue
            for name, at, job in self._jobs(day):
                due = datetime.combine(day, time.fromisoformat(at))
                if due > now or (f"{day}", name) in done:
                    continue
                with self.database.change() as db:
                    if db.execute("INSERT OR IGNORE INTO jobs VALUES (?, ?)", [f"{day}", name]).rowcount:
                        job(db, due)
        try:
            self.money_in.take_new_accounts()
            self.money_in.check_again()
            self.runs.prepare(now)
            self.other_charges.prepare_noted()
            self._look_for_mistakes(now)
            self.messages.look()
            self.documents.look()
        except NoAnswer:
            return  # without the CRM or the AML part all of this waits, and the next run goes on with it

    def _look_for_mistakes(self, now):
        """Once on each working day, after the check of the money book. One look sees everything, so days that were missed are not repeated."""
        done = [f"{now:%Y-%m-%d}", "Look for mistakes"]
        if (is_working_day(now.date()) and f"{now:%H:%M}" >= rule("daily_check_time", now) and self.jobs.may_work("ADM-3")
                and not self.database.rows("SELECT 1 FROM jobs WHERE day = ? AND job = ?", done)):
            self.mistakes.look()
            with self.database.change() as db:
                db.execute("INSERT OR IGNORE INTO jobs VALUES (?, ?)", done)

    def _jobs(self, day):
        return [("Load the prices", rule("price_time", day), lambda db, due: self.prices.load(db, due.date(), self.feed(due.date()))),
                ("Check the money book", rule("daily_check_time", day), lambda db, due: self.checks.run_inside(db, due, "Every working day"))]

    def note(self, db, who, what, about, details="", sums=(), at=None):
        """One line in the record, inside the change that it describes, with the versions of the documents behind it. sums are the ones that
        were used, and each of them names its document."""
        numbers = sorted(BEHIND.get(what, set()) | {number_of_the_document(found.source) for found in sums if found} - {None})
        only_for = AML if what in SHOW_A_STOP or sees_stops(self.job_of(who)) else ""  # the job that this person has now
        self.record.add(db, at or self.now(), who, what, about, details, only_for=only_for, documents=", ".join(f"{number} (version {self.library.version(number)})" for number in numbers))

    @staticmethod
    def no_calendar(now):
        """The message when nobody has put the bank holidays of this year into rules.json yet, or None. No job runs until then."""
        try:
            is_working_day(now.date())
        except RulesMissing as problem:
            return str(problem)
        return None

    def money_may_not_move(self):
        """Why nobody may approve or charge anything now, or None."""
        return self.checks.stopped(self.now()) or self.library.problem(self.now()) or self.no_calendar(self.now()) or self.not_answering()

    def not_answering(self):
        """The words when a tool does not answer that is needed for every payment, or None."""
        return self.crm.problem() or self.aml.problem()

    def last_day_with_a_price(self):
        return starting.last_practice_day()

    def value(self, number, day):
        """What an account is worth at the end of a day, with the steps of the sum."""
        account = self.book.account(number)
        units, cash = self.book.held(number, day)
        price = self.prices.last(account["option"], day)[1]
        return sums.value(units, price, day, cash)
