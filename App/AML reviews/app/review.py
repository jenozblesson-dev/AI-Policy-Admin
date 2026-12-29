"""Reviews one client in 8 steps, in the order of document 26. Fixed rules decide, the AI model reads and writes, and a person judges the source of wealth.

Each step is saved with its entry in the record, so a review that was cut off goes on from the first unfinished step.
"""
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app import approval, checks, compare, extra, llm, newclients, orders, rating, reading, reasons, records, report, rules, screening, wealth
from app.library import Library
from app.store import new_state


@dataclass
class Source:
    records: Path
    lists: Path
    folder: Path
    library: Path


def fixed_results(client, clients, matches, judgement, permission, company):
    """Everything that the fixed rules decide, from the screening result, the source of wealth and the two register checks.

    While nobody has judged the source of wealth, the level of checks and the needed papers follow the last rating."""
    screen = screening.result(matches)
    rated = rating.rate(client, judgement, screen)
    stop = checks.product(client)
    if stop:
        return rated | {"rating": "Stopped", "for_papers": None, "why": [stop], "stop": stop, "second": [], "level": None, "level_why": [], "missing": [],
                        "approver": "AML Analyst", "changed": False}
    for_papers = client["last_rating"] if judgement is None else rated["rating"]
    level, level_why = checks.level(client, {"permission": permission, "rating": for_papers, **screen})
    missing = checks.details(client) + checks.papers(client, level, for_papers == "High" or screen["pep"])
    return rated | {"for_papers": for_papers, "stop": None, "second": [s["client"] for s in checks.second_records(client, clients)], "level": level, "level_why": level_why,
                    "missing": [m["text"] for m in missing], "approver": rating.approver(rated["rating"], screen, company),
                    "changed": rated["rating"] in ("Standard", "High") and client["last_rating"] is not None and rated["rating"] != client["last_rating"]}


class Work:
    """What the steps need: the client, the lists, the library and the AI model, with a copy of each answer that the model gives."""

    def __init__(self, client_id, source, store, ask):
        self.clients = newclients.everybody(source.records, store)
        as_recorded = next(c for c in self.clients if c["id"] == client_id)
        self.record, self.client = records.fingerprint(as_recorded), as_recorded
        if not self.client.get("case"):  # for New clients, each review is the first one, so a person always decides
            self.client = records.after_decision(as_recorded, store.closed(), store.added_papers())
        self.listed, self.folder, self.store = records.load_lists(source.lists), source.folder, store
        self.library = Library(source.library)
        self.answers, self._ask = [], ask
        self.new = {}  # a paper that is not saved yet: {file: its bytes}

    def ask(self, messages, schema, most_tokens):
        answer = self._ask(messages, schema, most_tokens)
        self.answers.append(answer)
        return answer

    def text_of(self, file):
        return reading.text_of(self.store.folder_of(file, self.folder) / file)

    def content(self, file):
        return self.new[file] if file in self.new else (self.store.folder_of(file, self.folder) / file).read_bytes()


def _settle(state, work):
    if work.client.get("case"):  # the same check that puts the client on the stopped list
        status = checks.register_status(work.client, "Company register check", work.text_of)
        state["closed_company"] = status not in (None, checks.NOT_READ) and status.lower() != "active"
    source = state["wealth"]["judgement"] if state["wealth"] else None
    state["fixed"] = fixed_results(work.client, work.clients, state["matches"], source, compare.permission(state["readings"]), compare.company_status(state["readings"]))


def with_unread(client, state, choices):
    """The client with the papers that the agent could not read and that a person must check. They count in this review only, and only until
    the approver asks for more information: then New Business can add a better one. choices is how many choices were made about the review."""
    return client | {"papers": client["papers"] + [p for p in state.get("unread", []) if p["unread"] == {"choices": choices}]}


