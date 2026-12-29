"""Our own mistakes: fixed rules find them, Customer Services says yes or no, and a second person approves the correction.

Rule E5 finds requests that are late. There is nothing to correct in them, so they are only listed.
"""
import json
from datetime import date

from app import jobs
from app.access import HEAD_OF_COMPLIANCE, HEAD_OF_SERVICE, PAYMENTS_MANAGER, TEAM_LEADER
from app.book import CLOSED, POTS, Line, NotRight
from app.client_view import words_for
from app.database import NotPossible
from app.dates import in_words
from app.exact import from_pence, to_pence
from app.other_charges import PAPER, SAME_DAY, TAKEN, is_free_with
from app.rules import named, rule, text
from app.sums import money
from app.suspicion import keep_out
from app.ten_checks import HOLD

WAITS_SERVICE, WAITS_APPROVAL, PUT_RIGHT, NO_MISTAKE = "Waits for Customer Services", "Waits for approval", "Put right", "No mistake"
PREPARED, APPROVED, REFUSED = "Waits for the Head of Compliance", "Approved", "Refused"  # a correction of a line
NOT_OF_A_CLIENT = ("tax", "charges", "outside")


def rule_words(name, day):
    """What one of the rules E1 to E5 finds, in words."""
    return text(f"mistake_{name.lower()}", day)


