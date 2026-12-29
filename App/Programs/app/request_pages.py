"""The list of requests, the short form, and the page of one request: the client's words on the left, the figures and the 10 checks on the right."""
from html import escape

from fastapi import Form
from fastapi.responses import HTMLResponse, RedirectResponse

from app import explain_pages, message_pages, model, reading_pages, ten_checks
from app.access import PAYMENTS_MANAGER
from app.bank import CALL_BACK
from app.database import NotPossible
from app.approvals import APPROVED
from app.approval_pages import approvals_given, approve_part, payments_part
from app.figures import AFTER_TAX
from app.pages import day, facts, late_words, message, panel, pounds, steps, table, why
from app.requests import ENDED, HOW, HOW_WORDS, PAID, read_amount
from app.stand_in import NoAnswer
from app.rules import rule, text
from app.sums import in_words, money
from app.web import NotFound, Refused

AS_IT_IS = "as it is"
ENDS = ("Client changed their mind", "Not possible", "Refused")


NOT_KNOWN = "Not known yet"


def add(app, web):
    web.tabs.append(("/requests", "Requests", lambda desk: "D" in desk.may.groups and not desk.may.one_at_a_time))

    def handler(desk):
        if not desk.handles:
            raise NotFound(desk)
        return desk

    def request_of(desk, number):
        request = desk.tool.requests.one(number)
        if not request:
            raise NotFound(desk)
        return request

    def step(desk, number, work):
        """One step of Customer Services on a request, and back to its page."""
        handler(desk)
        request = request_of(desk, number)
        try:
            work(desk.tool.requests, request)
        except NotPossible as problem:
            raise Refused(desk, str(problem), f"/requests/{number}") from None
        return RedirectResponse(f"/requests/{number}", status_code=303)

    @app.get("/requests", response_class=HTMLResponse)
    def requests(desk=web.reader()):
        if desk.may.one_at_a_time:
            raise NotFound(desk)
        tool = desk.tool
        rows = []
        for request in tool.requests.all():
            stage, missing = tool.requests.stage(request), tool.requests.due_is_not_known(request)
            due = None if missing else tool.requests.due(request)
            late = tool.requests.days_late(request, desk.today) if stage not in (ten_checks.HOLD, PAID, ENDED) else 0
            client = tool.crm.client(request["client_id"]) if request["client_id"] else None
            rows.append((stage in (PAID, ENDED), -late, [
                f'<a href="/requests/{request["number"]}">{request["number"]}</a>', escape(client["client_name"] if client else request["client_words"] or "Not read yet"),
                "Everything" if request["everything"] else money(request["amount"]) if request["amount"] is not None else "Not known yet",
                f'<span class="nowrap">{day(request["at"])}</span>', escape(stage), (in_words(due.result) if due else escape(missing or "") if request["account"] else "") + (f"<br><strong>{late_words(late)}</strong>" if late else "")]))
        rows.sort(key=lambda row: row[:2])
        html = '<p><a class="button" href="/requests/new">New request</a></p>\n' if desk.handles else ""
        return web.page(desk, "Requests", html + table(["Request", "Client", "Amount (pounds)", "Asked on", "Stage", "Due"], [row[2] for row in rows], "Requests", numbers={2}), "/requests")

    @app.get("/worried", response_class=HTMLResponse)
    def worried(desk=web.reader()):
        return web.page(desk, "I am worried about this request", f"<p><strong>{text('suspicion', desk.today)}</strong></p>\n<p>The company's policy on this is library document 16. This page saves nothing.</p>\n", "/requests")

    @app.get("/requests/new", response_class=HTMLResponse)
    def new_form(client: str = "", desk=web.reader()):
        handler(desk)
        fits = desk.tool.requests.clients_that_fit(client) if client.strip() else []
        return web.page(desk, "New request", short_form(desk.tool, fits[0]) if len(fits) == 1 else ("" if client.strip() else reading_pages.paste_form(desk)) + choose_client(client, fits), "/requests")

    @app.post("/requests/new")
    def new(client: str = Form(""), client_words: str = Form(""), asker: str = Form(""), other_asker: str = Form(""), how: str = Form(""), sender: str = Form(""),
            words: str = Form(""), amount: str = Form(""), everything: str = Form(""), same_day: str = Form(""), bank: str = Form("held"), bank_name: str = Form(""),
            sort_code: str = Form(""), bank_number: str = Form(""), identity: str = Form(""), wise: str = Form(""), tax_told: str = Form(""), other_pension: str = Form(""),
            differs: str = Form(""), warning: str = Form(""), desk=web.reader()):
        handler(desk)
        tool, sender = desk.tool, sender.strip()
        found = tool.crm.client(client) if client else None
        if how == "email" and sender and found and sender.casefold() != (found["email"] or "").casefold():
            differs = f"{differs.strip()} {text('address_differs', desk.today, address=sender)}".strip()
        new_account = None if bank != "new" else (bank_name, sort_code, bank_number) if any((bank_name.strip(), sort_code.strip(), bank_number.strip())) else ()
        try:
            number = tool.requests.enter(
                desk.name, client_id=found and found["client_id"], client_words=client_words, asker=(other_asker or asker).strip(), how=how, sender=sender or None, words=words.strip(),
                amount=None if everything else read_amount(amount, desk.today), everything=bool(everything), same_day=bool(same_day), new_bank_account=new_account, identity_passed=bool(identity),
                wise=bool(wise), tax_told=bool(tax_told), other_pension=other_pension if other_pension in ("Yes", "No") else None, differs=differs.strip() or None, warning=warning.strip() or None)
        except NotPossible as problem:
            raise Refused(desk, str(problem), f"/requests/new?client={client}") from None
        return RedirectResponse(f"/requests/{number}", status_code=303)

    @app.get("/requests/{number}", response_class=HTMLResponse)
    def request_page(number: str, desk=web.reader()):
        request = request_of(desk, number)
        try:
            return web.page(desk, f"Request {number}", '<p><a href="/requests">All requests</a></p>\n' + body(desk, request, "h1"), "/requests", heading="none")
        except NoAnswer as problem:
            # Without this line, somebody could think that a new request is lost, and type it again
            saved = f"<p>{text('request_is_saved', desk.today, number=number)}</p>\n"
            return HTMLResponse(web.page(desk, f"Request {number}", message(str(problem)) + saved, "/requests"), status_code=503)

    @app.post("/requests/{number}/client")
    def client(number: str, client: str = Form(""), desk=web.reader()):
        return step(desk, number, lambda requests, _: requests.choose_client(number, desk.name, client.strip().upper()))

    @app.post("/requests/{number}/identity")
    def identity(number: str, desk=web.reader()):
        return step(desk, number, lambda requests, _: requests.confirm_identity(number, desk.name))

    @app.post("/requests/{number}/agree")
    def agree(number: str, person: str = Form(""), desk=web.reader()):
        return step(desk, number, lambda requests, _: requests.agree(number, desk.name, person))

    @app.post("/requests/{number}/amount")
    def amount(number: str, amount: str = Form(""), everything: str = Form(""), desk=web.reader()):
        def work(requests, _):
            typed = read_amount(amount, desk.today)
            if typed is None and not everything:
                raise NotPossible(text("amount_or_everything", desk.today))
            requests.set_amount(number, desk.name, typed, bool(everything))
        return step(desk, number, work)

    @app.post("/requests/{number}/bank-account")
    def bank_account(number: str, bank: str = Form(""), bank_name: str = Form(""), sort_code: str = Form(""), bank_number: str = Form(""), desk=web.reader()):
        return step(desk, number, lambda requests, _: requests.use_held_bank_account(number, desk.name) if bank == "held"
                    else requests.set_new_bank_account(number, desk.name, bank_name, sort_code, bank_number))

    @app.post("/requests/{number}/again")
    def again(number: str, desk=web.reader()):
        return step(desk, number, lambda requests, _: requests.ask_again(number, desk.name))

    @app.post("/requests/{number}/call-back")
    def call_back(number: str, called: str = Form(""), last_4: str = Form(""), whose: str = Form(""), desk=web.reader()):
        def work(requests, _):
            if not called:
                raise NotPossible(text("call_first", desk.today))
            if whose == "other":
                requests.not_the_clients_name(number, desk.name)
            else:
                requests.call_back(number, desk.name, last_4, desk.leads, full_name_fits=whose == "own")
        return step(desk, number, work)

    @app.post("/requests/{number}/pension")
    def pension(number: str, wise: str = Form(""), tax_told: str = Form(""), other_pension: str = Form(""), desk=web.reader()):
        def work(requests, request):
            values = {"wise_by": desk.name, "wise_on": f"{desk.today}"} if wise else {}
            values |= {"tax_told_by": desk.name} if tax_told else {}
            values |= {"other_pension": other_pension} if other_pension in ("Yes", "No") else {}
            requests.change(number, desk.name, "Pension details", ", ".join(values), **values)
        return step(desk, number, work)

    @app.post("/requests/{number}/settled")
    def settled(number: str, desk=web.reader()):
        return step(desk, number, lambda requests, _: requests.change(number, desk.name, "Difference settled", differs_by=desk.name))

    @app.post("/requests/{number}/second")
    def second(number: str, desk=web.reader()):
        return step(desk, number, lambda requests, _: requests.change(number, desk.name, "This is a second one", second_one_by=desk.name))

    @app.post("/requests/{number}/normal")
    def normal(number: str, desk=web.reader()):
        return step(desk, number, lambda requests, _: requests.change(number, desk.name, "The client agreed to a normal payment", same_day=0))

    @app.post("/requests/{number}/today")
    def today(number: str, answer: str = Form(""), desk=web.reader()):
        return step(desk, number, lambda requests, _: requests.answer_today(number, desk.name, answer == "yes"))

    @app.post("/requests/{number}/warning")
    def warning(number: str, desk=web.reader()):
        if not desk.leads:
            raise NotFound(desk)
        return step(desk, number, lambda requests, _: requests.change(number, desk.name, "Warning sign decided: go on", warning_by=desk.name))

    @app.post("/requests/{number}/end")
    def end(number: str, reason: str = Form(""), desk=web.reader()):
        def work(requests, _):
            if reason not in ENDS:
                raise NotPossible(text("choose_why_it_ends", desk.today))
            requests.end(number, desk.name, reason)
        return step(desk, number, work)


