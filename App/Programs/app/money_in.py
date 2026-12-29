"""Accounts that onboarding opened, and money that comes in. Until the payments tool says when money arrived, the Payments Manager enters it.

Money that fits all rules goes into the account at once. Everything else waits for the team leader, and is not in the money book until then.
"""
from datetime import date

from app.access import HEAD_OF_SERVICE, PAYMENTS_MANAGER, TEAM_LEADER
from app.book import CLOSED, Line
from app.database import NotPossible
from app.dates import in_words
from app.exact import NotExact, from_pence, nearest_penny, to_pence
from app.names import is_own, plain
from app.other_charges import OPENING
from app.prices import OPTIONS
from app.rules import RulesMissing, rule, text
from app.stand_in import NoAnswer
from app.starting import OPENING_DAY
from app.sums import money, tax_year_starts

BOOKED, WAITS, SENT_BACK, WAS_SENT_BACK = "In the account", "Waits for the team leader", "To send back", "Sent back"
FIRST_MONEY = "Waiting for the first money"
ISA, PENSION, INVESTMENT = "Stocks and Shares ISA", "Personal Pension", "Investment Account"
DOCUMENT = {PENSION: "05", ISA: "06", INVESTMENT: "09"}  # where the smallest payment of each product stands
# What the payments tool is told about money for an account. These names are agreed between the two tools
FINE, BELOW_SMALLEST, ISA_YEAR, PENSION_YEAR, LIMIT_NOT_KNOWN, NO_ACCOUNT = "fine", "below_smallest", "isa_year", "pension_year", "limit_not_known", "no_open_account"
BOOKED_ALREADY = "booked_already"  # its answer to "book this" for a bank line that is here with another client or amount
NOT_THE_CLIENT = "not_the_client"  # only here: the payments tool looks at the sender itself
AMOUNTS = ("pounds", "relief_expected", "relief_received")


