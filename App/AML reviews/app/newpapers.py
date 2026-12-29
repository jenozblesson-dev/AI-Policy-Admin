"""New Business adds a missing paper.

The AI model reads only the new paper. Fixed rules check the kind of paper, the name and the dates, and then work out the review again.
"""
import copy
import io

from app import checks, compare, decisions, llm, newclients, orders, reading, records, report, review, rules, screening, wealth
from app.store import ADDED

MOST_BYTES = 20 * 1024 * 1024
ACCEPTED = "Thank you. The paper is right, and it is off the list."
CHECKED_BY_A_PERSON = "Thank you. The agent could not read this paper well enough, so the AML team will check it."
NOT_SURE = "The agent is not sure which kind of paper this is. A person must check it."
NOT_A_PDF = "Choose one PDF of up to 20 MB."
NO_TEXT = "No text could be read from this file."
NOT_RUNNING = "The AI model is not running. The paper has not been checked."


def _open_review(store, client_id):
    """The review that can still get a paper, or None: it is finished, and nobody has closed it."""
    row = store.last_review(client_id, finished=False)
    return row if row and not decisions.is_closed(store.decisions(row["id"])) else None


def _missing(client, state, choices):
    """What this review still needs. Nothing for a review on hold, because New Business must not see that there is a match."""
    if not state["fixed"] or state["fixed"]["rating"] == "On hold":
        return []
    client = review.with_unread(client, state, choices)
    return [m | {"label": f"{m['who']}: {m['what']}" if m["who"] else m["what"]} for m in report.missing_items(client, state["fixed"], screening.result(state["matches"])["pep"])]


def needed(store, client):
    """None when no review of this client is open. Otherwise the missing papers and details, and an empty list means that the case is with the AML team."""
    row = _open_review(store, client["id"])
    if row is None or client.get("case"):
        return None
    return _missing(client, row["state"], len(store.decisions(row["id"]))) if row["finished"] else []


def waiting(store, source):
    """Each client with an open review, with what it needs."""
    closed, added = store.closed(), store.added_papers()
    clients = [records.after_decision(c, closed, added) for c in newclients.everybody(source.records, store) if not c.get("case")]  # New clients asks for papers itself
    return [(client, missing) for client in clients if (missing := needed(store, client)) is not None]


def _name_problem(client, wanted, kind, details, text):
    """The name that we expect, when it is not on the paper."""
    if wanted["person"]:
        return None if compare.same_name(details["name"]["value"] or "", wanted["who"] or "") else wanted["who"] or "known in our record"
    found = details.get("company") or details.get("trust")
    if found:
        return None if compare.same_name(found["value"] or "", client["name"]) else client["name"]
    names = [client["name"]] + ([p["name"] for p in client["people"] if p["name"]] if kind == wealth.EVIDENCE else [])
    return None if any(reading.flat(name) in reading.flat(text) for name in names) else client["name"]


def _date_problem(paper):
    """Why the dates are not right, in the words of section 6, or None."""
    if checks.problem(paper) is None:
        return None
    name = paper["kind"].lower()
    if paper["kind"] in rules.value("photo_id"):
        return f"This {name} expired on {checks.day(paper['expires'])}." if paper["expires"] else f"This {name} has no expiry date."
    return f"This paper is more than {rules.value('papers_months')[paper['kind']]} months old." if paper["issued"] else "This paper has no date."


def _date(details, name):
    value = (details.get(name) or {}).get("value")
    return reading.as_date(value) if value else None


def _checked(client, wanted, content, ask):
    """Reads the new paper. Returns (paper, reading, None) when it can be used, and (None, None, why) when it is refused.

    The reading has an error when the agent could not tell the kind or read the details. Then the paper is not refused, and a person checks it."""
    def for_a_person(why):
        paper = {"client": client["id"], "person": wanted["person"], "kind": wanted["kinds"][0], "issued": None, "expires": None}
        return paper, {"details": None, "orders": orders.plain(text), "error": why, "problems": []}, None

    if len(content) > MOST_BYTES or not content.startswith(b"%PDF-"):
        return None, None, NOT_A_PDF
    try:
        text = reading.text_of(io.BytesIO(content))
    except Exception:  # a broken or locked file can fail in many ways
        text = ""
    if not text.strip():
        return None, None, NO_TEXT
    try:
        kind = reading.kind_of(text, ask)
    except llm.NotFinished:
        kind = reading.OTHER
    if kind == reading.OTHER:
        return for_a_person(NOT_SURE)
    if kind not in wanted["kinds"]:
        return None, None, f"This is not the right paper. Needed: {wanted['what']}."
    found = reading.read_text(text, kind, ask)
    if found["error"]:
        return for_a_person(found["error"])
    details = found["details"]
    if name := _name_problem(client, wanted, kind, details, text):
        return None, None, f"The name on this paper is not {name}."
    paper = {"client": client["id"], "person": wanted["person"], "kind": kind, "issued": _date(details, "issued") or _date(details, "date"), "expires": _date(details, "expires")}
    return (None, None, why) if (why := _date_problem(paper)) else (paper, found, None)