class Mistakes:
    def __init__(self, tool):
        self.tool, self.database = tool, tool.database
        self.database.make(
            """CREATE TABLE IF NOT EXISTS mistakes (number TEXT PRIMARY KEY, rule TEXT, key TEXT UNIQUE, cause TEXT, client_id TEXT, account TEXT, pounds INTEGER, what TEXT, evidence TEXT,
                found_on TEXT, state TEXT, decided_by TEXT, decided_at TEXT, sent_back TEXT, sent_back_by TEXT, request TEXT, movement INTEGER)""",
            "CREATE TABLE IF NOT EXISTS mistake_approvals (mistake TEXT, who TEXT, job TEXT, opened_at TEXT, at TEXT, counts INTEGER NOT NULL DEFAULT 1)",
            """CREATE TABLE IF NOT EXISTS line_corrections (row INTEGER PRIMARY KEY, movement INTEGER, account TEXT, wrong TEXT, "right" TEXT, pounds INTEGER, prepared_by TEXT, prepared_on TEXT,
                state TEXT, decided_by TEXT, decided_on TEXT, why TEXT, new_movement INTEGER)""")

    # Finding them

    def look(self):
        """Looks at everything, also at the old records of 2026. What was found before is not found again."""
        known = {row["key"] for row in self.all()}
        new = [one for one in [*self._twice(), *self._sent_later(), *self._waiting_money(), *self._free_paper()] if one["key"] not in known]
        if not new:
            return
        with self.database.change() as db:
            for one in new:
                last = db.execute("SELECT MAX(number) FROM mistakes").fetchone()[0]
                row = one | {"number": f"M-{int(last[2:]) + 1 if last else 1:04}", "pounds": to_pence(one["pounds"]), "evidence": json.dumps(one["evidence"]),
                             "found_on": f"{self.tool.now():%Y-%m-%d}", "state": WAITS_SERVICE}
                if db.execute(f"INSERT OR IGNORE INTO mistakes ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values())).rowcount:
                    self.tool.note(db, "The tool", "Possible mistake found", row["number"], f"{row['account']}: {rule_words(row['rule'], self.tool.now())}")

    def _charges(self):
        """Every one-off charge that was taken, the old ones and ours, in the order of the days."""
        accounts = {row["client_id"]: row["number"] for row in self.tool.book.accounts()}
        clients = {row["number"]: row["client_id"] for row in self.tool.book.accounts()}
        old = [{"name": f"Charge {row['number']}", "client_id": row["client_id"], "account": accounts.get(row["client_id"]), "kind": row["service"], "day": row["date_taken"], "pounds": row["amount"],
                "asked": f"{row['client_asked']}. {row['note'] or ''}".strip(), "request": None} for row in self.tool.old.charges()]
        ours = [{"name": f"One-off charge {row['row']}", "client_id": clients[row["account"]], "account": row["account"], "kind": row["kind"], "day": row["decided_on"], "pounds": row["pounds"],
                 "asked": row["asked"], "request": row["request"]} for row in self.tool.other_charges.all(state=TAKEN)]
        return sorted((row for row in old + ours if row["account"]), key=lambda row: row["day"])

    @staticmethod
    def _of_a_charge(rule_name, charge, evidence):
        return {"rule": rule_name, "key": f"{rule_name} {charge['name']}", "cause": f"{rule_name} {charge['kind']} {charge['day']}", "client_id": charge["client_id"], "account": charge["account"],
                "pounds": charge["pounds"], "what": charge["kind"], "evidence": evidence}

    @staticmethod
    def _side_by_side(*charges):
        return {"columns": [""] + [charge["name"] for charge in charges],
                "rows": [["What", *(charge["kind"] for charge in charges)], ["Taken on", *(_day(charge["day"]) for charge in charges)], ["Pounds", *(money(charge["pounds"]) for charge in charges)],
                         ["Did the client ask?", *(charge["asked"] for charge in charges)]]}

    def _twice(self):
        """E1. Two same-day payments of two requests are two services, so they are not the same charge."""
        last = {}
        for charge in self._charges():
            same = (charge["client_id"], charge["kind"])
            before = last.get(same)
            if before and _days(before["day"], charge["day"]) <= rule("same_charge_within", charge["day"]) and not (charge["request"] and before["request"] and charge["request"] != before["request"]):
                yield self._of_a_charge("E1", charge, self._side_by_side(before, charge))
            last[same] = charge

    def _sent_later(self):
        """E2."""
        old = {(row["client_id"], row["date_asked"]): (row["number"], row["date_paid"]) for row in self.tool.old.withdrawals() if row["same_day"] == "Yes"}
        for charge in self._charges():
            if charge["kind"] != SAME_DAY:
                continue
            if charge["request"]:
                sent = min((row["sent_on"] for row in self.tool.payments.of_request(charge["request"]) if row["sent_on"]), default=None)
                name, asked = charge["request"], (self.tool.requests.one(charge["request"]) or {"at": charge["day"]})["at"][:10]
            else:
                name, sent = old.get((charge["client_id"], charge["day"]), (None, None))
                asked = charge["day"]
            if sent and sent > asked:
                yield self._of_a_charge("E2", charge, {"columns": ["", f"Withdrawal {name}"], "rows": [
                    ["Asked for as a same-day payment on", _day(asked)], ["Sent on", _day(sent)], [f"{charge['name']}, taken on {_day(charge['day'])}", f"{money(charge['pounds'])} pounds"]]})

    def _waiting_money(self):
        """E3: less was paid than asked for, or money waits to go out and no payment is open for it."""
        explained, accounts = {}, {row["client_id"]: row["number"] for row in self.tool.book.accounts()}
        for row in self.all(rule="E3"):
            explained[row["account"]] = explained.get(row["account"], 0) + (row["pounds"] if not row["request"] else 0)
        known = {row["key"] for row in self.all(rule="E3")}
        for row in self.tool.old.withdrawals():
            if not row["date_paid"] or row["paid"] >= row["asked"] or row["note"]:
                continue
            account, missing = accounts.get(row["client_id"]), row["asked"] - row["paid"]
            if f"E3 {row['number']}" not in known:
                explained[account] = explained.get(account, 0) + missing
            yield {"rule": "E3", "key": f"E3 {row['number']}", "cause": f"E3 {row['number']}", "client_id": row["client_id"], "account": account, "pounds": missing, "what": f"The missing part of {row['number']}",
                   "evidence": {"columns": ["", f"Withdrawal {row['number']}"], "rows": [["Asked for", f"{money(row['asked'])} pounds on {_day(row['date_asked'])}"],
                                ["Paid", f"{money(row['paid'])} pounds on {_day(row['date_paid'])}"], ["Missing, and no reason in the record", f"{money(missing)} pounds"]]}}
        for part in self.tool.payments.not_paid():
            payment, key = self.tool.payments.as_saved(part["payment"]), f"E3 {part['difference']}"
            if key not in known:
                explained[payment["account"]] = explained.get(payment["account"], 0) + part["pounds"]
            yield {"rule": "E3", "key": key, "cause": key, "client_id": payment["client_id"], "account": payment["account"], "pounds": part["pounds"], "what": f"The missing part of {payment['request']}",
                   "evidence": {"columns": ["", f"Payment {payment['number']}"], "rows": [["Sent", f"{money(payment['for_client'])} pounds on {_day(payment['sent_on'])}"],
                                ["Not paid by the bank", f"{money(part['pounds'])} pounds, known since {_day(part['day'])}"]]}}
        with self.database.change() as db:
            waiting = self.tool.payments.not_sent(db)
        for account, pounds in self.tool.book.pots("going_out").items():
            left = pounds - waiting.get(account, 0) - explained.get(account, 0)
            if left > 0:
                yield {"rule": "E3", "key": f"E3 {account} {left}", "cause": f"E3 {account} {left}", "client_id": self.tool.book.account(account)["client_id"], "account": account, "pounds": left,
                       "what": "Money that waits to go out", "evidence": {"columns": ["", "Pounds"], "rows": [["In \"Money going out\"", money(pounds)], ["In payments that are not sent yet", money(waiting.get(account, 0))]]}}

    def _free_paper(self):
        """E4: only when Client Care has confirmed the support note."""
        for charge in self._charges():
            if charge["kind"] == PAPER:
                note = next((note for note in self.tool.crm.support_notes(charge["client_id"]) if note["confirmed"] and is_free_with(note)), None)
                if note:
                    evidence = self._side_by_side(charge)
                    evidence["rows"].append(["Support note", note["what_we_do"]])
                    yield self._of_a_charge("E4", charge, evidence)

    def late(self):
        """E5: open requests that are later than document 15 allows, with the days. Requests that are on hold are left out."""
        today = self.tool.now().date()
        found = [(row, self.tool.requests.days_late(row, today)) for row in self.tool.requests.open() if self.tool.requests.stage(row) != HOLD]
        return sorted((pair for pair in found if pair[1]), key=lambda pair: -pair[1])

    # Reading

    def all(self, **which):
        """confirmed says if Customer Services said yes. After an approver sent it back it is only found again."""
        where = " AND ".join(f'"{name}" = ?' for name in which) or "1"
        return [row | {"pounds": from_pence(row["pounds"]), "evidence": json.loads(row["evidence"]), "confirmed": row["state"] in (WAITS_APPROVAL, PUT_RIGHT)}
                for row in self.database.rows(f"SELECT * FROM mistakes WHERE {where} ORDER BY number", list(which.values()))]

    def one(self, number):
        return next(iter(self.all(number=number)), None)

    def line_of(self, mistake):
        """The line that the client sees for this mistake: the charge, or the withdrawal of which a part is missing. None for money that waits without a line."""
        name = mistake["key"].removeprefix(f"{mistake['rule']} ")
        if mistake["rule"] == "E3":
            old = next((row for row in self.tool.old.withdrawals(mistake["client_id"]) if row["number"] == name), None)
            return old and {"day": old["date_paid"], "words": "Withdrawal", "account": mistake["account"], "pounds": old["paid"]}
        charge = next((charge for charge in self._charges() if charge["name"] == name), None)
        return charge and {"day": charge["day"], "words": words_for(charge["kind"]), "account": charge["account"], "pounds": charge["pounds"]}

    def approvals(self, number):
        return self.database.rows("SELECT * FROM mistake_approvals WHERE mistake = ? AND counts", [number])

    def total(self, mistake):
        """If one mistake touches several clients, the total decides who approves (document 13)."""
        return sum(row["pounds"] for row in self.all(cause=mistake["cause"]) if row["state"] != NO_MISTAKE)

    def approvers(self, mistake):
        """The jobs that must approve this correction, all of them."""
        today, total = self.tool.now(), self.total(mistake)
        step = "up to the first limit" if total <= rule("correction_leader_up_to", today) else "up to the second limit" if total <= rule("correction_head_up_to", today) else "above"
        return rule("correction_approvers", today)[step]

    def problem(self, mistake, who, job, stands_in=False):
        """Why this person cannot decide about the correction now, or None. stands_in: the team leader is away, or said yes to it before."""
        if mistake["state"] in (PUT_RIGHT, NO_MISTAKE) or mistake["request"]:
            return text("already_done", self.tool.now())
        if mistake["state"] == WAITS_SERVICE:
            return text("service_first", self.tool.now())
        if self._has_complaint(mistake):
            return text("open_complaint", self.tool.now())
        needed, given = self.approvers(mistake), {row["job"] for row in self.approvals(mistake["number"])}
        if job not in needed and not (needed == [TEAM_LEADER] and job == HEAD_OF_SERVICE and stands_in):
            return text("one_approves" if len(needed) == 1 else "both_approve", self.tool.now(), jobs=" and the ".join(needed))
        if job in given:
            return text("you_approved_already", self.tool.now(), jobs=" and the ".join(set(needed) - given))
        if who == mistake["decided_by"]:
            return text("said_yes_yourself", self.tool.now())
        return self.tool.money_may_not_move()

    def _has_complaint(self, mistake):
        return bool(self.tool.crm.client(mistake["client_id"])["open_complaint"])

    # Deciding

    def _waiting_for_service(self, number):
        mistake = self.one(number)
        if not mistake or mistake["state"] != WAITS_SERVICE:
            raise NotPossible(text("already_done", self.tool.now()))
        if self._has_complaint(mistake):
            raise NotPossible(text("open_complaint", self.tool.now()))
        return mistake

    def _set(self, db, number, **values):
        db.execute(f"UPDATE mistakes SET {', '.join(f'{name} = ?' for name in values)} WHERE number = ?", [*values.values(), number])

    def say_yes(self, number, who):
        """Customer Services agrees that it is a mistake. The missing part of a withdrawal becomes a request, because it is the client's own money."""
        with self.database.change() as db:
            mistake = self._waiting_for_service(number)
            request = self.tool.requests.missing_part(db, mistake, who) if mistake["rule"] == "E3" else None
            self._set(db, number, state=WAITS_APPROVAL, decided_by=who, decided_at=f"{self.tool.now():%Y-%m-%d %H:%M}", sent_back=None, sent_back_by=None, request=request)
            self.tool.note(db, who, "Correction: yes", number, f"{mistake['account']}, {money(mistake['pounds'])} pounds")
            self._line(db, mistake, jobs.TAKEN, who)

    def say_no(self, number, who):
        with self.database.change() as db:
            mistake = self._waiting_for_service(number)
            self._set(db, number, state=NO_MISTAKE, decided_by=who, decided_at=f"{self.tool.now():%Y-%m-%d %H:%M}")
            self.tool.note(db, who, "Correction: no", number, mistake["account"])
            self._line(db, mistake, jobs.NOT_USED, who)

    def _line(self, db, mistake, decision, who):
        """One line for each decision of a person, also for the second one after an approver refused."""
        self.tool.jobs.suggestion(db, "ADM-3", f"Correction {mistake['number']} of {mistake['account']}", suggestion(mistake), f"{mistake['rule']}: {rule_words(mistake['rule'], self.tool.now())}", decision, who, f"Mistake {mistake['number']}")

    def approve(self, number, who, job, stands_in=False):
        """With the last approval the charge goes back into the client's account, at the price of the day."""
        def work(db, mistake):
            db.execute("INSERT INTO mistake_approvals (mistake, who, job, opened_at, at) VALUES (?, ?, ?, ?, ?)",
                       [number, who, job, self.tool.looks.at(db, f"Mistake {number}", who), f"{self.tool.now():%Y-%m-%d %H:%M:%S}"])
            self.tool.note(db, who, "Correction approved", number, f"{job}, {money(mistake['pounds'])} pounds" + (", the team leader worked on it or is away" if stands_in and job == HEAD_OF_SERVICE else ""))
            if len(self.approvals(number)) + 1 < len(self.approvers(mistake)):
                return
            account, pounds, cause = mistake["account"], mistake["pounds"], f"Correction {number}"
            if self.tool.book.account(account)["status"] in CLOSED:
                raise NotPossible(text("account_is_closed", self.tool.now()))
            movement = self.tool.book.write(db, self.tool.now(), f"{mistake['what']}: charge given back", cause, [Line(account, "charges", -pounds), Line(account, "cash", pounds)])
            self.tool.trades.buy(db, account, pounds, cause)
            self._set(db, number, state=PUT_RIGHT, movement=movement)
        self._decide(number, who, job, stands_in, work)

    def refuse(self, number, who, job, why, stands_in=False):
        """Back to Customer Services, with the reason."""
        keep_out(self.tool.now(), why)

        def work(db, mistake):
            if not why.strip():
                raise NotPossible(text("write_why", self.tool.now()))
            db.execute("UPDATE mistake_approvals SET counts = 0 WHERE mistake = ?", [number])
            self._set(db, number, state=WAITS_SERVICE, sent_back=why.strip(), sent_back_by=who)
            self.tool.note(db, who, "Correction refused", number, why.strip())
        self._decide(number, who, job, stands_in, work)

    def _decide(self, number, who, job, stands_in, work):
        with self.database.change() as db:
            mistake = self.one(number)
            problem = self.problem(mistake, who, job, stands_in)
            if problem:
                raise NotPossible(problem)
            work(db, mistake)

    def request_for_the_rest(self, payment):
        """The number of the last request for a part of this payment that the bank did not pay, or None."""
        keys = {f"E3 {part['difference']}" for part in self.tool.payments.not_paid(payment=payment)}
        return next((row["request"] for row in reversed(self.all(rule="E3")) if row["key"] in keys and row["request"]), None)

    def paid(self, db, request):
        """The missing part was sent, so this mistake is put right."""
        db.execute("UPDATE mistakes SET state = ? WHERE request = ?", [PUT_RIGHT, request])

    # A wrong line, with no money for a client. The Payments Manager prepares it, and the Head of Compliance approves it

    def lines(self, **which):
        """The corrections of a line that were prepared so far."""
        where = " AND ".join(f'"{name}" = ?' for name in which) or "1"
        return [row | {"pounds": from_pence(row["pounds"])} for row in self.database.rows(f"SELECT * FROM line_corrections WHERE {where} ORDER BY row", list(which.values()))]

    def _in_line(self, movement, wrong, right, pounds):
        """The lines of this movement that hold the amount in the wrong pot, less what was corrected before."""
        if wrong not in NOT_OF_A_CLIENT or right not in NOT_OF_A_CLIENT:
            raise NotPossible(text("not_clients_money", self.tool.now(), pots=", ".join(POTS[pot] for pot in NOT_OF_A_CLIENT)))
        lines = [line for line in self.tool.book.lines(movement=movement) if line["pot"] == wrong]
        moved = -sum(line["pounds"] for line in self.tool.book.lines(cause=f"Correction of movement {movement}") if line["pot"] == wrong)
        if wrong == right or pounds is None or pounds <= 0 or not lines or pounds > abs(sum(line["pounds"] for line in lines)) - abs(moved):
            raise NotPossible(text("movement_without_amount", self.tool.now(), movement=movement, pot=POTS[wrong]))
        return lines

    def prepare_line(self, movement, wrong, right, pounds, who, job):
        """An amount was written into the wrong pot. Nothing changes in the book yet."""
        if job != PAYMENTS_MANAGER:
            raise NotPossible(text("only_payments_manager", self.tool.now()))
        with self.database.change() as db:
            account = self._in_line(movement, wrong, right, pounds)[0]["account"]
            row = db.execute("""INSERT INTO line_corrections (movement, account, wrong, "right", pounds, prepared_by, prepared_on, state) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                             [movement, account, wrong, right, to_pence(pounds), who, f"{self.tool.now():%Y-%m-%d}", PREPARED]).lastrowid
            self.tool.note(db, who, "Correction of a line prepared", account, line_words({"movement": movement, "wrong": wrong, "right": right, "pounds": pounds}))
        return row

    def _decide_line(self, db, row, state, who, why=None, new=None):
        db.execute("UPDATE line_corrections SET state = ?, decided_by = ?, decided_on = ?, why = ?, new_movement = ? WHERE row = ?", [state, who, f"{self.tool.now():%Y-%m-%d}", why, new, row["row"]])
        self.tool.note(db, who, f"Correction of a line: {state.lower()}", row["account"], ". ".join(filter(None, [line_words(row), why, new and f"New movement {new}"])))

    def _prepared(self, row, job):
        if job != HEAD_OF_COMPLIANCE:
            raise NotPossible(text("only_head_compliance", self.tool.now()))
        found = self.lines(row=row)
        if not found or found[0]["state"] != PREPARED:
            raise NotPossible(text("already_done", self.tool.now()))
        return found[0]

    def approve_line(self, row, who, job):
        """The old line stays, and a new movement refers to it."""
        with self.database.change() as db:
            line = self._prepared(row, job)
            problem = self.tool.money_may_not_move()
            if problem:
                raise NotPossible(problem)
            movement, wrong, right, pounds = line["movement"], line["wrong"], line["right"], line["pounds"]
            sign = 1 if sum(one["pounds"] for one in self._in_line(movement, wrong, right, pounds)) > 0 else -1
            try:
                new = self.tool.book.write(db, self.tool.now(), "Correction", f"Correction of movement {movement}", [Line(line["account"], wrong, -sign * pounds), Line(line["account"], right, sign * pounds)])
            except NotRight as problem:
                raise NotPossible(str(problem)) from None
            self._decide_line(db, line, APPROVED, who, new=new)

    def refuse_line(self, row, who, job, why):
        keep_out(self.tool.now(), why)
        with self.database.change() as db:
            line = self._prepared(row, job)
            if not why.strip():
                raise NotPossible(text("write_why_payments", self.tool.now()))
            self._decide_line(db, line, REFUSED, who, why.strip())


def line_words(line):
    """What a correction of a line does, in words."""
    return f"Movement {line['movement']}: {money(line['pounds'])} pounds from \"{POTS[line['wrong']]}\" to \"{POTS[line['right']]}\""


def suggestion(mistake):
    """What the tool suggests, in a few words."""
    return f"Pay out the missing {money(mistake['pounds'])} pounds" if mistake["rule"] == "E3" else f"Give back {money(mistake['pounds'])} pounds"


def limit_words(tool, mistake):
    """Who approves it, and why."""
    first, second = rule("correction_leader_up_to", tool.now()), rule("correction_head_up_to", tool.now())
    total, needed = tool.mistakes.total(mistake), tool.mistakes.approvers(mistake)
    limit = f"up to {first:,} pounds" if needed == [TEAM_LEADER] else f"above {second:,} pounds" if len(needed) > 1 else f"above {first:,} and up to {second:,} pounds"
    more = f" {text('several_clients', tool.now(), total=money(total))}" if total != mistake["pounds"] else ""
    return text("one_approves_because" if len(needed) == 1 else "both_approve_because", tool.now(), jobs=" and the ".join(needed), limit=limit, source=named("correction_leader_up_to")) + more


def _day(text):
    return in_words(date.fromisoformat(text))


def _days(earlier, later):
    return (date.fromisoformat(later) - date.fromisoformat(earlier)).days
