"""The list of accounts, and the page of one account."""
import re
from html import escape

from fastapi.responses import HTMLResponse, RedirectResponse

from app import sums
from app.book import POTS
from app.charge_pages import service_form
from app.money_in_pages import option_part
from app.figures import AFTER_TAX
from app.pages import day, facts, late_words, panel, pounds, table, why
from app.sums import money
from app.database import NotPossible
from app.rules import text
from app.stand_in import NoAnswer
from app.ten_checks import HOLD
from app.web import NotFound, Refused

ONE_AT_A_TIME = "You can look at one client at a time, so please type the full name or the client number in the search."
REQUEST = re.compile(r"W\d+", re.I)


def find_accounts(tool, words):
    clients = tool.crm.clients()
    rows = [row | {"client": clients[row["client_id"]]} for row in tool.book.accounts()]
    words = words.strip().casefold()
    return [row for row in rows if any(words in text.casefold() for text in (row["number"], row["client_id"], row["client"]["client_name"], row["client"]["main_contact"]))]


def add(app, web):
    web.tabs.append(("/accounts", "Accounts", lambda desk: "D" in desk.may.groups))

    @app.get("/accounts", response_class=HTMLResponse)
    def accounts(find: str = "", desk=web.reader()):
        words = find.strip()
        if REQUEST.fullmatch(words) and desk.tool.requests.one(words.upper()):
            return RedirectResponse(f"/requests/{words.upper()}", status_code=303)
        rows = find_accounts(desk.tool, words) if words or not desk.may.one_at_a_time else []
        if desk.may.one_at_a_time and len(rows) != 1 and (rows or not words):
            result = f"<p>{ONE_AT_A_TIME}</p>\n"
        elif not rows:
            result = f"<p>{escape(text('nothing_found', desk.today))}</p>\n"
        else:
            result = f"<p>{len(rows)} account{'' if len(rows) == 1 else 's'}</p>\n" + table(
                ["Account", "Client", "Product", "Option", "Value today (pounds)", "Status"],
                [[f'<a class="nowrap" href="/accounts/{row["number"]}">{row["number"]}</a>', escape(row["client"]["client_name"]), escape(row["product"]),
                  escape(row["option"] or "Not chosen yet"), money(desk.tool.value(row["number"], desk.today).result), escape(row["status"])] for row in rows],
                "Accounts", numbers={4})
        return web.page(desk, "Accounts", result, "/accounts", find=words)

    @app.get("/accounts/{number}", response_class=HTMLResponse)
    def account(number: str, desk=web.reader()):
        row = desk.tool.book.account(number)
        if not row:
            raise NotFound(desk)
        client = desk.tool.crm.client(row["client_id"])
        return web.page(desk, f'{client["client_name"]}, {number}', account_page(desk, row, client), "/accounts", heading="none")


    @app.post("/accounts/{number}/statement")
    def statement(number: str, desk=web.reader()):
        if not desk.handles or not desk.tool.book.account(number):
            raise NotFound(desk)
        try:
            desk.tool.pensions.statement_sent(number, desk.name, desk.today)
        except NotPossible as problem:
            raise Refused(desk, str(problem), f"/accounts/{number}") from None
        return RedirectResponse(f"/accounts/{number}", status_code=303)


def account_page(desk, account, client):
    tool, client_id = desk.tool, account["client_id"]
    price_day, price = tool.prices.last(account["option"], desk.today)
    # After a run was released only a stopped client could still have an open month, so a month shows only while its run waits
    waiting = {run["month"] for run in tool.runs.waiting()}
    not_taken = [charge for charge in tool.charges.open(account["number"], desk.today) if (charge.month in waiting if charge.month else tool.other_charges.is_waiting(charge.other))]
    worth, relief = tool.value(account["number"], desk.today), tool.money_in.relief_expected(account["number"])
    first = panel(f'{escape(client["client_name"])}, {account["number"]}', pounds(worth.result), f"<p>At the price of {day(price_day)}</p>\n" if price_day else "", tag="h1")
    html = f'<p><a href="/accounts">All accounts</a></p>\n<div class="pair"><div>{first}{why(worth, f"Value of the {account['product']}", desk.today, client_id, desk.handles)}</div>\n'
    html += facts([("Client", f'{escape(client["client_name"])}, {client_id}'), ("Product", escape(account["product"])),
                   ("Investment option", escape(account["option"] or "Not chosen yet")), ("Status", escape(account["status"])),
                   ("Opened", day(account["opened"]))]
                  + [(charge.title, f"{pounds(charge.sum.result)}, not taken yet {why(charge.sum, charge.title, desk.today, client_id, desk.handles)}") for charge in not_taken]
                  + ([("Tax relief expected", f"{pounds(relief)} from HMRC. {text('relief_not_in_value', desk.today)}")] if relief else [])
                  + ([("Mark", text("trust_with_isa", desk.today))] if client["client_type"] == "Trust" and "ISA" in account["product"] else [])) + "</div>\n"
    html += option_part(desk, account) + _pension(desk, account)
    html += "<h2>What is happening</h2>\n" + _happening(tool, client_id, desk.today)
    html += "<h2>Movements</h2>\n" + _movements(tool, account, desk.today, desk.handles)
    if "Q" in desk.may.groups:
        html += "<h2>Bank account</h2>\n" + _bank_accounts(tool, client_id, desk.today)
    if desk.handles and account["status"] == "Open":
        html += service_form(account["number"], desk.today)
    return html


