"""The Tests page of the Payments Manager: run a practice set and read the report."""
import threading
from datetime import datetime
from html import escape

from fastapi import Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app import model, practice
from app.practice import SETS
from app.access import PAYMENTS_MANAGER
from app.database import NotPossible
from app.messages import RIGHT, WRONG
from app.onboarding import COMPANY
from app.pages import day, message, table, times
from app.rules import text
from app.starting import FIRST_WORKING_DAY
from app.sums import in_words
from app.test_copy import CannotMove
from app.web import NotFound, Refused

KIND = {"practice": "Practice", "final": "Final"}
NOT_SAVED = "Not saved"
_runs = {}  # {the tool: its last run of a set that the AI answers}, because this takes some minutes


class BackgroundRun(threading.Thread):
    def __init__(self, tool, which):
        super().__init__(daemon=True)
        self.tool, self.which, self.count, self.problem = tool, which, 0, ""

    def run(self):
        one_model = self.tool.reading.reader.model
        name = one_model.name
        try:
            self.tool.test_runs.save(self.which, SETS[self.which].run(one_model, self._done), name, one_model.pretend)
        except (practice.NoTests, practice.RunStopped) as problem:
            self.problem = str(problem)
        except Exception:
            self.problem = "Something went wrong in the tool."
            raise

    def _done(self, count):
        self.count = count


def is_running(tool):
    return tool in _runs and _runs[tool].is_alive()


def wait_for_the_run(tool):
    _runs[tool].join()


def may_test(desk):
    return desk.job == PAYMENTS_MANAGER


def may_run(which):
    """The set of the explanations needs the AI's sentences, which are switched off in version 1."""
    return which in SETS and (which != "explaining" or model.ai_sentences())


def add(app, web):
    web.tabs.append(("/tests", "Tests", may_test))

    def show(desk, problem=""):
        html = message(problem) + copy_part(web.copy, desk) + "<p>The practice sets run on a copy that is thrown away afterwards. The real data does not change.</p>\n"
        for key, one in SETS.items():
            if not may_run(key):
                html += f"<h2>{one.name}</h2>\n<p>{escape(text('explaining_later', desk.today))}</p>\n"
                continue
            html += f"<h2>{one.name}</h2>\n" + (background_part(desk, key) if one.reads else "") + f"""<form method="post" action="/tests/run"><input type="hidden" name="set" value="{key}"><button>Run this set</button></form>
""" + report(desk.tool.test_runs.last(key), one)
        html += all_runs(desk.tool.test_runs.all())
        return web.page(desk, "Tests", html, "/tests")

    @app.get("/tests", response_class=HTMLResponse)
    def tests(desk=web.reader()):
        if not may_test(desk):
            raise NotFound(desk)
        return show(desk)

    @app.post("/tests/copy", response_class=HTMLResponse)
    def new_copy(request: Request, desk=web.reader()):
        if not may_test(desk) or not web.copy:
            raise NotFound(desk)
        web.copy.start_again()
        web.go_to_copy(request, True)
        return RedirectResponse("/tests", status_code=303)

    @app.post("/tests/clock", response_class=HTMLResponse)
    def clock(day: str = Form(""), at: str = Form("", alias="time"), desk=web.reader()):
        if not may_test(desk):
            raise NotFound(desk)
        if not desk.in_copy:
            raise Refused(desk, text("clock_only_in_copy", desk.today, day=in_words(FIRST_WORKING_DAY)), "/tests")
        try:
            web.copy.move_to(datetime.strptime(f"{day} {at}", "%Y-%m-%d %H:%M"))
        except CannotMove as problem:
            raise Refused(desk, str(problem), "/tests") from None
        except ValueError:
            raise Refused(desk, text("choose_day_and_time", desk.today), "/tests") from None
        return RedirectResponse("/tests", status_code=303)

    @app.post("/tests/onboarding", response_class=HTMLResponse)
    def practice_company(desk=web.reader()):
        """What will come from the onboarding tool later. Only in the test copy, so the real data stays as it is."""
        if not may_test(desk) or not desk.in_copy:
            raise NotFound(desk)
        desk.tool.onboarding.open_practice_company(desk.tool.crm, desk.today)
        desk.tool.run()
        return RedirectResponse(f"/accounts?find={COMPANY['client_id']}", status_code=303)

    @app.post("/tests/run", response_class=HTMLResponse)
    def run(which: str = Form("", alias="set"), desk=web.reader()):
        if not may_test(desk) or not may_run(which):
            raise NotFound(desk)
        if is_running(desk.tool):
            return show(desk, text("a_set_is_running", desk.today))
        if SETS[which].reads:
            _runs[desk.tool] = BackgroundRun(desk.tool, which)
            _runs[desk.tool].start()
            return RedirectResponse("/tests", status_code=303)
        try:
            desk.tool.test_runs.save(which, SETS[which].run())
        except practice.NoTests as problem:
            return show(desk, str(problem))
        return RedirectResponse("/tests", status_code=303)


    @app.post("/tests/marks", response_class=HTMLResponse)
    async def marks(request: Request, desk=web.reader()):
        if not may_test(desk):
            raise NotFound(desk)
        given = await request.form()
        try:
            desk.tool.test_runs.mark(int(given.get("run", 0)), {item: word == RIGHT for item, word in given.items() if word in (RIGHT, WRONG)}, desk.name)
        except (NotPossible, ValueError) as problem:
            return show(desk, str(problem))
        return RedirectResponse("/tests", status_code=303)


