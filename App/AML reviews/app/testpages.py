"""The Tests page: start a run, follow it, read the marks, and confirm or change each one. The test report can be saved as a PDF."""
from datetime import datetime
from html import escape
from urllib.parse import quote

from app import checks, pdf, testruns
from app.pages import MADE_UP, alert, page

TARGETS = {clients: dict.fromkeys(("Reading the papers", "Source of wealth facts", testruns.OLD_PART), at_least) for clients, at_least in ((34, 31), (10, 9))}


def list_page(runs, message=""):
    rows = "".join(f'<li><a href="/tests/{quote(name)}">{escape(name)}</a></li>' for name in testruns.all_runs(runs))
    return page("Tests", f"""{alert(message)}
<form method="post" action="/tests"><p><label>Client folder, inside the project folder<br><input name="folder" value="data" size="50"></label></p>
<p><label>Answer file in that folder<br><input name="answers" value="expected-answers.xlsx" size="50"></label></p><button>Run test</button></form>
<h2>Earlier runs</h2>{'<ul>' + rows + '</ul>' if rows else '<p>None</p>'}""")


def _scores(run):
    """For each part: its name, the score, the pass mark, and whether it is met."""
    total, rows = len(run["clients"]), []
    for part, (right, marked) in testruns.scores(run).items():
        target = TARGETS.get(total, {}).get(part, total)
        rows.append((part, f"{right} of {marked}", f"{target} of {total}", "Yes" if right >= target else "No"))
    return rows


def _day(text):
    at = datetime.fromisoformat(text)
    return f"{checks.day(at.date())} at {at:%H:%M}"


MOST_SECONDS = 120  # for one review, with nothing else running on the laptop
ORDINARY_CODE = "In the code tests, ordinary code took the place of the AI model."
CHECKS_NOT_RUN = "The fixed checks C1 to C27 have not been run yet."


def _times(run):
    over = [client for client, result in run["results"].items() if result["seconds"] > MOST_SECONDS]
    return (f"Middle time for one client: {run['times']['middle']} seconds. Longest time: {run['times']['longest']} seconds. "
            f"Over the limit of {MOST_SECONDS} seconds: {len(over)}{' (' + ', '.join(over) + ')' if over else ''}.")


def _checks_in_words(found):
    results = [c["result"] for c in found["results"].values()]
    return f"Fixed checks C1 to C{len(results)}, run on {_day(found['at'])}: {results.count('Pass')} passed, {results.count('Fail')} failed, {sum(r.startswith('Not done') for r in results)} not done. {ORDINARY_CODE}"


def _fixed_checks(runs):
    found = testruns.fixed_checks(runs)
    if not found:
        return f"<p>{CHECKS_NOT_RUN}</p>"
    rows = "".join(f"<tr><td>{escape(n)}</td><td>{escape(c['text'])}</td><td>{escape(c['result'])}</td><td>{escape(c['how'])}</td></tr>" for n, c in found["results"].items())
    return (f"<p>{_checks_in_words(found)}</p><details><summary>Each fixed check</summary><div class=wide><table class=list><thead><tr><th>Check</th><th>What</th><th>Result</th><th>How</th></tr></thead><tbody>{rows}</table></div></details>")


def _mark_row(name, mark):
    suggested = "Pass" if mark["right"] else "Fail"
    owner = f"<br>You chose {mark['owner']}" + (f": {escape(mark['reason'])}" if mark["reason"] else "") if mark["owner"] else ""
    form = (f'<form method="post" action="/tests/{quote(name)}/decide"><input type="hidden" name="client" value="{escape(mark["client"])}">'
            f'<input type="hidden" name="part" value="{escape(mark["part"])}"><input name="reason" aria-label="Reason" placeholder="Reason" maxlength="500">'
            '<button name="owner" value="Pass">Pass</button><button name="owner" value="Fail">Fail</button></form>')
    return (f"<tr><td>{escape(mark['client'])}</td><td>{escape(mark['part'])}</td><td>{escape(mark['expected'])}</td><td>{escape(mark['ours'])}</td>"
            f"<td>{suggested}{owner}</td><td>{form}</td></tr>")


def _automatic(run):
    if not any(m["part"] == "Automatic approval" for m in run["marks"]):
        return "Automatic approval was not built yet when this run was made."
    found = {name: f"{len(clients)}{' (' + ', '.join(clients) + ')' if clients else ''}" for name, clients in testruns.automatic(run).items()}
    return (f"Approved automatically by mistake: {found['by mistake']}. Approved automatically, as expected: {found['right']}. "
            f"Clean clients that went to a person, which is safe: {found['to a person']}.")


