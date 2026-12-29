"""The Review page: the summary, the problems, the full report, the steps taken and the decision."""
from datetime import date, datetime
from html import escape

from app import approval, calls, checks, corrections, decisions, newclients, recordpage, review, wealth
from app.pages import STATIC, alert, page
from app.store import ASKED

PANEL = (STATIC / "review.js").read_text(encoding="utf-8")
BY_AGENT = '<span class="by-agent">Suggested by the agent</span>'


def all_evidence(state):
    """Every piece of evidence of a review, in the order of the page. Its place in this list is its number in a link."""
    return [e for part in state["report"] for line in part["lines"] for e in line["evidence"]] + [e for c in state.get("conditions", []) for e in c["evidence"]]


class _Lines:
    """Draws the findings of one review, each with links to its evidence."""

    def __init__(self, row, marked):
        self.address = f"/client/{escape(row['client'])}/evidence/{row['id']}/"
        self.places = {id(e): place for place, e in enumerate(all_evidence(row["state"]))}
        self.marked = marked  # False once a person has decided

    def proof(self, e):
        name = escape(e["file"].rsplit("/", 1)[-1])
        if e["source"] == "document":
            name = f"Document {name}, version {escape(e['version'])}"
        words = f"“{escape(e['line'])}”" if e["line"] is not None else escape(e["why"])
        return f'<li><a class="proof" href="{self.address}{self.places[id(e)]}">{name}: {words}</a></li>'

    def closed(self, evidence):
        return f"<details><summary>Evidence</summary><ul>{''.join(map(self.proof, evidence))}</ul></details>" if evidence else ""

    def line(self, line, is_open):
        found = f"<br><small>The finding: {escape(line['finding'])}</small>" if line["text"] != line["finding"] else ""
        by_model = line["write"] or line["finding"].startswith("Rating: ") and not line["finding"].endswith("Cannot rate yet")
        mark = f" {BY_AGENT}" if self.marked and by_model and "Changed by" not in line["text"] else ""
        evidence = f"<ul>{''.join(map(self.proof, line['evidence']))}</ul>" if is_open and line["evidence"] else self.closed(line["evidence"])
        return f"<li>{escape(line['text'])}{mark}{found}{evidence}</li>"

    def problems(self, lines):
        return '<ul class="problems">' + "".join(self.line(line, True) for line in lines) + "</ul>" if lines else "<p>Nothing</p>"

    def report(self, lines):
        return "<ul>" + "".join(self.line(line, False) for line in lines) + "</ul>"


def _steps(entries):
    rows = []
    for e in entries:
        model = f"<br>{escape(e['model'])}, {len(e['answers'])} answer{'s' if len(e['answers']) != 1 else ''}" if e.get("answers") else ""
        rows.append(f"<tr><td>{e['number'] or ''}</td><td>{escape(e['step'])}</td><td class='time'>{datetime.fromisoformat(e['at']):%H:%M:%S}</td><td>{escape(e['who'])}{model}</td>"
                    f"<td>{escape(recordpage.in_words(e.get('input', '')))}</td><td>{escape(recordpage.result_of(e))}</td></tr>")
    return ("<div class=wide><table class=list><thead><tr><th>Step</th><th>Name</th><th>Time</th><th>Done by</th><th>What it used</th><th>Result</th></tr></thead><tbody>" + "".join(rows) + "</table></div>")


def _first(state):
    """What the agent suggested, when a person has changed something."""
    first = state.get("agent")
    points = f", with {first['total']} points" if first and first["total"] is not None else ""
    return f"<li>The agent suggested {escape(first['rating'])}{points}. Changed by {escape(', '.join(sorted({c['by'] for c in state['changes'] if c['kind'] != 'paper'})))}.</li>" if first else ""


