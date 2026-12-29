"""Needs you: what each person should look at, late things first. Fixed rules make this list."""
from datetime import date, timedelta
from html import escape

from app import explain_pages, message_pages, mistake_pages, money_in_pages, task_pages, ten_checks
from app.access import HEAD_OF_COMPLIANCE, HEAD_OF_SERVICE, PAYMENTS_MANAGER
from app.approval_pages import waits_for
from app.charges import month_in_words
from app.dates import in_words
from app.mistakes import PREPARED, WAITS_SERVICE
from app.pages import day, late_words, panel, request_words
from app.payments import CAME_BACK, READY, REFUSED
from app.rules import ends, rule, text
from app.sums import money

TAX_NUMBERS = ("income_tax_for_one_month", "emergency_tax_code", "isa_year", "pension_year")


def of(desk):
    """(comes first, days late, words, link) for each thing."""
    return sorted(_customer_services(desk) + _approvals(desk) + _corrections(desk) + money_in_pages.needs(desk) + task_pages.needs(desk) + message_pages.needs(desk) + explain_pages.needs(desk) + _payments(desk) + _head_of_service(desk), key=lambda item: (not item[0], -item[1]))


def _customer_services(desk):
    tool, found = desk.tool, []
    if not desk.handles:
        return found
    for request in tool.requests.open():
        stage = tool.requests.stage(request)
        if stage not in (ten_checks.SERVICE, ten_checks.WAITING):
            continue
        if tool.reading.waits_for_the_form(request["number"]):
            found.append((False, 0, f"{request['number']}: please fill in the short form.", f"/requests/{request['number']}"))
            continue
        payments = tool.payments.of_request(request["number"])
        if payments and tool.payments.waits_for_the_reason(payments[-1]):
            continue
        last = payments[-1] if payments else {"state": None}
        warned = desk.leads and bool((request["warning"] or request["order_to_ai"]) and not request["warning_by"])
        why = ("a warning sign" if warned else f"{request['sent_back_by']} sent it back" if request["sent_back"] else f"payment {last['number']} came back" + _reason(last) if last["state"] == CAME_BACK
               else f"the bank refused payment {last['number']}" if last["state"] == REFUSED else "we do not know yet when it is due" if tool.requests.due_is_not_known(request) else "the client must tell us something" if stage == ten_checks.WAITING else "it cannot go on yet")
        found.append((warned, tool.requests.days_late(request, desk.today), f"{request_words(tool, request)}: {why}.", f"/requests/{request['number']}"))
    mistakes = len(tool.mistakes.all(state=WAITS_SERVICE))
    if mistakes:
        found.append((False, 0, f"{mistakes} possible mistake{'' if mistakes == 1 else 's'} of ours to look at.", "/mistakes"))
    for pension in tool.pensions.statements_to_send():
        client = tool.crm.client(tool.book.account(pension["account"])["client_id"])
        found.append((False, 0, f"{client['client_name']} took money out of the pension for the first time. Send the statement about the lower yearly allowance by {day(pension['statement_due'])}.",
                      f"/accounts/{pension['account']}"))
    return found


def _reason(payment):
    """Why it came back, when the payments tool said so. After Client Care has looked, nothing here names what the bank thought."""
    return f": {payment['return_kind'].lower()}" if payment["return_kind"] and not payment["passed_on_by"] else ""


def _approvals(desk):
    return [(False, desk.tool.requests.days_late(request, desk.today), f"{request_words(desk.tool, request)}: it waits for your approval.", f"/requests/{request['number']}") for request in waits_for(desk)]


def _corrections(desk):
    return [(False, 0, f"Correction {row['number']}, {money(row['pounds'])} pounds: it waits for your approval.", f"/mistakes/{row['number']}") for row in mistake_pages.waits_for(desk)] + [
        (False, 0, f"A correction of a line of the money book, {money(row['pounds'])} pounds: it waits for your approval.", "/mistakes") for row in desk.tool.mistakes.lines(state=PREPARED) if desk.job == HEAD_OF_COMPLIANCE]


