"""The four messages that the tool sends alone, after 5 send checks. A message that does not pass all of them waits for Customer Services.

"Sent" is a made-up sending: no message leaves this computer. The words are in texts.json. No AI writes them.
"""
from datetime import date

from app.access import TEAM_LEADER
from app.bank import CALL_BACK
from app.database import NotPossible
from app.dates import in_words, working_days_since
from app.requests import AMOUNT, BANK_ACCOUNT
from app.rules import RulesMissing, rule, text
from app.stand_in import NoAnswer
from app.sums import DAYS, money
from app.ten_checks import HOLD

SENT, WAITS, BY_A_PERSON, NOT_NEEDED = "Sent", "Waits for Customer Services", "Sent by a person", "Not needed"
JOB = "ADM-2"
NEEDED = {AMOUNT: "n2_amount", BANK_ACCOUNT: "n2_bank_account"}  # the names of the texts
EMAIL, LARGE_PRINT = "Email", "Letter in large print"
NOT_ASKED = {"N1": 5, "N3": 4}  # this message goes out anyway, so the list does not claim that the check was true
RIGHT, WRONG = "Right", "Wrong"
KINDS_OF_WRONG = ("Wrong client", "Should have gone to a person", "Money or bank account wrong", "Told something to the wrong person", "Wrong detail", "Something missing", "Wrong words", "Too late", "Other")


