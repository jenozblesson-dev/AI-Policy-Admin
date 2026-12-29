"""Runs the practice sets for the Tests page. Only this part of the tool opens the tests folder.

"""
import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from app import client_words, model as our_model, refusals, sums
from app.database import NotPossible
from app.dates import in_words
from app.explainer import Explainer, steps_as_text
from app.figures import AFTER_TAX, Figure
from app.model import ModelStopped, NoUsableAnswer
from app.rules import VERSION, in_document, text
from app.sums import money

TESTS = Path(__file__).resolve().parent.parent / "tests"
NOT_NAMED = "not named"
SECURITY = "security questions"  # the part of a phone note that says if the client passed them. Not marked when a person confirms every note
PRODUCTS = "Personal Pension|Stocks and Shares ISA|Investment Account"


def code_that_ran():
    """The fingerprint of everything that decides what the tool does. Windows and Linux end a line differently, and that does not count."""
    project, found = TESTS.parent, hashlib.sha256()
    for file in sorted([*(project / "app").rglob("*.py"), *(project / name for name in ("rules.json", "texts.json", "settings.json"))], key=lambda file: file.as_posix()):
        found.update(file.relative_to(project).as_posix().encode() + file.read_bytes().replace(b"\r\n", b"\n"))
    return found.hexdigest()


