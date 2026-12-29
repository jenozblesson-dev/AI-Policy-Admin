"""The page "Possible mistakes": what the fixed rules found, the prepared correction, and who decides about it."""
from html import escape

from fastapi import Form
from fastapi.responses import HTMLResponse, RedirectResponse

from app.access import HEAD_OF_COMPLIANCE, HEAD_OF_SERVICE, PAYMENTS_MANAGER, TEAM_LEADER
from app.book import POTS
from app.database import NotPossible
from app.mistakes import (NO_MISTAKE, NOT_OF_A_CLIENT, PREPARED, PUT_RIGHT, WAITS_APPROVAL, WAITS_SERVICE, limit_words, line_words,
                          rule_words, suggestion)
from app.pages import day, facts, late_words, message, request_words, table
from app.requests import read_amount
from app.rules import text
from app.sums import money
from app.web import NotFound, Refused

APPROVERS = (TEAM_LEADER, HEAD_OF_SERVICE, HEAD_OF_COMPLIANCE)


def may_read(desk):
    return desk.handles or desk.job in (HEAD_OF_SERVICE, HEAD_OF_COMPLIANCE, PAYMENTS_MANAGER)


def add(app, web):
    web.tabs.append(("/mistakes", "Possible mistakes", may_read))

    def step(desk, work, allowed, back):
        if not allowed:
            raise NotFound(desk)
        try:
            work(desk.tool.mistakes)
        except NotPossible as problem:
            raise Refused(desk, str(problem), back) from None
        return RedirectResponse(back, status_code=303)

    def decide(desk, number, work, allowed):
        return step(desk, work, allowed and desk.tool.mistakes.one(number), f"/mistakes/{number}")

    @app.get("/mistakes", response_class=HTMLResponse)
    def mistakes(desk=web.reader()):
        if not may_read(desk):
            raise NotFound(desk)
        return web.page(desk, "Possible mistakes", the_list(desk), "/mistakes")

    @app.post("/mistakes/line")
    def line(movement: int = Form(0), wrong: str = Form(""), right: str = Form(""), amount: str = Form(""), desk=web.reader()):
        return step(desk, lambda mistakes: mistakes.prepare_line(movement, wrong, right, read_amount(amount, desk.today), desk.name, desk.job), desk.job == PAYMENTS_MANAGER, "/mistakes")

    @app.post("/mistakes/line/{row}/approve")
    def approve_line(row: int, desk=web.reader()):
        return step(desk, lambda mistakes: mistakes.approve_line(row, desk.name, desk.job), desk.job == HEAD_OF_COMPLIANCE, "/mistakes")

    @app.post("/mistakes/line/{row}/refuse")
    def refuse_line(row: int, why: str = Form(""), desk=web.reader()):
        return step(desk, lambda mistakes: mistakes.refuse_line(row, desk.name, desk.job, why), desk.job == HEAD_OF_COMPLIANCE, "/mistakes")

    @app.get("/mistakes/{number}", response_class=HTMLResponse)
    def mistake(number: str, desk=web.reader()):
        found = desk.tool.mistakes.one(number)
        if not may_read(desk) or not found:
            raise NotFound(desk)
        return web.page(desk, f"{number}: {rule_words(found['rule'], desk.today)}", body(desk, found), "/mistakes")

    @app.post("/mistakes/{number}/yes")
    def yes(number: str, desk=web.reader()):
        return decide(desk, number, lambda mistakes: mistakes.say_yes(number, desk.name), desk.handles)

    @app.post("/mistakes/{number}/no")
    def no(number: str, desk=web.reader()):
        return decide(desk, number, lambda mistakes: mistakes.say_no(number, desk.name), desk.handles)

    @app.post("/mistakes/{number}/approve")
    def approve(number: str, away: str = Form(""), desk=web.reader()):
        return decide(desk, number, lambda mistakes: mistakes.approve(number, desk.name, desk.job, bool(away) or leader_said_yes(desk, mistakes.one(number))), desk.job in APPROVERS)

    @app.post("/mistakes/{number}/refuse")
    def refuse(number: str, why: str = Form(""), away: str = Form(""), desk=web.reader()):
        return decide(desk, number, lambda mistakes: mistakes.refuse(number, desk.name, desk.job, why, bool(away) or leader_said_yes(desk, mistakes.one(number))), desk.job in APPROVERS)


def leader_said_yes(desk, mistake):
    return desk.job_of(mistake["decided_by"]) == TEAM_LEADER if mistake["decided_by"] else False