def _judging(run):
    if any(m["part"] == testruns.OLD_PART for m in run["marks"]):
        return "In this run the AI model still judged the source of wealth itself."
    too_early, left_out = run["too_early"], run["left_out"]
    return (f"Evidence papers on file that the facts leave out: {len(left_out)}{' (' + ', '.join(left_out) + ')' if left_out else ''}. "
            f"Reviews with points or a rating before a person's judgement: {len(too_early)}{' (' + ', '.join(too_early) + ')' if too_early else ''}. "
            "Where a review waited for a judgement, the test put in the right one, in the place of a person.")


def run_page(name, runs, message=""):
    run = testruns.load(name, runs)
    if run is None:
        return None
    top = alert(message)
    if run["error"]:
        return page(f"Test run {name}", top + f"<p>{escape(run['error'])}</p>")
    if not run["marks"]:
        return page(f"Test run {name}", top + f"<p>{len(run['results'])} of {len(run['clients'])} clients are done. This page looks again every 10 seconds.</p>", 10)
    missed = testruns.missed_sanctions(run, run["folder"])
    marks = sorted(run["marks"], key=lambda m: m["right"])  # what went wrong comes first
    score_rows = "".join("<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in row) + "</tr>" for row in _scores(run))
    return page(f"Test run {name}", top + f"""<p>Date: {_day(run['started'])}. Model: {escape(run['model'])}. Clients: {len(run['clients'])}. <a href="/tests/{quote(name)}/pdf">Save as PDF</a></p>
<div class=wide><table class=list><thead><tr><th>Part</th><th>Right</th><th>Pass mark</th><th>Pass mark met</th></tr></thead><tbody>{score_rows}</table></div>
<p>{escape(_times(run))}</p>
<p>Missed sanctions matches: {len(missed)}{': ' + escape(str(missed)) if missed else ''}</p>
{_fixed_checks(runs)}
<p>{escape(_automatic(run))}</p>
<p>{escape(_judging(run))}</p>
<p>The answer file was opened after the last review ended: {escape(run['answers_opened'])}.</p>
<h2>Each part of each client</h2><p>The app suggests Pass or Fail, and your choice counts. If yours is different, write a reason.</p>
<div class=wide><table class=list><thead><tr><th>Client</th><th>Part</th><th>Expected</th><th>What the agent said</th><th>Suggested</th><th>Your choice</th></tr></thead><tbody>
{''.join(_mark_row(name, m) for m in marks)}</table></div>""")


def run_pdf(name, runs):
    """The test report. The date, the model, the scores, the missed sanctions matches and the fixed checks are on the first page."""
    run = testruns.load(name, runs)
    if run is None or run["error"] or not run["marks"]:
        return None
    missed, found = testruns.missed_sanctions(run, run["folder"]), testruns.fixed_checks(runs)
    widths = (190, 80, 80, 100)
    lines = [("text", f"Date: {_day(run['started'])}. Model: {run['model']}. Clients: {len(run['clients'])}."),
             ("head", list(zip(widths, ("Part", "Right", "Pass mark", "Pass mark met")))), *(("row", list(zip(widths, row))) for row in _scores(run)),
             ("text", f"Missed sanctions matches: {len(missed)}{': ' + str(missed) if missed else ''}"), ("text", _automatic(run)), ("text", _judging(run)),
             ("text", _times(run)),
             ("text", _checks_in_words(found) if found else CHECKS_NOT_RUN)]
    if found:
        lines += [("row", [(30, n), (255, c["text"]), (210, f"{c['result']}. {c['how']}" if c["how"] else c["result"])]) for n, c in found["results"].items()]
    lines.append(("heading", "Each part of each client"))
    widths = (45, 85, 105, 150, 35, 75)
    lines.append(("head", list(zip(widths, ("Client", "Part", "Expected", "What the agent said", "Result", "Reason")))))
    for m in sorted(run["marks"], key=testruns.passed):  # what went wrong comes first
        lines.append(("row", list(zip(widths, (m["client"], m["part"], m["expected"], m["ours"], "Pass" if testruns.passed(m) else "Fail", m["reason"] or "")))))
    return pdf.make(f"Test report of the AML agent, {len(run['clients'])} clients", lines, MADE_UP)
