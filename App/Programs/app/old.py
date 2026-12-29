"""The withdrawals, transfers and charges of 2026, copied once as old records. They are shown and can be asked about, but not worked out again."""
from app.crm import COMPLAINTS_DATA
from app.exact import from_pence, to_pence
from app.starting import _exact, day_text, sheet

COLUMNS = {
    "withdrawals": ("Withdrawals", {
        "Withdrawal ID": "number", "Client ID": "client_id", "Product": "product", "Amount asked for (pounds)": "asked", "Date asked": "date_asked",
        "Same-day payment?": "same_day", "Time approved": "time_approved", "Date paid": "date_paid", "Amount paid (pounds)": "paid",
        "Status": "status", "Note": "note"}),
    "transfers": ("Transfers", {
        "Transfer ID": "number", "Client ID": "client_id", "In or out": "in_or_out", "Amount (pounds)": "amount",
        "Full papers received": "papers_received", "Date finished": "date_finished", "Status": "status"}),
    "charges": ("Charges", {
        "Charge ID": "number", "Client ID": "client_id", "Service": "service", "Date taken": "date_taken", "Amount (pounds)": "amount",
        "Did the client ask for the service?": "client_asked", "Note": "note"}),
}
MONEY = {"asked", "paid", "amount"}


class OldRecords:
    def __init__(self, database):
        self.database = database
        database.make(*(f"CREATE TABLE IF NOT EXISTS old_{part} ({', '.join(columns.values())})" for part, (_, columns) in COLUMNS.items()))
        self._copy_once()

    def _copy_once(self):
        if self.database.rows("SELECT 1 FROM old_withdrawals LIMIT 1"):
            return
        file = COMPLAINTS_DATA / "client-history.xlsx"
        found = {part: sheet(name, file) for part, (name, _) in COLUMNS.items()}
        with self.database.change() as db:
            for part, (_, columns) in COLUMNS.items():
                for row in found[part]:
                    values = [None if row[theirs] is None else to_pence(_exact(row[theirs])) if ours in MONEY else day_text(row[theirs])
                              for theirs, ours in columns.items()]
                    db.execute(f"INSERT INTO old_{part} VALUES ({', '.join('?' * len(values))})", values)

    def _rows(self, part, client_id):
        rows = self.database.rows(f"SELECT * FROM old_{part} WHERE ? IS NULL OR client_id = ? ORDER BY number", [client_id, client_id])
        return [{name: from_pence(value) if name in MONEY and value is not None else value for name, value in row.items()} for row in rows]

    def withdrawals(self, client_id=None):
        return self._rows("withdrawals", client_id)

    def transfers(self, client_id=None):
        return self._rows("transfers", client_id)

    def charges(self, client_id=None):
        return self._rows("charges", client_id)