def waits_for(desk):
    """The corrections that this person can approve now."""
    if desk.job not in APPROVERS:
        return []
    mistakes = desk.tool.mistakes
    return [row for row in mistakes.all(state=WAITS_APPROVAL) if not mistakes.problem(row, desk.name, desk.job, desk.job == HEAD_OF_SERVICE and leader_said_yes(desk, row))]


def the_list(desk):
    tool = desk.tool
    found = tool.mistakes.all()
    html = "" if tool.jobs.may_work("ADM-3") else message(text("job_off_mistakes", desk.today))
    still_open = [row for row in found if row["state"] in (WAITS_SERVICE, WAITS_APPROVAL)]
    html += f"<h2>To put right: {len(still_open)}</h2>\n<p class=\"note\">Fixed rules look for these every working day, also in the old records of 2026. No AI is used for it.</p>\n"
    html += table(["No.", "Client", "What was found", "Pounds", "Stage"], [_row(tool, row) for row in still_open], "To put right", numbers={3}) if still_open else "<p>Nothing at the moment.</p>\n"
    late = tool.mistakes.late()
    html += f"<h2>Late requests: {len(late)}</h2>\n" + ("<ul>" + "".join(
        f'<li><a href="/requests/{request["number"]}">{escape(request_words(tool, request))}</a>. <strong>{late_words(days)}</strong></li>\n' for request, days in late) + "</ul>\n" if late else "<p>None.</p>\n")
    done = [row for row in reversed(found) if row["state"] in (PUT_RIGHT, NO_MISTAKE)]
    if done:
        html += "<h2>Done</h2>\n" + table(["No.", "Client", "What was found", "Pounds", "Result"], [_row(tool, row) for row in done], "Done", numbers={3})
    return html + _lines(desk)


def _row(tool, row):
    return [f'<a class="nowrap" href="/mistakes/{row["number"]}">{row["number"]}</a>', escape(tool.crm.client(row["client_id"])["client_name"]),
            f'{escape(rule_words(row["rule"], tool.now()))}<br><span class="note">{escape(row["what"])}</span>', money(row["pounds"]), escape(_stage(tool, row))]


def _stage(tool, row):
    """The missing part of a withdrawal is approved and paid as a request."""
    return f"Request {row['request']} waits to be approved and sent" if row["request"] and row["state"] == WAITS_APPROVAL else row["state"]


def _lines(desk):
    """Corrections of a line of the money book: prepared by the Payments Manager, and approved by the Head of Compliance."""
    rows = desk.tool.mistakes.lines()
    if desk.job != PAYMENTS_MANAGER and not rows:
        return ""
    html = "<h2>A line in the wrong pot</h2>\n"
    for row in (row for row in rows if row["state"] == PREPARED and desk.job == HEAD_OF_COMPLIANCE):
        html += f"""<p>{escape(line_words(row))}. Prepared by {escape(row["prepared_by"])}, {day(row["prepared_on"])}.</p>
<div class="side"><form method="post" action="/mistakes/line/{row["row"]}/approve"><button>Approve this correction</button></form></div>
<details class="why"><summary>Refuse</summary><form method="post" action="/mistakes/line/{row["row"]}/refuse" class="small">
<p><label>Why? The Payments Manager will read this<textarea name="why" rows="2" required></textarea></label></p><button class="quiet">Refuse</button></form></details>
"""
    if rows:
        html += table(["What", "Prepared", "Result"], [[escape(line_words(row)), f'{escape(row["prepared_by"])}, {day(row["prepared_on"])}', _line_result(row)] for row in reversed(rows)], "Corrections of a line")
    return html + (_line_form(desk.today) if desk.job == PAYMENTS_MANAGER else "")


def _line_result(row):
    if row["state"] == PREPARED:
        return PREPARED
    return f'{row["state"]} by {escape(row["decided_by"])}, {day(row["decided_on"])}' + (f': {escape(row["why"])}' if row["why"] else "")


def _line_form(today):
    pots = "".join(f'<option value="{pot}">{escape(POTS[pot])}</option>' for pot in NOT_OF_A_CLIENT)
    return f"""<details class="why"><summary>Correct a line of the money book</summary><form method="post" action="/mistakes/line" class="small">
<p>{text('line_correction_rule', today)}</p>
<p><label>Number of the movement<input name="movement" inputmode="numeric" required></label></p>
<p><label>The amount was written into<select name="wrong">{pots}</select></label></p>
<p><label>It belongs into<select name="right">{pots}</select></label></p>
<p><label>Amount in pounds<input name="amount" inputmode="decimal" required></label></p>
<button>Prepare this correction</button></form></details>
"""