def choose_client(words, fits, address="/requests/new"):
    """address is the page that shows the short form: for a new request, or for one that is there already."""
    html = f"""<form method="get" action="{address}" class="bar"><label>Which client?<input name="client" size="40" value="{escape(words)}" required></label><button>Go on</button></form>
<p class="note">Type a name or a client number.</p>
"""
    if len(fits) > 1:
        html += "<p>More than one client fits. Choose one:</p>\n<ul>" + "".join(
            f'<li><a href="{address}?client={row["client_id"]}">{row["client_id"]}, {escape(row["client_name"])}</a>, {escape(row["product"])}</li>' for row in fits) + "</ul>\n"
    if words.strip() and address == "/requests/new":
        html += f"""<details class="why"><summary>I don't know which client it is</summary>
<form method="post" action="/requests/new" class="small"><input type="hidden" name="client_words" value="{escape(words)}">
{_how_it_came()}<p><label>Who asks?<input name="asker" required></label></p>
{_words_field()}{_amount_fields()}<button>Save the request</button></form></details>
"""
    return html


# No choice is made beforehand, because only a phone note can confirm a client
HOW_FIELD = '<select name="how" required><option value="">Choose</option>' + "".join(f'<option value="{how}">{words}</option>' for how, words in HOW.items()) + "</select>"


