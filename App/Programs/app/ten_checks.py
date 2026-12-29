"""The 10 checks of a request for money. Fixed rules, without the AI.

A check is Passed, Not passed, or Missing, when the client still has to tell us something. A check that cannot run yet is "Not yet".
"""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from app import model
from app.bank import WAITING as WAITING_TO_PAY
from app.dates import in_words, working_days_since
from app.names import is_own, may_be_own
from app.rules import RulesMissing, rule, text
from app.sums import DoesNotFit, money, tax_month

DUE = "Due date"  # the line below the 10 checks
PASSED, FAILED, MISSING, NOT_YET = "Passed", "Not passed", "Missing", "Not yet"
# How the client was confirmed: a short name, and its text in texts.json. The list can grow
CONFIRMED = {"questions": "confirmed_by_questions", "call back": "confirmed_by_call_back", "old record": "confirmed_in_old_record", "first part": "confirmed_for_first_part",
             "portal sign-in": "confirmed_by_portal"}
READY, WAITING, SERVICE, HOLD = "Ready to approve", "Waiting for the client", "Needs Customer Services", "On hold"


@dataclass(frozen=True)
class Check:
    no: int | str
    name: str
    state: str
    reason: str = ""


def result(checks):
    """One of the four results. A missing amount only waits for the client when nothing else is wrong."""
    failed = {check.no for check in checks if check.state == FAILED}
    if 8 in failed:
        return HOLD
    if failed:
        return SERVICE
    return WAITING if any(check.state == MISSING for check in checks) else READY


def run(tool, request, now, ready, ignore=None):
    """The 10 checks for one request, and one line more when a same-day payment is not possible, or when the due date is not known.

    After the last approval the money is no longer in the account, so checks 4 and 10 and the tax are not repeated. All others are: before
    the payment goes to the list, before it is sent, and when a payment came back. When check 8 does not count, nobody is asked about a stop."""
    client = tool.crm.client(request["client_id"]) if request["client_id"] else None
    if not client:
        return [Check(1, _name(1, request, now), FAILED, _which_client(tool, request))] + [Check(no, _name(no, request, now), NOT_YET, text("first_the_client", now)) for no in range(2, 11)]
    people, account = tool.crm.people(request["client_id"]), tool.book.account(request["account"]) if request["account"] else None
    found = [_one_account(request, account, now), _identity(tool, client, request, now), _may_ask(tool, client, people, request), _enough(tool, request, account, now, ready),
             _bank_account(tool, client, people, request, now), _pension(tool, people, request, account, now), _product(client, account, now),
             (PASSED, "") if ignore == 8 else _not_stopped(tool, request), _no_warning(tool, request), _not_twice(tool, request)]
    checks = [Check(no, _name(no, request, now), *answer) for no, answer in enumerate(found, 1)]
    if tool.payments.live(request["number"]):
        return checks
    more = (("Same-day", "check_same_day", same_day_problem(tool, request, now)), (DUE, "check_due_date", None if request["booked"] else tool.requests.due_is_not_known(request)))
    return checks + [Check(no, text(name, now), FAILED, problem) for no, name, problem in more if problem]


def _name(no, request, now):
    """The words of today. The number of working days in the name of check 10 is the one that counted when the client asked."""
    return text(f"check_{no}", now, **({"same_amount_within_working_days": rule("same_amount_within_working_days", request["asked_on"])} if no == 10 else {}))


def _which_client(tool, request):
    if not request["client_words"]:
        return text("not_filled_in", tool.now())
    fits = tool.requests.clients_that_fit(request["client_words"])
    names = " or ".join(f"{client['client_id']} ({client['client_name']})" for client in fits)
    return text("several_clients_fit", tool.now(), names=names) if len(fits) > 1 else f"Is this {names}?" if fits else text("no_client_fits", tool.now())


def _one_account(request, account, now):
    if not account:
        return FAILED, text("client_without_account", now)
    if account["status"] != "Open" and not request["booked"]:
        return FAILED, text("account_not_open", now, status=account["status"])
    if request["differs"] and not request["differs_by"]:
        return FAILED, text("does_not_fit_record", now, words=request["differs"])
    return PASSED, ""


