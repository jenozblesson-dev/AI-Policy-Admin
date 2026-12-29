"""The page "Record", for the Head of Compliance: who asked, saw, approved or changed what, when, and with which versions of the documents."""
import re
from datetime import date
from html import escape
from urllib.parse import urlencode

from fastapi.responses import HTMLResponse

from app.access import HEAD_OF_COMPLIANCE
from app.pages import day, message, table
from app.rules import text
from app.stops import SHOW_A_STOP
from app.web import NotFound

MOST = 200  # entries on one page
HEADINGS = ["Entry", "When", "Who or what", "What", "About", "Details", "Company documents"]
LAST_4 = re.compile(r"Ends in \d{4}(, )?")  # the Head of Compliance does not see bank accounts
PAGES = {"AC": "/accounts/", "W": "/requests/", "M-": "/mistakes/"}


def add(app, web):
    web.tabs.append(("/record", "Record", lambda desk: desk.job == HEAD_OF_COMPLIANCE))

    @app.get("/record", response_class=HTMLResponse)
    def record(about: str = "", who: str = "", since: str = "", until: str = "", before: str = "", desk=web.reader()):
        if desk.job != HEAD_OF_COMPLIANCE:
            raise NotFound(desk)
        asked = {"about": about.strip().upper(), "who": who, "since": _day(since), "until": _day(until)}
        return web.page(desk, "Record", page(desk, asked, int(before) if before.isdecimal() else None), "/record")


def _day(words):
    try:
        return date.fromisoformat(words).isoformat()
    except ValueError:
        return ""


def _kept_apart(row):
    """An old entry has no mark, and then what it says decides."""
    return bool(row["only_for"]) or row["what"] in SHOW_A_STOP


def shown(record):
    """The entries that everybody who reads the record may see. Each one has its number in this list, so that nothing seems to be missing."""
    return [row | {"no": no} for no, row in enumerate((row for row in record.entries() if not _kept_apart(row)), 1)]


def for_the_mlro(desk, before):
    """The other entries, for the page "Stops", with their real numbers in the record."""
    first = desk.tool.record.first_changed()
    left = [row | {"no": row["row"]} for row in reversed(desk.tool.record.entries()) if _kept_apart(row) and (before is None or row["row"] < before)]
    html = "<h2>Entries of the record that others do not see</h2>\n" + message(text("record_changed_exact", desk.today, number=first) if first else "")
    if not left:
        return html + "<p>There are none.</p>\n"
    html += table(HEADINGS, [_cells(desk, row) for row in left[:MOST]], "Entries of the record that others do not see")
    return html + (f'<p><a href="/stops?before={left[MOST - 1]["no"]}">Older entries</a></p>\n' if len(left) > MOST else "")


def changed(record, entries, today):
    """The warning when somebody changed the record outside the tool, or nothing. It has the same words when the changed entry is one that is not
    shown here. After the last entry, the number is the one of the next."""
    first = record.first_changed()
    if not first:
        return ""
    return text("record_changed", today, number=next((row["no"] for row in entries if row["row"] >= first), len(entries) + 1))


def belongs_to(tool, about):
    """A client number stands for the client, the accounts, the requests and the mistakes."""
    if not tool.crm.client(about):
        return {about}
    found = {about} | {row["number"] for row in tool.book.accounts(client_id=about)}
    return found | {row["number"] for row in tool.requests.all(client_id=about)} | {row["number"] for row in tool.mistakes.all(client_id=about)}


def page(desk, asked, before):
    record, everything = desk.tool.record, shown(desk.tool.record)
    about = belongs_to(desk.tool, asked["about"])
    found = [row for row in everything if (not asked["about"] or row["about"] in about) and (not asked["who"] or row["who"] == asked["who"])
             and (not asked["since"] or row["at"][:10] >= asked["since"]) and (not asked["until"] or row["at"][:10] <= asked["until"])]
    left = [row for row in reversed(found) if before is None or row["no"] < before]
    html = message(changed(record, everything, desk.today)) + _form(desk, asked, sorted({row["who"] for row in everything}))
    if not left:
        return html + "<p>No entry fits.</p>\n"
    html += f'<p>{len(found):,} {"entry" if len(found) == 1 else "entries"}, the newest first. {text("record_nobody_changes", desk.today)}</p>\n'
    html += table(HEADINGS, [_cells(desk, row) for row in left[:MOST]], "Entries of the record")
    if len(left) > MOST:
        html += f'<p><a href="/record?{escape(urlencode(asked | {"before": left[MOST - 1]["no"]}))}">Older entries</a></p>\n'
    return html


def _cells(desk, row):
    return [str(row["no"]), f'<span class="nowrap">{day(row["at"])}</span> <span class="nowrap">{row["at"][11:]}</span>', _who(desk, row["who"]), escape(row["what"]), _about(row["about"]),
            escape(LAST_4.sub("", row["details"])), escape(row["documents"])]


def _form(desk, asked, people):
    choices = "".join(f'<option value="{escape(name)}"{" selected" if name == asked["who"] else ""}>{_who(desk, name)}</option>' for name in people)
    return f"""<form method="get" action="/record" class="bar"><label>Client, account or request<input name="about" size="14" value="{escape(asked["about"])}"></label>
<label>Who or what<select name="who"><option value="">Everyone</option>{choices}</select></label>
<label>From<input type="date" name="since" value="{asked["since"]}"></label><label>To<input type="date" name="until" value="{asked["until"]}"></label>
<button>Show</button><a href="/record">Show everything</a></form>
"""


def _who(desk, name):
    person = desk.person(name)
    return escape(name if person == name else f"{person} ({name})")


def _about(about):
    address = next((page for start, page in PAGES.items() if re.fullmatch(rf"{start}\d[\d-]*", about)), None)
    return f'<a class="nowrap" href="{address}{about}">{about}</a>' if address else escape(about)