def _how_it_came():
    return f"""<p><label>How did it come?{HOW_FIELD}</label></p>
<p><label>Email address it came from, if it was an email<input name="sender" type="email"></label></p>
"""


def _words_field():
    return """<p><label>The client's own words, or your note<textarea name="words" rows="4" required></textarea></label></p>
"""


def _amount_fields(amount=None, everything=False):
    return f"""<p><label>Amount in pounds<input name="amount" inputmode="decimal" value="{money(amount) if amount is not None else ""}"></label></p>
{_tick("everything", everything, "Everything that is in the account")}"""


def _tick(name, on, words):
    return f"""<p><label class="tick"><input type="checkbox" name="{name}" value="yes"{" checked" if on else ""}> {words}</label></p>
"""


def _askers(people, asker):
    """The linked people to choose from, and a box for somebody else."""
    names = [person["full_name"] for person in people]
    options = "".join(f'<option value="{escape(person["full_name"])}"{" selected" if person["full_name"] == asker else ""}>{escape(person["full_name"])} ({escape(person["role"])})</option>' for person in people)
    return f"""<p><label>Who asks?<select name="asker">{options}</select></label></p>
<p><label>Or somebody else, with a permission to speak for the client<input name="other_asker" value="{escape(asker) if asker and asker not in names else ""}"></label></p>
"""