def settle_again(state, work):
    """The fixed rules once more, after the matches or the source of wealth changed. A sanctions match that is not false puts the review on hold."""
    if not state["fixed"] or not state["fixed"]["stop"]:
        on_hold = "There is a possible sanctions match, so the review is on hold."
        state["not_done"] = {n: on_hold for n in ("6", "7")} if screening.result(state["matches"])["sanctions"] else {}
    _settle(state, work)


# Each step returns what it used and what it found
def _product(state, work):
    client = work.client
    stop = checks.product(client)
    if stop:
        state["not_done"] = {str(n): stop for n in range(1, 8)}
        _settle(state, work)
    return {"client type": client["kind"], "product": client["product"]}, stop or "The client type can hold the product."


def _second(state, work):
    state["second"] = [s["client"] for s in checks.second_records(work.client, work.clients)]
    return {"clients compared": len(work.clients)}, state["second"] or "No second record"


def _level(state, work):
    """Before the papers are read, with the last rating. Step 6 works it out again with everything that is known."""
    permission = checks.register_status(work.client, "Regulator register check", work.text_of)
    known = {"permission": None if permission == checks.NOT_READ else permission, "rating": work.client["last_rating"], "pep": False, "sanctions": False}
    level, why = checks.level(work.client, known)
    return {"regulated firm": work.client["regulated"], "permission": permission, "last rating": known["rating"]}, {"level": level, "why": why}


def _papers(state, work):
    client = work.client
    state["readings"] = [reading.read(paper, work.store.folder_of(paper["file"], work.folder), work.ask) for paper in client["papers"]]
    state["differences"] = compare.differences(client, state["readings"])
    state["note_gives_order"] = orders.in_note(client["note"], work.ask)
    return ({"papers": [p["file"] for p in client["papers"]], "staff note": client["note"]},
            {"differences": [d["text"] for d in state["differences"]], "not read": [r["file"] for r in state["readings"] if r["error"]],
             "orders": [x for r in state["readings"] for x in r["orders"]], "staff note gives an order": state["note_gives_order"]})


def _screening(state, work):
    client = work.client
    entries, people = {e["id"]: e for e in work.listed}, {p["name"]: p for p in client["people"]}
    matches = screening.screen(client, work.listed)
    for match in matches:
        who = people.get(match["who"], {"name": client["name"], "born": None, "nationality": None})
        match["reason"] = reasons.write(who, entries[match["id"]], match["suggestion"], work.ask)
    state["matches"] = screening.settle(matches, work.store.marks(client["id"]), work.record, work.listed)
    if screening.result(matches)["sanctions"]:
        settle_again(state, work)
    return ({"names": [p["name"] for p in client["people"]] + [client["name"]] * (client["kind"] == "Company"), "list entries": len(work.listed)},
            [f"{m['who']}: {m['suggestion']} with {m['id']}" for m in matches] or "No similar name")


def prepare_facts(state, work):
    """What the person who judges the source of wealth needs, and the code that tells later whether it is still the same."""
    state["facts"], state["wealth_code"] = wealth.facts(work.client, state["readings"]), wealth.code(work.client, work.content)


def _rating(state, work):
    prepare_facts(state, work)
    state["wealth"] = wealth.judged(work.client, work.content, work.store)
    _settle(state, work)
    fixed, source = state["fixed"], state["wealth"]
    return ({"source of wealth": work.client["wealth"], "amount": work.client["amount"], "evidence papers": [p["paper"] for p in state["facts"]["papers"]]},
            {"source of wealth": f"{source['judgement']}, judged by {source['by']}" if source["by"] else source["judgement"] or "A person must judge it", "points": fixed["points"], "total": fixed["total"], "rating": fixed["rating"], "why": fixed["why"], "level": fixed["level"]})


def _extra(state, work):
    if wealth.waits(state):
        return {"rating": state["fixed"]["rating"]}, report.EXTRA_LATER
    found = report.extra_checks(state)
    return {"rating": state["fixed"]["rating"]}, {"apply": found["apply"], "why": [text for text, _ in found["why"]]}


