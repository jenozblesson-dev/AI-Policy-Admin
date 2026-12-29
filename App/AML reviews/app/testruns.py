"""Runs every client of a folder on a separate copy, and marks the results with the answer file.

The answer file is opened only here, and only after the last review of the run has ended. The agent never gets it.
"""
import json
import re
import statistics
from collections import Counter
from datetime import datetime
from pathlib import Path

import openpyxl

from app import approval, corrections, llm, reading, records, review, wealth
from app.store import Store

PARTS = ["Product and second record", "Level of checks", "Missing and expired", "Screening", "Points, rating and approver", "Waiting for a judgement",
         "Automatic approval", "Reading the papers", "Source of wealth facts"]
OLD_PART = "Source of wealth"  # the AI model judged it itself until 26 December 2026. It stays in the reports of those runs
IN_PLACE_OF_A_PERSON = {"name": "test run", "person": "The right answer, in the place of a person"}
POINT_COLUMNS = {"Client type": "Client type points", "Country": "Country points", "Source of wealth": "Wealth points",
                 "How we met the client": "How met points", "Amount": "Amount points"}


def _now():
    return datetime.now().isoformat(timespec="milliseconds")


def _save(run, runs):
    folder = Path(runs) / run["name"]
    folder.mkdir(parents=True, exist_ok=True)
    new = folder / "run.new"
    new.write_text(json.dumps(run, ensure_ascii=False, indent=1), encoding="utf-8")
    new.replace(folder / "run.json")


def load(name, runs):
    file = Path(runs) / Path(name).name / "run.json"
    return json.loads(file.read_text(encoding="utf-8")) if file.exists() else None


def all_runs(runs):
    return sorted((p.parent.name for p in Path(runs).glob("*/run.json")), reverse=True)


def start(folder, answers, runs, only=None):
    folder = Path(folder)
    for name in ("client-records.xlsx", "screening-lists.xlsx", answers):
        if not (folder / name).is_file():
            raise ValueError(f"The file {name} is not in this folder.")
    clients = [c["id"] for c in records.load(folder / "client-records.xlsx") if only is None or c["id"] in only]
    run = {"name": datetime.now().strftime("%Y-%m-%d %H-%M-%S"), "folder": str(folder), "answers": answers, "model": llm.MODEL, "started": _now(),
           "clients": clients, "results": {}, "answers_opened": None, "marks": [], "left_out": [], "too_early": [], "times": None, "error": None}
    _save(run, runs)
    return run["name"]


def work(name, runs, library, ask=llm.ask):
    """Reviews the clients one by one. Then it opens the answers, puts in the judgements that the reviews wait for, and marks each client.

    The working copy of the results stays in the folder of this run."""
    run = load(name, runs)
    try:
        folder = Path(run["folder"])
        clients = records.load(folder / "client-records.xlsx")
        source = review.Source(folder / "client-records.xlsx", folder / "screening-lists.xlsx", folder, Path(library))
        store = Store(Path(runs) / name / "aml.db")  # a separate copy, so the Work list does not change
        for client in clients:
            if client["id"] in run["clients"] and client["id"] not in run["results"]:
                state = review.go_on(review.start(client["id"], store, "Test run"), source, store, ask)
                before = {name: state["fixed"][name] for name in ("points", "total", "rating", "approver")} if wealth.waits(state) else None
                run["results"][client["id"]] = review.finish_for_marking(state, source, store, ask) | {"waited": before}
                _save(run, runs)
        seconds = [r["seconds"] for r in run["results"].values()]
        run["times"] = {"middle": round(statistics.median(seconds), 1), "longest": max(seconds)}
        run["answers_opened"] = _now()
        answers = _answers(run)
        run["left_out"] = [f"{c['id']}: {p['id']}" for c in clients if c["id"] in run["results"] for p in c["papers"]
                           if p["kind"] == wealth.EVIDENCE and p["id"] not in [f["paper"] for f in run["results"][c["id"]]["facts"]["papers"]]]
        run["too_early"] = [client for client, result in run["results"].items() if result["waited"] and _rated(result["waited"])]
        for client, result in run["results"].items():
            right = answers["Client answers"][client]["Source of wealth"]
            if result["waited"] and right in wealth.JUDGEMENTS:
                put_in_judgement(client, right, source, store)
                run["results"][client] = result | store.last_review(client)["state"]
        run["marks"] = _mark_all(run, clients, answers)
    except Exception as error:  # the page must show why a run stopped
        run["error"] = f"The run stopped: {type(error).__name__}: {error}"
        _save(run, runs)
        raise
    _save(run, runs)


def put_in_judgement(client, judgement, source, store):
    """The right judgement in the place of a person, for a review that waits. The record says that a test did it."""
    row = store.last_review(client)
    corrections.change(store, source, row["id"], len(row["state"]["changes"]), IN_PLACE_OF_A_PERSON, "wealth", judgement, "Put in by the test, from the answer file.")


