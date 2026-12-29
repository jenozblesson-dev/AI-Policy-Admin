"""Money that came in: the part of the Payments list where it is entered, and the page of money that waits for the team leader."""
from datetime import date
from html import escape

from fastapi import Form
from fastapi.responses import HTMLResponse, RedirectResponse

from app.access import HEAD_OF_SERVICE, PAYMENTS_MANAGER, TEAM_LEADER
from app.book import CLOSED
from app.database import NotPossible
from app.money_in import SENT_BACK, WAITS, WAS_SENT_BACK
from app.pages import day, facts, pounds, table
from app.prices import OPTIONS
from app.requests import read_amount
from app.rules import text
from app.sums import money
from app.web import NotFound, Refused

DECIDES = (TEAM_LEADER, HEAD_OF_SERVICE)


def may_see(desk):
    return desk.job in (*DECIDES, PAYMENTS_MANAGER)


def add(app, web):
    web.tabs.append(("/money-in", "Money in", may_see))

    def step(desk, work, allowed, back):
        if not allowed:
            raise NotFound(desk)
        try:
            row = work(desk.tool.money_in)
        except NotPossible as problem:
            raise Refused(desk, str(problem), back) from None
        return RedirectResponse(f"/money-in/{row}" if row else back, status_code=303)

    @app.post("/money-in")
    def enter(account: str = Form(""), arrived: str = Form("", alias="day"), amount: str = Form(""), sender: str = Form(""), kind: str = Form(""), again: str = Form(""), desk=web.reader()):
        def work(money_in):
            try:
                when = date.fromisoformat(arrived)
            except ValueError:
                raise NotPossible(text("choose_day_arrived", desk.today)) from None
            return money_in.enter(account.strip().upper(), when, read_amount(amount, desk.today), sender, desk.name, desk.job, kind == "monthly", bool(again))
        return step(desk, work, desk.job == PAYMENTS_MANAGER, "/payments")

    @app.get("/money-in", response_class=HTMLResponse)
    def money_in_page(desk=web.reader()):
        if not may_see(desk):
            raise NotFound(desk)
        return web.page(desk, "Money in", what_waits(desk), "/money-in")

    @app.get("/money-in/{row}", response_class=HTMLResponse)
    def one(row: int, desk=web.reader()):
        found = desk.tool.money_in.one(row)
        if not found or not may_see(desk):
            raise NotFound(desk)
        desk.about = found["account"]
        return web.page(desk, f"Money in: {pounds(found['pounds'])}", body(desk, found), "/money-in")

    @app.post("/money-in/{row}/use")
    def use(row: int, desk=web.reader()):
        return step(desk, lambda money_in: money_in.use(row, desk.name, desk.job), desk.job in DECIDES and desk.tool.money_in.one(row), f"/money-in/{row}")

    @app.post("/money-in/{row}/send-back")
    def send_back(row: int, desk=web.reader()):
        return step(desk, lambda money_in: money_in.send_back(row, desk.name, desk.job), desk.job in DECIDES and desk.tool.money_in.one(row), f"/money-in/{row}")

    @app.post("/money-in/{row}/was-sent-back")
    def was_sent_back(row: int, desk=web.reader()):
        return step(desk, lambda money_in: money_in.was_sent_back(row, desk.name, desk.job), desk.job == PAYMENTS_MANAGER and desk.tool.money_in.one(row), "/money-in")

    @app.post("/accounts/{number}/option")
    def option(number: str, option: str = Form(""), desk=web.reader()):
        return step(desk, lambda money_in: money_in.choose_option(number, option, desk.name), desk.handles and desk.tool.book.account(number), f"/accounts/{number}")


def _client(tool, row):
    return escape(tool.crm.client(tool.book.account(row["account"])["client_id"])["client_name"])


def body(desk, row):
    html = f'<p class="stage">{escape(row["state"])}</p>\n' + facts([
        ("Account", f'{_client(desk.tool, row)}, <a href="/accounts/{row["account"]}">{row["account"]}</a>'), ("Arrived on", day(row["arrived"])), ("From", escape(row["sender"])),
        ("Kind", "Monthly payment" if row["monthly"] else "Single payment")]
        + ([("Tax relief expected", f'{pounds(row["relief_expected"])} from HMRC. {text("relief_not_in_value", desk.today)}')] if row["relief_expected"] else [])
        + ([("Put into the account on", day(row["booked_on"]))] if row["booked_on"] else []) + ([("Decided by", escape(row["decided_by"]))] if row["decided_by"] else []))
    if row["why"]:
        html += f"<h2>Why a person looks at it</h2>\n<p>{escape(row['why'])}</p>\n"
    if row["state"] == WAITS:
        html += f"<p>{text('money_not_in_account', desk.today)}</p>\n"
        if desk.job in DECIDES:
            missing, only_back = desk.tool.money_in.missing_for(row), desk.tool.money_in.only_back(row)
            html += f"<p>{text('wait_for_the_limit' if missing else 'isa_only_back' if only_back else 'call_before_deciding', desk.today)}</p>\n"
            html += ('<div class="side">' + ("" if missing or only_back else f'<form method="post" action="/money-in/{row["row"]}/use"><button>Put it into the account</button></form>')
                     + f'<form method="post" action="/money-in/{row["row"]}/send-back"><button class="quiet">{"The client asks for it back" if missing else "Send it back"}</button></form></div>\n'
                     '<p class="note">If you think of money laundering, press nothing here. <a href="/worried">What to do instead</a></p>\n')
    return html