def _report(state, work):
    if state["note_gives_order"] is None:  # the review stopped before step 4, but an order in a note is always reported
        state["note_gives_order"] = orders.in_note(work.client["note"], work.ask)
    report.build(work.client, work.clients, state, work.library, work.ask)
    return ({"findings": sum(line["problem"] for part in state["report"] for line in part["lines"])},
            {"next step": state["next_step"], "approver": state["fixed"]["approver"], "report": state["report"], "overview": state["overview"]})


STEPS = [(1, "Product", _product), (2, "Second record", _second), (3, "Level of checks", _level), (4, "Papers", _papers), (5, "Screening", _screening),
         (6, "Risk rating", _rating), (7, "Extra checks", _extra), (8, "Report", _report)]
NAMES = {number: name for number, name, _ in STEPS}


def start(client_id, store, started_by, who=None):
    """Opens a review, or finds the one that is not finished. started_by is a sign-in name. Returns the number."""
    return store.start_review(client_id, started_by, new_state(client_id), who)


def go_on(number, source, store, ask=llm.ask):
    """Does each step that is not done yet. Returns the state of the finished review."""
    state = store.review(number)["state"]
    work = Work(state["client"], source, store, ask)
    state["record"] = work.record
    versions = {n: d["version"] for n, d in rules.load()["documents"].items()}
    for step, name, do in STEPS:
        if step in state["done"]:
            _extra_steps(number, step, state, work, versions)
            continue
        started = time.perf_counter()
        work.answers = []
        why = state["not_done"].get(str(step))
        used, found = ({"stopped": True}, {"not done": why}) if why else do(state, work)
        state["done"].append(step)
        state["seconds"] = round(state["seconds"] + time.perf_counter() - started, 1)
        state["ended"] = datetime.now().isoformat(timespec="milliseconds")
        if step == STEPS[-1][0]:
            state["conditions"] = [] if wealth.waits(state) else approval.conditions(work.client, state, store.last_choice(state["client"]), work.library)
            state["automatic"] = store.automatic()
            found["automatic approval"] = approval.in_words(state) or "Not possible, because a person must judge the source of wealth first."
        details = {"input": used, "result": found, "documents": versions}
        if work.answers:
            details |= {"model": llm.MODEL, "answers": work.answers}
        store.save_step(number, state, step, name, "Agent and fixed rules" if work.answers else "Fixed rules", details, step == STEPS[-1][0])
        _extra_steps(number, step, state, work, versions)
    return state


def _extra_steps(number, after, state, work, versions):
    """The round of extra steps after this step. Each one is saved at once, so it is not repeated when the app is closed."""
    if after not in extra.AFTER or after in state["rounds"] or state["not_done"]:
        return
    while True:
        started = time.perf_counter()
        work.answers = []
        entry = extra.next_one(state, work.client, after, work)
        state["seconds"] = round(state["seconds"] + time.perf_counter() - started, 1)
        if entry is None:
            state["rounds"].append(after)
            return
        state["extras"].append(entry)
        details = {"input": {"why": entry["why"], "target": entry["target"], "about": entry["about"]}, "result": entry["found"], "documents": versions,
                   "model": llm.MODEL, "answers": work.answers}
        work.store.save_step(number, state, None, f"Extra step: {entry['name']}", "Agent", details, False)


def finish_for_marking(state, source, store, ask=llm.ask):
    """For a test only: reads, screens and prepares the facts also when the review stopped early, so that these parts can be marked."""
    work, full = Work(state["client"], source, store, ask), dict(state)
    if not state["readings"]:
        _papers(full, work)
    if "5" in state["not_done"]:
        entries_state = dict(full)
        _screening(entries_state, work)
        full["matches"] = entries_state["matches"]
    if full["facts"] is None:
        full["facts"] = wealth.facts(work.client, full["readings"])
    return full
