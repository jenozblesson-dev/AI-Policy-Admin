"""The Payments list, for the Payments Manager only. It is the one page with the full number of a bank account. The payments tool will replace it."""
from datetime import date
from decimal import Decimal, InvalidOperation
from html import escape

from fastapi import Form
from fastapi.responses import HTMLResponse, RedirectResponse

from app import money_in_pages
from app.database import NotPossible
from app.pages import day, message, pounds, table
from app.payments import ON_HOLD, READY, SENT
from app.rules import text
from app.sums import in_words, money
from app.web import NotFound, Refused


def add(app, web):
    web.tabs.append(("/payments", "Payments list", lambda desk: desk.may.full_bank_numbers))

    def step(desk, work, by_hand=True):
        if not desk.may.full_bank_numbers:
            raise NotFound(desk)
        if by_hand and desk.tool.payments_joined:
            raise Refused(desk, text("payments_tool_does_it", desk.today), "/payments")
        try:
            work(desk.tool)
        except NotPossible as problem:
            raise Refused(desk, str(problem), "/payments") from None
        return RedirectResponse("/payments", status_code=303)

    @app.get("/payments", response_class=HTMLResponse)
    def payments(desk=web.reader()):
        if not desk.may.full_bank_numbers:
            raise NotFound(desk)
        return web.page(desk, "Payments list", prices_part(desk) + the_list(desk) + money_in_pages.payments_part(desk), "/payments")

    @app.post("/payments/price")
    def price(option: str = Form(""), price: str = Form(""), right: str = Form(""), desk=web.reader()):
        def work(tool):
            try:
                typed = None if right else Decimal(price.replace(",", "").strip())
            except InvalidOperation:
                raise NotPossible(text("price_in_pounds", tool.now())) from None
            tool.prices.settle(option, desk.today, desk.name, typed)
        return step(desk, work, by_hand=False)

    @app.post("/payments/{number}/sent")
    def sent(number: str, desk=web.reader()):
        return step(desk, lambda tool: tool.payments.sent(number, desk.name))

    @app.post("/payments/{number}/came-back")
    def came_back(number: str, desk=web.reader()):
        return step(desk, lambda tool: tool.payments.came_back(number, desk.name))


def prices_part(desk):
    html = ""
    for row in desk.tool.prices.to_check(desk.today):
        option = escape(row["option"])
        given = f"We got {row['price'] / 10000:.4f} pounds. " if row["price"] else ""
        html += f"""<h2>The price for {option} needs your check</h2>
<p>{given}{escape(row["reason"])} {text('no_money_moves', desk.today, option=option)}</p>
<div class="side">{f'<form method="post" action="/payments/price"><input type="hidden" name="option" value="{option}"><button name="right" value="yes">This price is right</button></form>' if row["price"] else ""}
<form method="post" action="/payments/price" class="bar"><input type="hidden" name="option" value="{option}"><label>The right price in pounds<input name="price" inputmode="decimal" required></label><button>Use this price</button></form></div>
"""
    return html


def the_list(desk):
    tool, today = desk.tool, f"{desk.today}"
    rows = tool.payments.ready_for_payments()
    listed = {row["number"] for row in rows}
    later = [row for row in map(lambda one: tool.payments.one(one["number"]), tool.payments.not_sent_yet()) if row["number"] not in listed]
    ready, on_hold = [row for row in rows if row["state"] == READY], [row for row in rows if row["state"] == ON_HOLD]
    stopped = tool.switches.money_is_stopped()
    html = message(text("money_is_stopped", tool.now())) if stopped else ""
    html += f"<p>{text('payments_tool_does_it', tool.now())}</p>\n" if tool.payments_joined else ""
    html += f"<h2>Ready to send: {len(ready)}</h2>\n"
    if ready:
        ready.sort(key=lambda row: (not row["same_day"], row["due"]))
        html += f"<p>{'' if tool.payments_joined else 'Send none of them now. ' if stopped else text("bank_first", tool.now()) + ' '}Together {pounds(sum(row['for_client'] for row in ready))}.</p>\n"
        html += table(["Payment", "To", "Amount (pounds)", "Due", "Approved by", "What happened"], [_ready(tool, row, today, stopped) for row in ready], "Ready to send", numbers={2})
    else:
        html += "<p>Nothing at the moment.</p>\n"
    if on_hold:
        html += "<h2>On hold</h2>\n<p>Do not send these. The reason is not shown here.</p>\n" + table(["Payment", "Client", "Amount (pounds)"], [_short(tool, row) for row in on_hold], "On hold", numbers={2})
    if later:
        html += f"<h2>Not yet</h2>\n<p>{text('not_usable_yet', tool.now())}</p>\n" + table(
            ["Payment", "Client", "Amount (pounds)", "From"], [_short(tool, row) + [in_words(date.fromisoformat(row["usable_from"]))] for row in later], "Not yet", numbers={2})
    done = [row for row in reversed(rows) if row["state"] not in (READY, ON_HOLD)]
    if done:
        html += "<h2>Done</h2>\n" + table(["Payment", "Client", "Amount (pounds)", "State", ""], [_short(tool, row) + _done(tool, row) for row in done], "Done", numbers={2})
    return html


def _button(number, step, words, quiet=False, off=False):
    return f'<form method="post" action="/payments/{number}/{step}"><button{" class=quiet" if quiet else ""}{" disabled" if off else ""}>{words}</button></form>'


def _link(row):
    note = f'<br><span class="note">Takes the place of {row["replaces"]}</span>' if row["replaces"] else ""
    return f'<span class="nowrap">{row["number"]}, <a href="/requests/{row["request"]}">{row["request"]}</a></span>{note}'


def _ready(tool, row, today, stopped):
    tax = f'<br><span class="note">{money(row["before_tax"])} before tax<br>{money(row["tax"])} tax</span>' if row["before_tax"] != row["for_client"] else ""
    approved = "<br>".join(f'{escape(one["who"])}, {escape(one["role"])}, {day(one["at"])}{f", {one["at"][11:]}" if len(one["at"]) > 10 else ""}' for one in row["approvals"])
    due = in_words(date.fromisoformat(row["due"])) + ("<br><strong>Same-day payment</strong>" if row["same_day"] else "") + ("<br><strong>Late</strong>" if row["due"] < today else "")
    return [_link(row), f'{escape(row["name"])}<br><span class="nowrap">{escape(row["sort_code"])}, {escape(row["full_number"])}</span>', f'<strong>{money(row["for_client"])}</strong>{tax}', due, approved,
            "With the bank" if row["released_at"] else "" if tool.payments_joined else _button(row["number"], "sent", "Sent", off=stopped) + _button(row["number"], "came-back", "Came back", quiet=True)]


def _short(tool, row):
    return [_link(row), escape(tool.crm.client(row["client_id"])["client_name"]), money(row["for_client"])]


def _done(tool, row):
    when = row["came_back_on"] or row["refused_on"] or row["sent_on"] or row["cancelled_on"]
    return [f'{escape(row["state"])}, {day(when)}', _button(row["number"], "came-back", "Came back", quiet=True) if row["state"] == SENT and not tool.payments_joined else ""]