def _identity(tool, client, request, now):
    if request["identity_by"]:
        said = f' {text("note_says", now, words=request["identity_words"])}' if request["identity_words"] else ""
        return PASSED, text(CONFIRMED[request["identity_how"]], now) + said
    if request["how"] == "phone":
        unclear = text("note_is_not_clear" if model.phone_notes_confirm() else "person_reads_the_note", now) + " " if tool.reading.was_read(request["number"]) else ""
        return FAILED, unclear + text("ask_the_questions", now)
    return FAILED, text("call_to_confirm", now, name=client["main_contact"], phone=client["phone"], how="request" if request["how"] == "portal" else request["how"])


def _may_ask(tool, client, people, request):
    still_to_agree = tool.requests.still_to_agree(request, client, people)
    if request["missing_part"] and not still_to_agree:
        return PASSED, text("settled_before", tool.now())
    kind = client["client_type"]
    asker = next((person for person in people if person["full_name"] == request["asker"]), None)
    permission = tool.crm.permission(client["client_id"], request["asker"])
    if not permission:
        if not asker:
            return FAILED, text("not_linked", tool.now(), name=request["asker"] or "This person")
        role = asker["role"].lower()
        if (kind == "Company" and "director" not in role) or (kind == "Trust" and "trustee" not in role):
            return FAILED, text("may_not_ask", tool.now(), name=request["asker"], role=role, allowed="director" if kind == "Company" else "trustee")
    if still_to_agree:
        return FAILED, text("others_must_agree", tool.now(), names=" and ".join(still_to_agree))
    return PASSED, f"Permission: {permission['kind']}." if permission else ""


def _enough(tool, request, account, now, ready):
    if request["second_amount"] is not None:
        return FAILED, text("two_amounts", now, first=money(request["amount"]), second=money(request["second_amount"]))
    if not account:
        return NOT_YET, ""
    if request["booked"]:
        return PASSED, text("already_booked", now)
    if request["amount"] is None and not request["everything"]:
        return MISSING, text("amount_missing", now)
    day = now.date()
    worth = tool.value(account["number"], day).result
    others = tool.requests.promised(account["number"], request["number"], ready)
    if request["everything"]:
        if others:
            return FAILED, text("another_request_open", now, pounds=money(others))
        left = tool.charges.everything(account["number"], day)[0].result
        return (PASSED, "") if left > 0 else (FAILED, text("nothing_left", now))
    if request["amount"] <= 0:
        return FAILED, text("more_than_zero", now)
    charges = sum(charge.sum.result for charge in tool.charges.open(account["number"], day)) + (rule("same_day_charge", day) if request["same_day"] else 0)
    if request["amount"] + charges + others <= worth:
        return PASSED, ""
    if request["amount"] > worth:
        return FAILED, text("more_than_worth", now, worth=money(worth))
    parts = [f"charges that are still open ({money(charges)})"] * bool(charges) + [f"other requests ({money(others)})"] * bool(others)
    return FAILED, text("together_more_than_worth", now, parts=" and ".join(parts), worth=money(worth))


def _bank_account(tool, client, people, request, now):
    bank = tool.bank.one(request["bank_account"], now.date()) if request["bank_account"] else None
    if not bank:
        return MISSING, text("bank_account_missing", now)
    unsure = may_be_own(bank["name"], client, people)
    if not unsure and not is_own(bank["name"], client, people):
        return FAILED, text("bank_account_refused", now, name=bank["name"])
    if bank["state"] == "Not used any more":
        return FAILED, text("bank_account_not_used", now, last_4=bank["last_4"])
    if bank["state"] == "Waiting for a call back":
        return FAILED, text("bank_account_new", now, last_4=bank["last_4"]) + (
            " " + text("bank_account_ask_name", now, name=bank["name"]) if unsure else "")
    if bank["state"] == WAITING_TO_PAY:
        return PASSED, text("bank_account_usable_from", now, day=in_words(date.fromisoformat(bank["usable_from"])))
    return PASSED, ""


def age(born, day):
    return day.year - born.year - ((day.month, day.day) < (born.month, born.day))


