"""Automatic approval. Fixed rules check the 7 conditions. The words of the AI model are never used here.

met is True, False, or None when the review stopped before the agent could look at it. Only 7 times True leads to an approval.
"""
from app import checks, compare, decisions, llm, report, rules
from app.store import AUTO, BY_ITSELF

ALL_MET = "Approved automatically. All 7 conditions were met."
OFF = "Automatic approval is off, so a person must decide."
RULES = {1: ("The client has been reviewed before, and the last decision was an approval.", "The client has been reviewed before"),
         2: ("The rating is Standard and has not changed since the last review.", "The rating is Standard and has not changed"),
         3: ("No paper or detail is missing, expired or different from our record.", "No paper or detail was missing"),
         4: ("No linked person or company has a similar name on the sanctions list or the PEP list.", "No linked person or company has a similar name"),
         5: ("A person judged the source of wealth Clear in an earlier review, the client's words and evidence papers have not changed since, and the amount is not more than 10% higher.", "The source of wealth is clear"),
         6: ("The product is allowed, there is no second record and no order in a note or paper, and the registers show an active company or permission.", "The product is allowed"),
         7: ("The agent finished every step, and no extra step added a finding or a question. No paper that the review rests on was read by a person in the place of the agent.",
             "The agent finished every step")}


def _active(status):
    return status is not None and status.strip().lower() == "active"


def _group(paper):
    return "Photo ID" if paper["kind"] in rules.value("photo_id") else paper["kind"]


def _rests_on_a_person(client):
    """Is there a paper that only a person has read? It counts no longer when the agent could read a newer one of the same person and kind."""
    return any(p.get("read_by") and not any(not o.get("read_by") and (o["person"], _group(o)) == (p["person"], _group(p)) and checks.problem(o) is None for o in client["papers"])
               for p in client["papers"])


def _found(client, state, last_choice):
    """For each condition whether it is met. last_choice is the last choice about this client, of a person or of these rules."""
    fixed, readings = state["fixed"], state["readings"]
    stopped, on_hold = bool(fixed["stop"]), fixed["rating"] == "On hold"
    approved_last = last_choice is None or last_choice["status"] in decisions.APPROVALS
    return {
        1: client["last_review"] is not None and approved_last,
        2: fixed["rating"] == "Standard" and client["last_rating"] == "Standard" and not fixed["changed"],
        3: None if stopped else not fixed["missing"] and not state["differences"],
        4: None if stopped else not state["matches"],
        5: None if stopped or on_hold else bool(state["wealth"].get("kept")) and state["wealth"]["judgement"] == "Clear",
        6: (not stopped and not state["second"] and state["note_gives_order"] is False and not any(r["orders"] for r in readings)
            and (client["kind"] != "Company" or _active(compare.company_status(readings))) and (not client["regulated"] or _active(compare.permission(readings)))),
        7: None if stopped or on_hold else (set(range(1, 9)) <= set(state["done"]) and not any(r["error"] for r in readings) and not _rests_on_a_person(client)
                                            and not any(e["finding"] or e["step"] == "E" or e["found"] == llm.NOT_FINISHED for e in state["extras"]))}


def conditions(client, state, last_choice, library):
    """The 7 conditions, each with the rule and with the lines of the report that show it."""
    met, parts = _found(client, state, last_choice), {part["number"]: part["lines"] for part in state["report"]}
    proof = {1: parts[2], 2: [line for line in parts[5] if line["finding"].startswith(("Rating", "The rating"))], 3: parts[3], 4: parts[4],
             5: [line for line in parts[5] if line["finding"].startswith("Source of wealth: ")], 6: parts[7], 7: []}
    return [{"number": n, "text": text, "met": met[n], "evidence": [e for line in proof[n] for e in line["evidence"]] + [library.quote("26", rule)]} for n, (text, rule) in RULES.items()]


def all_met(found):
    """found is the list of conditions of one review. Only 7 times True counts."""
    return len(found) == 7 and all(c["met"] is True for c in found)


def finish(number, store):
    """Approves a finished review when every condition is met and the switch is on. Returns True when it did."""
    row = store.review(number)
    state = row["state"]
    if row["started_by"] == BY_ITSELF or store.case(row["client"]):  # a person always decides about a case from New clients
        return False
    if not state.get("automatic") or not all_met(state.get("conditions", [])):
        return False
    if decisions.cannot_approve(state) or decisions.to_settle(state):  # a second look by the rules for a person, which must always agree
        return False
    due = checks.months_before(rules.TODAY, -rules.value("review_months")["Standard"])
    return store.save_decision(number, 0, 0, {
        "client": row["client"], "day": rules.TODAY.isoformat(), "choice": "Approve automatically", "status": AUTO, "who": "Fixed rules", "reason": ALL_MET, "notes": {},
        "rating": state["fixed"]["rating"], "next_review": due.isoformat(), "record": state["record"], "matches": []})


def in_words(state):
    """Why the review was not approved automatically, or that it was."""
    found = state.get("conditions")
    if not found:
        return ""
    wrong = [str(c["number"]) for c in found if c["met"] is False]
    if not wrong:
        return ALL_MET if state["automatic"] else OFF
    return (f"Not approved automatically. This condition was not met: {wrong[0]}." if len(wrong) == 1
            else f"Not approved automatically. These conditions were not met: {', '.join(wrong[:-1])} and {wrong[-1]}.")
