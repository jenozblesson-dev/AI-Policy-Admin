"""One message to a client, and the page "Done by the AI": what was done alone, the second checks, the switches, and what people decided."""
from html import escape

from fastapi import Form
from fastapi.responses import HTMLResponse, RedirectResponse

from app import explain_pages
from app.access import HEAD_OF_SERVICE, PAYMENTS_MANAGER
from app.database import NotPossible
from app.jobs import ALONE, JOBS, SECOND_CHECK, SUGGESTION
from app.messages import KINDS_OF_WRONG, WAITS
from app.pages import day, facts, late_words, table
from app.rules import text
from app.switches import LEADERS, READING, REASONS
from app.web import NotFound, Refused


def add(app, web):
    web.tabs.append(("/done", "Done by the AI", lambda desk: "T" in desk.may.groups))

    def step(desk, work, allowed, back):
        if not allowed:
            raise NotFound(desk)
        try:
            work(desk.tool)
        except NotPossible as problem:
            raise Refused(desk, str(problem), back) from None
        return RedirectResponse(back, status_code=303)

    @app.get("/done", response_class=HTMLResponse)
    def done(desk=web.reader("T")):
        return web.page(desk, "Done by the AI", second_checks(desk) + switches_part(desk) + done_alone(desk) + explain_pages.explained_part(desk) + suggested(desk), "/done")

    @app.get("/messages/{row}", response_class=HTMLResponse)
    def message(row: int, desk=web.reader()):
        found = desk.tool.messages.one(row)
        if not found or not may_read(desk):
            raise NotFound(desk)
        desk.about = found["request"]
        return web.page(desk, name_of(desk, found), body(desk, found), "/requests")

    @app.post("/messages/{row}/sent")
    def sent(row: int, desk=web.reader()):
        return step(desk, lambda tool: tool.messages.by_a_person(row, desk.name), desk.handles, f"/messages/{row}")

    @app.post("/messages/{row}/not-needed")
    def not_needed(row: int, desk=web.reader()):
        return step(desk, lambda tool: tool.messages.not_needed(row, desk.name), desk.handles, f"/messages/{row}")

    @app.post("/messages/{row}/check")
    def check(row: int, answer: str = Form(""), kind: str = Form(""), desk=web.reader()):
        return step(desk, lambda tool: tool.messages.second_check(row, desk.name, desk.job, answer, kind), desk.leads, "/done")

    @app.post("/switches/turn")
    def turn(switch: str = Form(""), turn: str = Form(""), reason: str = Form(""), desk=web.reader("T")):
        def work(tool):
            if turn == "off":
                tool.switches.turn_off(switch, desk.name, desk.job)
            else:
                tool.switches.turn_on(switch, desk.name, desk.job, reason)
        return step(desk, work, True, "/done")

    @app.post("/switches/money")
    def all_money(turn: str = Form(""), reason: str = Form(""), desk=web.reader("T")):
        return step(desk, lambda tool: tool.switches.stop(desk.name, desk.job) if turn == "off" else tool.switches.switch_on(desk.name, desk.job, reason), True, "/done")


def may_read(desk):
    """A message holds the last digits of a bank account (group Q)."""
    return "Q" in desk.may.groups


def name_of(desk, message):
    return text(f"{message['kind'].lower()}_name", message["at"])


# One message