def body(desk, mistake):
    tool, number = desk.tool, mistake["number"]
    client, evidence = tool.crm.client(mistake["client_id"]), mistake["evidence"]
    html = f'<p class="stage">{escape(_stage(tool, mistake))}</p>\n'
    details = [("Client", f'{escape(client["client_name"])}, {client["client_id"]}'), ("Account", f'<a href="/accounts/{mistake["account"]}">{mistake["account"]}</a>'),
               ("What we suggest", f"<strong>{escape(suggestion(mistake))}</strong>"), ("Found", f'{day(mistake["found_on"])}, by fixed rule {mistake["rule"]}')]
    if mistake["decided_by"]:
        details.append(("Customer Services", f'{"No" if mistake["state"] == NO_MISTAKE else "Yes"}, by {escape(mistake["decided_by"])}, {day(mistake["decided_at"])}'))
    details += [("Approved", f'{escape(row["who"])}, {escape(row["job"])}, {day(row["at"])}') for row in tool.mistakes.approvals(number)]
    if mistake["request"]:
        details.append(("Request", f'<a href="/requests/{mistake["request"]}">{mistake["request"]}</a>'))
    html += facts(details) + "<h2>What we found</h2>\n" + table(evidence["columns"], [[escape(cell) for cell in row] for row in evidence["rows"]], "What we found")
    if mistake["state"] == WAITS_SERVICE:
        html += _for_service(desk, mistake, client)
    elif mistake["state"] == WAITS_APPROVAL and not mistake["request"]:
        html += approve_part(desk, mistake)
    return html


def _for_service(desk, mistake, client):
    number = mistake["number"]
    desk.tool.looks.opened(f"Mistake {number}", desk.name)
    html = "<h2>Is this a mistake?</h2>\n"
    if mistake["sent_back"]:
        html += f"<h3>Sent back by {escape(mistake['sent_back_by'])}</h3>\n<blockquote>{escape(mistake['sent_back'])}</blockquote>\n"
    if client["open_complaint"]:
        return html + message(text("open_complaint", desk.tool.now()))
    if not desk.handles:
        return html + f"<p>{text('service_first', desk.today)}</p>\n"
    after = text("like_every_withdrawal" if mistake["rule"] == "E3" else "second_person_first", desk.today)
    return html + f"""<div class="side"><form method="post" action="/mistakes/{number}/yes"><button>Yes. {escape(suggestion(mistake))}</button></form>
<form method="post" action="/mistakes/{number}/no"><button class="quiet">No, this is not a mistake</button></form></div>
<p class="note">{after}</p>
"""


def approve_part(desk, mistake):
    tool, number = desk.tool, mistake["number"]
    html = f"<h2>Approval</h2>\n<p>{escape(limit_words(tool, mistake))}</p>\n"
    if desk.job not in APPROVERS:
        return html
    leader_did = leader_said_yes(desk, mistake)
    stands_in = desk.job == HEAD_OF_SERVICE
    problem = tool.mistakes.problem(mistake, desk.name, desk.job, stands_in)
    if problem:
        return html if "approve" in problem and desk.job not in tool.mistakes.approvers(mistake) else html + f"<p><strong>{escape(problem)}</strong></p>\n"
    tool.looks.opened(f"Mistake {number}", desk.name)
    away = ('<p><label class="tick"><input type="checkbox" name="away" value="yes" required> The team leader is away, so I decide</label></p>\n'
            if stands_in and not leader_did and tool.mistakes.approvers(mistake) == [TEAM_LEADER] else "")
    return html + f"""<form method="post" action="/mistakes/{number}/approve" class="small">{away}<button>Approve: {escape(suggestion(mistake)).lower()}</button></form>
<p class="note">{text('correction_at_todays_price', desk.today)}</p>
<details class="why"><summary>Refuse</summary><form method="post" action="/mistakes/{number}/refuse" class="small">
{away}<p><label>Why? Customer Services will read this<textarea name="why" rows="2" required></textarea></label></p>
<p class="note">If you think of money laundering, write nothing here. <a href="/worried">What to do instead</a></p>
<button class="quiet">Refuse</button></form></details>
"""