def next_number(store):
    return f"N{sum(map(len, store.added_papers().values())) + 1:04}"


def add(store, source, client_id, account, label, content, ask=llm.ask):
    """Checks one new paper, uses it in the open review and returns what New Business must know. A wrong paper raises decisions.Refused with the reason."""
    work, row = review.Work(client_id, source, store, ask), _open_review(store, client_id)
    wanted = next((m for m in _missing(work.client, row["state"], len(store.decisions(row["id"]))) if m["label"] == label and m.get("kinds")), None) if row and row["finished"] and not work.client.get("case") else None
    if wanted is None:
        raise decisions.NotPossible
    who = decisions.shown(account)
    try:
        paper, found, why = _checked(work.client, wanted, content, work.ask)
    except OSError:  # Ollama was closed in the meantime
        raise decisions.Refused(NOT_RUNNING)
    if why:
        store.note(client_id, row["id"], "Paper refused", who, {"input": {"paper": label}, "result": why, "model": llm.MODEL, "answers": work.answers})
        raise decisions.Refused(why)

    row = store.review(row["id"])  # somebody may have worked on the review while the agent was reading
    state, made = copy.deepcopy(row["state"]), store.decisions(row["id"])
    unread = found["error"] is not None
    if unread:  # kept in this review only, so that no later review or nightly check counts a paper without its kind and dates
        number = f"U{row['id']}-{len(state['changes']) + 1}"
        paper = {"id": number, **paper, "file": f"{ADDED}/{number} {client_id} paper to check.pdf", "unread": {"choices": len(made)}, "label": label, "kinds": wanted["kinds"]}
        state.setdefault("unread", []).append(paper)
    else:
        number = next_number(store)
        paper = {"id": number, **paper, "file": f"{ADDED}/{number} {client_id} {paper['kind']}.pdf"}
        work.client = work.client | {"papers": work.client["papers"] + [paper]}
    work.client = review.with_unread(work.client, state, len(made))
    reading_of_it = {"paper": paper["id"], "file": paper["file"], "kind": paper["kind"], "person": paper["person"], **found}
    state["readings"].append(reading_of_it)
    state["differences"] += compare.differences(work.client, [reading_of_it])
    state["changes"].append({"what": label, "kind": "paper", "from": "missing", "to": "added", "by": who, "because": ""})
    work.new[paper["file"]] = content
    if state["wealth"]:
        review.prepare_facts(state, work)
    if paper["kind"] == wealth.EVIDENCE and state["wealth"] and not wealth.waits(state):
        state["new_wealth_paper"] = paper["file"]  # nobody judges again, so the report tells the approver to read it
    review.settle_again(state, work)
    report.rebuild(work.client, work.clients, state, work.library)
    if not state["fixed"]["missing"]:
        state["complete_after"] = len(made)  # the choices so far. "Ask for more information" is answered
    file = store.file.parent / paper["file"]
    file.parent.mkdir(exist_ok=True)
    with open(file, "xb") as out:  # never over another paper
        out.write(content)
    saved = False
    try:
        saved = store.save_change(row["id"], len(row["state"]["changes"]), len(made), state, True, decisions.status(state, made), state["fixed"]["approver"], "Paper added for a person to check" if unread else "Paper added", who, {
            "input": {"paper": label, "file": paper["file"]}, "model": llm.MODEL, "answers": work.answers, "documents": {n: d["version"] for n, d in rules.load()["documents"].items()},
            "result": {"kind": found["error"] if unread else paper["kind"], "still missing": state["fixed"]["missing"] or "Nothing", "orders": found["orders"]}}, paper=None if unread else paper)
    finally:
        if not saved:
            file.unlink()
    if not saved:
        raise decisions.Refused(decisions.CHANGED)
    return CHECKED_BY_A_PERSON if unread else ACCEPTED
