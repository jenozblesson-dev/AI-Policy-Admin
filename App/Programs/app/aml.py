"""The AML part (tool 2) behind the section "AML reviews". The only fact that this tool uses from it is "payments stopped: yes or no", and it never
saves that, or anything else from there, in its own files.

The setting "aml_reviews" switches it on. In the test copy, in the practice runs and in most tests, a stand-in with its own file takes the place of
the AML part, so nothing there can reach the real one.
"""
import sqlite3

from app import model, refusals
from app.aml_link import Silent
from app.stand_in import NoAnswer, StandIn


class Aml:
    def __init__(self, file, silent, link=None):
        """silent() gives the words for a page when there is no answer. They say nothing about AML, because everybody sees them."""
        self.link, self.silent, self.joined = link, silent, bool(link) or model.aml_reviews()
        if link or not self.joined:
            return
        self.database = StandIn(file, silent)
        try:
            self.database.make("CREATE TABLE IF NOT EXISTS stopped (client_id TEXT PRIMARY KEY)")
        except (sqlite3.Error, NoAnswer) as problem:
            refusals.note(refusals.STAND_IN, problem)  # each question says it again

    def problem(self):
        """The words for a page when the AML part does not answer now, or None."""
        if not self.link:
            return self.database.problem("stopped") if self.joined else None
        try:
            self.clients()
        except NoAnswer as problem:
            return str(problem)
        return None

    def clients(self):
        """(whose payments are stopped, whom the AML part knows), over the link."""
        try:
            return self.link.clients()
        except Silent:
            raise NoAnswer(self.silent()) from None

    def approved(self):
        """(application, client) of each application that the AML part has approved now. Always the whole list, so that no question names a client."""
        if not self.link:
            raise NoAnswer(self.silent())
        try:
            return self.link.approved()
        except Silent:
            raise NoAnswer(self.silent()) from None

    def stopped(self):
        """The clients whose payments the AML part stops: always the whole list, so that no question names a client. No answer is never "none"."""
        if self.link:
            return self.clients()[0]
        return {row["client_id"] for row in self.database.rows("SELECT client_id FROM stopped")} if self.joined else set()

    # The stand-in only: what the AML team does in the AML part

    def stop(self, client_id):
        with self.database.change() as db:
            db.execute("INSERT OR IGNORE INTO stopped VALUES (?)", [client_id])

    def release(self, client_id):
        with self.database.change() as db:
            db.execute("DELETE FROM stopped WHERE client_id = ?", [client_id])
