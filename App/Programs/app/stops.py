"""If the payments of a client are stopped: yes or no. No reason is stored here, and there is no place to write one (document 16).

A stop has two sources: the AML team sets it by hand on the page "Stops", or the AML part says so. Each one ends only where it began."""
from app.database import NotPossible
from app.rules import text

WHAT = "Stop changed"
# These entries of the record could show a stop, whoever made them. So does everything that the AML team does (section 5, point 8)
SHOW_A_STOP = {WHAT, "Stops opened", "Approval not possible, on hold"}


class Stops:
    def __init__(self, tool):
        self.tool, self.database = tool, tool.database
        self.database.make("""CREATE TABLE IF NOT EXISTS stops (client_id TEXT PRIMARY KEY, payments INTEGER NOT NULL, charges INTEGER NOT NULL, who TEXT, since TEXT)""",
                      # Our old record already shows W014 of FW1010 as on hold
                      "INSERT OR IGNORE INTO stops VALUES ('FW1010', 1, 0, 'The old record', '2026-12-01')")

    def all(self):
        """The stops that were set by hand."""
        return self.database.rows("SELECT * FROM stops WHERE payments ORDER BY client_id")

    def of(self, client_id):
        return next(iter(self.database.rows("SELECT * FROM stops WHERE client_id = ?", [client_id])), None)

    def is_stopped(self, client_id):
        by_the_part = client_id in self.tool.aml.stopped()  # asked first and for every client, so that a silent AML part looks the same for all
        found = self.of(client_id)
        return by_the_part or bool(found and found["payments"])

    def set(self, client_id, who, payments, charges):
        """charges is for the rare case that the law freezes everything. Otherwise a missing charge would give the stop away."""
        if charges and not payments:
            raise NotPossible(text("stop_both", self.tool.now()))
        with self.database.change() as db:
            db.execute("INSERT OR REPLACE INTO stops VALUES (?, ?, ?, ?, ?)", [client_id, int(payments), int(charges), who, f"{self.tool.now():%Y-%m-%d}"])
            self.tool.note(db, who, WHAT, client_id, f"Payments {'stopped' if payments else 'released'}{', charges too' if charges else ''}")
