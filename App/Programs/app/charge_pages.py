"""The page "Charges": the monthly run with its 5 checks and one button, what is unusual, and the one-off charges. Others can read it."""
from datetime import date
from html import escape

from fastapi import Form
from fastapi.responses import HTMLResponse, RedirectResponse

from app.access import PAYMENTS_MANAGER
from app.charges import month_in_words
from app.database import NotPossible
from app.other_charges import LEFT_OUT, OLD_COPY, PAPER, REFUSED, TAKEN
from app.pages import day, message, pounds, table, why
from app.rules import rule, text
from app.runs import RELEASED, THROWN_AWAY, split
from app.sums import money
from app.web import NotFound, Refused



def may_read(desk):
    return "D" in desk.may.groups and not desk.may.one_at_a_time


def add(app, web):
    web.tabs.append(("/charges", "Charges", may_read))

    def step(desk, work, allowed, back):
        if not allowed:
            raise NotFound(desk)
        try:
            work(desk.tool)
        except NotPossible as problem:
            raise Refused(desk, str(problem), back) from None
        return RedirectResponse(back, status_code=303)

    def for_payments(desk, work):
        return step(desk, work, desk.job == PAYMENTS_MANAGER, "/charges")

    @app.get("/charges", response_class=HTMLResponse)
    def charges(desk=web.reader()):
        if not may_read(desk):
            raise NotFound(desk)
        tool, decides = desk.tool, desk.job == PAYMENTS_MANAGER
        html = "" if tool.jobs.may_work("ADM-3") else message(text("job_off_charges", desk.today))
        waiting = tool.runs.waiting()
        for run in waiting:
            if decides:
                tool.looks.opened(f"Run {run['row']}", desk.name)
            html += run_part(tool, run, decides)
        if decides:
            tool.looks.opened("Charges", desk.name)
        html += _made_again(tool, decides) + ("" if waiting else "<h2>Monthly run</h2>\n<p>No run is waiting.</p>\n") + other_part(tool, decides) + _done(tool)
        return web.page(desk, "Charges", html, "/charges")

    @app.post("/charges/runs/{row}/release")
    def release(row: int, desk=web.reader()):
        return for_payments(desk, lambda tool: tool.runs.release(row, desk.name, desk.job))

    @app.post("/charges/runs/{row}/throw-away")
    def throw_away(row: int, desk=web.reader()):
        return for_payments(desk, lambda tool: tool.runs.throw_away(row, desk.name, desk.job))

    @app.post("/charges/months/{month}/make-again")
    def make_again(month: str, desk=web.reader()):
        return for_payments(desk, lambda tool: tool.runs.make_again(month, desk.name, desk.job))

    @app.post("/charges/other/{row}/release")
    def release_other(row: int, desk=web.reader()):
        return for_payments(desk, lambda tool: tool.other_charges.release(row, desk.name, desk.job))

    @app.post("/charges/other/{row}/refuse")
    def refuse_other(row: int, desk=web.reader()):
        return for_payments(desk, lambda tool: tool.other_charges.refuse(row, desk.name, desk.job))

    @app.post("/accounts/{number}/service")
    def service(number: str, kind: str = Form(""), asked: str = Form(""), statement_day: str = Form(""), desk=web.reader()):
        def work(tool):
            if kind == PAPER:
                tool.other_charges.paper_statements(number, desk.name, asked)
            elif kind == OLD_COPY:
                try:
                    wanted = date.fromisoformat(statement_day)
                except ValueError:
                    raise NotPossible(text("choose_statement_date", tool.now())) from None
                tool.other_charges.old_statement(number, desk.name, wanted, asked)
            else:
                raise NotPossible(text("choose_the_service", tool.now()))
        return step(desk, work, desk.handles and desk.tool.book.account(number), f"/accounts/{number}")


def service_form(number, today):
    """For Customer Services, on the page of an account."""
    return f"""<h2>Other services</h2>
<details class="why"><summary>The client asked for paper statements, or a copy of an old statement</summary><form method="post" action="/accounts/{number}/service" class="small">
<p><label class="tick"><input type="radio" name="kind" value="{PAPER}" required> Paper statements, {rule('paper_statements', today)} pounds a year</label></p>
<p><label class="tick"><input type="radio" name="kind" value="{OLD_COPY}"> Copy of a statement that is more than {rule('old_statement_after', today)} years old, {rule('old_statement', today)} pounds</label></p>
<p><label>Date of the old statement<input name="statement_day" type="date"></label></p>
<p><label>How did the client ask? For example: by phone on 4 January<input name="asked" required></label></p>
<p class="note">The Payments Manager looks at each charge before it is taken.</p>
<button>Note this charge</button></form></details>
"""