def _pension(tool, people, request, account, now):
    if not account or account["product"] != "Personal Pension":
        return PASSED, text("not_a_pension", now)
    if request["missing_part"]:
        return PASSED, text("settled_before", now)
    day, wrong = now.date(), []
    owner = next((person for person in people if person["role"] == "Client"), None)
    if not owner or not owner["date_of_birth"]:
        wrong.append(text("no_date_of_birth", now))
    elif age(date.fromisoformat(owner["date_of_birth"]), day) < rule("earliest_pension_age", day):
        wrong.append(text("too_young", day))
    pension = tool.pensions.of(account["number"])
    if not pension["first_taken_on"] and not request["wise_by"]:
        wrong.append(text("first_withdrawal", now))
    if not request["tax_told_by"]:
        wrong.append(text("tell_about_tax", now))
    if request["booked"]:
        return (FAILED, " ".join(wrong)) if wrong else (PASSED, text("tax_already_done", now))
    if request["other_pension"] is None:
        wrong.append(text("ask_other_pension", now))
    elif request["other_pension"] == "Yes":
        wrong.append(text("took_from_other_pension", now))
    if request["amount"] is not None or request["everything"]:
        # Without an amount there is no tax to work out yet
        first, last = tax_month(day)
        if tool.pensions.taken_between(account["number"], first, last, request["number"]):
            wrong.append(text("second_in_tax_month", now, first=in_words(first), last=in_words(last)))
        try:
            tool.requests.figures(request, now)
        except (DoesNotFit, RulesMissing) as problem:
            wrong.append(str(problem))
    return (FAILED, " ".join(wrong)) if wrong else (PASSED, "")


def _product(client, account, now):
    if account and account["product"] not in rule("products_for", now)[client["client_type"]]:
        article = "Joint clients" if client["client_type"] == "Joint clients" else f"A {client['client_type'].lower()}"
        return FAILED, text("cannot_hold", now, client=article, product=account["product"]) if "ISA" not in account["product"] else text("cannot_hold_isa", now, client=article)
    return PASSED, ""


def _not_stopped(tool, request):
    return (FAILED, text("on_hold", tool.now())) if tool.stops.is_stopped(request["client_id"]) else (PASSED, "")


def _no_warning(tool, request):
    wrong = []
    if request["warning"] and not request["warning_by"]:
        wrong.append(text("warning_sign", tool.now(), words=request["warning"]))
    if request["order_to_ai"] and not request["warning_by"]:
        wrong.append(text("order_to_the_ai", tool.now(), words=request["order_to_ai"]))
    if tool.crm.waiting_permissions(request["client_id"]):
        wrong.append(text("permission_not_checked", tool.now()))
    return (FAILED, " ".join(wrong)) if wrong else (PASSED, "")


def _not_twice(tool, request):
    if request["booked"]:
        return PASSED, ""
    if request["second_one_by"]:
        return PASSED, text("second_one_wanted", tool.now())
    same = tool.requests.same_before(request)
    if same:
        return FAILED, text("same_amount_before", tool.now(), day=in_words(date.fromisoformat(same["at"][:10])), number=same["number"])
    return PASSED, ""


def same_day_problem(tool, request, now):
    """Why the money cannot be sent today, or None. It is also asked at the last approval."""
    if request["wants_today"] and not (request["warning"] and not request["warning_by"]):
        return text("wants_it_today", now)
    if not request["same_day"]:
        return None
    if request["everything"]:
        return text("same_day_everything", now)
    if now.date() > date.fromisoformat(request["at"][:10]):
        return text("same_day_over", now)
    if now.time() >= time.fromisoformat(rule("same_day_payment_approved_before", now)):
        return text("too_late_today", now)
    bank = tool.bank.one(request["bank_account"], now.date()) if request["bank_account"] else None
    if bank and bank["state"] != "Confirmed":
        return text("same_day_bank_account", now)
    return None


def within_working_days(earlier, later, count):
    first, last = datetime.fromisoformat(earlier).date(), datetime.fromisoformat(later).date()
    passed = working_days_since(first, last)
    # A weekend or a bank holiday after the last of these working days is too late
    return passed < count or passed == count and working_days_since(last - timedelta(1), last) == 1