def _pension_fields(now):
    chosen = "".join(f"<option{' selected' if now.get('other_pension') == one else ''}>{one}</option>" for one in ("No", "Yes"))
    return f"""<fieldset><legend>Pension</legend>
{_tick("wise", now.get("wise_by"), "I told the client about Pension Wise and offered to book it")}{_tick("tax_told", now.get("tax_told_by"), "I told the client about the tax")}
<p><label>Did the client take tax-free money from another pension?<select name="other_pension"><option value="">Not asked yet</option>{chosen}</select></label></p>
</fieldset>
"""


def short_form(tool, client, request=None, correcting=False):
    """For a new request, for one that came in as a text (request), and with the values in it that the AI read (correcting)."""
    client_id, today, now = client["client_id"], tool.now().date(), request if correcting else {}
    account, held = next(iter(tool.book.accounts(client_id=client_id)), None), tool.bank.held(client_id, today)
    address = f"/requests/{request['number']}/short-form" if request else "/requests/new"
    worth = f", {account['product']}, worth {pounds(tool.value(account['number'], today).result)} today" if account else ". This client has no account"
    other = f'<a href="{address}?client=%20">Another client</a>' if request else '<a href="/requests/new">Another client</a>'
    html = f"""<p><strong>{escape(client["client_name"])}, {client_id}</strong>{escape(worth)}. {other}</p>
<form method="post" action="{address}" class="small"><input type="hidden" name="client" value="{client_id}">
"""
    html += ("" if request else _how_it_came()) + _askers(tool.crm.people(client_id), now.get("asker")) + ("" if request else _words_field())
    html += _amount_fields(now.get("amount"), now.get("everything")) + _tick("same_day", now.get("same_day"), f"Same-day payment. The client pays {rule('same_day_charge', today)} pounds for it")
    as_it_is = f"""<p><label class="tick"><input type="radio" name="bank" value="{AS_IT_IS}" checked> As it is now</label></p>
""" if correcting else ""
    html += f"""<fieldset><legend>Bank account</legend>
{as_it_is}<p><label class="tick"><input type="radio" name="bank" value="held"{"" if correcting else " checked"}> The one that we hold{f", ends in {held['last_4']}" if held else ""}</label></p>
<p><label class="tick"><input type="radio" name="bank" value="new"> A new one:</label></p>
{_bank_fields()}</fieldset>
"""
    if not request or request["how"] == "phone" and (not correcting or model.phone_notes_confirm()):
        html += f"""<fieldset><legend>Who the client is</legend>
{_tick("identity", now.get("identity_by"), "On the phone: the client gave the full name, the date of birth and two right security answers")}</fieldset>
"""
    html += _pension_fields(now) if account and account["product"] == "Personal Pension" else ""
    return html + f"""<p><label>Something that differs from our record, such as a new address<input name="differs" value="{escape(now.get("differs") or "")}"></label></p>
<p><label>{"Another" if now.get("warning") else "A"} warning sign, such as somebody who tells the client what to say<input name="warning"></label></p>
<button>{"Save the correction" if correcting else "Check the request"}</button></form>
<p><a href="/worried">I am worried about this request</a></p>
"""