def copy_part(copy, desk):
    if not copy:
        return ""
    html = "<h2>The test copy</h2>\n<p>It has its own data and its own clock. Everybody who signs in can open it from Home.</p>\n"
    if desk.in_copy:
        now = desk.tool.now()
        html += f"""<form method="post" action="/tests/clock" class="bar"><label>Move the clock to<input type="date" name="day" value="{now:%Y-%m-%d}" min="{now:%Y-%m-%d}" max="{desk.tool.last_day_with_a_price():%Y-%m-%d}" required></label>
<label>Time<input type="time" name="time" value="{now:%H:%M}" required></label><button>Move the clock</button></form>
<form method="post" action="/tests/onboarding"><button class="quiet">Open the account of a practice company, as onboarding will do</button></form>
"""
    elif copy.tool:
        html += '<form method="post" action="/test-copy"><button class="quiet">Open the test copy</button></form>\n'
    again = "Throw this copy away and start a new one" if copy.tool else "Make a test copy"
    return html + f'<form method="post" action="/tests/copy"><button class="quiet">{again}</button></form>\n<h2>The practice sets</h2>\n'


def background_part(desk, key):
    run = _runs.get(desk.tool)
    if not run or run.which != key:
        return ""
    if run.is_alive():
        return f'<p><strong>This set is running: {run.count} of {SETS[key].total} are finished.</strong> <a href="/tests">Look again</a></p>\n'
    return message(text("run_not_saved", desk.today, why=run.problem)) if run.problem else ""


def _model(run):
    return "No AI model was used" if not run["model"] else f"{escape(run['model'])}{', a pretend model' if run['pretend'] else ''}"


def _passed(run):
    if run["finished"] == 0:  # a row stopped twice
        return "Not finished"
    return "Not marked yet" if run["rights"] is None else "Only a part of the set" if run["passed"] is None else "Passed" if run["passed"] else "Not passed"


def _how_many(run):
    if run["total"] is None:  # a run in which a row stopped twice, or a run from before the facts were saved
        return "Not counted"
    return f"{'?' if run['rights'] is None else run['rights']} of {run['total']}" + (f" asked, {run['set_size']} in the set" if run["total"] < run["set_size"] else "")


def all_runs(runs):
    if not runs:
        return ""

    def saved(run, words):
        """A run from before the facts were saved has nothing here."""
        return NOT_SAVED if run["finished"] is None else words
    return "<h2>All runs</h2>\n" + table(["Set", "Kind", "Date and time", "Right", "Pass mark", "Result", "Model", "Version of the rules"], [
        [escape(SETS[run["part"]].name), saved(run, KIND.get(run["kind"], "")), f'<span class="nowrap">{day(run["at"])}, {run["at"][11:]}</span>', saved(run, _how_many(run)),
         saved(run, f"{run['target']} of {run['set_size']}"), saved(run, _passed(run)), saved(run, "None" if not run["model"] else _model(run)),
         saved(run, escape(run["rules_version"] or ""))] for run in runs], "All runs")


def marks_form(run):
    """Each answer beside what a right one says. The code has checked the numbers already."""
    def mark(row):
        if row["passed"] is not None:
            return "<strong>Wrong</strong>, nothing was shown"
        return "".join(f'<label class="tick"><input type="radio" name="{escape(row["item"])}" value="{word}" required> {word}</label>' for word in (RIGHT, WRONG))
    rows = [[f'<span class="nowrap">{escape(row["item"])}</span>', escape(row["question"]), escape(row["actual"]), escape(row["expected"]), f'<details class="why"><summary>The steps</summary><p>{"<br>".join(map(escape, row["reason"].splitlines()))}</p></details>', mark(row)] for row in run["results"]]
    return (f'<p>{text("how_to_mark", run["at"])}</p>\n<form method="post" action="/tests/marks"><input type="hidden" name="run" value="{run["row"]}">'
            + table(["Item", "Question", "What the AI wrote", "What a right answer says", "", "Your mark"], rows, "Answers to mark") + "<button>Save the marks</button></form>\n")


def report(run, one):
    if not run:
        return "<p>No run yet.</p>\n"
    results = run["results"]
    if not run["finished"]:
        return f"<p>The last run is from before these facts were saved: {NOT_SAVED.lower()}.</p>\n"
    marks = run["rights"] is None
    html = (f'<p><strong>{"The answers wait for the marks of a person" if marks else f"{_how_many(run)} right"}.</strong> Pass mark: {run["target"]} of {run["set_size"]}. <strong>{_passed(run)}.</strong> '
            f'Run on {day(run["at"])} at {run["at"][11:]}, by the clock of this computer. {_model(run)}.{times(results, 'answer' if one.marked else 'request')}</p>\n')
    if marks:
        return html + marks_form(run)
    rows = [[escape(row["item"]), escape(row.get("question") or row["part"]), escape(row["expected"]), escape(row["actual"]), "Pass" if row["passed"] else "<strong>Fail</strong>", escape(row["reason"])]
            for row in sorted(results, key=lambda row: row["passed"])]
    return html + table(["Item", "Question" if one.marked else "Part", "Expected", "What the tool did", "Pass or fail", "The steps" if one.marked else "Reason"], rows, "Report")
