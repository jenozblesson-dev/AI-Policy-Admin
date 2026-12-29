"""The source of wealth. The agent prepares the facts, and a person judges. The AI model never judges here.

A judgement is kept for the next review, until the client's words or the evidence papers change, or the amount goes up by more than 10%.
"""
import hashlib

from app import rules

EVIDENCE = "Source of wealth evidence"
JUDGEMENTS = ("Clear", "Partly clear", "Unclear")
NOT_ENOUGH = "Not enough information"
AT_THE_LAST_REVIEW = "a person at the last review"  # client-records.xlsx holds no name


def _nothing_told(client):
    return not client["wealth"] or client["wealth"].lower().startswith("not given") or client["amount"] is None


def code(client, content):
    """A code that changes when the client's words or an evidence paper changes. content gives the bytes of a file. A paper that a person must still check does not count."""
    papers = sorted(hashlib.sha256(content(p["file"])).hexdigest() for p in client["papers"] if p["kind"] == EVIDENCE and not p.get("unread"))
    return hashlib.sha256("\n".join([client["wealth"] or "", *papers]).encode()).hexdigest()


def _much_higher(amount, judged_for):
    """True from more than 10% above the amount at the time of the judgement. A lower amount never asks for a new judgement."""
    return amount * 100 > judged_for * (100 + rules.value("wealth_amount_up_percent"))


def judged(client, content, store):
    """The judgement that a person made in an earlier review. judgement is None when a person must judge now."""
    if _nothing_told(client):
        return {"judgement": NOT_ENOUGH, "reason": "The client has not told us the amount or the source yet.", "by": None, "on": None, "kept": False}
    now, held = code(client, content), store.kept_judgement(client["id"])
    if held is None and client.get("judged") in JUDGEMENTS and client["last_review"]:  # the first time, it comes from the client records
        held = {"code": now, "judgement": client["judged"], "reason": None, "by": AT_THE_LAST_REVIEW, "on": client["last_review"].isoformat(), "amount": client["amount"]}
        store.keep_judgement(client["id"], held)
    if held is None or held["code"] != now or _much_higher(client["amount"], held["amount"]):
        return {"judgement": None, "reason": None, "by": None, "on": None, "kept": False}
    return {name: held[name] for name in ("judgement", "reason", "by", "on", "amount")} | {"kept": True}


def waits(state):
    """True while a review waits for a person who judges the source of wealth."""
    return bool(state.get("wealth")) and state["wealth"]["judgement"] is None


def to_keep(state):
    """What stays for the next review when this one is decided, or None. Only a judgement of a person counts."""
    source = state["wealth"]
    if not source or not source.get("by") or not state.get("wealth_code"):
        return None
    return {"code": state["wealth_code"]} | {name: source[name] for name in ("judgement", "reason", "by", "on", "amount")}  # the amount at the time of the judgement, not of today


def facts(client, readings):
    """What the person who judges needs: the words, the amount, the jobs, and every amount and date on each evidence paper."""
    papers = []
    for r in readings:
        if r["kind"] == EVIDENCE:
            found = r["details"] or {}
            papers.append({"paper": r["paper"], "file": r["file"], "title": found.get("title"), "amounts": found.get("amounts", []), "dates": found.get("dates", []),
                           "problem": "was read by a person" if r.get("read_by") else "could not be read by the agent" if r["error"] else None})
    return {"words": client["wealth"], "amount": client["amount"], "papers": papers, "jobs": [{"name": p["name"], "role": p["role"], "job": p["job"]} for p in client["people"]]}