def body(desk, message):
    tool, client = desk.tool, desk.tool.crm.client(message["client_id"])
    html = f'<p class="stage">{escape(message["state"])}</p>\n' + facts([
        ("Client", f'{escape(client["client_name"])}, {client["client_id"]}'), ("Request", f'<a href="/requests/{message["request"]}">{message["request"]}</a>'),
        ("To", escape(message["address"] or "No address")), ("Made as", message["made_as"]), ("Made on", f'{day(message["at"])}, {message["at"][11:]}')]
        + ([("Decided by", f'{escape(message["decided_by"])}, {day(message["decided_at"])}')] if message["decided_by"] else []))
    if message["state"] == WAITS:
        html += f"<h2>Why a person writes</h2>\n<p>{escape(message['why'])}</p>\n"
    html += "<h2>The words</h2>\n<blockquote>" + "".join(f"<p>{escape(part)}</p>" for part in message["words"].split("\n\n")) + "</blockquote>\n"
    if message["state"] == WAITS and desk.handles:
        if tool.messages.on_hold(message):
            return html + f"<p><strong>{escape(text('nobody_writes', desk.today, on_hold=text('on_hold', desk.today)))}</strong></p>\n"
        html += (f'<div class="side"><form method="post" action="/messages/{message["row"]}/sent"><button>I told the client</button></form>'
                 f'<form method="post" action="/messages/{message["row"]}/not-needed"><button class="quiet">This is not needed</button></form></div>\n')
    return html


def of_request(desk, request):
    """On the page of a request."""
    rows = desk.tool.messages.all(request=request["number"])
    if not rows or not may_read(desk):
        return ""
    return "<h2>Messages to the client</h2>\n" + table(["Message", "State", "When"], [
        [f'<a href="/messages/{row["row"]}">{escape(name_of(desk, row))}</a>', escape(row["state"]), day(row["at"])] for row in rows], "Messages to the client")


def needs(desk):
    tool, found = desk.tool, []
    if desk.handles:
        found += [(False, 0, f"A message to {tool.crm.client(row['client_id'])['main_contact']} waits for you: {name_of(desk, row).lower()}.", f"/messages/{row['row']}")
                  for row in tool.messages.all(state=WAITS) if not tool.messages.on_hold(row)]
    if desk.leads:
        waiting = tool.messages.to_check()
        found += [(False, max(days for _, days in waiting), f"{len(waiting)} message{' needs' if len(waiting) == 1 else 's need'} a second check.", "/done")] if waiting else []
    return found


# The page "Done by the AI"

def second_checks(desk):
    waiting = desk.tool.messages.to_check()
    html = f"<h2>Second check needed: {len(waiting)}</h2>\n"
    if not waiting:
        return html + "<p>Nothing at the moment.</p>\n"
    kinds = "".join(f"<option>{kind}</option>" for kind in KINDS_OF_WRONG)
    for message, late in waiting:
        html += f'<h3>{message["number"]}: {escape(name_of(desk, message))}, request {message["request"]}</h3>\n' + (f"<p><strong>{late_words(late)}</strong></p>\n" if late else "")
        if desk.leads:
            address = f'/messages/{message["row"]}/check'
            html += f"""<p><a href="/messages/{message["row"]}">Read the message</a></p>
<div class="side"><form method="post" action="{address}"><button name="answer" value="Right">Right</button></form>
<form method="post" action="{address}" class="bar"><label>What was wrong?<select name="kind"><option value="">Choose</option>{kinds}</select></label><button name="answer" value="Wrong" class="quiet">Wrong</button></form></div>
"""
    return html


def switches_part(desk):
    """The two switches of the team leader, and the emergency switch."""
    switches, rows = desk.tool.switches, []
    options = "".join(f"<option>{reason}</option>" for reason in REASONS)
    for switch in LEADERS:
        on, button = switches.is_on(switch), ""
        if desk.leads:
            start = f'<form method="post" action="/switches/turn"{"" if on else " class=bar"}><input type="hidden" name="switch" value="{switch}">'
            button = start + ('<button name="turn" value="off" class="quiet">Switch off</button></form>' if on else
                              f'<label>Why can it start again?<select name="reason" required><option value="">Choose</option>{options}</select></label><button name="turn" value="on">Switch on</button></form>')
        rows.append([switch, "<strong>On</strong>" if on else "<strong>Off</strong>", "A person fills in the short form when this is off" if switch == READING else "A message waits for Customer Services when this is off", button])
    html = "<h2>Switches</h2>\n" + table(["Switch", "Now", "What it does", ""], rows, "Switches") + _money_switch(desk, options)
    words = {"off": "Stopped", "agreed": "Agreed to start again", "on": "Started again"}
    uses = sorted((use for name in (*LEADERS, None) for use in (switches.uses(name) if name else switches.uses())), key=lambda use: use["row"], reverse=True)
    rows = [[escape(use["switch"]), f'{day(use["at"])}, {use["at"][11:16]}', words[use["turned"]], f'{escape(use["who"])}, {escape(use["job"])}', escape(use["reason"] or "")] for use in uses]
    return html + ("<h3>What happened so far</h3>\n" + table(["Switch", "When", "What", "Who", "Reason"], rows, "Uses of the switches") if rows else "")