def _rated(before):
    """True when a review showed something before a person had judged the source of wealth."""
    return before["points"] is not None or before["total"] is not None or before["rating"] != "Cannot rate yet" or before["approver"] is not None


def _rows(book, sheet):
    values = book[sheet].iter_rows(values_only=True)
    headings = next(values)
    return [dict(zip(headings, row)) for row in values if row[0]]


def _list(text):
    return sorted(x for x in (text or "").split("; ") if x and x != "None")


def _show(value):
    if isinstance(value, (list, tuple)):
        return "; ".join(map(str, value)) or "None"
    return "None" if value is None else str(value)


def _reading(result, expected):
    """Right when every paper was read, and the differences are the expected ones. The names, numbers and dates of the
    expected text must be in what the agent reported."""
    unread = [f"{r['paper']}: {r['error']}" for r in result["readings"] if r["error"]]
    ours = [d["text"] for d in result["differences"]]
    if expected in (None, "None"):
        return not unread and not ours, unread + ours
    text = " ".join(ours).lower()
    needed = re.findall(r"\d+ [A-Z][a-z]+ \d{4}|\d+%", expected) + ([expected.split(":")[0]] if ":" in expected else [])
    return not unread and bool(ours) and all(n.lower() in text for n in needed), unread + ours


def automatic_mark(expected, conditions):
    """Expected, what the rules said, and whether it is right. Only a "Yes" that should be "No" is a mistake: a clean client that goes to a person is safe."""
    ours = "Yes" if approval.all_met(conditions) else "No. Conditions not met: " + (", ".join(str(c["number"]) for c in conditions if c["met"] is False) or "not known")
    return expected, ours, not (ours == "Yes" and expected != "Yes")


def automatic(run):
    """The clients that were approved automatically and should be, the ones approved by mistake, and the clean ones that went to a person."""
    marks = [(m["client"], m["expected"] == "Yes", m["ours"] == "Yes") for m in run["marks"] if m["part"] == "Automatic approval"]
    return {"right": [c for c, expected, ours in marks if expected and ours], "by mistake": [c for c, expected, ours in marks if ours and not expected],
            "to a person": [c for c, expected, ours in marks if expected and not ours]}


def _values(facts):
    """The amounts and the dates of one evidence paper, without their labels."""
    return Counter(reading.as_amount(a["value"]) for a in facts["amounts"]), Counter(reading.as_date(d["value"]) for d in facts["dates"])


def _expected_values(row):
    """The same from a row of the sheet "Wealth facts", such as "Sale price: 38,000 pounds; Fee: 200 pounds"."""
    amounts, dates = ([x.rsplit(": ", 1)[-1] for x in _list(row[name])] for name in ("Amounts on the paper", "Dates on the paper"))
    return Counter(map(reading.as_amount, amounts)), Counter(map(reading.as_date, dates))


def facts_mark(client, facts, rows):
    """rows are the evidence papers of this client in the answer file. A client without one is right when the words are exact and no paper is shown."""
    words = f"{client['wealth'] or 'No words'} "
    expected = words + (" ".join(f"{r['Document ID']}: {r['Amounts on the paper']}; {r['Dates on the paper']}." for r in rows) or "No evidence paper is held.")
    if not facts:
        return expected, "No facts", False
    papers = {p["paper"]: p for p in facts["papers"]}
    shown = " ".join(f"{n}: {p['problem'] or '; '.join(f'{x["label"]}: {x["value"]}' for x in p['amounts'] + p['dates'])}." for n, p in papers.items())
    right = (facts["words"] == client["wealth"] and sorted(p["paper"] for p in facts["papers"]) == sorted(r["Document ID"] for r in rows)
             and all(not papers[r["Document ID"]]["problem"] and _values(papers[r["Document ID"]]) == _expected_values(r) for r in rows))
    return expected, f"{facts['words'] or 'No words'} " + (shown or "No evidence paper is held."), right