class MoneyIn:
    def __init__(self, tool):
        self.tool, self.database = tool, tool.database
        self.database.make("""CREATE TABLE IF NOT EXISTS money_in (row INTEGER PRIMARY KEY, account TEXT NOT NULL, arrived TEXT NOT NULL, pounds INTEGER NOT NULL, sender TEXT NOT NULL,
            monthly INTEGER NOT NULL, first INTEGER NOT NULL, relief_expected INTEGER NOT NULL, relief_received INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL, why TEXT NOT NULL,
            entered_by TEXT NOT NULL, decided_by TEXT, booked_on TEXT, limit_missing INTEGER NOT NULL DEFAULT 0)""",
                           "CREATE TABLE IF NOT EXISTS from_onboarding (account TEXT PRIMARY KEY, client_id TEXT, product TEXT, opened TEXT, opening_charge INTEGER, UNIQUE (client_id, product, opened))")
        if "line" not in {column["name"] for column in self.database.rows("PRAGMA table_info(money_in)")}:
            self.database.make("ALTER TABLE money_in ADD COLUMN line TEXT")  # the number of the bank line, when the payments tool books it
        self.database.make("CREATE UNIQUE INDEX IF NOT EXISTS one_booking_a_line ON money_in (line)")

    # New accounts

    def take_new_accounts(self):
        """Makes an account for each new line on onboarding's list. A line waits until the CRM knows the client. Safe to repeat."""
        known = {(row["client_id"], row["product"], row["opened"]) for row in self.database.rows("SELECT * FROM from_onboarding")}
        try:
            lines = self.tool.onboarding.ready_for_core_admin()
        except NoAnswer:
            return  # nobody else has to wait for onboarding
        for line in lines:
            if (line["client_id"], line["product"], line["opened"]) in known or not self.tool.crm.client(line["client_id"]):
                continue
            with self.database.change() as db:
                number = f"AC{line['client_id'][2:]}-{len(self.tool.book.accounts(db, client_id=line['client_id'])) + 1}"
                charge = line["opening_charge"]
                if not db.execute("INSERT OR IGNORE INTO from_onboarding VALUES (?, ?, ?, ?, ?)", [number, line["client_id"], line["product"], line["opened"], charge and to_pence(charge)]).rowcount:
                    continue
                self.make_account(db, number, line["client_id"], line["product"], line["option"], line["opened"], "from onboarding's list")

    def make_account(self, db, number, client_id, product, option, opened, origin):
        """db is the change in which the caller saves where the account comes from."""
        db.execute("INSERT INTO accounts (number, client_id, product, option, status, opened) VALUES (?, ?, ?, ?, ?, ?)", [number, client_id, product, option, FIRST_MONEY, opened])
        if product == PENSION:
            db.execute("INSERT INTO pensions (account) VALUES (?)", [number])
        self.tool.note(db, "The tool", "Account made", number, f"{client_id}, {product}, {origin}")

    # Reading

    def all(self, **which):
        where = " AND ".join(f'"{name}" IS ?' for name in which) or "1"
        return [row | {name: from_pence(row[name]) for name in AMOUNTS} for row in self.database.rows(f"SELECT * FROM money_in WHERE {where} ORDER BY row", list(which.values()))]

    def one(self, row):
        return next(iter(self.all(row=row)), None)

    def relief_expected(self, account):
        """Tax relief that HMRC still has to pay. It is not part of the value."""
        return sum((row["relief_expected"] - row["relief_received"] for row in self.all(account=account, state=BOOKED)), from_pence(0))

    def without_option(self):
        """Accounts with cash that nobody can invest, because the client has not chosen an option yet."""
        return [account for account in self.tool.book.accounts(status="Open") if not account["option"] and account["cash"]]

    # The rules

    def check(self, account, pounds, arrived, monthly=False, line=None):
        """For the payments tool: FINE, or the name of what is wrong, with all the words for a person. pounds is what the client pays, without the tax
        relief. It is an answer and never an error, because an error would hold up all other lines of the bank.
        line is the number of the bank line: when it is booked already, it does not count a second time."""
        found = self.tool.book.account(account)
        if not found or found["status"] in CLOSED:
            return {"answer": NO_ACCOUNT, "words": text("no_open_account", arrived)}
        wrong = self._against_the_rules(found, pounds, self._relief(found, pounds, arrived), arrived, monthly, line)
        return {"answer": wrong[0][0], "words": " ".join(words for _, words in wrong)} if wrong else {"answer": FINE, "words": ""}

    def against(self, account, pounds, relief, arrived, sender, monthly):
        """What a person has to look at before this money goes into the account: pairs of a name and the words."""
        client = self.tool.crm.client(account["client_id"])
        found = [] if is_own(sender, client, self.tool.crm.people(account["client_id"])) else [(NOT_THE_CLIENT, text("money_not_from_client", arrived, sender=sender))]
        return found + self._against_the_rules(account, pounds, relief, arrived, monthly)

    def _against_the_rules(self, account, pounds, relief, arrived, monthly, line=None):
        """The day on which the money arrived decides which numbers count."""
        product, found = account["product"], []
        sizes = rule("smallest_payments", arrived)[product]
        smallest = (sizes["first"] if account["status"] == FIRST_MONEY else 0) if product == INVESTMENT else sizes["monthly" if monthly else "single"]
        if pounds < smallest:  # what the client pays counts, without the tax relief
            found.append((BELOW_SMALLEST, text("money_too_small", arrived, smallest=f"{smallest:,}", document=DOCUMENT[product])))
        missing = self.limit_is_missing(account, arrived)
        too_much = None if missing else self._too_much(account, pounds + relief, arrived, line)
        return found + ([(LIMIT_NOT_KNOWN, missing)] if missing else [(ISA_YEAR if product == ISA else PENSION_YEAR, too_much)] if too_much else [])

    @staticmethod
    def _relief(account, pounds, arrived):
        percent = rule("relief_percent", arrived) if account["product"] == PENSION else 0
        return nearest_penny(pounds * percent / (100 - percent))

    def _limit(self, account, arrived):
        """The rule with the limit of the tax year for this account, and the words when a payment goes above it. None for an account without a limit."""
        if account["product"] == INVESTMENT:
            return None
        if account["product"] == ISA:
            return "isa_year", "isa_too_much"
        first_taken = self.tool.pensions.of(account["number"])["first_taken_on"]
        return ("yearly_allowance_after_first_withdrawal", "pension_too_much_after") if first_taken and first_taken <= f"{arrived}" else ("pension_year", "pension_too_much")

    def limit_is_missing(self, account, arrived):
        """The reason in words when nobody has entered the limit of this tax year yet, or None."""
        limit = self._limit(account, arrived)
        try:
            return limit and rule(limit[0], arrived) and None
        except RulesMissing:
            return text("no_yearly_limit", arrived, start=in_words(tax_year_starts(arrived)))

    def _too_much(self, account, total, arrived, line=None):
        """If this payment goes above the limit of the tax year: the words, or None. The relief counts for a pension."""
        if not self._limit(account, arrived):
            return None
        limit, words = self._limit(account, arrived)
        paid = total + sum(row["pounds"] + row["relief_expected"] for row in self.all(account=account["number"], state=BOOKED) if (line is None or row["line"] != line) and tax_year_starts(date.fromisoformat(row["arrived"])) == tax_year_starts(arrived))
        if paid <= rule(limit, arrived):
            return None
        return f"{text(words, arrived, total=money(paid))} {text('older_payments', arrived, first_day=in_words(OPENING_DAY))}".strip()

    def missing_for(self, row):
        """The same reason for money that waits already. It can go into the account when somebody has entered the limit."""
        return self.limit_is_missing(self.tool.book.account(row["account"]), date.fromisoformat(row["arrived"]))

    def only_back(self, row):
        """Nobody here may allow more than the yearly limit of an ISA."""
        account = self.tool.book.account(row["account"])
        return bool(account["product"] == ISA and not self.missing_for(row) and self._too_much(account, row["pounds"], date.fromisoformat(row["arrived"])))

    def check_again(self):
        """Money that waited for a limit, after somebody has entered it. When it fits all rules now, it goes into the account like any other money.
        Otherwise the team leader sees the reasons of today. Safe to repeat."""
        for row in self.all(state=WAITS, limit_missing=1):
            account, arrived = self.tool.book.account(row["account"]), date.fromisoformat(row["arrived"])
            if self.limit_is_missing(account, arrived):
                continue
            try:
                with self.database.change() as db:
                    if not db.execute("SELECT 1 FROM money_in WHERE row = ? AND state = ? AND limit_missing = 1", [row["row"], WAITS]).fetchone():
                        continue  # somebody has decided since the list above was read
                    why = self.against(account, row["pounds"], row["relief_expected"], arrived, row["sender"], row["monthly"])
                    db.execute("UPDATE money_in SET why = ?, limit_missing = 0 WHERE row = ?", [" ".join(words for _, words in why), row["row"]])
                    self.tool.note(db, "The tool", "Money in checked again", row["account"], "Waits for the team leader" if why else "It fits all rules now")
                    if not why:
                        self._book(db, row["row"])
            except NotPossible:
                continue  # such as no price yet today. The next run tries again

    # What people do

    def enter(self, account, arrived, pounds, sender, who, job, monthly=False, again=False):
        """The Payments Manager saw this money in the bank account. Gives the row."""
        if job != PAYMENTS_MANAGER:
            raise NotPossible(text("only_payments_manager", self.tool.now()))
        found, sender, now = self.tool.book.account(account), sender.strip(), self.tool.now()
        if self.tool.payments_joined:
            raise NotPossible(text("payments_tool_does_it", now))
        if not found or found["status"] in CLOSED:
            raise NotPossible(text("no_open_account", now))
        if not sender:
            raise NotPossible(text("write_the_sender", self.tool.now()))
        if arrived > now.date():
            raise NotPossible(text("choose_day_arrived", self.tool.now()))
        try:
            pence = to_pence(pounds if pounds is not None else 0)
        except NotExact:
            raise NotPossible(text("type_the_amount", self.tool.now())) from None
        if pence <= 0:
            raise NotPossible(text("more_than_zero", self.tool.now()))
        relief = self._relief(found, from_pence(pence), arrived)
        with self.database.change() as db:
            before = db.execute("SELECT sender FROM money_in WHERE account = ? AND arrived = ? AND pounds = ?", [account, f"{arrived}", pence]).fetchall()
            if not again and any(plain(row["sender"]) == plain(sender) for row in before):
                raise NotPossible(text("money_entered_before", now))
            why = self.against(found, from_pence(pence), relief, arrived, sender, monthly)
            row = db.execute("""INSERT INTO money_in (account, arrived, pounds, sender, monthly, first, relief_expected, state, why, entered_by, limit_missing) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             [account, f"{arrived}", pence, sender, int(monthly), int(found["status"] == FIRST_MONEY), to_pence(relief), WAITS, " ".join(words for _, words in why), who, int(LIMIT_NOT_KNOWN in dict(why))]).lastrowid
            self.tool.note(db, who, "Money in entered", account, f"{money(from_pence(pence))} pounds from {sender}" + (", waits for the team leader" if why else ""))
            if not why:
                self._book(db, row)
        return row

    def from_the_bank(self, line, client_id, pounds, arrived, sender, who):
        """The payments tool holds this money and says "book this". One bank line is booked once, and money that does not fit our rules stays there."""
        with self.database.change() as db:
            before = db.execute("SELECT account, pounds FROM money_in WHERE line = ?", [line]).fetchone()
            if before:
                its_client = self.tool.book.account(before["account"], db)["client_id"]
                same = (its_client, before["pounds"]) == (client_id, to_pence(pounds))
                return {"answer": FINE, "words": ""} if same else {"answer": BOOKED_ALREADY, "words": text("line_booked_already", self.tool.now(), client=its_client)}
            account = self.account_of(client_id)
            answer = self.check(account, pounds, arrived)
            if answer["answer"] != FINE:
                return answer
            found = self.tool.book.account(account, db)
            row = db.execute("""INSERT INTO money_in (account, arrived, pounds, sender, monthly, first, relief_expected, state, why, entered_by, line) VALUES (?, ?, ?, ?, 0, ?, ?, ?, '', ?, ?)""",
                             [account, f"{arrived}", to_pence(pounds), sender, int(found["status"] == FIRST_MONEY), to_pence(self._relief(found, pounds, arrived)), WAITS, who, line]).lastrowid
            self.tool.note(db, who, "Money in entered", account, f"{money(pounds)} pounds from {sender}")
            self._book(db, row)
        return answer

    def account_of(self, client_id):
        """The open account of this client, or a closed one, or None."""
        accounts = self.tool.book.accounts(client_id=client_id)
        return next((row["number"] for row in sorted(accounts, key=lambda row: row["status"] in CLOSED)), None)

    def relief_arrived(self, db, account, pounds):
        """HMRC paid this tax relief, and it was expected for the oldest payments first."""
        left = to_pence(pounds)
        for row in db.execute("SELECT row, relief_expected - relief_received AS open FROM money_in WHERE account = ? AND state = ? ORDER BY row", [account, BOOKED]).fetchall():
            part = min(left, max(0, row["open"]))
            left -= part
            db.execute("UPDATE money_in SET relief_received = relief_received + ? WHERE row = ?", [part, row["row"]])

    def _book(self, db, row):
        """Puts the money into the account, and into its option at the price of the day. The first money opens the account.
        Only money that still waits can be booked, so nothing goes in twice or after it was sent back."""
        found, now = db.execute("SELECT * FROM money_in WHERE row = ?", [row]).fetchone(), self.tool.now()
        if found["state"] != WAITS:
            raise NotPossible(text("already_done", now))
        number, pounds, cause = found["account"], from_pence(found["pounds"]), f"Money in {row}"
        problem = self.tool.money_may_not_move()
        if problem:
            raise NotPossible(problem)
        account = self.tool.book.account(number, db)
        if account["status"] in CLOSED:
            raise NotPossible(text("no_open_account", now))
        self.tool.book.write(db, now, "Money in", cause, [Line(number, "outside", -pounds), Line(number, "cash", pounds)])
        self.tool.trades.buy(db, number, pounds, cause)
        db.execute("UPDATE money_in SET state = ?, booked_on = ?, first = ? WHERE row = ?", [BOOKED, f"{now:%Y-%m-%d}", int(account["status"] == FIRST_MONEY), row])
        if account["status"] == FIRST_MONEY:
            db.execute("UPDATE accounts SET status = 'Open', first_money = ? WHERE number = ?", [f"{now:%Y-%m-%d}", number])
            self.tool.note(db, "The tool", "Account opened", number, "The first money is in it")
            if any(line["opening_charge"] for part in ("from_onboarding", "new_accounts") for line in db.execute(f"SELECT opening_charge FROM {part} WHERE account = ?", [number])):
                self.tool.other_charges.prepare(db, OPENING, number, "The tool", "Named on onboarding's list")

    def _decide(self, db, row, job):
        if job not in (TEAM_LEADER, HEAD_OF_SERVICE):
            raise NotPossible(text("only_service_leaders", self.tool.now()))
        found = db.execute("SELECT * FROM money_in WHERE row = ?", [row]).fetchone()
        if not found or found["state"] != WAITS:
            raise NotPossible(text("already_done", self.tool.now()))
        return found

    def use(self, row, who, job):
        """The team leader has settled it with the client: the money goes into the account."""
        with self.database.change() as db:
            found = self._decide(db, row, job)
            missing = self.missing_for(self.one(row))
            if missing:
                raise NotPossible(missing)
            if self.only_back(self.one(row)):
                raise NotPossible(text("isa_only_back", self.tool.now()))
            self._book(db, row)
            db.execute("UPDATE money_in SET decided_by = ? WHERE row = ?", [who, row])
            self.tool.note(db, who, "Money in: put into the account", found["account"], f"Money in {row}")

    def send_back(self, row, who, job):
        """It never was in the money book, so nothing is booked. Then the Payments Manager returns it."""
        with self.database.change() as db:
            found = self._decide(db, row, job)
            db.execute("UPDATE money_in SET state = ?, decided_by = ? WHERE row = ?", [SENT_BACK, who, row])
            self.tool.note(db, who, "Money in: to send back", found["account"], f"Money in {row}")

    def was_sent_back(self, row, who, job):
        if job != PAYMENTS_MANAGER:
            raise NotPossible(text("only_payments_manager", self.tool.now()))
        if self.tool.switches.money_is_stopped():
            raise NotPossible(text("money_is_stopped", self.tool.now()))
        with self.database.change() as db:
            if not db.execute("UPDATE money_in SET state = ? WHERE row = ? AND state = ?", [WAS_SENT_BACK, row, SENT_BACK]).rowcount:
                raise NotPossible(text("already_done", self.tool.now()))
            self.tool.note(db, who, "Money in: sent back", self.one(row)["account"], f"Money in {row}")

    def choose_option(self, account, option, who):
        """The client told Customer Services how to invest the cash."""
        if option not in OPTIONS:
            raise NotPossible(text("choose_an_option", self.tool.now(), options=f"{', '.join(OPTIONS[:-1])} or {OPTIONS[-1]}"))
        with self.database.change() as db:
            found = self.tool.book.account(account, db)
            if not found or found["option"] or found["status"] in CLOSED:
                raise NotPossible(text("already_done", self.tool.now()))
            problem = found["cash"] and self.tool.money_may_not_move()
            if problem:
                raise NotPossible(problem)
            db.execute("UPDATE accounts SET option = ? WHERE number = ?", [option, account])
            self.tool.trades.buy(db, account, found["cash"], f"The client chose {option}")
            self.tool.note(db, who, "Option chosen", account, option)
