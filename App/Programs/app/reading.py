"""From the words of a client to a filled in request. The request gets its number at once. Then the AI reads the words, or a person fills in the
short form. What a person corrects is kept, and each reading gives one line in the numbered list when a person has decided."""
import json

from app import client_words, model as our_model
from app.database import NotPossible
from app.jobs import MODEL, NOT_USED, TAKEN
from app.model import Model, ModelStopped, is_on_this_computer
from app.phone_note import IDENTITY, PENSION_WISE, TAX, confirmed
from app.reader import Reader, is_new_account, is_same_day, wants_it_today
from app.rules import text
from app.stand_in import NoAnswer
from app.sums import money
from app.suspicion import keep_out
from app.ten_checks import HOLD
from app.who_asks import caller, find

JOB, THE_MODEL = "ADM-1", "The AI model"
TO_READ, READ, BY_HAND, THROWN_AWAY = "To read", "Read by the AI", "Filled in by hand", "Thrown away"


class Reading:
    def __init__(self, tool, model=None):
        self.tool, self.database, self.reader = tool, tool.database, Reader(model or Model())
        self.stopped = False  # the last try found no model
        self.database.make("""CREATE TABLE IF NOT EXISTS readings (request TEXT PRIMARY KEY, state TEXT NOT NULL, model TEXT, seconds REAL, words TEXT, left_out TEXT, suggested TEXT,
                                corrected TEXT, corrected_by TEXT, corrected_after INTEGER, decided INTEGER NOT NULL DEFAULT 0)""",
                           # A bank account number of the client waits here until the request is filled in. Only group Q may see it, so no page shows this table
                           "CREATE TABLE IF NOT EXISTS waiting_bank_accounts (request TEXT PRIMARY KEY, name TEXT, sort_code TEXT, full_number TEXT, asked INTEGER NOT NULL DEFAULT 0)",
                           # The scan of a letter, until the request is paid or has ended, so that the approver can compare it. It can hold a full account number, so only group Q opens it
                           "CREATE TABLE IF NOT EXISTS waiting_pictures (request TEXT, page INTEGER, picture BLOB, PRIMARY KEY (request, page))")

    # Looking at a reading

    def of(self, number):
        return next(iter(self.database.rows("SELECT * FROM readings WHERE request = ?", [number])), None)

    def found(self, number):
        """{what: the words in the text} that the AI found."""
        return json.loads(self.of(number)["words"] or "{}")

    def was_read(self, number):
        reading = self.of(number)
        return bool(reading) and reading["state"] == READ

    def left_out(self, number):
        return json.loads(self.of(number)["left_out"] or "[]")

    def corrected(self, number):
        return json.loads(self.of(number)["corrected"] or "{}")

    def is_running(self):
        return not self.stopped

    def may_read(self):
        return self.is_running() and self.tool.jobs.may_work(JOB)

    # A text comes in

    def arrive(self, who, words, how, sender=None, at=None, pictures=()):
        """pictures are the scan of a letter, and words are then what the second reading tool read. The request gets its number at once. A note of our own staff goes through the same words as every box. The words of a client are
        always kept, because nobody may lose a request."""
        at = at or self.tool.now()
        if how == "phone":
            keep_out(at, words)
        (sort_code, full_number), masked = client_words.take_out_bank_numbers(words.strip())
        reads = self.tool.jobs.may_work(JOB)
        with self.database.change() as db:
            number = self.tool.requests.arrive(db, who, at, masked, how, sender, unread=reads)
            db.execute("INSERT INTO readings (request, state) VALUES (?, ?)", [number, TO_READ if reads else BY_HAND])
            db.execute("INSERT INTO waiting_bank_accounts (request, sort_code, full_number) VALUES (?, ?, ?)", [number, sort_code, full_number])
            for page, picture in enumerate(pictures):
                db.execute("INSERT INTO waiting_pictures VALUES (?, ?, ?)", [number, page, picture])
        return number

    def look(self):
        """Reads what waits, one after the other. It is never done inside a change, because the model needs its time."""
        for row in self.database.rows("SELECT request FROM readings WHERE state = ? ORDER BY request", [TO_READ]):
            if not self.tool.jobs.may_work(JOB) or self.tool.crm.problem():
                return  # without the CRM nobody can say which client it is, so the model is not asked
            request = self.tool.requests.one(row["request"])
            pictures = self.pictures(request["number"])
            if pictures and not is_on_this_computer():
                self._for_a_person(request["number"])
                continue
            try:
                found = self.reader.read(request["words"], request["how"], self.tool.now(), pictures)
            except ModelStopped:
                self.stopped = True
                return
            self.stopped = False
            try:
                self._fill_in(request, found)
            except NoAnswer:
                return  # the text is read again when the CRM is back

    def _for_a_person(self, number):
        with self.database.change() as db:
            if self._is(db, number, TO_READ):
                db.execute("UPDATE readings SET state = ? WHERE request = ?", [BY_HAND, number])
                db.execute("UPDATE requests SET unread = 0 WHERE number = ?", [number])

    def pictures(self, number):
        return [row["picture"] for row in self.database.rows("SELECT picture FROM waiting_pictures WHERE request = ? ORDER BY page", [number])]

    @staticmethod
    def _nothing_waits(db, number, client_id):
        """With a client, the bank account number has its place in the list of the bank accounts."""
        if client_id:
            db.execute("DELETE FROM waiting_bank_accounts WHERE request = ?", [number])

    @staticmethod
    def forget_the_scan(db, number):
        """The request was paid or has ended."""
        db.execute("DELETE FROM waiting_pictures WHERE request = ?", [number])

    def _fill_in(self, request, found):
        number, words, how, who = request["number"], found.words, request["how"], request["entered_by"]
        amount, second = client_words.amount(words["amount"], request["words"]) if "amount" in words else (None, None)
        everything = "everything" in words
        if everything and amount is not None:
            everything, amount, second = False, None, None  # both cannot be true, so a person asks
        person = find(self.tool.crm, words.get("asks"), words.get("client"), request["words"])
        def said(what, key):
            """The words of a phone note that confirm it, as the fixed rules read them. An email or a letter never confirms anything."""
            return confirmed(what, words[key], request["words"], caller(self.tool.crm, person, words.get("asks"))) if how == "phone" and key in words else None
        passed = said(IDENTITY, "identity") if our_model.phone_notes_confirm() else None
        values = dict(client_id=person.client_id, client_words=words.get("client") if words.get("client") and not person.client_id else words.get("asks"), asker=person.asker, amount=amount, everything=everything,
                      second_amount=second, same_day=is_same_day(words.get("same_day"), request["words"]), wants_today=wants_it_today(words.get("same_day"), request["words"]),
                      identity_passed=bool(passed), identity_words=passed, wise=bool(said(PENSION_WISE, "pension_wise")),
                      tax_told=bool(said(TAX, "tax")), other_pension="Yes" if how == "phone" and "other_pension" in words else None, warning=words.get("warning"), order_to_ai=words.get("order"))
        with self.database.change() as db:
            if not self._is(db, number, TO_READ):
                return  # a person was quicker
            db.execute("UPDATE readings SET state = ?, model = ?, seconds = ?, words = ?, left_out = ?, suggested = ? WHERE request = ?",
                       [READ, found.model, found.seconds, json.dumps(words), json.dumps(found.left_out), _suggested(values), number])
            db.execute("UPDATE waiting_bank_accounts SET name = ?, asked = ? WHERE request = ?", [words.get("name_on_account"), int(is_new_account(words.get("new_account"))), number])
            self.tool.requests.fill_in(db, number, who, THE_MODEL, new_bank_account=self.waiting_bank_account(db, number), differs=self.differences(request, person.client_id, words), **values)
            self._nothing_waits(db, number, person.client_id)
            if found.no_order:
                self.tool.note(db, THE_MODEL, "Not an order to the AI", number, found.no_order)
        self.tool.requests.look_again(number)

    def waiting_bank_account(self, db, number):
        """The new bank account that the words of this request name: (name, sort code, number), an empty one when a part is missing, or None."""
        row = db.execute("SELECT * FROM waiting_bank_accounts WHERE request = ?", [number]).fetchone()
        if not row or not (row["asked"] or row["sort_code"] or row["full_number"]):
            return None
        whole = (row["name"], row["sort_code"], row["full_number"])
        return whole if all(whole) else ()

    def new_bank_account(self, number):
        with self.database.change() as db:
            return self.waiting_bank_account(db, number)

    def differences(self, request, client_id, words):
        """What does not fit our record, in one text, or None."""
        client, now = self.tool.crm.client(client_id) if client_id else None, self.tool.now()
        if not client:
            return words.get("new_details")
        products = [account["product"] for account in self.tool.book.accounts(client_id=client_id)]
        named = client_words.product(words.get("product") or "")
        found = [words.get("new_details")]
        if request["how"] == "email" and request["sender"] and request["sender"].casefold() != (client["email"] or "").casefold():
            found.append(text("address_differs", now, address=request["sender"]))
        if named and named not in products:
            found.append(text("product_differs", now, product=named))
        return " ".join(filter(None, found)) or None

    def after_the_client_was_chosen(self, db, request, client_id):
        """The rest of the reading, which needs the client: (the new bank account or None, what differs)."""
        reading = self.of(request["number"])
        if not reading or reading["state"] != READ or request["client_id"]:
            return None, request["differs"]
        bank = self.waiting_bank_account(db, request["number"])
        self._nothing_waits(db, request["number"], client_id)
        return bank, self.differences(request, client_id, json.loads(reading["words"]))

    # What a person does

    def _is(self, db, number, *states):
        return db.execute(f"SELECT 1 FROM readings WHERE request = ? AND state IN ({', '.join('?' * len(states))})", [number, *states]).fetchone()

    def waits_for_the_form(self, number):
        """If a person can fill in this request with the short form: the AI did not read it, or its reading was thrown away."""
        reading = self.of(number)
        return bool(reading) and (reading["state"] in (TO_READ, THROWN_AWAY, BY_HAND)) and not self.tool.requests.one(number)["asker"]

    def fill_in_by_hand(self, number, who, *, new_bank_account=None, differs=None, warning=None, **values):
        keep_out(self.tool.now(), differs, warning)
        with self.database.change() as db:
            if not self.waits_for_the_form(number):
                raise NotPossible(text("already_done", self.tool.now()))
            if self._is(db, number, TO_READ):
                db.execute("UPDATE readings SET state = ? WHERE request = ?", [BY_HAND, number])
            self.tool.requests.fill_in(db, number, who, who, new_bank_account=new_bank_account, differs=differs, warning=warning, **values)
            self._nothing_waits(db, number, values.get("client_id"))
        self.tool.requests.look_again(number)

    def correct(self, number, who, **values):
        """A person puts right what the AI read. Only what is really different counts as a correction."""
        keep_out(self.tool.now(), values.get("differs"), values.get("warning"))
        if not our_model.phone_notes_confirm():
            values.pop("identity_passed", None)  # the click on the request is the only way, and it is no correction of the AI
        with self.database.change() as db:
            if not self._is(db, number, READ):
                raise NotPossible(text("already_done", self.tool.now()))
            changed = self.tool.requests.correct(db, number, who, values)
            if not changed:
                return
            seconds = self.tool.looks.seconds_since(db, f"Reading {number}", who)
            db.execute("UPDATE readings SET corrected = ?, corrected_by = ?, corrected_after = ? WHERE request = ?", [json.dumps(self.corrected(number) | changed), who, seconds, number])
        self.tool.requests.look_again(number)

    def throw_away(self, number, who):
        """The request is empty again, with the words of the client. A person fills in the short form."""
        with self.database.change() as db:
            request = self.tool.requests.one(number)
            if not self._is(db, number, READ):
                raise NotPossible(text("already_done", self.tool.now()))
            on_hold = self.tool.requests.stage(request) == HOLD
            self.tool.requests.empty(db, number, who)
            if not on_hold:
                self._line(db, number, NOT_USED, who)
            db.execute("UPDATE readings SET state = ? WHERE request = ?", [THROWN_AWAY, number])

    # One line for each reading. A request on hold gives none, because the list must not show a stop

    def decided(self, db, request, who, booked):
        """The request is being booked, or it ends. An end without a correction says nothing about the AI."""
        number = request["number"]
        if not self._is(db, number, READ):
            return
        changed = self.corrected(number)
        if booked or (changed and self.tool.requests.stage(request) != HOLD):
            reading = self.of(number)
            self._line(db, number, "Changed: " + ", ".join(f"{name} to {value}" for name, value in changed.items()) if changed else TAKEN,
                       reading["corrected_by"] or who, reading["corrected_after"] if changed else None)

    def _line(self, db, number, decision, who, seconds=None):
        if db.execute("UPDATE readings SET decided = 1 WHERE request = ? AND NOT decided", [number]).rowcount:
            reading = self.of(number)
            self.tool.jobs.suggestion(db, JOB, f"Request {number}", reading["suggested"], f"The words of request {number}", decision, who, number, MODEL, reading["model"], seconds)


def _suggested(values):
    """What the AI filled in, without the words of the client and without a bank account."""
    how_much = "everything" if values["everything"] else f"{money(values['amount'])} pounds" if values["amount"] is not None else "no amount"
    return f"Client {values['client_id'] or 'not found'}, {how_much}, {'same-day' if values['same_day'] else 'normal'} payment"