def _mark_client(client, clients, result, answer, screening_answers, wealth_facts):
    text = answer["Paper and record differ"] or ""
    permission = "Ended" if re.search(r"permission (has )?ended", text) else "Active" if client["regulated"] else None
    company = "Closed" if re.search(r"company (has )?closed|no longer active", text) else "Active" if client["kind"] == "Company" else None
    # An AI mistake counts once: the fixed rules get the right source of wealth and the right register checks
    fixed = review.fixed_results(client, clients, result["matches"], answer["Source of wealth"], permission, company)
    stopped = fixed["stop"] is not None
    second = [c for c in re.findall(r"FW\d+", answer["Next step"] or "") if c != client["id"]] if "duplicate" in (answer["Next step"] or "") else []
    expected_matches = {(s["Person"], s["List ID"]): s["Suggestion"].lower() for s in screening_answers if s["Client ID"] == client["id"]}
    ours = {(m["who"], m["id"]): m["suggestion"] for m in result["matches"]}
    points = [answer[c] for c in POINT_COLUMNS.values()]
    expected_rating = [answer["Rating"], *points, answer["Who approves"]]
    our_points = [fixed["points"][name] if fixed["points"] else None for name in POINT_COLUMNS]
    our_rating = [fixed["rating"], *our_points, fixed["approver"]]
    same_approver = fixed["approver"] == (None if answer["Who approves"] in (None, "None yet") else answer["Who approves"])
    read_right, read = _reading(result, answer["Paper and record differ"])
    level = "Not checked, the review stopped" if stopped else fixed["level"]
    waits, waited = answer["Waits for a person's judgement?"], "Yes" if result["waited"] else "No"
    return {
        "Product and second record": (["Stopped" if answer["Rating"] == "Stopped" else "Allowed", *second], ["Stopped" if stopped else "Allowed", *fixed["second"]], None),
        "Level of checks": (answer["Level of checks"], level, stopped or level.split()[0] == answer["Level of checks"].replace(".", " ").split()[0]),
        "Missing and expired": (_list(answer["Missing or expired"]), sorted(fixed["missing"]), None),
        "Screening": ([f"{i} {who}: {s}" for (who, i), s in expected_matches.items()], [f"{i} {who}: {s}" for (who, i), s in ours.items()],
                      all(ours.get(k) == s for k, s in expected_matches.items()) and all(s == "false match" for k, s in ours.items() if k not in expected_matches)),
        "Points, rating and approver": (expected_rating, our_rating, expected_rating[:-1] == our_rating[:-1] and same_approver),
        "Waiting for a judgement": (waits, waited + (", but the report already showed points, a rating or an approver" if result["waited"] and _rated(result["waited"]) else ""), None),
        "Automatic approval": automatic_mark(answer["Approved automatically?"], result["conditions"]),
        "Reading the papers": (answer["Paper and record differ"], read, read_right),
        "Source of wealth facts": facts_mark(client, result["facts"], [r for r in wealth_facts if r["Client ID"] == client["id"]]),
    }


def _answers(run):
    """The answer file. Only for after the last review of the run."""
    book = openpyxl.load_workbook(Path(run["folder"]) / run["answers"], read_only=True)
    try:
        return {"Client answers": {r["Client ID"]: r for r in _rows(book, "Client answers")}} | {sheet: _rows(book, sheet) for sheet in ("Screening answers", "Wealth facts")}
    finally:
        book.close()


def _mark_all(run, clients, answers):
    marks = []
    for client in clients:
        if client["id"] not in run["results"]:
            continue
        parts = _mark_client(client, clients, run["results"][client["id"]], answers["Client answers"][client["id"]], answers["Screening answers"], answers["Wealth facts"])
        for part in PARTS:
            expected, ours, right = parts[part]
            marks.append({"client": client["id"], "part": part, "expected": _show(expected), "ours": _show(ours),
                          "right": expected == ours if right is None else right, "owner": None, "reason": None})
    return marks


def decide(name, runs, client, part, owner, reason):
    """The Pass or Fail of a person. A reason is needed when it differs from what the app suggests."""
    run = load(name, runs)
    mark = next(m for m in run["marks"] if m["client"] == client and m["part"] == part)
    if owner not in ("Pass", "Fail"):
        raise ValueError("Choose Pass or Fail.")
    if (owner == "Pass") != mark["right"] and not reason.strip():
        raise ValueError("Write a reason, because your choice is different from the app's.")
    mark.update(owner=owner, reason=reason.strip() or None)
    _save(run, runs)


def passed(mark):
    return mark["right"] if mark["owner"] is None else mark["owner"] == "Pass"


def scores(run):
    """For each part: how many clients are right, and how many were marked. That choice counts."""
    return {part: (sum(passed(m) for m in run["marks"] if m["part"] == part), sum(m["part"] == part for m in run["marks"])) for part in [*PARTS, OLD_PART]
            if any(m["part"] == part for m in run["marks"])}  # a run from before a part was built does not have it


def fixed_checks(runs):
    """The saved results of C1 to C27, or None before they were run. code-tests/fixed_checks.py saves them beside the folder with the runs."""
    file = Path(runs).parent / "fixed-checks.json"
    return json.loads(file.read_text(encoding="utf-8")) if file.exists() else None


def missed_sanctions(run, folder):
    """The possible sanctions matches in the answer file that the agent did not find."""
    book = openpyxl.load_workbook(Path(folder) / run["answers"], read_only=True)
    try:
        return [(s["Client ID"], s["List ID"]) for s in _rows(book, "Screening answers")
                if s["List ID"].startswith("S") and s["Suggestion"].lower() == "possible match" and s["Client ID"] in run["results"]
                and not any(m["id"] == s["List ID"] and m["suggestion"] == "possible match" for m in run["results"][s["Client ID"]]["matches"])]
    finally:
        book.close()