def _bank_fields(needed=""):
    return f"""<p><label>Name on the account<input name="bank_name" {needed}></label></p>
<p><label>Sort code, such as ZZ-00-01<input name="sort_code" {needed}></label></p>
<p><label>Account number, 8 digits<input name="bank_number" inputmode="numeric" {needed}></label></p>
"""


def _button(address, words, name="", value="", quiet=False):
    hidden = f'<input type="hidden" name="{name}" value="{escape(value)}">' if name else ""
    return f'<form method="post" action="{address}">{hidden}<button{" class=quiet" if quiet else ""}>{escape(words)}</button></form>\n'


def way(desk, request, stage):
    """The steps of a request, for everybody the same words as its stage. A stop has no look of its own."""
    tool = desk.tool
    live, valid = tool.payments.live(request["number"]), {row["row"] for row in tool.approvals.valid(request)}
    given = [row for row in tool.approvals.decisions(request["number"]) if row["row"] in valid or live and row["decision"] == APPROVED and row["payment"] == live["number"]]
    done = [f"Asked for on {day(request['asked_on'])}"] + [f"Approved by the {escape(row['job'])}, {day(row['at'])}" for row in given]
    if stage == ENDED:
        return steps(done, ENDED, [])
    bank = tool.requests.bank_of(request) if "Q" in desk.may.groups else None
    paid = f"Paid to the account ending {bank['last_4']}" if bank else "Paid to the client"
    if stage == PAID:
        return steps([*done, paid], "", [])
    return steps(done, escape(stage), ([] if given else ["Approved"]) + [paid])


def the_main_thing(desk, request, stage, client, late, tag):
    """The green panel of a request: who, how much, where it stands and when it is due."""
    tool = desk.tool
    name = escape(client["client_name"] if client else request["client_words"] or "client not known yet")
    amount = "Everything in the account" if request["everything"] else pounds(request["amount"]) if request["amount"] is not None else "Amount not known yet"
    lines = f"<p><strong>{escape(stage)}.</strong>{f' {late_words(late)}' if late else ''}</p>\n"
    due = None if stage in (ten_checks.HOLD, PAID, ENDED) or tool.requests.due_is_not_known(request) else tool.requests.due(request)
    lines += f"<p>Due on {in_words(due.result)}.</p>\n" if due else ""
    return panel(f"Request {request['number']}, {name}", amount, lines, tag=tag)


def body(desk, request, tag="h2"):
    """tag is h1 on the request's own page, where the green panel has the heading."""
    tool, number = desk.tool, request["number"]
    stage, checks = tool.requests.stage(request), tool.requests.checks(request)
    client = tool.crm.client(request["client_id"]) if request["client_id"] else None
    on_hold = stage == ten_checks.HOLD
    late = 0 if on_hold or stage in (PAID, ENDED) else tool.requests.days_late(request, desk.today)
    html = f'<div class="pair">{the_main_thing(desk, request, stage, client, late, tag)}{way(desk, request, stage)}</div>\n'
    if on_hold:
        html += f"<p><strong>{text('on_hold', desk.today)}</strong> {text('on_hold_answer', desk.today)}</p>\n"
    if request["missing_part"]:
        html += f"<p>Asked for on {day(request['asked_on'])}.</p>\n"
    left = f"<h2>{'Where it comes from' if request['missing_part'] else 'What the client said'}</h2>\n<blockquote>{escape(request['words'])}</blockquote>\n"
    left += reading_pages.scan_links(desk, number)
    account = f'<a href="/accounts/{request["account"]}">{request["account"]}</a>' if request["account"] else "None"
    details = [("Client", f'{escape(client["client_name"])}, {client["client_id"]}' if client else f'Not known yet: "{escape(request["client_words"])}"' if request["client_words"] else "Not known yet"), ("Account", account),
               ("Who asks", escape(request["asker"] or "Not known")), ("How it came", f'{HOW_WORDS[request["how"]]}, {day(request["at"])}, {request["at"][11:]}')]
    details += [("Came from", escape(request["sender"]))] if request["sender"] else []
    details += [("Also agreed", ", ".join(escape(row["person"]) for row in tool.requests.agreements(request)))] if tool.requests.agreements(request) else []
    if "Q" in desk.may.groups:
        bank = tool.requests.bank_of(request)
        details.append(("Bank account", f'{escape(bank["name"])}, ends in {bank["last_4"]}, {escape(bank["state"].lower())}' if bank else "Not known yet"))
    given = approvals_given(desk, number)
    left += facts(details + ([("Approvals", given)] if given else []))
    left += reading_pages.what_was_read(desk, request) + message_pages.of_request(desk, request)
    approval = approve_part(desk, request, stage)
    right, live = (explain_pages.settled_part(desk, request) if approval else "") + approval, tool.payments.live(number)
    if desk.handles and not live and not request["ended"]:
        unfilled = reading_pages.next_step(desk, request)
        right += "<h2>What to do next</h2>\n" + (unfilled or next_steps(desk, request, client, checks) if not on_hold else f"<p>{text('mlro_decides', desk.today)}</p>\n")
        right += "" if unfilled else change_form(number, request, any(check.no == 5 and check.state != ten_checks.PASSED for check in checks), desk.today)
        right += end_form(number, request)
    right += payments_part(desk, request) + "<h2>The figures</h2>\n" + (f"<p>{text('figures_later', tool.now())}</p>\n" if on_hold else figures_part(desk, request))
    right += "<h2>The 10 checks</h2>\n" + checks_part(desk, request, checks, on_hold)
    return html + f'<div class="two"><section>{left}</section><section>{right}</section></div>\n'