def _payments(desk):
    tool, found = desk.tool, []
    if desk.job != PAYMENTS_MANAGER:
        return found
    for price in tool.prices.to_check(desk.today):
        found.append((True, 0, f"The price for {price['option']} is not right today. No money moves until you have checked it.", "/payments"))
    ready = [row for row in tool.payments.ready_for_payments() if row["state"] == READY]
    if ready and not tool.payments_joined:
        found.append((False, 0, f"{len(ready)} payment{'' if len(ready) == 1 else 's'} to send, together {money(sum(row['for_client'] for row in ready))} pounds.", "/payments"))
    for run in tool.runs.waiting():
        found.append((False, 0, f"The charges for {month_in_words(run['month'])} are ready to release: {len(tool.runs.lines(run))} accounts, {money(tool.runs.total(run))} pounds.", "/charges"))
    other = len(tool.other_charges.waiting())
    if other:
        found.append((False, 0, f"{other} one-off charge{'' if other == 1 else 's'} to look at.", "/charges"))
    return found + _numbers_that_end(desk.today) + _switch(desk)


def _numbers_that_end(today):
    """In good time before rules.json has no value for a day any more. The line stays until somebody has entered the next ones."""
    found = []
    for words, names, warn in (("holidays_end", ("bank_holidays_england",), "holidays_told_before"), ("tax_numbers_end", TAX_NUMBERS, "tax_year_told_before")):
        end = min(filter(None, (ends(name, today) for name in names)), default=None)
        if end and f"{today}" >= f"{_months_before(date.fromisoformat(end), rule(warn, today))}":
            found.append((f"{today}" >= end, 0, text(words, today, day=in_words(date.fromisoformat(end) - timedelta(days=1))), "/payments"))
    return found


def _months_before(end, months):
    """Every end here is one of the first days of a month."""
    count = end.year * 12 + end.month - 1 - months
    return end.replace(year=count // 12, month=count % 12 + 1)


def _head_of_service(desk):
    tool = desk.tool
    if desk.job != HEAD_OF_SERVICE:
        return []
    return [(True, tool.requests.days_late(request, desk.today), f"{request_words(tool, request)}. It has waited for the second approval since {day(tool.approvals.valid(request)[0]['at'])}.",
             f"/requests/{request['number']}") for request in tool.approvals.waiting_too_long()] + _switch(desk)


def _switch(desk):
    if not desk.tool.switches.money_is_stopped():
        return []
    first = desk.tool.switches.waits_for_second()
    more = f" {first['who']} agreed to start it again." if first else ""
    return [(True, 0, f"All money that leaves is stopped.{more}", "/done")]


OPEN = {"requests": "Open the request", "accounts": "Open the account", "messages": "Open the message", "answers": "Open the answer", "money-in": "Open the money in"}


def page_part(desk, book):
    """The first thing stands in the green panel, and the others are lines below it. book is the part about the accounts, beside the panel."""
    found = [(*_in_two(words), late, link) for _, late, words, link in of(desk)]
    if not found:
        return "<h2>Needs you</h2>\n<p>Nothing at the moment.</p>\n" + book
    (what, why, late, link), others = found[0], found[1:]
    words = " ".join(filter(None, (why, late_words(late))))
    first = panel("Needs you", escape(what if ". " in what else what.rstrip(".")), f"<p>{escape(words)}</p>\n" if words else "", f'<a class="button" href="{link}">{OPEN.get(link.split("/")[1], "Open")}</a>')
    rows = "".join(f"""<li><div><strong><a href="{link}">{escape(what)}</a></strong>{f' <span class="tag late">{late_words(late)}</span>' if late else ""}{f"<p>{escape(why)}</p>" if why else ""}</div>
<a class="button quiet" href="{link}" aria-label="Open: {escape(what)}">Open</a></li>
""" for what, why, late, link in others)
    return f'<div class="pair">{first}{book}</div>\n' + (f'<h2>Next</h2>\n<ul class="rows">{rows}</ul>\n' if rows else "")


def _in_two(words):
    """What it is, and why it needs somebody."""
    what, _, why = words.partition(": ")
    return what, why[:1].upper() + why[1:]
