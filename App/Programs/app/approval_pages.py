"""The page "Approvals", and the parts of a request's page that belong to the approval and the payment."""
from datetime import date
from html import escape

from fastapi import Form
from fastapi.responses import HTMLResponse, RedirectResponse

from app.access import HEAD_OF_COMPLIANCE, HEAD_OF_SERVICE, PAYMENTS_MANAGER, TEAM_LEADER
from app.approvals import APPROVED
from app.database import NotPossible
from app.pages import day, pounds, table
from app.payments import READY, SENT
from app.requests import SECOND_APPROVAL, amount_that_counts
from app.rules import RULES, rule, start, text
from app.sums import in_words, money
from app.ten_checks import READY as READY_TO_APPROVE
from app.web import NotFound, Refused

APPROVERS = (TEAM_LEADER, HEAD_OF_SERVICE, PAYMENTS_MANAGER)


def add(app, web, body, corrections, correction):
    """body(desk, request) is the page of one request, and correction(desk, mistake) that of one correction. corrections(desk) lists those
    that this person can approve now."""
    web.tabs.append(("/approvals", "Approvals", lambda desk: desk.job in (*APPROVERS, HEAD_OF_COMPLIANCE)))

    def decide(desk, number, work, back):
        if desk.job not in APPROVERS:
            raise NotFound(desk)
        request = desk.tool.requests.one(number)
        if not request:
            raise NotFound(desk)
        try:
            work(desk.tool.approvals)
        except NotPossible as problem:
            raise Refused(desk, str(problem), back) from None
        return RedirectResponse(f"/requests/{number}", status_code=303)

    @app.get("/approvals", response_class=HTMLResponse)
    def approvals(desk=web.reader()):
        if desk.job not in (*APPROVERS, HEAD_OF_COMPLIANCE):
            raise NotFound(desk)
        waiting = [("Request", "/requests", row, body) for row in waits_for(desk)] + [("Correction", "/mistakes", row, correction) for row in corrections(desk)]
        if not waiting:
            return web.page(desk, "Approvals", "<p>Nothing waits for your approval.</p>\n", "/approvals")
        (name, _, first, show), others = waiting[0], waiting[1:]
        desk.about = first["number"]
        links = ", ".join(f'<a href="{address}/{row["number"]}">{row["number"]}</a>' for _, address, row, _ in others)
        html = f'<p>{name} {first["number"]}. {f"After this one: {links}." if others else "This is the only one."}</p>\n'
        return web.page(desk, "Approvals", html + show(desk, first), "/approvals")

    @app.post("/requests/{number}/approve")
    def approve(number: str, seen: str = Form(None), away: str = Form(""), desk=web.reader()):
        stands_in = bool(away) or leader_worked_on(desk, number)
        return decide(desk, number, lambda approvals: approvals.approve(number, desk.name, desk.job, stands_in, seen), f"/requests/{number}")

    @app.post("/requests/{number}/refuse")
    def refuse(number: str, why: str = Form(""), away: str = Form(""), desk=web.reader()):
        stands_in = bool(away) or leader_worked_on(desk, number)
        return decide(desk, number, lambda approvals: approvals.refuse(number, desk.name, desk.job, why, stands_in), f"/requests/{number}")

    @app.post("/payments/{number}/cancel")
    def cancel(number: str, why: str = Form(""), desk=web.reader()):
        payment = desk.tool.payments.one(number)
        if not desk.leads or not payment:
            raise NotFound(desk)
        try:
            desk.tool.payments.cancel(number, desk.name, why)
        except NotPossible as problem:
            raise Refused(desk, str(problem), f"/requests/{payment['request']}") from None
        return RedirectResponse(f"/requests/{payment['request']}", status_code=303)


    @app.post("/requests/{number}/give-up")
    def give_up(number: str, desk=web.reader()):
        if not desk.leads or not desk.tool.requests.one(number):
            raise NotFound(desk)
        try:
            desk.tool.payments.give_up(number, desk.name)
        except NotPossible as problem:
            raise Refused(desk, str(problem), f"/requests/{number}") from None
        return RedirectResponse(f"/requests/{number}", status_code=303)


def leader_worked_on(desk, number):
    return any(desk.job_of(who) == TEAM_LEADER for who in desk.tool.approvals.worked_on(number))


def waits_for(desk):
    """The requests that this person can decide about now, the latest ones first."""
    tool, found = desk.tool, []
    if desk.job not in APPROVERS:
        return found
    for request in tool.requests.open():
        stage = tool.requests.stage(request)
        if stage == SECOND_APPROVAL and desk.job == PAYMENTS_MANAGER or stage == READY_TO_APPROVE and desk.job in (TEAM_LEADER, HEAD_OF_SERVICE):
            stands_in = desk.job == HEAD_OF_SERVICE and leader_worked_on(desk, request["number"])
            if not tool.approvals.problem(request, desk.name, desk.job, stands_in):
                found.append(request)
    return sorted(found, key=lambda request: -tool.requests.days_late(request, desk.today))


