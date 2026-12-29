"""The monthly run: code prepares the charge of every open account, and the Payments Manager releases all of them with one click."""
from dataclasses import dataclass
from datetime import date, datetime, time

from app import jobs
from app.access import PAYMENTS_MANAGER
from app.charges import last_working_day, month_in_words, second_sum, second_value
from app.database import NotPossible
from app.dates import is_working_day
from app.exact import from_pence, to_pence
from app.other_charges import LEFT_OUT
from app.rules import named, rule, text
from app.starting import OPENING_DAY
from app.sums import money

WAITING, RELEASED, THROWN_AWAY = "Waiting", "Released", "Thrown away"


@dataclass(frozen=True)
class RunCheck:
    no: int
    name: str
    problem: str | None


def next_month(year, month):
    return (year + 1, 1) if month == 12 else (year, month + 1)


def split(month):
    return int(month[:4]), int(month[5:])


class Runs:
    def __init__(self, tool):
        self.tool, self.database = tool, tool.database
        self.database.make("CREATE TABLE IF NOT EXISTS runs (row INTEGER PRIMARY KEY, month TEXT, state TEXT, prepared_at TEXT, decided_by TEXT, decided_at TEXT)",
                           "CREATE UNIQUE INDEX IF NOT EXISTS one_run_a_month ON runs (month) WHERE state <> 'Thrown away'",
                           "CREATE TABLE IF NOT EXISTS run_lines (run INTEGER, account TEXT, pounds INTEGER)")

    def all(self, **which):
        where = " AND ".join(f'"{name}" = ?' for name in which) or "1"
        return self.database.rows(f"SELECT * FROM runs WHERE {where} ORDER BY month, row", list(which.values()))

    def waiting(self):
        return self.all(state=WAITING)

    # Preparing

    def prepare(self, now):
        """The run of each finished month, on the first working day of the next one. A run that was thrown away is only made again by a person."""
        if not self.tool.jobs.may_work("ADM-3"):
            return
        known, (year, month) = {run["month"] for run in self.all()}, (OPENING_DAY.year, OPENING_DAY.month)
        while (year, month) < (now.year, now.month):
            following = next_month(year, month)
            due = date(*following, 1)
            while not is_working_day(due):
                due = due.replace(day=due.day + 1)
            due = datetime.combine(due, time.fromisoformat(rule("daily_check_time", due)))
            if f"{year}-{month:02}" not in known and due <= now:
                with self.database.change() as db:
                    self._make(db, f"{year}-{month:02}", due)
            year, month = following

    def _make(self, db, month, at):
        """All open accounts, also one whose charges are stopped: this is only looked at when the run is shown or released."""
        if db.execute("SELECT 1 FROM runs WHERE month = ? AND state <> ?", [month, THROWN_AWAY]).fetchone():
            return
        run = db.execute("INSERT INTO runs (month, state, prepared_at) VALUES (?, ?, ?)", [month, WAITING, f"{at:%Y-%m-%d %H:%M}"]).lastrowid
        taken = self._taken(month)
        for account in self.tool.book.accounts(status="Open"):
            charge = self.tool.charges.for_month(account["number"], *split(month))
            if charge and account["number"] not in taken:
                db.execute("INSERT INTO run_lines VALUES (?, ?, ?)", [run, account["number"], to_pence(charge.sum.result)])
        self.tool.note(db, "The tool", "Monthly run prepared", f"Run {run}", month_in_words(month))

    def make_again(self, month, who, job):
        self._may(job)
        if not self.tool.jobs.may_work("ADM-3"):
            raise NotPossible(text("job_off", self.tool.now()))
        with self.database.change() as db:
            if any(run["state"] != THROWN_AWAY for run in self.all(month=month)) or not self.all(month=month):
                raise NotPossible(text("already_done", self.tool.now()))
            self._make(db, month, self.tool.now())

    def _taken(self, month):
        return {row["account"] for row in self.database.rows("SELECT account FROM monthly_charges WHERE month = ?", [month])}

    def frozen(self):
        """Accounts of clients whose charges are stopped as well, which happens only when the law freezes the money."""
        clients = {stop["client_id"] for stop in self.tool.stops.all() if stop["charges"]}
        return {account["number"] for account in self.tool.book.accounts() if account["client_id"] in clients}

    # Looking at it

    def lines(self, run):
        """The charge that was prepared for each account, in pounds. All of them, always: a missing one would show that a client was stopped."""
        return [row | {"pounds": from_pence(row["pounds"])} for row in self.database.rows("SELECT account, pounds FROM run_lines WHERE run = ? ORDER BY account", [run["row"]])]

    def left_out(self):
        """Charges that were prepared and never taken, because the charges of the client were stopped. Only the page "Stops" may show them.
        No later run takes them. They are taken when the client takes everything out."""
        rows = self.database.rows("""SELECT run_lines.account, run_lines.pounds, runs.month FROM run_lines JOIN runs ON runs.row = run_lines.run WHERE runs.state = ?
            AND NOT EXISTS (SELECT 1 FROM monthly_charges WHERE account = run_lines.account AND month = runs.month) ORDER BY runs.month, run_lines.account""", [RELEASED])
        return [{"account": row["account"], "what": month_in_words(row["month"]), "pounds": from_pence(row["pounds"])} for row in rows] + [
            {"account": row["account"], "what": row["kind"], "pounds": row["pounds"]} for row in self.tool.other_charges.all(state=LEFT_OUT)]

    def total(self, run):
        return sum((line["pounds"] for line in self.lines(run)), from_pence(0))

    def checks(self, run):
        """The 5 run checks. All must be true before a person can release the run."""
        lines, tool = self.lines(run), self.tool
        (year, month), today = split(run["month"]), tool.now().date()
        problems = {1: self._prices(lines, last_working_day(year, month)), 2: self._each_once(run, lines), 3: tool.checks.stopped(tool.now()),
                    4: self._second_sum(run, lines), 5: tool.library.problem(today)}
        return [RunCheck(no, text(f"run_check_{no}", today), problem) for no, problem in problems.items()]

    def _prices(self, lines, month_end):
        accounts = {account["number"]: account for account in self.tool.book.accounts()}
        options = sorted({accounts[line["account"]]["option"] for line in lines if accounts[line["account"]]["units"]})
        try:
            for day in (month_end, self.tool.now().date()):
                for option in options:
                    self.tool.prices.today(option, day)
        except NotPossible as problem:
            return str(problem)
        return None

    def _each_once(self, run, lines):
        numbers, taken = [line["account"] for line in lines], self._taken(run["month"])
        end = last_working_day(*split(run["month"]))
        expected = {account["number"] for account in self.tool.book.accounts(status="Open") if self.tool.charges.for_month(account["number"], end.year, end.month)}
        wrong = ([text("run_twice", self.tool.now(), account=number) for number in sorted(set(numbers)) if numbers.count(number) > 1]
                 + [text("run_missing", self.tool.now(), account=number) for number in sorted(expected - set(numbers) - taken)] + [text("run_not_open", self.tool.now(), account=number) for number in sorted(set(numbers) - expected)]
                 + [text("run_already_taken", self.tool.now(), account=number) for number in sorted(set(numbers) & taken)])
        return " ".join(wrong) or None

    def already_paid(self, run):
        """Accounts that paid for this month when the client asked for everything. They are not in the run, and are shown apart."""
        rows = self.database.rows("SELECT account, pounds, released_by FROM monthly_charges WHERE month = ? ORDER BY account", [run["month"]])
        inside = {line["account"] for line in self.lines(run)}
        return [row | {"pounds": from_pence(row["pounds"])} for row in rows if row["account"] not in inside and row["released_by"].startswith("Request ")]

    def _second_sum(self, run, lines):
        year, month = split(run["month"])
        valued, wrong = last_working_day(year, month), []
        for line in lines:
            account = self.tool.book.account(line["account"])
            days, all_days = self.tool.charges.days_open(account, year, month)
            second = second_sum(second_value(self.database, account, valued), account["product"], valued, days, all_days)
            if second != line["pounds"]:
                wrong.append(text("run_second_sum", self.tool.now(), account=line["account"], pounds=money(line["pounds"]), second=money(second)))
        return " ".join(wrong) or None

    def last_month(self, run):
        """The total of the month before, or None for the first month of the book."""
        year, month = split(run["month"])
        before = f"{year - 1}-12" if month == 1 else f"{year}-{month - 1:02}"
        found = [other for other in self.all(month=before) if other["state"] != THROWN_AWAY]
        return found[0] if found else None

    def unusual(self, run):
        """Each account whose charge changed a lot since the last month (rule charge_moved_percent), with the reason."""
        before, found = self.last_month(run), []
        if not before:
            return found
        earlier = {line["account"]: line["pounds"] for line in self.lines(before)}
        for line in self.lines(run):
            last = earlier.get(line["account"])
            if last is None or abs(line["pounds"] - last) * 100 <= last * rule("charge_moved_percent", run["prepared_at"]):
                continue
            found.append(line | {"last": last, "reason": self._reason(line["account"], run["month"], before["month"])})
        return found

    def _reason(self, number, month, before):
        account, (year, one) = self.tool.book.account(number), split(before)
        days, all_days = self.tool.charges.days_open(account, year, one)
        if days < all_days:
            return text("run_part_of_month", self.tool.now(), days=days, all_days=all_days, month=month_in_words(before))
        lines = [line for line in self.tool.book.lines(account=number) if line["day"][:7] == month]
        came = -sum(line["pounds"] for line in lines if line["pot"] == "outside" and line["pounds"] < 0 and line["kind"] != "Payment came back")
        went = sum(line["pounds"] for line in lines if line["pot"] in ("going_out", "tax") and line["kind"] == "Withdrawal")
        reasons = [text("run_money_in", self.tool.now(), pounds=money(came))] * bool(came) + [text("run_money_out", self.tool.now(), pounds=money(went))] * bool(went)
        return " ".join(reasons) or text("run_price_changed", self.tool.now())

    # Deciding

    def _may(self, job):
        if job != PAYMENTS_MANAGER:
            raise NotPossible(text("only_payments_manager", self.tool.now()))

    def _still_waiting(self, row):
        found = self.all(row=row)
        if not found or found[0]["state"] != WAITING:
            raise NotPossible(text("already_done", self.tool.now()))
        return found[0]

    def release(self, row, who, job):
        """Takes every charge of the run in one go: all of them, or none. Only the charge of a client whose charges are stopped stays in the
        account, and nothing here says so."""
        self._may(job)
        with self.database.change() as db:
            run = self._still_waiting(row)
            silent = self.tool.not_answering()
            if silent:
                raise NotPossible(silent)
            problems = [check.problem for check in self.checks(run) if check.problem]
            if problems:
                raise NotPossible(text("run_not_released", self.tool.now(), problems=" ".join(problems)))
            lines, name, frozen = self.lines(run), month_in_words(run["month"]), self.frozen()
            for line in lines:
                if line["account"] in frozen:
                    continue
                self.tool.charges.take(db, self.tool.charges.for_month(line["account"], *split(run["month"])), f"Monthly run {row}", who)
            self._decided(db, run, RELEASED, jobs.TAKEN, who, f"{len(lines)} charges for {name}, {money(sum(line['pounds'] for line in lines))} pounds")
            self.tool.checks.run_inside(db, self.tool.now(), "After the monthly run")

    def throw_away(self, row, who, job):
        """A rule was wrong. The rule is put right first, and then the run is made again."""
        self._may(job)
        with self.database.change() as db:
            run = self._still_waiting(row)
            self._decided(db, run, THROWN_AWAY, jobs.NOT_USED, who, f"{len(self.lines(run))} charges for {month_in_words(run['month'])}, {money(self.total(run))} pounds")

    def _decided(self, db, run, state, decision, who, suggested):
        db.execute("UPDATE runs SET state = ?, decided_by = ?, decided_at = ? WHERE row = ?", [state, who, f"{self.tool.now():%Y-%m-%d %H:%M}", run["row"]])
        self.tool.jobs.suggestion(db, "ADM-3", f"Monthly run for {month_in_words(run['month'])}", suggested, named("yearly_charge"), decision, who, f"Run {run['row']}")
        self.tool.note(db, who, f"Monthly run: {state.lower()}", f"Run {run['row']}", suggested)