def figures_part(desk, request):
    tool, client_id, answer = desk.tool, request["client_id"], desk.handles
    missing = tool.requests.due_is_not_known(request)
    due = None if missing else tool.requests.due(request)
    when = [("Due", f"{in_words(due.result)} {why(due, "The day on which the payment is due", desk.today, client_id, answer)}" if due else escape(missing if missing.startswith(NOT_KNOWN) else f"{NOT_KNOWN}. {missing}"))] if due or missing else []
    if not request["account"] or (request["amount"] is None and not request["everything"]):
        return "<p>The amount is not known yet.</p>\n" + facts(when)
    try:
        found = tool.requests.figures(request)
    except (ten_checks.DoesNotFit, ten_checks.RulesMissing) as problem:
        return facts([("Amount", pounds(request["amount"]))] + when) + f"<p>{escape(str(problem))}</p>\n"
    reasons = dict(found.sums)
    rows = [("Amount before tax", pounds(found.before_tax) + (" " + why(reasons["Everything in the account"], "Everything in the account", desk.today, client_id, answer) if "Everything in the account" in reasons else ""))]
    if "Tax" in reasons:
        rows.append(("Tax", f"{pounds(found.tax)} {why(reasons['Tax'], AFTER_TAX, desk.today, client_id, answer, found.tax)}"))
    rows.append(("For the client", f"<strong>{pounds(found.for_client)}</strong>"))
    if request["same_day"] and not request["everything"]:
        rows.append(("Same-day payment", f"{pounds(rule('same_day_charge', tool.now()))} more. {text('same_day_only_when_sent', tool.now())}"))
    product = tool.book.account(request["account"])["product"]
    note = (f'<p class="note">{text("isa_not_flexible", tool.now())}</p>\n' if "ISA" in product else "")
    return facts(rows + when) + note


def checks_part(desk, request, checks, on_hold):
    rows = []
    for check in checks:
        hidden = (check.no == 9 and "R" not in desk.may.groups) or (check.no == 5 and "Q" not in desk.may.groups)
        reason = text("service_sees_why", desk.today) if hidden and check.reason else check.reason
        if on_hold and check.no == 4 and reason:
            reason = text("figures_later", desk.today)
        if check.no == 2 and request["identity_words"]:
            reason += " " + text("note_typed_by", desk.today, person=desk.person(request["identity_by"]), day=day(request["identity_at"]))
        mark = {ten_checks.PASSED: "yes", ten_checks.FAILED: "no"}.get(check.state, "wait")
        rows.append([str(check.no), escape(check.name), f'<span class="mark {mark}">{escape(check.state)}</span>', escape(reason)])
    return table(["No.", "Check", "Result", "Why"], rows, "The 10 checks")