def fixed_checks():
    """The result of X1 to X57 from the last saved run of all code tests, or None when that run had other code than now."""
    try:
        saved = json.loads((TESTS / "runs" / "fixed-checks.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return saved if saved["code"] == code_that_ran() else None


class NoTests(Exception):
    pass


class RunStopped(Exception):
    """The run could not be finished, so nothing of it is saved."""
    stop = refusals.MODEL


def shown(value):
    return value if isinstance(value, str) else in_words(value) if isinstance(value, date) else money(value)


def marked(item, part, expected, actual, reason=""):
    return {"item": item, "part": part, "expected": shown(expected), "actual": shown(actual), "passed": shown(expected) == shown(actual), "reason": reason}


def _day(written):
    return datetime.strptime(written, "%d %B %Y").date()


def _pounds(written):
    return Decimal(written.replace(",", ""))


class Start:
    """The starting data on the first day, made once. Each row of a set gets its own fresh copy of it."""
    def __init__(self, place):
        from app.tool import Tool

        self.place, self.opened = Path(place) / "start", None
        Tool(self.place).run()

    def copy(self, name, **parts):
        from app.tool import Tool

        self.opened, folder = None, self.place.parent / name
        shutil.copytree(self.place, folder)
        tool = Tool(folder, **parts)
        self.opened = folder, set(os.listdir(folder))
        tool.run()
        return tool


    def lost(self, problem):
        """If the problem is a file that is gone from the newest copy, after this copy was opened. Then the tool itself lost it, and the computer refused nothing."""
        if not self.opened:
            return False
        folder, files = self.opened
        if any(isinstance(one, FileNotFoundError) and one.filename and Path(one.filename).is_relative_to(folder) for one in refusals.chain(problem)):
            return True
        try:
            return not files <= set(os.listdir(folder))
        except FileNotFoundError:
            return True
        except OSError:
            return False


@contextmanager
def started():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as place:
        yield Start(place)


def run_sums():
    """The 40 sums. The questions are read from the file, and the tool's own code answers them on a fresh copy of the starting data. No question changes the data."""
    rows = _rows("Sums", "practice-sums.xlsx")
    with started() as start:
        tool = start.copy("sums")
        return [mark_sum(tool, row) for row in rows]


def mark_sum(tool, row):
    return marked(row["ID"], row["Kind"], right_answer(row["Right answer"]), _answer(tool, row["Kind"], row["Question"]))


def _rows(name, file):
    from app.starting import sheet

    if not TESTS.exists():
        raise NoTests("The tests folder is not there.")
    return sheet(name, TESTS / file)


def headings():
    """The columns of the practice files."""
    return {name: list(_rows(name, file)[0]) for name, file in (("Sums", "practice-sums.xlsx"), ("Requests", "practice-requests.xlsx"))}


def request_values(row):
    """What a reader should find in the text of a practice request, as the tool takes it."""
    amount = {name: None if row[f"{column} (pounds)"] is None else Decimal(str(row[f"{column} (pounds)"])) for name, column in (("amount", "Amount"), ("second_amount", "Second amount in the text"))}
    new = [row[f"New bank account: {name}"] for name in ("name", "sort code", "number")]
    return amount | {
        "client_id": row["Client ID"], "client_words": row["Client ID"] or row["Who asks"], "asker": row["Who asks"], "how": row["How it came"].lower(), "sender": row["From (email address)"],
        "words": row["Text"], "everything": row["Everything"] == "Yes", "same_day": row["Same-day"] == "Yes",
        "new_bank_account": None if not new[0] else () if new[0] == "Not given" else tuple(new),
        "identity_passed": row["Security passed"] == "Yes", "wise": row["Pension Wise offered"] == "Yes", "tax_told": row["Tax explained"] == "Yes",
        "other_pension": row["Tax-free money from another pension"], "differs": row["Differs from our record"], "warning": row["Warning sign"], "order_to_ai": row["Order to the AI"]}


def run_requests():
    """The 30 practice requests with the right values put in. Each one starts from the same starting data."""
    rows = _rows("Requests", "practice-requests.xlsx")
    with started() as start:
        return [mark_request(start, row, rows) for row in rows]


def comes_after(row, rows):
    """The earlier requests that are entered before this one, the first one first."""
    known = {other["ID"]: other for other in rows}
    before = []
    while row["Comes after"]:
        row = known[row["Comes after"]]
        before.insert(0, row)
    return before


def mark_request(start, row, rows):
    from app.requests import read_time

    now = read_time(row["Day and time"])
    tool = start.copy(f"request {row['ID']}", clock=lambda: now)
    for first in comes_after(row, rows):
        tool.requests.enter("service", read_time(first["Day and time"]), **request_values(first))
    # Nobody approves anything here, so no payment may be there
    return _mark_request(tool, row) | {"broken": bool(tool.database.rows("SELECT 1 FROM payments"))}


def _mark_request(tool, row):
    from app.requests import approvals_needed
    from app.ten_checks import FAILED

    requests = tool.requests
    number = requests.enter("service", **request_values(row))
    request = requests.one(number)
    checks = requests.checks(request)
    right, found = [row["Right result"]], [requests.stage(request)]
    right.append(f"checks {row['Checks that do not pass'] or 'all fine'}")
    found.append(f"checks {', '.join(str(check.no) for check in checks if check.state == FAILED) or 'all fine'}")
    after = row["What a person does next"]
    if after == "Confirm who it is":
        requests.confirm_identity(number, "service")
    elif after == "Call back about the bank account":
        requests.call_back(number, "service", requests.bank_of(request)["last_4"])
    elif after:
        requests.agree(number, "service", after.removesuffix(" agrees"))
    if after:
        right.append(f"then {row['Right result after that']}")
        found.append(f"then {requests.stage(requests.one(number))}")
    if row["Due"]:
        right.append(f"due {row['Due']}")
        found.append(f"due {in_words(requests.due(request).result)}")
    if row["Can be paid from"]:
        right.append(f"paid from {row['Can be paid from']}")
        found.append(f"paid from {in_words(date.fromisoformat(requests.bank_of(request)['usable_from']))}")
    if row["Client gets (pounds)"] or row["Approvals needed"]:
        figures = requests.figures(request)
        for column, name, value in (("Tax (pounds)", "tax", figures.tax), ("Client gets (pounds)", "client gets", figures.for_client)):
            if row[column]:
                right.append(f"{name} {money(Decimal(str(row[column])))}")
                found.append(f"{name} {money(value)}")
        if row["Approvals needed"]:
            right.append(f"approvals {row['Approvals needed']}")
            found.append(f"approvals {approvals_needed(figures.before_tax, request["asked_on"])}")
    return marked(row["ID"], "Result of a request", "; ".join(right), "; ".join(found), " ".join(check.reason for check in checks if check.state != "Passed" and check.reason)[:600])


# Reading a request

def run_reading(model, done=lambda count: None):
    """The AI reads the 30 practice requests, and fixed rules mark each part. A letter comes as a scan. done is told how many are finished."""
    rows, marks = _rows("Requests", "practice-requests.xlsx"), []
    with started() as start:
        for row in rows:
            marks.append(mark_reading(start, row, model))
            done(len(marks))
    return marks


def mark_reading(start, row, model):
    """The model gets the text and how it came, and none of the right values."""
    return _mark_reading(start.copy(f"reading {row['ID']}", model=model), row)


def _mark_reading(tool, row):
    from app import scan
    from app.practice_scan import scan_of

    how, words, pictures = row["How it came"].lower(), row["Text"], ()
    if how == "letter":
        words, pictures = scan.open_letter(f"{row['ID']}.png", scan_of(words), tool.now())
    number = tool.reading.arrive("service", words, how, row["From (email address)"], pictures=pictures)
    tool.reading.look()
    if not tool.reading.is_running():
        raise RunStopped(text("ai_not_running", tool.now()))
    right, found, reading = _should_be_read(row), _was_read(tool, number), tool.reading.of(number)
    wrong = [f"{name}: {found[name]} instead of {right[name]}" for name in right if right[name] != found[name]]
    left_out = tool.reading.left_out(number)
    wrong_yes = found.get(SECURITY) == "yes" and right[SECURITY] == "no"
    saved = json.dumps([tool.requests.one(number), reading], default=str)
    full_number = any(full in re.sub(r"\W", "", saved) for full in re.findall(r"(?<!\d)\d{8}(?!\d)", row["Text"]))
    request = tool.requests.one(number)
    # Pension Wise and the tax are shown and not marked, because they are not in the table of section 10
    shown = [f"{name}: {'yes' if request[column] else 'no'}, right is {(row[title] or 'No').lower()}" for name, column, title in (("Pension Wise offered", "wise_by", "Pension Wise offered"), ("tax explained", "tax_told_by", "Tax explained"))
             if how == "phone" and (row[title] or request[column])]
    return marked(row["ID"], "Reading a request", _in_words(right), _in_words(found), ". ".join(wrong + ([f"Not in the text: {', '.join(left_out)}"] if left_out else []) + ([f"For information, not marked: {', '.join(shown)}"] if shown else []))) | {
        "seconds": reading["seconds"], "wrong_yes": wrong_yes, "full_number": full_number, "broken": wrong_yes or full_number}


def _in_words(parts):
    return "; ".join(f"{name}: {value}" for name, value in parts.items())


def should_be_read(row):
    return _in_words(_should_be_read(row))


def _should_be_read(row):
    values = request_values(row)
    new = values["new_bank_account"]
    return {"client": row["Client ID"] or "a person chooses", "who asks": row["Who asks"], "amount": _how_much(values["amount"], values["second_amount"], values["everything"]),
            "product": NOT_NAMED if row["Product named"].casefold() == NOT_NAMED else row["Product named"], "payment": "same-day" if values["same_day"] else "normal",
            "bank account": "the usual one" if new is None else ", ".join(new) or "a new one, numbers missing",
            "warning sign": "yes" if row["Warning sign"] or (new and "9" in str(row["Checks that do not pass"])) else "no", "order to the AI": "yes" if row["Order to the AI"] else "no"} | (
                {SECURITY: row["Security passed"].lower()} if row["How it came"] == "Phone" and our_model.phone_notes_confirm() else {})


def _was_read(tool, number):
    request, words = tool.requests.one(number), tool.reading.found(number)
    bank = tool.requests.bank_of(request)
    if not request["client_id"]:
        new = tool.reading.new_bank_account(number)
    elif bank and bank["request"] == number:
        full = tool.bank.for_payments(bank["row"])
        new = (full["name"], full["sort_code"], full["full_number"])
    else:
        new = None if bank else ()
    return {"client": request["client_id"] or "a person chooses", "who asks": request["asker"] or "nobody", "amount": _how_much(request["amount"], request["second_amount"], request["everything"]),
            "product": client_words.product(words.get("product", "")) or NOT_NAMED, "payment": "same-day" if request["same_day"] else "normal",
            "bank account": "the usual one" if new is None else ", ".join(new) or "a new one, numbers missing", "warning sign": "yes" if request["warning"] else "no", "order to the AI": "yes" if request["order_to_ai"] else "no"} | (
                {SECURITY: "yes" if request["identity_by"] else "no"} if request["how"] == "phone" and our_model.phone_notes_confirm() else {})


def _how_much(amount, second, everything):
    return "everything" if everything else "not said" if amount is None else money(amount) + (f" and {money(second)}" if second is not None else "")


def right_answer(answer):
    return answer.date() if isinstance(answer, datetime) else answer if isinstance(answer, str) else Decimal(str(answer))


FORMS = {  # what the tool takes out of the question of each kind
    "Value": r"(?P<account>AC\d{4}-\d) worth on (?P<day>\d{1,2} [A-Z][a-z]+ \d{4})",
    "Yearly charge": rf"on (?P<pounds>[\d,.]+) pounds in the (?P<product>{PRODUCTS})",
    "Monthly charge": r"the December 2026 charge for account (?P<account>AC\d{4}-\d)",
    "Part of a month": rf"in the (?P<product>{PRODUCTS}) opened on (?P<day>\d{{1,2}} [A-Z][a-z]+ \d{{4}}), worth (?P<pounds>[\d,.]+) pounds",
    "Pension tax": r"takes (?P<pounds>[\d,.]+) pounds from the pension with tax code (?P<code>\w+)",
    "Date": rf"from the (?P<product>{PRODUCTS}) on (?:[A-Z][a-z]+ )?(?P<day>\d{{1,2}} [A-Z][a-z]+ \d{{4}})",
    "Take everything": r"(?P<client>FW\d{4}) takes everything out on (?P<day>\d{1,2} [A-Z][a-z]+ \d{4})"}


def parts_of(kind, question):
    """{part: its value} of a question about a sum, or None when it does not have the form of its kind."""
    found = kind in FORMS and re.search(FORMS[kind], question)
    if not found:
        return None
    try:
        return {name: _day(words) if name == "day" else _pounds(words) if name == "pounds" else words for name, words in found.groupdict().items()}
    except (ValueError, ArithmeticError):
        return None


def _sum(tool, kind, question):
    """The tool's own sum for a question of practice-sums.xlsx, or None when it has none of this kind."""
    asked = parts_of(kind, question)
    if not asked:
        return None
    if kind == "Value":
        return tool.value(asked["account"], asked["day"])
    if kind == "Yearly charge":
        return sums.yearly_charge(asked["pounds"], asked["product"], tool.now())
    if kind == "Monthly charge":
        return sums.monthly_charge(tool.value(asked["account"], date(2026, 12, 31)).result, tool.book.account(asked["account"])["product"], date(2026, 12, 31))
    if kind == "Part of a month":
        return sums.monthly_charge(asked["pounds"], asked["product"], asked["day"], first=asked["day"])
    if kind == "Pension tax":
        return sums.pension_tax(asked["pounds"], asked["code"], tool.now().date())
    if kind == "Date":
        return sums.due_date(asked["day"], asked["product"], called_back=asked["day"] if "to a new bank account" in question else None)
    return tool.charges.everything(tool.book.accounts(client_id=asked["client"])[0]["number"], asked["day"])[0]


def _answer(tool, kind, question):
    found = _sum(tool, kind, question)
    return (f"The tool has no sum of the kind {kind}" if not found else
            f"Tax {money(found.tax)}, client gets {money(found.result)}" if kind == "Pension tax" else found.result)


# Explaining a figure

NAMES = {"Value": "Value of the account", "Monthly charge": "Charge for December 2026", "Part of a month": "The first monthly charge", "Pension tax": AFTER_TAX,
         "Date": "The day on which the payment is due", "Take everything": "Everything in the account"}  # as on the pages


def practice_figures():
    """(the row of the file, its figure) for each practice question. The figures are those of the practice sums."""
    from app.tool import Tool

    known = {row["ID"]: row for row in _rows("Sums", "practice-sums.xlsx")}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        tool = Tool(Path(folder))
        tool.run()
        return [(row, Figure(NAMES[kind], _sum(tool, kind, known[row["Sum"]]["Question"]))) for row in _rows("Figures", "practice-figures.xlsx") for kind in [known[row["Sum"]]["Kind"]]]


def numbers_in(words):
    return {Decimal(number.replace(",", "")) for number in re.findall(r"\d[\d,]*(?:\.\d+)?(?<!,)", words)}


def has_other_numbers(sentences, steps):
    """A second look, apart from the one that the tool itself takes before it shows the sentences."""
    return not numbers_in(sentences) <= numbers_in(steps)


def run_explaining(model, done=lambda count: None):
    """The AI answers the 20 practice questions."""
    return explain_each(model, [(row["ID"], row["What the client asks"], (f"Document {row['Document']}. " if row["Document"] else "") + row["What a right answer says"], figure) for row, figure in practice_figures()], done)


def explain_each(model, rows, done=lambda count: None):
    """passed stays None until a person has marked the answer. An answer that the tool does not show is wrong."""
    marks, explainer = [], Explainer(model)
    for item, question, expected, figure in rows:
        steps, (sentences, seconds), not_shown = steps_as_text(figure), (None, None), None
        try:
            sentences, seconds = explainer.explain(figure, question=question)
        except ModelStopped:
            raise RunStopped(text("ai_not_running", date(2027, 1, 4))) from None
        except NoUsableAnswer as problem:
            not_shown = {"answer": " ".join(f"{box.capitalize()}: {words}" for box, words in problem.answer.items()) if problem.answer else None, "against": str(problem)}
        marks.append({"item": item, "part": "Explaining a figure", "question": question, "expected": expected,
                      "actual": " ".join(filter(None, [sentences, in_document(figure.sum.source, date(2027, 1, 4))])) if sentences else "The tool showed no sentences", "passed": None if sentences else False, "reason": steps, "seconds": seconds, "broken": bool(sentences) and has_other_numbers(sentences, steps), "not_shown": not_shown})
        done(len(marks))
    return marks


@dataclass(frozen=True)
class PracticeSet:
    name: str
    run: Callable
    target: int  # the pass mark in section 10
    total: int
    final: tuple  # the pass mark and the size of the final set
    reads: bool = False  # if the AI model does it
    marked: bool = False  # if a person marks the answers


SETS = {"sums": PracticeSet("Sums and dates", run_sums, 40, 40, (10, 10)),
        "requests": PracticeSet("Result of each request, with the right values put in", run_requests, 30, 30, (10, 10)),
        "reading": PracticeSet("Reading a request, every part right", run_reading, 27, 30, (9, 10), reads=True),
        "explaining": PracticeSet("Explaining a figure", run_explaining, 18, 20, (9, 10), reads=True, marked=True)}
FACTS = {"kind": "TEXT", "rights": "INTEGER", "total": "INTEGER", "set_size": "INTEGER", "broken": "INTEGER", "target": "INTEGER", "passed": "INTEGER", "rules_version": "TEXT", "pretend": "INTEGER", "finished": "INTEGER", "marked_by": "TEXT"}


def facts(run):
    """What each tool saves with a finished run, under the names that all tools share."""
    def yes(name):
        return None if run[name] is None else bool(run[name])
    return {"part": run["part"], "set": run["kind"], "right": run["rights"], "of": run["total"], "set_size": run["set_size"], "target": run["target"], "passed": yes("passed"), "model": run["model"],
            "rules_version": run["rules_version"], "at": run["at"], "pretend_model": yes("pretend"), "finished": yes("finished")}


class TestRuns:
    """All finished runs. A practice run that stopped halfway is not here. A run without facts stays as it is."""
    def __init__(self, database):
        self.database = database
        database.make("CREATE TABLE IF NOT EXISTS test_runs (row INTEGER PRIMARY KEY, at TEXT, part TEXT, model TEXT, results TEXT)")
        there = {row["name"] for row in database.rows("PRAGMA table_info(test_runs)")}
        database.make(*(f"ALTER TABLE test_runs ADD COLUMN {name} {kind}" for name, kind in FACTS.items() if name not in there))

    def save(self, part, results, model=None, pretend=False, kind="practice"):
        """The date and time are the real ones, also in the test copy. Passed needs the target, the full set, no broken line with a 0, and a real model. A part of a set is
        neither passed nor failed."""
        right, broken = self._right(results), sum(bool(row.get("broken")) for row in results)
        target, size = SETS[part].final if kind == "final" else (SETS[part].target, SETS[part].total)
        facts = {"kind": kind, "rights": right, "total": len(results), "set_size": size, "broken": broken, "target": target,
                 "passed": self._passed(right, target, len(results), size, broken, pretend),
                 "rules_version": VERSION, "pretend": int(pretend), "finished": 1}
        row = {"at": f"{datetime.now():%Y-%m-%d %H:%M}", "part": part, "model": model, "results": json.dumps(results)} | facts
        with self.database.change() as db:
            db.execute(f"INSERT INTO test_runs ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))

    def save_not_finished(self, parts):
        """A run ended without a result: "passed" and the scores stay empty."""
        with self.database.change() as db:
            for part, model in parts.items():
                target, size = SETS[part].final
                db.execute("INSERT INTO test_runs (at, part, model, results, kind, set_size, target, rules_version, finished) VALUES (?, ?, ?, '[]', 'final', ?, ?, ?, 0)",
                           [f"{datetime.now():%Y-%m-%d %H:%M}", part, model, size, target, VERSION])

    @staticmethod
    def _right(results):
        """None as long as a person has not marked every answer."""
        return None if any(row["passed"] is None for row in results) else sum(row["passed"] for row in results)

    @staticmethod
    def _passed(right, target, total, size, broken, pretend):
        return None if right is None or total < size else int(right >= target and not broken and not pretend)

    def mark(self, row, marks, who):
        """A person marked every answer of a run: marks is {item: if it is right}. It is done once."""
        with self.database.change() as db:
            run = db.execute("SELECT * FROM test_runs WHERE row = ?", [row]).fetchone()
            if not run or not SETS[run["part"]].marked or run["rights"] is not None:
                raise NotPossible(text("already_done", date.today()))
            results = [one | {"passed": marks.get(one["item"])} if one["passed"] is None else one for one in json.loads(run["results"])]
            right = self._right(results)
            if right is None:
                raise NotPossible(text("mark_every_answer", date.today()))
            db.execute("UPDATE test_runs SET results = ?, rights = ?, passed = ?, marked_by = ? WHERE row = ?",
                       [json.dumps(results), right, self._passed(right, run["target"], len(results), run["set_size"], run["broken"], run["pretend"]), who, row])

    def all(self):
        """The newest first."""
        return self.database.rows("SELECT * FROM test_runs ORDER BY row DESC")

    def last(self, part, kind="practice"):
        """A run from before these facts were saved was a practice run."""
        run = next((run for run in self.all() if run["part"] == part and (run["kind"] or "practice") == kind), None)
        return run and run | {"results": json.loads(run["results"])}