def run_part(tool, run, decides):
    lines, checks, month = tool.runs.lines(run), tool.runs.checks(run), month_in_words(run["month"])
    problems = [check.problem for check in checks if check.problem]
    before, unusual, paid = tool.runs.last_month(run), tool.runs.unusual(run), tool.runs.already_paid(run)
    html = f"""<h2>Monthly run for {month}</h2>
<p class="worth">{pounds(tool.runs.total(run))}</p>
<p class="note">{len(lines)} accounts. Prepared by a fixed rule on {day(run["prepared_at"])}, not by an AI. {f"The month before: {pounds(tool.runs.total(before))}." if before else "This is the first run, so there is no month before to compare with."}</p>
"""
    if decides:
        html += (f'<div class="side"><form method="post" action="/charges/runs/{run["row"]}/release"><button{" disabled" if problems else ""}>Release {len(lines)} charges</button></form>'
                 f'{"<p><strong>Release is switched off, because a check below did not pass.</strong></p>" if problems else ""}</div>\n')
    html += "<h3>The 5 run checks</h3>\n" + table(["No.", "Check", "Result", "Why"], [
        [str(check.no), escape(check.name), f'<span class="mark {"no" if check.problem else "yes"}">{"Not passed" if check.problem else "Passed"}</span>', escape(check.problem or "")] for check in checks], "Run checks")
    html += f"<p>{text('what_was_prepared', tool.now())}</p>\n"
    if paid:
        html += f"<h3>Already paid for {month}</h3>\n<p>These clients asked for everything in the account, and paid this charge then. They are not in the run: " + ", ".join(
            f'<a class="nowrap" href="/accounts/{row["account"]}">{row["account"]}</a> ({pounds(row["pounds"])})' for row in paid) + ".</p>\n"
    if before:
        html += "<h3>What is unusual</h3>\n" + (table(["Account", "Client", "Last month", "This month", "Why"], [
            [_account(row), _client(tool, row), money(row["last"]), money(row["pounds"]), escape(row["reason"])] for row in unusual], "Unusual", numbers={2, 3})
            if unusual else f"<p>{text('nothing_unusual', run['prepared_at'])}</p>\n")
    html += f"<h3>Each charge</h3>\n<p class=\"note\">{text('not_one_charge', tool.now())}</p>\n" + table(["Account", "Client", "Charge (pounds)", ""], [
        [_account(line), _client(tool, line), money(line["pounds"]), why(tool.charges.for_month(line["account"], *split(run["month"])).sum, f"Charge for {month}", tool.now())] for line in lines], "Charges", numbers={2})
    if decides:
        html += f"""<details class="why"><summary>A rule was wrong</summary><p>Throw this run away. After the rule was put right, you can make the run for {month} again.</p>
<form method="post" action="/charges/runs/{run["row"]}/throw-away"><button class="quiet">Throw the run for {month} away</button></form></details>
"""
    return html


def _made_again(tool, decides):
    """Months whose run was thrown away, and that have no new one yet."""
    alive = {run["month"] for run in tool.runs.all() if run["state"] != THROWN_AWAY}
    html = ""
    for month in sorted({run["month"] for run in tool.runs.all(state=THROWN_AWAY)} - alive):
        button = f'<form method="post" action="/charges/months/{month}/make-again"><button>Make the run for {month_in_words(month)} again</button></form>\n' if decides else ""
        html += f"<h2>Monthly run for {month_in_words(month)}</h2>\n<p>It was thrown away, because a rule was wrong.</p>\n{button}"
    return html


def other_part(tool, decides):
    waiting = tool.other_charges.waiting()
    if not waiting:
        return "<h2>One-off charges</h2>\n<p>Nothing is waiting.</p>\n"
    rows = [[_account(row), _client(tool, row), escape(row["kind"]), money(row["pounds"]), f'{escape(row["asked"])}<br><span class="note">Noted by {escape(row["noted_by"])}, {day(row["noted_on"])}</span>']
            + ([_button(row, "release", "Release") + _button(row, "refuse", "Do not charge", quiet=True)] if decides else []) for row in waiting]
    return f"<h2>One-off charges: {len(waiting)}</h2>\n<p>{text('what_was_prepared', tool.now())}</p>\n" + table(["Account", "Client", "Charge for", "Pounds", "Who asked, and how"] + ["Your decision"] * decides, rows, "One-off charges", numbers={3})


def _button(row, step, words, quiet=False):
    return f'<form method="post" action="/charges/other/{row["row"]}/{step}"><button{" class=quiet" if quiet else ""}>{words}</button></form>'


def _done(tool):
    rows = [(run["decided_at"], ["Monthly run", month_in_words(run["month"]), money(tool.runs.total(run)), f'{run["state"]} by {escape(run["decided_by"])}, {day(run["decided_at"])}'])
            for run in tool.runs.all() if run["state"] in (RELEASED, THROWN_AWAY)]
    rows += [(row["decided_on"], [escape(row["kind"]), _account(row), money(row["pounds"]), f'{"Not charged" if row["state"] == REFUSED else "Released"}, {day(row["decided_on"])}'])
             for row in tool.other_charges.all() if row["state"] in (TAKEN, LEFT_OUT, REFUSED)]
    rows.sort(key=lambda row: row[0], reverse=True)
    return f"<h2>Done</h2>\n<p>{text('what_was_prepared', tool.now())}</p>\n" + table(["What", "For", "Pounds", "Result"], [row for _, row in rows], "Done", numbers={2}) if rows else ""


def _account(row):
    return f'<a class="nowrap" href="/accounts/{row["account"]}">{row["account"]}</a>'


def _client(tool, row):
    return escape(tool.crm.client(tool.book.account(row["account"])["client_id"])["client_name"])
