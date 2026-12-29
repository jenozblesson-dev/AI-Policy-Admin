"""The page "Calls" of the Head of New Business: the call after "Phone the AML team" about a case from New clients.

Until it is recorded, New clients gets no other answer (newclients.py). Everything is chosen from lists, and nobody can type words of their own.
The page never says why the AML team wants to talk."""
from datetime import date, time
from html import escape

from app import checks, rules
from app.decisions import shown
from app.pages import alert, page

NEW_BUSINESS, AML_TEAM = ("newbusiness", "headnewbusiness"), ("mlro", "senioraml")  # who can have been on the call
MISSING = "Please choose who was on the call, and the day and the time."
WRONG_DAY = "The call cannot be from before the day on which the AML team asked for it, and not from the future."
CHANGED = "The AML team has asked again since you opened this page. Please look at it once more."
NOT_YET = "The call with New Business is not recorded yet. New clients gets no other answer before that."


class Refused(Exception):
    """Nothing is saved. The text says why."""


def _people(staff, names):
    return {name: {"name": name, "person": person} for name, person, _, _, status in staff if name in names and status == "Active"}


def record(store, client, given, account, staff):
    """given: what was chosen in the form. Returns False when no call is wanted for this client."""
    wanted = store.call_wanted(client)
    if wanted is None:
        return False
    ours, theirs = _people(staff, NEW_BUSINESS).get(given.get("new_business")), _people(staff, AML_TEAM).get(given.get("aml_team"))
    try:
        day, at = date.fromisoformat(given.get("day", "")), time.fromisoformat(given.get("time", ""))
    except ValueError:
        raise Refused(MISSING) from None
    if not ours or not theirs:
        raise Refused(MISSING)
    if not date.fromisoformat(wanted["day"]) <= day <= rules.TODAY:
        raise Refused(WRONG_DAY)
    if given.get("call") != str(wanted["id"]) or not store.save_call(client, wanted["id"], {
            "new_business": shown(ours), "aml_team": shown(theirs), "called": f"{day.isoformat()} {at:%H:%M}"}, shown(account)):
        raise Refused(CHANGED)
    return True


def _choice(name, words, people):
    options = "".join(f'<option value="{escape(one["name"])}">{escape(one["person"])}</option>' for one in people.values())
    return f'<p><label>{words}<br><select name="{name}" required><option value="">Choose</option>{options}</select></label></p>'


def _form(one, staff):
    today = rules.TODAY.isoformat()
    return f"""<form class="small" method="post" action="/calls/{escape(one['client'])}"><input type="hidden" name="call" value="{one['id']}">
{_choice("new_business", "Who from New Business was on the call", _people(staff, NEW_BUSINESS))}{_choice("aml_team", "Who from the AML team was on the call", _people(staff, AML_TEAM))}
<p><label>Day<br><input type="date" name="day" min="{one['day']}" max="{today}" required></label></p>
<p><label>Time<br><input type="time" name="time" required></label></p><button>Record the call</button></form>"""


def list_page(store, staff, message=""):
    parts = "".join(f"<h2>{escape(one['body']['application_id'])}, {escape(one['body']['client']['client_name'])}</h2>"
                    f"<p>Client {escape(one['client'])}. The AML team asked for a call on {checks.day(date.fromisoformat(one['day']))}.</p>{_form(one, staff)}" for one in store.calls_wanted())
    if not parts:
        return page("Calls", f"{alert(message)}<p>The AML team is not waiting for a call.</p>")
    return page("Calls", f"""{alert(message)}<p>Phone the AML team on extension 4310 about each application below, or wait for their call. Then record the call here.</p>
<p>Do not tell the client, and do not write about it anywhere else.</p>{parts}""")


def line(store, client):
    """What the AML team sees on the page of the client."""
    if store.call_wanted(client):
        return f"<p>{NOT_YET}</p>"
    last = store.last_call(client)
    if last is None:
        return ""
    day, at = last["called"].split()
    return f"<p>Call with New Business: {checks.day(date.fromisoformat(day))} at {at}, {escape(last['new_business'])} and {escape(last['aml_team'])}.</p>"