def _made(made):
    """The choices that people made, the first one first."""
    rows = []
    for d in made:
        due = f" The next review is due on {checks.day(date.fromisoformat(d['next_review']))}." if d["next_review"] else ""
        notes = "".join(f"<li>{escape(decisions.in_line(finding, note))}</li>" if finding == ASKED else f"<li>{escape(finding)}<br>Settled: {escape(note)}</li>" for finding, note in d["notes"].items())
        rows.append(f"<li><strong>{escape(d['choice'])}</strong>, by {escape(d['who'])}, on {checks.day(date.fromisoformat(d['day']))}.{due}<br>Reason: {escape(d['reason'])}"
                    + (f"<ul>{notes}</ul>" if notes else "") + "</li>")
    return "<ul>" + "".join(rows) + "</ul>" if rows else ""


AGAIN = "<p>When you review again, this decision stops counting at once, until a person decides again.</p>"
SWITCH = """<script>
const lines = [...document.querySelectorAll(".line")], approve = document.querySelector("[value=approve]");
const check = () => { approve.disabled = lines.some(line => !line.value.trim()); };
lines.forEach(line => line.addEventListener("input", check)); check();
</script>"""


def _conditions(state, lines):
    """The 7 conditions for an automatic approval, each with its evidence."""
    if not state.get("conditions"):
        return ""
    result = {True: "Met", False: "Not met", None: "Not checked, because the review stopped"}
    rows = "".join(f"<li>Condition {c['number']}: {escape(c['text'])} <strong>{result[c['met']]}</strong>{lines.closed(c['evidence'])}</li>" for c in state["conditions"])
    return f"<p>{approval.in_words(state)}</p><ul>{rows}</ul>"


def _approved(row, store, name):
    """For an automatic approval: the second check, and the way to open it again."""
    found = next((a for a in store.automatic_approvals() if a["review"] == row["id"] and not a["opened_again"]), None)
    if not found:
        return ""

    def form(path, button):
        return f"""<form method="post" action="/client/{escape(row['client'])}/{path}"><input type="hidden" name="review" value="{row['id']}">
<p><label>Reason, 10 to 500 characters<br><input class="reason" name="reason" maxlength="500"></label></p><button>{button}</button></form>"""
    check = ""
    if found["second_check"] == "needed":
        check = f"<p>Second check needed by {checks.day(decisions.second_check_until())}.</p>" + (f"<p>{decisions.CHECK_BY_ANOTHER}</p>" if name == row["started_by"] else form("second-check", "Second check done"))
    elif found["second_check"]:
        check = f"<p>Second check {escape(found['second_check'])}.</p>"
    return f'<div id="again">{check}{form("again", "Open again")}</div>'


def _change_form(row, what, words, choices, fields="", button=""):
    """The form for a judgement or a correction: one button for each choice, and a reason."""
    buttons = "".join(f'<button class="quiet" name="to" value="{escape(to)}">{escape(label)}</button> ' for to, label in choices)
    return f"""<form method="post" action="/client/{escape(row['client'])}/change"><p>{escape(words)}</p>
<input type="hidden" name="review" value="{row['id']}"><input type="hidden" name="changes" value="{len(row['state']['changes'])}"><input type="hidden" name="what" value="{what}">{fields}
<p><label>Reason, 10 to 500 characters<br><input class="reason" name="reason" maxlength="500"></label></p>{buttons}{button}</form>"""


def _judging(row, name, lines):
    """While the review waits: the facts once more, and the form for the person who judges the source of wealth."""
    if not wealth.waits(row["state"]):
        return ""
    facts = [line for part in row["state"]["report"] for line in part["lines"] if line.get("fact")]
    why = decisions.cannot_judge(name, row)
    form = f"<p>{escape(why)}</p>" if why else _change_form(row, "wealth", "Choose one of the three. The person who judges cannot decide on this review.", [(j, j) for j in wealth.JUDGEMENTS])
    return f'<section class="correct" id="judge"><h2>Judge the source of wealth</h2><p>The agent prepared these facts, and suggests nothing.</p>{lines.report(facts)}{form}</section>'