def next_steps(desk, request, client, checks):
    """A button or a small form for each thing that a person has to do."""
    tool, address = desk.tool, f"/requests/{request['number']}"
    failed = {check.no for check in checks if check.state in (ten_checks.FAILED, ten_checks.MISSING)}
    if not client:
        fits = tool.requests.clients_that_fit(request["client_words"])
        return "".join(_button(f"{address}/client", f"It is {row['client_id']}, {row['client_name']}", "client", row["client_id"]) for row in fits) + f"""<form method="post" action="{address}/client" class="bar">
<label>Client number<input name="client" required></label><button>This is the client</button></form>
"""
    html = ""
    if request["sent_back"]:
        html += (f"<h3>Sent back by {escape(request['sent_back_by'])}</h3>\n<blockquote>{escape(request['sent_back'])}</blockquote>\n"
                 + _button(f"{address}/again", "This is settled. Ask for the approval again"))
    came_back = tool.payments.of_request(request["number"])[-1:]
    if came_back and tool.payments.waits_for_the_reason(came_back[0]):
        return html + f"<p>{text('look_after_the_return', desk.today)}</p>\n"
    if came_back and came_back[0]["state"] == "Refused by the bank" and 5 in failed:
        html += f"<h3>The bank refused payment {came_back[0]['number']}</h3>\n<p>The money waits with us. Ask the client for another bank account.</p>\n"
    if came_back and came_back[0]["state"] == "Came back" and 5 in failed:
        html += f"<h3>Payment {came_back[0]['number']} came back</h3>\n<p>The money waits with us. Ask the client for another bank account.</p>\n"
    if 1 in failed and request["differs"] and not request["differs_by"]:
        html += f"<h3>Our record and the request differ</h3>\n<p>{text('settle_first', desk.today)}</p>\n" + _button(f"{address}/settled", "This is settled")
    if 2 in failed:
        html += "<h3>Confirm who the client is</h3>\n"
        if request["how"] == "phone":
            html += f"<p>{text('security_questions', desk.today)}</p>\n" + _button(f"{address}/identity", "The client passed the questions")
        else:
            html += f'<p>{text("call_client", desk.today, name=escape(client["main_contact"]), phone=f"<strong>{escape(client['phone'])}</strong>")}</p>\n' + _button(f"{address}/identity", "I called, and the client confirmed it")
    if 3 in failed:
        others = tool.requests.still_to_agree(request, client, tool.crm.people(client["client_id"]))
        if others and not tool.requests.can_be_agreed(request):
            html += f"<h3>Others must agree</h3>\n<p>{text('agree_later', desk.today)}</p>\n"
        elif others:
            html += f"<h3>Others must agree</h3>\n<p>{text('call_others', desk.today, phone=escape(client['phone']))}</p>\n" + "".join(
                _button(f"{address}/agree", f"{person} agreed", "person", person) for person in others)
    if 4 in failed:
        html += f"""<h3>The amount</h3>
<form method="post" action="{address}/amount" class="bar"><label>Amount in pounds<input name="amount" inputmode="decimal"></label>
<label class="tick"><input type="checkbox" name="everything" value="yes"> Everything</label><button>Set the amount</button></form>
"""
    if 5 in failed:
        html += bank_step(tool, request, client, address)
    if 6 in failed:
        html += f"""<h3>Pension</h3>
<form method="post" action="{address}/pension" class="small">
<p><label class="tick"><input type="checkbox" name="wise" value="yes"{" checked" if request["wise_by"] else ""}> I told the client about Pension Wise and offered to book it</label></p>
<p><label class="tick"><input type="checkbox" name="tax_told" value="yes"{" checked" if request["tax_told_by"] else ""}> I told the client about the tax</label></p>
<p><label>Did the client take tax-free money from another pension?<select name="other_pension"><option value="">No change</option><option>No</option><option>Yes</option></select></label></p>
<button>Save</button></form>
"""
    if 9 in failed and (request["warning"] or request["order_to_ai"]) and not request["warning_by"]:
        html += "<h3>Warning sign</h3>\n" + (_button(f"{address}/warning", "I spoke to the client, and we can go on") if desk.leads else f"<p>{text('leader_decides', desk.today)}</p>\n")
    if 10 in failed:
        html += "<h3>The same amount twice</h3>\n" + _button(f"{address}/second", "The client wants a second payment")
    if "Same-day" in failed and request["wants_today"]:
        html += (f"<h3>Same-day payment</h3>\n<p>{text('wants_it_today', desk.today)}</p>\n" + _button(f"{address}/today", "The client wants the same-day payment", "answer", "yes")
                 + _button(f"{address}/today", "A normal payment is fine", "answer", "no", quiet=True))
    elif "Same-day" in failed:
        html += "<h3>Same-day payment</h3>\n" + _button(f"{address}/normal", "The client agreed to a normal payment")
    return html or f"<p>Nothing. {text('gives_second_approval', desk.today, job=PAYMENTS_MANAGER) if tool.approvals.valid(request) else 'It waits for the approval of the team leader.'}</p>\n"


