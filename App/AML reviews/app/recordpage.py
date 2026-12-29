"""The Record page, and the PDF with the report, the decision and the record of one finished review."""
from datetime import date, datetime
from html import escape
from urllib.parse import urlencode

from app import approval, checks, decisions, pdf
from app.pages import MADE_UP, alert, page

MOST = 200  # entries on one page


def in_words(value):
    if isinstance(value, dict):
        return "; ".join(f"{k}: {in_words(v)}" for k, v in value.items()) or "none"
    if isinstance(value, list):
        return ", ".join(map(in_words, value)) or "none"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return "none" if value is None else str(value)


def result_of(entry):
    """The result of a step in words. The report itself is left out, because the Review page and the PDF show it already."""
    result = entry.get("result", "")
    if isinstance(result, dict):
        result = {k: v for k, v in result.items() if k not in ("report", "overview")}
    return in_words(result)


def _documents(entry):
    return ", ".join(f"{number} (version {version})" for number, version in entry.get("documents", {}).items())


def _changed(store):
    first = store.first_changed_entry()
    return f"The record was changed outside the app. The first entry affected is number {first}." if first else ""


def _day(text):
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return ""


def _row(e):
    at = datetime.fromisoformat(e["at"])
    model = ""
    if e.get("answers"):
        model = f"<br>{escape(e['model'])}<details><summary>What the model answered</summary>" + "".join(f"<p>{escape(a)}</p>" for a in e["answers"]) + "</details>"
    client = f'<a href="/client/{escape(e["client"])}">{escape(e["client"])}</a>' if e["client"] else ""
    return (f'<tr id="entry-{e["id"]}"><td>{e["id"]}</td><td>{checks.day(at.date())}<br>{at:%H:%M:%S}</td><td>{client}</td><td>{escape(e["step"])}</td><td>{escape(e["who"])}{model}</td>'
            f"<td>{escape(in_words(e.get('input', '')))}</td><td>{escape(result_of(e))}</td><td>{escape(_documents(e))}</td></tr>")


def record_page(store, asked, name):
    """asked holds the filters from the address: client, who, from and to, and before for the older entries."""
    everything = store.record()
    client, who, first, last = asked.get("client", "").strip().upper(), asked.get("who", ""), _day(asked.get("from", "")), _day(asked.get("to", ""))
    found = [e for e in everything if (not client or e["client"] == client) and (not who or e["who"] == who)
             and (not first or e["at"][:10] >= first) and (not last or e["at"][:10] <= last)]
    before = int(asked["before"]) if asked.get("before", "").isdecimal() else None
    left = [e for e in reversed(found) if before is None or e["id"] < before]
    people = "".join(f'<option value="{escape(p)}"{" selected" if p == who else ""}>{escape(p)}</option>' for p in sorted({e["who"] for e in everything}))
    form = f"""<form class="bar filters" action="/record"><label>Client ID<input name="client" size="8" value="{escape(client)}"></label>
<label>Person, or what did it<select name="who"><option value="">Everyone</option>{people}</select></label>
<label>From<input type="date" name="from" value="{first}"></label><label>To<input type="date" name="to" value="{last}"></label>
<button>Show</button><a href="/record">Show everything</a></form>"""
    files = ""
    if client and name == "mlro":
        closed = [n for n in dict.fromkeys(e["review"] for e in found if e["review"]) if decisions.is_closed(store.decisions(n))]
        files = "".join(f'<li>{escape(client)}, review {n}: <a href="/record/{n}/pdf">Save as PDF</a></li>' for n in closed)
        files = f"<p>Finished reviews of this client:</p><ul>{files}</ul>" if files else ""
    if not left:
        return page("Record", alert(_changed(store)) + form + files + "<p>No entry matches.</p>")
    more = ""
    if len(left) > MOST:
        address = "/record?" + urlencode({"client": client, "who": who, "from": first, "to": last, "before": left[MOST - 1]["id"]})
        more = f'<p><a href="{escape(address)}">Older entries</a></p>'
    return page("Record", f"""{alert(_changed(store))}{form}{files}<p>{len(found)} {'entry' if len(found) == 1 else 'entries'}, the newest first. Nobody can change or delete an entry in this app.</p>
<div class=wide><table class="list record"><thead><tr><th>Entry</th><th>Time</th><th>Client</th><th>Step</th><th>Done by</th><th>What it used</th><th>Result</th><th>Company documents</th></tr></thead><tbody>
{"".join(map(_row, left[:MOST]))}</table></div>{more}""")


def _evidence(e):
    name = e["file"].rsplit("/", 1)[-1]
    if e["source"] == "document":
        name = f"Document {name}, version {e['version']}"
    return f"{name}: “{e['line']}”" if e["line"] is not None else f"{name}: {e['why']}"


def review_pdf(row, client_name, store):
    """The PDF of one finished review."""
    state, made = row["state"], store.decisions(row["id"])
    lines = [("text", state["overview"]), ("text", f"Status: {decisions.status(state, made)}"), ("text", f"Rating: {state['fixed']['rating']}"),
             ("text", f"Suggested by the agent, with {state['model']}. Started by {row['started_by']}."), ("heading", "Report")]
    if _changed(store):
        lines.insert(0, ("strong", _changed(store)))
    for part in state["report"]:
        lines.append(("strong", f"{part['number']}. {part['title']}"))
        for line in part["lines"]:
            lines.append(("text", line["text"]))
            if line["text"] != line["finding"]:
                lines.append(("more", f"The finding: {line['finding']}"))
            lines += [("more", _evidence(e)) for e in line["evidence"]]
        if not part["lines"]:
            lines.append(("text", "See the decision below."))
    lines.append(("heading", "Decision"))
    if state.get("conditions"):
        lines.append(("text", approval.in_words(state)))
        lines += [("more", f"Condition {c['number']}: {c['text']} {({True: 'Met', False: 'Not met'}).get(c['met'], 'Not checked')}") for c in state["conditions"]]
    for d in made:
        due = f" The next review is due on {checks.day(date.fromisoformat(d['next_review']))}." if d["next_review"] else ""
        lines += [("strong", f"{d['choice']}, by {d['who']}, on {checks.day(date.fromisoformat(d['day']))}.{due}"), ("text", f"Reason: {d['reason']}")]
        lines += [("more", decisions.in_line(finding, note)) for finding, note in d["notes"].items()]
    lines.append(("heading", "Steps taken"))
    for e in store.record(row["client"], row["id"]):
        at = datetime.fromisoformat(e["at"])
        lines.append(("strong", f"{f'{e["number"]}. ' if e['number'] else ''}{e['step']}"))
        lines.append(("text", f"Entry {e['id']}, {checks.day(at.date())} at {at:%H:%M:%S}. Done by: {e['who']}" + (f", with {e['model']}" if e.get("answers") else "")))
        lines += [("more", f"{label}: {text}") for label, text in (("What it used", in_words(e.get("input", ""))), ("Result", result_of(e)), ("Company documents", _documents(e))) if text]
    return pdf.make(f"{row['client']}, {client_name}: review {row['id']}", lines, MADE_UP)