def _pension(desk, account):
    """After the first withdrawal the client can pay less into this kind of pension with tax relief."""
    pension = desk.tool.pensions.of(account["number"])
    if not pension["first_taken_on"]:
        return ""
    html = f"<p>{escape(text('lower_allowance', desk.today, first=day(pension['first_taken_on'])))}</p>\n"
    if pension["statement_due"] and not pension["statement_sent_by"]:
        html += f"<p><strong>The client needs a statement about this by {day(pension['statement_due'])}.</strong></p>\n"
        if desk.handles:
            html += f'<form method="post" action="/accounts/{account["number"]}/statement"><button>I sent the statement</button></form>\n'
    return html


def _happening(tool, client_id, today):
    """One line for each open request."""
    html = ""
    held = {row["number"] for row in tool.old.withdrawals(client_id) if row["status"] == HOLD}
    for request in tool.requests.open(client_id=client_id):
        # A stop never changes this page, also not the days late. Only W014 shows "On hold", because our old record already did.
        # The page of the request says it for every client
        on_hold = request["number"] in held and _still_held(tool, client_id)
        stage = tool.requests.stage(request, ignore=8)
        amount = "Everything" if request["everything"] else pounds(request["amount"]) if request["amount"] is not None else "An amount that we do not know yet"
        state = text("on_hold", today) if on_hold else f"{stage}. {late_words(tool.requests.days_late(request, today))}".strip()
        words = f"{amount} asked for on {day(request['at'])}. {state} Open the request before you talk to the client about it."
        html += f'<p><a href="/requests/{request["number"]}">{request["number"]}</a>: {escape(words)}</p>\n'
    return html or "<p>No open request.</p>\n"


def _still_held(tool, client_id):
    """While the AML part is silent, W014 keeps the words of our old record."""
    try:
        return tool.stops.is_stopped(client_id)
    except NoAnswer:
        return True


def _movements(tool, account, today, answer):
    """Newest first, in plain words."""
    seen = {}
    for line in tool.book.lines(account=account["number"]):
        seen.setdefault(line["movement"], []).append(line)
    lines = [(movement[0]["day"], number, movement_words(movement), _why(tool.book, movement, today, account["client_id"], answer)) for number, movement in seen.items()]
    lines += [(when, 0, what, f'<span class="note">{mark}</span>') for when, what, mark in _old(tool.old, account["client_id"], text("old_record_mark", today))]
    lines.sort(key=lambda line: line[:2], reverse=True)
    rows = [[f'<span class="nowrap">{day(when)}</span>', escape(what), reason] for when, _, what, reason in lines]
    return table(["Date", "What", ""], rows, "Movements") if rows else "<p>Nothing yet.</p>\n"


def _why(book, movement, today, client_id, answer):
    """The sums that were saved with a movement, or the units and the price of its lines."""
    kind, reasons = movement[0]["kind"], book.why(movement[0]["movement"])
    found = [reason for _, reason in reasons]
    if not found:
        found = [sums.value(abs(line["units"]), line["price"], line["day"]) for line in movement if line["units"]]
    if not found:
        found = [sums.Sum(movement[0]["pounds"], tuple(sums.Step(POTS[line["pot"]], "", money(line["pounds"])) for line in movement),
                          f"{movement[0]['cause']}. The lines of a movement always add up to zero.", "The money book")]
    tax = sum(line["pounds"] for line in movement if line["pot"] == "tax")
    names = [AFTER_TAX if name == "Tax" else name for name, _ in reasons] if len(reasons) > 1 else [kind] * len(found)
    return "".join(why(one, name, today, client_id, answer, tax if name == AFTER_TAX else None) for name, one in zip(names, found))


def movement_words(movement):
    """One movement in plain words, from its lines."""
    pots = {}
    for line in movement:
        pots[line["pot"]] = pots.get(line["pot"], 0) + line["pounds"]
    kind = movement[0]["kind"]
    if kind == "Opening value":
        waiting = f'. {pounds(pots["going_out"])} more were waiting to go out.' if pots.get("going_out") else ""
        return f'{kind}, {pounds(pots.get("investments", 0) + pots.get("cash", 0))}{waiting}'
    return f"{kind}, {pounds(sum(amount for amount in pots.values() if amount > 0))}"


def _old(old, client_id, mark):
    for row in old.withdrawals(client_id):
        if row["date_paid"]:
            note = f' {row["note"]}.' if row["note"] else ""
            yield (row["date_paid"], f'Withdrawal {row["number"]}: {pounds(row["paid"])} paid on {day(row["date_paid"])}. '
                                     f'{pounds(row["asked"])} asked for on {day(row["date_asked"])}.{" Same-day payment." if row["same_day"] == "Yes" else ""}{note}', mark)
    for row in old.transfers(client_id):
        way = "from another company to us" if row["in_or_out"] == "In" else "from us to another company"
        yield row["date_finished"], f'Transfer {row["number"]}: {pounds(row["amount"])} moved {way}.', mark
    for row in old.charges(client_id):
        note = f' {row["note"]}.' if row["note"] else ""
        yield row["date_taken"], f'Charge {row["number"]}: {row["service"]}, {pounds(row["amount"])}.{note}', mark


def _bank_accounts(tool, client_id, today):
    rows = [[escape(row["name"]), f'ends in {row["last_4"]}', escape(row["state"]), day(row["confirmed_on"]) if row["confirmed_on"] else "Not yet"]
            for row in tool.bank.of(client_id, today)]
    return table(["Name on the account", "Number", "Status", "Confirmed on"], rows, "Bank accounts") if rows else "<p>None.</p>\n"
