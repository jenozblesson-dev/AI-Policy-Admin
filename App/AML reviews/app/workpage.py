"""The Work list page."""
from datetime import datetime
from html import escape

from app import checks, decisions, llm
from app.pages import alert, bullets, page
from app.store import TO_REVIEW


def _row(row):
    client = escape(row["client"])
    action = (f'<form method="post" action="/client/{client}/review"><button class="quiet">Start review</button></form>' if row["status"] == TO_REVIEW
              else f'<a href="/client/{client}">Open review</a>')
    return (f'<tr id="{client}"><td><a href="/client/{client}">{client}</a></td><td>{escape(row["name"])}</td><td>{bullets(row["reasons"])}</td>'
            f"<td>{escape(row['last_rating'] or 'None')}</td><td>{checks.day(row['next_review']) if row['next_review'] else 'None'}</td>"
            f"<td class=time>{escape(row['status'])}</td><td>{escape(row['approver'] or 'None yet')}</td><td>{action}</td></tr>")


def _away(store, sets_away):
    """The mark that the MLRO is away, and the button for the two people who can set it."""
    away = store.mlro_away()
    words = "The MLRO is marked as away, so the Senior AML Analyst can decide the MLRO's cases." if away else ""
    button = (f'<form method="post" action="/away"><button class="quiet" name="away" value="{"no" if away else "yes"}">Mark the MLRO as {"back" if away else "away"}</button></form>' if sets_away else "")
    return (f"<p>{words}</p>" if words else "") + button


def _switch(store):
    """Only for the MLRO."""
    on = store.automatic()
    return (f'<form method="post" action="/automatic"><p>Automatic approval: {"on" if on else "off"} <button class="quiet" name="automatic" value="{"off" if on else "on"}">Switch {"off" if on else "on"}</button></p></form>')


def _approved(store):
    """The second table: each automatic approval that still counts."""
    rows = []
    for a in store.automatic_approvals():
        if a["opened_again"]:
            continue
        check = f"Second check needed by {checks.day(decisions.second_check_until())}" if a["second_check"] == "needed" else f"Second check {a['second_check']}" if a["second_check"] else ""
        client = escape(a["client"])
        rows.append(f'<tr><td>{escape(a["title"])}</td><td>{checks.day(a["day"])}</td><td>{checks.day(a["next_review"])}</td><td>{escape(check)}</td><td><a href="/client/{client}#again">{"Open for the second check" if a["second_check"] == "needed" else "Open again"}</a></td></tr>')
    return ("<h2>Approved automatically</h2>" + (f"<div class=wide><table class=list><thead><tr><th>Client</th><th>Approved on</th><th>Next review</th><th>Second check</th><th></th></tr></thead><tbody>{''.join(reversed(rows))}</table></div>" if rows else "<p>None</p>"))


NO_MODEL = (f"The AI model {llm.MODEL} is not ready, so no review can start. Please open Ollama from the Windows Start menu, and then open this page again. "
            "If this message stays, the model is not on this laptop.")


def work_page(store, problems, message="", name=None, model_runs=True):
    if problems:
        return page("Work list", bullets(problems))
    done, rows = store.nightly_checks(), store.work_list()
    when = "The nightly check has not run yet"
    if done:
        at = datetime.fromisoformat(done[0]["at"])
        when = f"Last nightly check: {checks.day(at)} at {at:%H:%M}"
    notes = f"<h2>Not checked fully</h2>{bullets(done[0]['notes'])}" if done and done[0]["notes"] else ""
    more = _away(store, name in decisions.SETS_AWAY) + (_switch(store) if name == "mlro" else "")
    return page("Work list", f"""{alert(message)}{"" if model_runs else alert(NO_MODEL)}<section class="green"><p class="over">To do</p><p class="main">{len(rows)} client{" needs" if len(rows) == 1 else "s need"} a review</p><p>{when}.</p>
<div class="acts"><form method="post" action="/nightly"><button>Run nightly check now</button></form></div></section>
{f'<div class="bar">{more}</div>' if more else ""}
<p class="note">Fixed rules choose the clients. "Start review" lets the agent review the client, and takes up to two minutes.</p>
<div class=wide><table class=list><thead><tr><th>Client</th><th>Name</th><th>Reasons</th><th>Last rating</th><th>Next review</th><th>Status</th><th>Who decides</th><th></th></tr></thead>
<tbody>{''.join(map(_row, rows))}</tbody></table></div>{notes}{_approved(store)}""")