def what_waits(desk):
    """The page "Money in": what waits for a decision, with the reason, and what goes back or went back."""
    tool, payments = desk.tool, desk.job == PAYMENTS_MANAGER
    waits, back, gone = (tool.money_in.all(state=state) for state in (WAITS, SENT_BACK, WAS_SENT_BACK))
    html = f"<p>{text('money_outside_book', desk.today)}</p>\n<h2>Waiting for a decision: {len(waits)}</h2>\n" + (_list(tool, waits, "Why", lambda row: escape(row["why"])) if waits else "<p>Nothing at the moment.</p>\n")
    if back:
        html += "<h2>To send back</h2>\n" + f"<p>{text('send_back_to_sender' if payments else 'payments_sends_back', desk.today)}</p>\n"
        html += _list(tool, back, "", lambda row: f'<form method="post" action="/money-in/{row["row"]}/was-sent-back"><button>I sent it back</button></form>' if payments else "")
    if gone:
        html += "<h2>Sent back</h2>\n" + _list(tool, gone, "Decided by", lambda row: escape(row["decided_by"]))
    return html


def _list(tool, rows, last, words):
    return table(["Arrived", "From", "For", "Amount (pounds)", last], [[_link(row), escape(row["sender"]), _for(tool, row), money(row["pounds"]), words(row)] for row in rows], last or "Money in", numbers={3})


def _link(row):
    return f'<a class="nowrap" href="/money-in/{row["row"]}">{day(row["arrived"])}</a>'


def _for(tool, row):
    return f'{_client(tool, row)}, <span class="nowrap">{row["account"]}</span>'


def payments_part(desk):
    """On the page of the Payments Manager: the form, and what was entered so far."""
    tool, today = desk.tool, f"{desk.today}"
    rows = tool.money_in.all()
    html = "<h2>Money that came in</h2>\n" + ("" if tool.payments_joined else f"""<details class="why"><summary>Enter money that arrived</summary><form method="post" action="/money-in" class="small">
<p><label>Account number, such as AC1001-1<input name="account" required></label></p>
<p><label>Arrived on<input name="day" type="date" value="{today}" max="{today}" required></label></p>
<p><label>Amount in pounds<input name="amount" inputmode="decimal" required></label></p>
<p><label>From whom, as the bank shows it<input name="sender" required></label></p>
<p><label class="tick"><input type="radio" name="kind" value="single" checked> A single payment</label></p>
<p><label class="tick"><input type="radio" name="kind" value="monthly"> A monthly payment</label></p>
<p><label class="tick"><input type="checkbox" name="again" value="yes"> The same amount came a second time</label></p>
<button>Enter this money</button></form></details>
""")
    return html + (_list(tool, rows[::-1], "State", lambda row: escape(row["state"])) if rows else "")


def option_part(desk, account):
    """The client has not chosen an option, so the money stays as cash."""
    if account["option"] or account["status"] in CLOSED:
        return ""
    html = f"<p>{text('stays_cash', desk.today)}</p>\n"
    if desk.handles:
        choices = "".join(f"<option>{one}</option>" for one in OPTIONS)
        html += f'<form method="post" action="/accounts/{account["number"]}/option" class="bar"><label>The client chose<select name="option" required><option value="">Choose</option>{choices}</select></label><button>Save the option</button></form>\n'
    return html


def needs(desk):
    """For "Needs you": what waits for the team leader, and cash without an option for Customer Services."""
    tool, found = desk.tool, []
    if desk.job in DECIDES:
        found += [(False, 0, f"{pounds(row['pounds'])} for {tool.crm.client(tool.book.account(row['account'])['client_id'])['client_name']} came in. A person must look at it first.", f"/money-in/{row['row']}")
                  for row in tool.money_in.all(state=WAITS)]
    if desk.handles:
        found += [(False, 0, f"{tool.crm.client(account['client_id'])['client_name']} has {pounds(account['cash'])} of cash. Ask the client which investment option to use.", f"/accounts/{account['number']}")
                  for account in tool.money_in.without_option()]
    if desk.job == PAYMENTS_MANAGER:
        back = len(tool.money_in.all(state=SENT_BACK))
        found += [(False, 0, f"{back} payment{'' if back == 1 else 's'} in to send back.", "/money-in")] if back else []
    return found
