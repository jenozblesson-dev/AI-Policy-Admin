"""A person judges the source of wealth. An approver corrects a name match, that judgement, or a finding.

What the agent suggested, and what the first person judged, stays in the review and in the record. Fixed rules work out the points, the rating and the approver again.
"""
import copy

from datetime import datetime

from app import approval, checks, compare, decisions, newpapers, reading, records, report, review, rules, screening, wealth

FALSE, CONFIRMED, NOT_RIGHT = "false match", "confirmed match", "not right"
WRITE_PAPER = "Write the name and the date that are on the paper."
RECORD_CHANGED = "The client's record has changed since this review. Start a new review."


def cannot_mark(name, row, mlro_away, on_list):
    """Why this person cannot settle a match, or None. A PEP match can be settled by each AML role, and a sanctions match only in the MLRO's place."""
    approver = "MLRO" if on_list == "Sanctions" else "AML Analyst"
    return decisions.cannot_decide(name, row | {"state": {"fixed": {"approver": approver}, "judged_by": row["state"].get("judged_by")}}, mlro_away)


def _place(what, count):
    """The number in "match:0", when there is such an item."""
    number = what.split(":")[1]
    if not number.isdecimal() or int(number) >= count:
        raise decisions.NotPossible
    return int(number)


def _read_by(paper, kind, typed, who, reason, agent):
    """The paper with what the approver typed. Fixed rules check the name and the date afterwards, like those of every other paper."""
    name, day = " ".join(typed.get("name", "").split())[:200], reading.as_date(typed.get("day", ""))
    photo = kind in rules.value("photo_id")
    if not name or (day is None and (photo or kind in rules.value("papers_months"))):
        raise decisions.NotComplete(WRITE_PAPER)
    found = f"{kind}, name {name}" + (f", {'expiry date' if photo else 'date'} {checks.day(day)}" if day else "")
    return {key: paper[key] for key in ("client", "person", "file")} | {"kind": kind, "issued": None if photo else day, "expires": day if photo else None, "read_by": {
        "by": who, "at": datetime.now().isoformat(timespec="seconds"), "because": reason if reason.endswith(".") else reason + ".", "name": name, "found": found, "agent": agent}}