def _corrections(row, made, name, mlro_away):
    """One small form for each thing that this person can correct: a match, the source of wealth, or a finding."""
    if decisions.is_closed(made):
        return ""
    state, forms = row["state"], []

    def form(*parts):
        forms.append(_change_form(row, *parts))

    for i, m in enumerate(state["matches"]):
        if not corrections.cannot_mark(name, row, mlro_away, m["list"]):
            form(f"match:{i}", f"{m['who']} and {m['id']}, {m['name']} ({m['list']}). Now: {m['suggestion']}.",
                 [(to, to.capitalize()) for to in (corrections.FALSE, corrections.CONFIRMED) if to != m["suggestion"]])
    if not decisions.cannot_decide(name, row, mlro_away):
        for i, p in enumerate(state.get("unread", [])):
            if p["unread"]["choices"] == len(made):
                kinds = "".join(f"<option>{escape(k)}</option>" for k in p["kinds"])
                form(f"paper:{i}", f"{p['label']}. The agent could not read this paper: {p['file'].rsplit('/', 1)[-1]}. Read it, and fill in what it says. Later reviews then count it.", [],
                     f"""<p><label>Kind of paper<br><select name="to">{kinds}</select></label></p>
<p><label>Name on the paper<br><input class="reason" name="name" maxlength="200"></label></p>
<p><label>Expiry date of a photo ID, or the date of another paper<br><input type="date" name="day"></label></p>""", '<button class="quiet">Save what the paper says</button>')
        if state["wealth"] and state["wealth"]["judgement"] in wealth.JUDGEMENTS:
            form("wealth", f"Source of wealth. Now: {state['wealth']['judgement']}.", [(j, j) for j in wealth.JUDGEMENTS if j != state["wealth"]["judgement"]])
        for i, finding in enumerate(decisions.to_settle(state)):
            form(f"finding:{i}", finding, [(corrections.NOT_RIGHT, "This finding is not right")])
    return '<section class="correct"><h2>Correct the agent</h2><p>The app then works out the points, the rating and the approver again. The report shows both versions.</p>' + "".join(forms) + "</section>" if forms else ""


def _ask_for(client, state, typed, off):
    """For a case from New clients: what they must ask for. The things that the fixed rules found missing are ticked already."""
    if not client.get("case"):
        return ""
    ticked = [n for i, n in enumerate(newclients.CAN_ASK) if typed.get(f"need{i}")] if typed else newclients.suggested(client, state)
    boxes = "".join(f'<label><input type="checkbox" name="need{i}" value="yes"{" checked" if n in ticked else ""}{off}> {n}</label><br>' for i, n in enumerate(newclients.CAN_ASK))
    return f"<fieldset><legend>To ask for more information, choose what New clients must ask for. They do not see your reason.</legend>{boxes}</fieldset>"


def _decision(client, row, made, name, mlro_away, problem, typed):
    """The buttons for this person. A button that is not allowed is switched off, and a line says why."""
    note = alert(problem)
    if decisions.is_closed(made):
        return note
    why = decisions.cannot_decide(name, row, mlro_away)
    not_yet, findings = decisions.cannot_approve(row["state"]), decisions.to_settle(row["state"])
    lines = "".join(f'<p><label>{escape(finding)}<br><input class="line" name="note{i}" maxlength="{decisions.MOST_IN_LINE}" value="{escape(typed.get(f"note{i}", ""))}"></label></p>'
                    for i, finding in enumerate(findings)) if not why and not not_yet else ""
    off = " disabled"
    box = "".join(f"<p>{escape(text)}</p>" for text in (why or not_yet,) if text and text != problem)
    wrong = ' class="wrong"' if problem == decisions.WRITE_REASON else ""
    return f"""{note}{box}<form method="post" action="/client/{escape(row['client'])}/decide">
<input type="hidden" name="review" value="{row['id']}"><input type="hidden" name="seen" value="{len(made)}">
<input type="hidden" name="changes" value="{len(row['state']['changes'])}">
{_ask_for(client, row["state"], typed, off if why else "")}
{'<p>To approve, write one line for each finding, to say how it was settled.</p>' + lines if lines else ''}
<p><label>Reason, 10 to 500 characters<br><textarea{wrong} name="reason" rows="3" maxlength="500"{off if why else ''}>{escape(typed.get('reason', ''))}</textarea></label></p>
<button name="choice" value="approve"{off if why or not_yet or lines else ''}>Approve</button>
<button name="choice" value="reject"{off if why else ''}>Reject</button>
<button class="quiet" name="choice" value="ask"{off if why else ''}>Ask for more information</button></form>{SWITCH if lines else ''}"""