def _money_switch(desk, options):
    switches, may_use = desk.tool.switches, desk.job in (PAYMENTS_MANAGER, HEAD_OF_SERVICE)
    html, first = "<h3>All money that leaves</h3>\n", switches.waits_for_second()
    if not switches.money_is_stopped():
        html += "<p>On. Approved payments can be sent.</p>\n"
        if may_use:
            html += f'<form method="post" action="/switches/money"><button name="turn" value="off">Stop all money that leaves</button></form>\n<p class="note">{text("both_start_again", desk.today)}</p>\n'
        return html
    html += f"<p><strong>{text('money_is_stopped', desk.today)}</strong></p>\n"
    if first:
        html += f'<p>{escape(first["who"])} agreed on {day(first["at"])} at {first["at"][11:16]}. Reason: {escape(first["reason"])}.</p>\n'
    if may_use and first and first["job"] != desk.job:
        html += '<form method="post" action="/switches/money"><button name="turn" value="on">I agree. Start it again</button></form>\n'
    elif may_use and not first:
        html += f"""<form method="post" action="/switches/money" class="bar"><label>Why can it start again?<select name="reason" required><option value="">Choose</option>{options}</select></label>
<button name="turn" value="on">I agree to start it again</button></form>
"""
    return html


def _facts(line):
    """The 5 facts about a message."""
    return [("Number", str(line["number"])), ("Job", f'{line["job"]}: {JOBS[line["job"]][0]}'), ("Made by", line["made_by"]), ("Model", line["model"] or "None"), ("Version of the rules", line["rules_version"])]


def _all_lines(line):
    return '<details class="why"><summary>All lines</summary>' + facts([(name, escape(str(value or ""))) for name, value in [*line["lines"].items(), *_facts(line)]]) + "</details>"


def done_alone(desk):
    lines, checked = desk.tool.jobs.lines(kind=ALONE), {line["about"]: line["lines"] for line in desk.tool.jobs.lines(kind=SECOND_CHECK)}

    def second(line):
        answer = checked.get(line["about"])
        return f'{answer["Result"]}{f": {answer["Kind"]}" if answer["Kind"] else ""}, by {answer["Who"]}' if answer else line["lines"]["Second check"]
    return "<h2>Done alone</h2>\n" + (table(["When", "What", "For", "Second check", ""], [
        [f'<span class="nowrap">{day(line["at"])}</span>', escape(line["lines"]["What the AI did"]), escape(line["about"]), escape(second(line)), _all_lines(line)] for line in reversed(lines)], "Done alone")
        if lines else "<p>Nothing yet.</p>\n")


def suggested(desk):
    lines = desk.tool.jobs.lines(kind=SUGGESTION)
    return "<h2>What was suggested, and what a person decided</h2>\n" + (table(["When", "About", "Suggested", "Decided", ""], [
        [f'<span class="nowrap">{day(line["at"])}</span>', escape(line["about"]), escape(line["lines"]["What it suggested"]), escape(line["lines"]["What the person decided"]), _all_lines(line)] for line in reversed(lines)], "What was suggested")
        if lines else "<p>Nothing yet.</p>\n")