def change(store, source, number, seen, account, what, to, reason, typed=None):
    """Saves one correction. typed has the name and the date of a paper that the agent could not read. Returns True when the agent must go on with the review, because a sanctions match was false."""
    row, who, reason = store.review(number), decisions.shown(account), reason.strip()
    state = copy.deepcopy(row["state"])
    kind, on_list = what.split(":")[0], None
    if kind == "match" and ":" in what:
        item = state["matches"][_place(what, len(state["matches"]))]
        on_list, name, old, allowed = item["list"], f"{item['who']} and {item['id']}", item["suggestion"], (FALSE, CONFIRMED)
    elif what == "wealth" and state["wealth"] and state["wealth"]["judgement"] != wealth.NOT_ENOUGH:
        name, old, allowed = "source of wealth", state["wealth"]["judgement"], wealth.JUDGEMENTS
    elif kind == "finding" and ":" in what:
        findings = decisions.to_settle(state)
        name, old, allowed = findings[_place(what, len(findings))], "a finding", (NOT_RIGHT,)
    elif kind == "paper" and ":" in what:
        unread = state.get("unread", [])[_place(what, len(state.get("unread", [])))]
        if unread["unread"]["choices"] != len(store.decisions(number)):  # the approver asked for a better paper
            raise decisions.NotPossible
        name, old, allowed = unread["label"], "not read by the agent", unread["kinds"]
    else:
        raise decisions.NotPossible
    if to not in allowed or to == old:
        raise decisions.NotPossible

    judging = kind == "wealth" and old is None  # the review waits for this, and anything else is a correction

    def refuse(why):
        store.note(row["client"], number, "Decision refused", who, {"input": {"change": name, "to": to}, "result": why})
        raise decisions.Refused(why)

    if why := decisions.outdated(store, row):
        refuse(why)
    if why := (cannot_mark(account["name"], row, store.mlro_away(), on_list) if on_list else decisions.cannot_judge(account["name"], row) if judging
               else decisions.cannot_decide(account["name"], row, store.mlro_away())):
        refuse(why)
    made = store.decisions(number)
    if decisions.is_closed(made):
        refuse(decisions.DECIDED)
    if len(state["changes"]) != seen:
        refuse(decisions.CHANGED)
    if not 10 <= len(reason) <= 500:
        raise decisions.NotComplete(decisions.WRITE_REASON)
    work = review.Work(row["client"], source, store, lambda *question: "")  # no question goes to the model here
    if work.record != state["record"]:
        refuse(RECORD_CHANGED)
    paper = None
    if kind == "paper":
        found = next(r for r in state["readings"] if r["paper"] == unread["id"])
        paper = {"id": newpapers.next_number(store)} | _read_by(unread, to, typed or {}, who, reason, found["error"])
        state["unread"].remove(unread)
        work.client = work.client | {"papers": work.client["papers"] + [paper]}
        found.update(paper=paper["id"], kind=to, error=None, read_by=paper["read_by"])
        state["differences"] += compare.differences(work.client, [found])
    work.client = review.with_unread(work.client, state, len(made))

    if state["wealth"] and kind == "paper":
        review.prepare_facts(state, work)
    if kind != "paper" and not wealth.waits(state):
        state.setdefault("agent", {"rating": state["fixed"]["rating"], "total": state["fixed"]["total"]})
    note = {"by": who, "because": reason, "was": old}
    mark = None
    if kind == "match":
        item.update(note | {"was": item.get("was", old), "suggestion": to})
        entry = next(e for e in work.listed if e["id"] == item["id"])
        mark = {"client": row["client"], "who": item["who"], "entry": item["id"], "result": to, "by": who, "reason": reason, "was": item["was"],
                "record": work.record, "entry_code": records.fingerprint(entry)}
    elif kind == "wealth":
        first = state["wealth"].get("was") or {part: state["wealth"].get(part) for part in ("judgement", "reason", "by", "on")}
        state["wealth"] = {"judgement": to, "reason": reason, "by": who, "on": rules.TODAY.isoformat(), "amount": work.client["amount"], "kept": False} | ({} if judging else {"was": first})
        state.pop("new_wealth_paper", None)  # this person has seen the paper
        if judging:
            state["judged_by"] = account["name"]
    old = old or "not judged yet"
    state["changes"].append({"what": name, "kind": kind, "from": old, "to": to, "by": who, "because": reason})

    goes_on = state["wealth"] is None and not screening.result(state["matches"])["sanctions"]
    if goes_on:
        state["done"], state["not_done"] = [n for n in state["done"] if n < 6], {}
    else:
        review.settle_again(state, work)
        report.rebuild(work.client, work.clients, state, work.library)
        if judging:
            state["conditions"] = approval.conditions(work.client, state, store.last_choice(row["client"]), work.library)
    if kind == "paper" and state["fixed"]["missing"]:  # for example, the date that the approver typed is too old
        state.pop("complete_after", None)
    fixed = state["fixed"]
    result = {"the agent goes on from step": 6} if goes_on else {"points": fixed["points"], "total": fixed["total"], "rating": fixed["rating"], "approver": fixed["approver"]}
    status = "Agent working" if goes_on else "On hold" if fixed["rating"] == "On hold" else decisions.status(state, made)
    if not store.save_change(number, seen, len(made), state, not goes_on, status, None if goes_on else fixed["approver"], "Paper read by a person" if paper else "Source of wealth judged by a person" if judging else f"Changed by a person: {name}", who,
                             {"input": {"from": old, "to": to, "reason": reason} | ({"paper": name, "read": paper["read_by"]["found"], "the agent said": paper["read_by"]["agent"]} if paper else {}), "result": result, "documents": {n: d["version"] for n, d in rules.load()["documents"].items()}},
                             mark, kind == "wealth", paper):
        refuse(decisions.CHANGED)
    return goes_on