def review_page(client, store, name=None, problem="", typed=None):
    """name is the sign-in name of the person who looks. Without it, the page has no buttons for a decision."""
    title = f"{client['id']}, {client['name']}"
    start = '<form class="again" method="post" action="/client/{}/review"><button class="quiet">{}</button> <span>This takes up to two minutes.</span></form>'
    row, case = store.last_review(client["id"], finished=False), ""
    if client.get("case"):
        case = f"<p>New client. {newclients.passed_on(client)}, application {escape(client['case']['application'])}. A person always decides.</p>{calls.line(store, client['id'])}"
        if client["case"]["waits"]:
            return page(title, f"{case}<p>{newclients.WAITS}</p>")
    if row is None:
        return page(title, "<p>This client has not been reviewed yet.</p>" + start.format(escape(client["id"]), "Start review").replace(' class="quiet"', "").replace("again", "first"))
    if not row["finished"]:
        if row["problem"]:
            return page(title, alert(row["problem"]) + start.format(escape(client["id"]), "Go on with the review"))
        step = next(n for n in review.NAMES if n not in row["state"]["done"])
        return page(title, f"<p>The agent is working on step {step} of 8: {review.NAMES[step]}. This page looks again every 5 seconds.</p>", 5)
    state, made = row["state"], store.decisions(row["id"])
    fixed = state["fixed"]
    status = decisions.status(state, made)
    decided = decisions.is_closed(made)
    problems = [line for part in state["report"] for line in part["lines"] if line["problem"]]
    lines = _Lines(row, not decided or status == approval.AUTO)
    saved = f'<p><a href="/record/{row["id"]}/pdf">Save as PDF</a></p>' if decided and name == "mlro" else ""
    parts = "".join(f"<h3>{part['number']}. {part['title']}</h3>" + (lines.report(part["lines"]) if part["lines"] else _made(made) or "<p>Not decided yet. A person fills this in.</p>") for part in state["report"])
    return page(title, f"""<div class="review"><div>{case}<h2>Summary</h2><p>{escape(state['overview'])}</p>
<ul><li>Status: {escape(status)}</li><li>{'Rating' if decided else 'Suggested rating'}: {escape(fixed['rating'])}{f' {BY_AGENT}' if lines.marked and not state.get('agent') and not wealth.waits(state) else ''}</li><li>Problems found: {len(problems)}</li><li>Suggested next step: {'<a href="#judge">' + escape(state['next_step']) + '</a>' if wealth.waits(state) and name else escape(state['next_step'])}</li>{_first(state)}</ul>
<p>Suggested by the agent, with {escape(state['model'])}, in {state['seconds']} seconds. {'It was approved by fixed rules.' if status == approval.AUTO else 'A person has decided.' if decided else 'A person decides.'} Started by {escape(row['started_by'])}.</p>
<h2>Problems first</h2>{lines.problems(problems)}
<h2>Full report</h2>{parts}
<h2>Steps taken</h2>{_steps(store.record(client['id'], row['id']))}
{_judging(row, name, lines) + _corrections(row, made, name, store.mlro_away()) if name else ''}
<h2>Decision</h2>{_made(made)}{_conditions(state, lines)}{_decision(client, row, made, name, store.mlro_away(), problem, typed or {}) + _approved(row, store, name) if name else ''}{saved}{AGAIN if case and decided else ""}{start.format(escape(client["id"]), "Review again")}</div>
<aside id="panel" tabindex="-1" aria-label="Evidence" hidden></aside></div><script>{PANEL}</script>""")
