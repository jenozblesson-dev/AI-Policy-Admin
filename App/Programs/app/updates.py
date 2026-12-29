"""The news for the CRM, through a read-only link. An update has five fields: its own number, the client, the account or the request, the day, and one of the fixed texts.

It never holds an amount, a status or a reason. A request that waits gives no news, whatever it waits for, so a stop can't be seen here, also not by something missing.
The news is worked out from what is saved anyway, so nothing is forgotten, and nothing is told twice.
"""
from fastapi import Request
from fastapi.responses import JSONResponse, PlainTextResponse

from app import door
from app.book import NEVER_OPENED

KEY = "FERNHAVEN_CORE_ADMIN_KEY_CRM"
LARGEST = 2 ** 63 - 1  # of a number in the file
OPENED, TAKEN_BACK, RECEIVED = "Account opened", "Account taken back", "Payment received"
REQUESTED, SENT, CAME_BACK, REFUSED = "Withdrawal requested", "Payment sent", "Payment came back", "Payment refused by the bank"
TEXTS = (OPENED, TAKEN_BACK, RECEIVED, REQUESTED, SENT, CAME_BACK, REFUSED)  # the last one comes only from the payments tool, and an older CRM does not know it

# (text, what it is about, client, reference, day, place in the order). What the CRM knows from 2026 is no news
WHAT_HAPPENED = f"""
    SELECT '{OPENED}' AS text, number AS key, client_id AS client, number AS reference, opened AS day, 0 AS place, number AS inside
        FROM accounts WHERE number IN (SELECT account FROM new_accounts UNION SELECT account FROM from_onboarding)
    UNION ALL SELECT '{TAKEN_BACK}', number, client_id, number, closed, 1, number FROM accounts WHERE status = '{NEVER_OPENED}'
    UNION ALL SELECT '{RECEIVED}', money_in.row, accounts.client_id, account, booked_on, 2, money_in.row FROM money_in JOIN accounts ON accounts.number = account WHERE booked_on IS NOT NULL
    UNION ALL SELECT '{REQUESTED}', number, client_id, number, asked_on, 3, number FROM requests WHERE client_id IS NOT NULL AND NOT old AND NOT missing_part
    UNION ALL SELECT '{SENT}', number, client_id, request, sent_on, 4, number || ' 1' FROM payments WHERE sent_on IS NOT NULL
    UNION ALL SELECT '{CAME_BACK}', number, client_id, request, came_back_on, 4, number || ' 2' FROM payments WHERE came_back_on IS NOT NULL
    UNION ALL SELECT '{REFUSED}', number, client_id, request, refused_on, 4, number || ' 3' FROM payments WHERE refused_on IS NOT NULL
    ORDER BY day, place, inside"""


class Updates:
    def __init__(self, tool):
        self.database = tool.database
        # AUTOINCREMENT: a number is never used again, so "everything after number 41" misses nothing
        self.database.make("CREATE TABLE IF NOT EXISTS updates (number INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT, key TEXT, client TEXT, reference TEXT, day TEXT, UNIQUE (text, key))")

    def after(self, number):
        with self.database.change() as db:
            told = {(row["text"], row["key"]) for row in db.execute("SELECT text, key FROM updates")}
            for row in db.execute(WHAT_HAPPENED).fetchall():
                if (row["text"], f"{row['key']}") not in told:
                    db.execute("INSERT INTO updates (text, key, client, reference, day) VALUES (?, ?, ?, ?, ?)", [row["text"], f"{row['key']}", row["client"], row["reference"], row["day"]])
        return [{"number": row["number"], "client": row["client"], "reference": row["reference"], "day": row["day"], "update": row["text"]}
                for row in self.database.rows("SELECT * FROM updates WHERE number > ? ORDER BY number", [number])]


def add(app, tool, key):
    @app.get("/link/updates")
    def for_the_crm(request: Request, after: str = "0"):
        if not door.fits(request, key):
            return JSONResponse({"error": "no key"}, 401)
        if not after.isdecimal() or int(after) > LARGEST:
            return PlainTextResponse("", 422)
        return JSONResponse({"updates": tool.updates.after(int(after))})