def approve_part(desk, request, stage):
    """The buttons for the person whose turn it is, or why this person cannot approve."""
    tool, number = desk.tool, request["number"]
    if desk.job not in APPROVERS or stage not in (READY_TO_APPROVE, SECOND_APPROVAL):
        return ""
    stands_in = desk.job == HEAD_OF_SERVICE and stage == READY_TO_APPROVE
    problem = tool.approvals.problem(request, desk.name, desk.job, stands_in)
    if problem:
        return f"<h2>Approval</h2>\n<p>{escape(problem)}</p>\n"
    stopped = tool.approvals.not_ready(request)
    if stopped:
        return f"<h2>Approval</h2>\n<p><strong>{escape(stopped)}</strong></p>\n"
    tool.approvals.opened(number, desk.name)
    figures = tool.requests.figures(request)
    away = ""
    if stands_in and not leader_worked_on(desk, number):
        away = '<p><label class="tick"><input type="checkbox" name="away" value="yes" required> The team leader is away, so I decide</label></p>\n'
    return f"""<h2>Approval</h2>
{limit_words(request, amount_that_counts(request, figures.before_tax), desk.today)}<form method="post" action="/requests/{number}/approve" class="small">
<input type="hidden" name="seen" value="{escape(tool.approvals.seen(request))}">{away}<button>Approve {pounds(figures.for_client)} for the client</button></form>
<details class="why"><summary>Refuse</summary><form method="post" action="/requests/{number}/refuse" class="small">
{away}<p><label>Why? Customer Services will read this<textarea name="why" rows="2" required></textarea></label></p>
<p class="note">If you think of money laundering, write nothing here. <a href="/worried">What to do instead</a></p>
<button class="quiet">Refuse</button></form></details>
"""


def limit_words(request, before_tax, today):
    """Why this request needs two people. When a document behind the rule still names the limit from before, the page says so."""
    asked, name = request["asked_on"], "second_approval_above"
    limit, (since, older), people = rule(name, asked), start(name, asked), rule("approvers", today)
    if before_tax <= limit:
        return ""
    words = [text("two_approvals", today, limit=f"{limit:,}", first=people["first"], second=people["second"])]
    lines = {cite["document"]: cite["line"] for cite in RULES[name]["cites"]}
    from_document = next((document for document, line in lines.items() if f"{limit:,} pounds" in line), None)
    if since:
        words.append(text("limit_since_document" if from_document else "limit_since", today, document=from_document, since=day(since)))
    if older:
        words += [text("limit_older", today, document=document, older=f"{older:,}") for document, line in lines.items() if document != from_document and f"{older:,} pounds" in line]
    return f"<p>{escape(' '.join(words))}</p>\n"


def approvals_given(desk, number):
    """Every decision so far, for the facts of a request."""
    rows, request = [], desk.tool.requests.one(number)
    counts = {row["row"] for row in desk.tool.approvals.valid(request)}
    for row in desk.tool.approvals.decisions(number):
        words = f'{escape(row["decision"])} by {escape(row["who"])}, {escape(row["job"])}, {day(row["at"])}{f", {row["at"][11:16]}" if len(row["at"]) > 10 else ""}'
        if row["decision"] == APPROVED and row["everything"]:
            words += f": everything, {pounds(row['for_client'])} on that day"
        words += " (does not count any more)" if row["decision"] == APPROVED and not row["payment"] and row["row"] not in counts else f": {escape(row['why'])}" if row["decision"] == "Refused" else ""
        rows.append(words)
    return "<br>".join(rows)


def payments_part(desk, request):
    """The payment numbers of a request, without the full bank account number. The team leader can cancel the one that was not sent yet."""
    tool, rows = desk.tool, []
    saved = tool.payments.of_request(request["number"])
    if not saved:
        return ""
    for row in map(lambda one: tool.payments.one(one["number"]), saved):
        when = row["came_back_on"] or row["refused_on"] or row["sent_on"] or row["cancelled_on"]
        words = f"on {day(when)}" if when else ""
        if row["state"] == READY and row["usable_from"] > f"{desk.today}":
            words = f"goes on the payments list on {in_words(date.fromisoformat(row['usable_from']))}, when the new bank account can be used"
        rows.append([row["number"], escape(row["state"]), money(row["for_client"]), escape(words)])
    html = "<h2>Payment</h2>\n" + table(["Number", "State", "For the client (pounds)", ""], rows, "Payments of this request", numbers={2})
    if desk.leads and tool.payments.may_give_up(request):
        html += f"""<details class="why"><summary>The client no longer wants the money</summary><form method="post" action="/requests/{request["number"]}/give-up" class="small">
<p>{text('give_up_rule', desk.today)}</p>
<button class="quiet">The client no longer wants the money</button></form></details>
"""
    live = tool.payments.live(request["number"])
    if live and live["state"] != SENT and desk.leads:
        html += f"""<details class="why"><summary>Cancel this payment</summary><form method="post" action="/payments/{live["number"]}/cancel" class="small">
<p>{text('cancel_rule', desk.today)}</p>
<p><label>Why? Customer Services will read this<textarea name="why" rows="2" required></textarea></label></p><button class="quiet">Cancel {live["number"]}</button></form></details>
"""
    return html