class Messages:
    def __init__(self, tool):
        self.tool, self.database = tool, tool.database
        self.database.make("""CREATE TABLE IF NOT EXISTS messages (row INTEGER PRIMARY KEY, request TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL, client_id TEXT NOT NULL,
            address TEXT, made_as TEXT NOT NULL, words TEXT NOT NULL, state TEXT NOT NULL, why TEXT NOT NULL, at TEXT NOT NULL, decided_by TEXT, decided_at TEXT,
            check_needed INTEGER NOT NULL DEFAULT 0, check_result TEXT, check_kind TEXT, checked_by TEXT, checked_at TEXT, UNIQUE (request, key))""")

    # Reading

    def all(self, **which):
        where = " AND ".join(f'"{name}" = ?' for name in which) or "1"
        return [row | {"number": f"Message {row['row']}"} for row in self.database.rows(f"SELECT * FROM messages WHERE {where} ORDER BY row", list(which.values()))]

    def one(self, row):
        return next(iter(self.all(row=row)), None)

    # Which messages are due

    def look(self):
        """Every request, so that nothing is missed when the tool stopped between two steps. Safe to repeat."""
        for request in self.tool.requests.all(old=0):
            self.about(request["number"])

    def about(self, number):
        """Makes each message that is due for this request and was not made before."""
        request = self.tool.requests.one(number)
        if request["old"] or not request["client_id"]:
            return
        known = {row["key"] for row in self.all(request=number)}
        try:
            for kind, key, words in self._due(request):
                if key not in known:
                    self._make(request, kind, key, words)
        except (RulesMissing, NoAnswer):
            return  # the next run tries again

    def _due(self, request):
        """(kind, key, words) of each message that belongs to this request now."""
        today, account = self.tool.now().date(), self.tool.book.account(request["account"]) if request["account"] else None
        known_amount = (request["amount"] is not None or request["everything"]) and request["second_amount"] is None
        if account and not request["missing_part"] and not request["ended"]:
            bank = self.tool.requests.bank_of(request)
            if known_amount and not self.tool.requests.due_is_not_known(request):
                yield "N1", "N1", self._n1(request, account, bank, today)
            missing = [NEEDED[one] for one in self.tool.requests.needed(request)]  # without a stop. A stop is asked by send check 5
            if missing:
                yield "N2", f"N2 {' '.join(missing)}", text("n2", today, needed=" and ".join(text(name, today) for name in missing))
        for bank in self.tool.bank.of(request["client_id"], today):
            if bank["request"] == request["number"] and bank["state"] == CALL_BACK:
                yield "N3", f"N3 {bank['row']}", text("n3", today, last_4=bank["last_4"])
        for payment in self.tool.payments.of_request(request["number"]):
            if payment["state"] == "Sent":
                bank, sent = self.tool.bank.one(payment["bank_account"], today), date.fromisoformat(payment["sent_on"])
                words = text("n4", today, amount=money(payment["for_client"]), last_4=bank["last_4"], day=in_words(sent))
                tax = 0 if request["missing_part"] else request["booked_tax"]
                yield "N4", f"N4 {payment['number']}", words + (f" {text('n4_tax', today, tax=money(tax))}" if tax else "")

    def _n1(self, request, account, bank, today):
        """The number of days is the one that counted when the client asked, with the extra days for a new bank account."""
        days = rule(DAYS[account["product"]], request["asked_on"]) + (rule("extra_days_new_bank_account", request["asked_on"]) if bank and bank["request"] == request["number"] else 0)
        words = (text("n1_everything", today, product=account["product"], days=days) if request["everything"]
                 else text("n1", today, amount=money(request["amount"]), product=account["product"], days=days))
        return words + (f" {text('n1_same_day', today)}" if request["same_day"] else "")

    # The 5 send checks

    def checks(self, request, kind, key):
        """(number, what is wrong or None) for each send check. N3 goes to the old contact details and also when a warning sign is open. N1 goes
        out also when the request is on hold, because its absence would give the stop away."""
        client, today = self.tool.crm.client(request["client_id"]), self.tool.now().date()
        return [(1, text("sent_before", today) if self._made_before(request, kind, key) else None), (2, self._details(client, kind, today)), (3, self._support(client, today)),
                (4, text("sign_is_open", today) if kind != "N3" and self._sign(request) else None),
                (5, text("on_hold", today) if kind != "N1" and self._is_on_hold(request) else None)]

    def _is_on_hold(self, request):
        """A request that was paid shows "Paid", also when the client was stopped later. Then its messages go on as before."""
        return self.tool.requests.stage(request) == HOLD

    def _made_before(self, request, kind, key):
        """N3 counts for each bank account, so each new account gives its own warning at once."""
        made = self.all(request=request["number"], kind=kind)
        return any(self.tool.bank.are_the_same(row["key"].split()[1], key.split()[1]) for row in made) if kind == "N3" else bool(made)

    def _address(self, client, kind, today):
        """The email address of the main contact. For N3 the one from before, when it changed a short time ago."""
        return client["email_before"] if kind == "N3" and self.tool.crm.changed_lately(client["email_changed_on"], today) else client["email"]

    def _details(self, client, kind, today):
        changed = [day for day in (client["email_changed_on"], client["phone_changed_on"]) if self.tool.crm.changed_lately(day, today)]
        if changed and kind != "N3":
            return text("details_are_new", today, changed=in_words(date.fromisoformat(max(changed))))
        return None if self._address(client, kind, today) else text("no_address", today)

    def warnings(self, client, today):
        """What a person should know before writing to this client: send checks 2 and 3."""
        return [problem for problem in (self._details(client, None, today), self._support(client, today)) if problem]

    def _support(self, client, today):
        """A note counts also before Client Care has confirmed it. The tool can make a letter in large print, and nothing else."""
        note = next((note["what_we_do"] for note in self.tool.crm.support_notes(client["client_id"]) if not in_large_print(note)), None)
        if note:
            return text("support_need", today, note=note)
        until = client["letters_paused_until"]
        return text("letters_paused", today, until=in_words(date.fromisoformat(until))) if until and until >= f"{today}" else None

    def _sign(self, request):
        return bool((request["warning"] or request["order_to_ai"]) and not request["warning_by"] or self.tool.crm.waiting_permissions(request["client_id"]))

    # Making them

    def _make(self, request, kind, key, words):
        """Sent, or put aside for Customer Services. It is saved in one step with its line in the lists."""
        now, client = self.tool.now(), self.tool.crm.client(request["client_id"])
        today = now.date()
        with self.database.change() as db:
            wrong = [problem for _, problem in self.checks(request, kind, key) if problem]
            if not self.tool.jobs.may_work(JOB):
                wrong.insert(0, text("messages_are_off", today))
            as_what = LARGE_PRINT if any(in_large_print(note) for note in self.tool.crm.support_notes(client["client_id"])) else EMAIL
            sent = db.execute("SELECT COUNT(*) FROM messages WHERE state = ?", [SENT]).fetchone()[0]
            needed = not wrong and sent % rule("second_check_every", today) == 0
            words = "\n\n".join([text("message_start", today, name=client["main_contact"]), words, ("" if wrong else f"{text('message_end', today)} ") + text("message_person", today)])
            row = db.execute("""INSERT OR IGNORE INTO messages (request, kind, key, client_id, address, made_as, words, state, why, at, check_needed) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             [request["number"], kind, key, client["client_id"], self._address(client, kind, today), as_what, words, WAITS if wrong else SENT, " ".join(wrong), f"{now:%Y-%m-%d %H:%M}", int(needed)])
            if not row.rowcount:
                return
            name = text(f"{kind.lower()}_name", today)
            if wrong:
                # Not in the list of the jobs, and the record does not say why: it could be a stop
                self.tool.note(db, "The tool", f"Message {kind} waits", request["number"], name)
                return
            self.tool.note(db, "The tool", f"Message {kind} sent", request["number"], name)
            self.tool.jobs.alone(db, JOB, f"Message {row.lastrowid} for request {request['number']}", f"Sent {kind}: {name}", f"Request {request['number']} and the fixed words of {kind}",
                                 ". ".join(text(f"send_check_{no}", today) for no in range(1, 6) if no != NOT_ASKED.get(kind)), "Needed" if needed else "Not needed")

    # What people do

    def _settle(self, row, who, state, what):
        with self.database.change() as db:
            found = self.one(row)
            if not found or found["state"] != WAITS:
                raise NotPossible(text("already_done", self.tool.now()))
            if state == BY_A_PERSON and self.on_hold(found):
                raise NotPossible(text("nobody_writes", self.tool.now(), on_hold=text("on_hold", self.tool.now())))
            db.execute("UPDATE messages SET state = ?, decided_by = ?, decided_at = ? WHERE row = ?", [state, who, f"{self.tool.now():%Y-%m-%d %H:%M}", row])
            self.tool.note(db, who, what, found["request"], found["kind"])

    def on_hold(self, message):
        return message["kind"] != "N1" and self._is_on_hold(self.tool.requests.one(message["request"]))

    def by_a_person(self, row, who):
        """An adviser wrote to the client, or called."""
        self._settle(row, who, BY_A_PERSON, "Message sent by a person")

    def not_needed(self, row, who):
        self._settle(row, who, NOT_NEEDED, "Message not needed")

    # Second checks

    def to_check(self):
        """(message, working days late) for each message that the team leader still has to check (rule second_check_within)."""
        today, found = self.tool.now().date(), []
        for row in self.all(check_needed=1):
            if not row["check_result"]:
                made = date.fromisoformat(row["at"][:10])
                waited = working_days_since(made, today)
                found.append((row, max(0, waited - rule("second_check_within", made))))
        return found

    def second_check(self, row, who, job, answer, kind=None):
        """Right, or Wrong with a kind. There is no box to write in: a text cannot be counted, and somebody could write a suspicion there."""
        if job != TEAM_LEADER:
            raise NotPossible(text("only_team_leader", self.tool.now(), job=TEAM_LEADER))
        if answer not in (RIGHT, WRONG):
            raise NotPossible(text("choose_right_or_wrong", self.tool.now()))
        if answer == WRONG and kind not in KINDS_OF_WRONG:
            raise NotPossible(text("choose_what_was_wrong", self.tool.now()))
        with self.database.change() as db:
            found = self.one(row)
            if not found or not found["check_needed"] or found["check_result"]:
                raise NotPossible(text("already_done", self.tool.now()))
            kind = kind if answer == WRONG else None
            db.execute("UPDATE messages SET check_result = ?, check_kind = ?, checked_by = ?, checked_at = ? WHERE row = ?", [answer, kind, who, f"{self.tool.now():%Y-%m-%d %H:%M}", row])
            self.tool.note(db, who, "Second check", found["request"], f"{found['number']}: {answer}" + (f", {kind}" if kind else ""))
            self.tool.jobs.second_check(db, JOB, f"{found['number']} for request {found['request']}", answer, kind, who)


def in_large_print(note):
    return "large print" in note["what_we_do"].casefold()
