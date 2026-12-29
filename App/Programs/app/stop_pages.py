"""The page "Stops", for the AML team only. It has no place for a reason (document 16)."""
from html import escape

from fastapi import Form
from fastapi.responses import HTMLResponse, RedirectResponse

from app import pages, record_page
from app.access import MLRO, SENIOR_AML
from app.database import NotPossible
from app.pages import day, table
from app.rules import text
from app.sums import money
from app.web import NotFound, Refused


def add(app, web):
    web.tabs.append(("/stops", "Stops", lambda desk: "S" in desk.may.groups))

    @app.get("/stops", response_class=HTMLResponse)
    def stops(before: str = "", desk=web.reader("S")):
        others = record_page.for_the_mlro(desk, int(before) if before.isdecimal() else None) if desk.job in (MLRO, SENIOR_AML) else ""
        return web.page(desk, "Stops", stops_page(desk) + others, "/stops")

    @app.post("/stops")
    def change_stop(client: str = Form(""), payments: str = Form(""), charges: str = Form(""), desk=web.reader("S")):
        if desk.job not in (MLRO, SENIOR_AML):
            raise NotFound(desk)
        client = client.strip().upper()
        if not desk.tool.crm.client(client):
            raise Refused(desk, text("no_such_client", desk.today), "/stops")
        if payments not in ("stopped", "released"):
            raise Refused(desk, text("choose_stop_or_release", desk.today), "/stops")
        try:
            desk.tool.stops.set(client, desk.name, payments == "stopped", bool(charges))
        except NotPossible as problem:
            raise Refused(desk, str(problem), "/stops") from None
        return RedirectResponse("/stops", status_code=303)


def _name(tool, client_id):
    client = tool.crm.client(client_id)
    return escape(client["client_name"]) if client else ""


def _waiting(tool, client_id):
    return ", ".join(f'<a href="/requests/{row["number"]}">{row["number"]}</a>' for row in tool.requests.open(client_id=client_id)) or "None"


def stops_page(desk):
    tool, rows, may_change = desk.tool, [], desk.job in (MLRO, SENIOR_AML)
    for stop in tool.stops.all():
        client_id = stop["client_id"]
        release = (f'<form method="post" action="/stops"><input type="hidden" name="client" value="{client_id}"><button name="payments" value="released" class="quiet">Release</button></form>'
                   if may_change else "")
        rows.append([client_id, _name(tool, client_id), "Payments and charges" if stop["charges"] else "Payments", escape(stop["who"]), day(stop["since"]), _waiting(tool, client_id), release])
    silent = tool.aml.problem()
    for client_id in () if silent else sorted(tool.aml.stopped()):
        rows.append([client_id, _name(tool, client_id), "Payments", '<a href="/aml">AML reviews</a>', "", _waiting(tool, client_id), "It ends in AML reviews"])
    html = pages.message(text("aml_silent_stops", desk.today)) if silent else ""
    html += f"<p>{text('who_sees_a_stop', desk.today, on_hold=text('on_hold', desk.today))}</p>\n"
    html += table(["Client number", "Client", "What is stopped", "By", "Since", "Requests on hold", ""], rows, "Clients with a stop") if rows else "<p>No client has a stop.</p>\n"
    if tool.aml.link and not silent:
        new = sorted({row["client_id"] for row in tool.book.accounts()} - tool.aml.clients()[1])
        html += f"<p>{text('no_aml_review', desk.today, clients=', '.join(new))}</p>\n" if new else ""
    left_out = tool.runs.left_out()
    if left_out:
        html += f"<h2>Charges that were left out</h2>\n<p>{text('left_out_charges', desk.today)}</p>\n" + table(
            ["Account", "Client", "Charge", "Pounds"], [[f'<a href="/accounts/{row["account"]}">{row["account"]}</a>', escape(tool.crm.client(tool.book.account(row["account"])["client_id"])["client_name"]),
                                                        escape(row["what"]), money(row["pounds"])] for row in left_out], "Charges that were left out", numbers={3})
    if may_change:
        html += f"""<h2>Stop a client</h2>
<form method="post" action="/stops" class="bar"><label>Client number<input name="client" required></label>
<label class="tick"><input type="checkbox" name="charges" value="yes"> The monthly charge too</label><button name="payments" value="stopped">Stop the payments</button></form>
<p class="note">{text('when_to_stop_charges', desk.today)}</p>
"""
    return html