def bank_step(tool, request, client, address):
    bank = tool.requests.bank_of(request)
    html = "<h3>The bank account</h3>\n"
    if bank and bank["state"] == CALL_BACK:
        lately = tool.crm.changed_lately(client["phone_changed_on"], tool.now().date())
        whose = f"""<fieldset><legend>The name on the account is {escape(bank["name"])}. Ask for the full name</legend>
<p><label class="tick"><input type="radio" name="whose" value="own" required> It is the client's own account</label></p>
<p><label class="tick"><input type="radio" name="whose" value="other"> It belongs to somebody else</label></p></fieldset>
""" if tool.requests.name_is_not_complete(request) else ""
        html += f"""<form method="post" action="{address}/call-back" class="small" id="call-back">
<p>{escape(text("call_only_our_number", tool.now(), name=client["main_contact"], phone=client["phone"]))}</p>
{f'<p><strong>{text("leader_calls", tool.now(), changed=day(client["phone_changed_on"]))}</strong></p>' if lately else ""}
<p><label class="tick"><input type="checkbox" name="called" value="yes" required> I called the client on this number</label></p>
<p><label>The last 4 digits of the new account, as the client says them<input name="last_4" inputmode="numeric" maxlength="4" required autocomplete="off"></label></p>
{whose}<button>Confirm the bank account</button></form>
"""
    if tool.bank.held(client["client_id"], tool.now().date()):
        html += _button(f"{address}/bank-account", "Use the account that we hold", "bank", "held", quiet=True)
    return html + f"""<details class="why"><summary>{"Another new account" if bank else "A new account"}</summary><form method="post" action="{address}/bank-account" class="small">
{_bank_fields("required")}<button>Save the bank account</button></form></details>
"""


def change_form(number, request, bank_is_asked, today):
    """The client can want something else until the last approval. An approval that was given falls away then."""
    amount = f"""<form method="post" action="/requests/{number}/amount" class="bar"><label>Amount in pounds<input name="amount" inputmode="decimal"></label>
<label class="tick"><input type="checkbox" name="everything" value="yes"> Everything</label><button class="quiet">Change the amount</button></form>
""" if not request["booked"] else ""
    bank = f"""<form method="post" action="/requests/{number}/bank-account" class="small">{_bank_fields("required")}<button class="quiet">Change the bank account</button></form>
""" if not bank_is_asked else ""
    if not amount and not bank:
        return ""
    return f"""<details class="why"><summary>The client wants something else</summary><p>{text('change_ends_approvals', today)}</p>
{amount}{bank}</details>
"""


def end_form(number, request):
    options = "".join(f"<option>{reason}</option>" for reason in ENDS)
    end = f"""<details class="why"><summary>End this request</summary><form method="post" action="/requests/{number}/end" class="bar">
<label>Why?<select name="reason">{options}</select></label><button class="quiet">End the request</button></form></details>
""" if not request["booked"] else ""  # money that was taken out has to arrive somewhere first
    return f"""{end}<p><a href="/worried">I am worried about this request</a></p>
"""
