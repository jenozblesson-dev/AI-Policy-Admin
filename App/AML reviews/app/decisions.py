"""Who decides on a review, when it is ready, and what is saved. Fixed rules only: the agent never decides here."""
from datetime import timedelta

from app import checks, rules, wealth
from app.store import ASK, APPROVED, ASKED, AUTO, BY_ITSELF, NOT_JUDGED, REJECTED, STILL_OPEN, WAITING

ROLES = {"amlanalyst": "AML Analyst", "senioraml": "Senior AML Analyst", "mlro": "MLRO"}
CHOICES = {"approve": ("Approve", APPROVED), "reject": ("Reject", REJECTED), "ask": ("Ask for more information", ASK)}
APPROVALS = (APPROVED, AUTO)
SETS_AWAY = {"mlro", "senioraml"}

YOU_STARTED = "You started this review, so another person must decide."
YOU_JUDGED = "You judged the source of wealth, so another person must decide."
JUDGE_FIRST = "Cannot rate yet. A person must judge the source of wealth first."
NOBODY_LEFT = "You cannot judge this review, because nobody would be left to decide it. The person who started it, or the AML Analyst, can judge."
ONLY_MLRO = "Only the MLRO can decide on this review."
NOT_KNOWN = "The app does not know who started this review. Start a new one first."
CHECK_BY_ANOTHER = "You started this review, so another person must do the second check."
ONLY_MLRO_SWITCH = "Only the MLRO can switch automatic approval on or off."
DECIDED = "This review has already been decided."
CHANGED = "This review has changed since you opened it. Read it again before you decide."
NEWER = "This client has a newer review."
WRITE_REASON = "Write a reason of 10 to 500 characters."
WRITE_LINES = "Write one line for each finding, to say how it was settled."
CHOOSE = "Choose what New clients must ask for."
CLOSED_COMPANY = "This company is closed on the register, so it can't become a client."
MOST_IN_LINE = 300


class Refused(Exception):
    """The app does not allow this choice. The record keeps it."""


class NotComplete(Exception):
    """Something still has to be written. Nothing is saved."""


class NotPossible(Exception):
    """The form asked for something that the page does not offer."""


def is_closed(made):
    """made is the list of choices about one review."""
    return bool(made) and made[-1]["status"] not in STILL_OPEN


def status(state, made):
    """The status of a finished review. Once New Business added the last missing paper, the review waits for the approver again."""
    if wealth.waits(state) and not is_closed(made):
        return NOT_JUDGED
    if made and not (made[-1]["status"] == ASK and state.get("complete_after") == len(made)):
        return made[-1]["status"]
    if state["fixed"]["rating"] == "On hold":
        return "On hold"
    return ASK if state.get("judged_by") and state["fixed"]["missing"] else WAITING


def outdated(store, row):
    """Why this review no longer counts, or None."""
    newest = store.last_review(row["client"], finished=False)
    return CHANGED if newest is None else NEWER if newest["id"] != row["id"] else None


def in_line(finding, note):
    """One line of a decision, for the page and the PDF."""
    return f"{finding}: {note}" if finding == ASKED else f"{finding} Settled: {note}"


def shown(account):
    return f"{account['person']} ({account['name']})"


def cannot_decide(name, row, mlro_away):
    """Why this person cannot decide on the review, or None."""
    if row["started_by"] not in ROLES and row["started_by"] != BY_ITSELF:
        return NOT_KNOWN
    judge = row["state"].get("judged_by")  # only for a judgement that this review waited for
    if wealth.waits(row["state"]):
        return JUDGE_FIRST
    if row["started_by"] == name:
        return YOU_STARTED
    if judge == name:
        return YOU_JUDGED
    if row["state"]["fixed"]["approver"] == "MLRO" and name != "mlro" and not (name == "senioraml" and (mlro_away or "mlro" in (row["started_by"], judge))):
        return ONLY_MLRO
    return None


def cannot_judge(name, row):
    """Why this person cannot judge the source of wealth, or None. The person who started the review can, but the MLRO or the Senior AML Analyst must be left to decide."""
    return NOBODY_LEFT if {name, row["started_by"]} == SETS_AWAY else None


def cannot_approve(state):
    """Why nobody can approve the review yet, or None."""
    fixed = state["fixed"]
    if any(m["list"] == "Sanctions" and m["suggestion"] == "confirmed match" for m in state["matches"]):
        return "You cannot approve this review. There is a confirmed sanctions match. The client stays on hold."
    if state.get("closed_company"):  # only for a case from New clients: its account could never open
        return CLOSED_COMPANY
    why = [fixed["stop"]] if fixed["stop"] else []
    if fixed["missing"]:
        why.append("Still needed: " + "; ".join(text.removesuffix(" missing") for text in fixed["missing"]))
    possible = [f"{m['who']}: possible match with {m['id']}" for m in state["matches"] if m["suggestion"] == "possible match"]
    if possible:
        why.append("A person must first settle this: " + "; ".join(possible))
    if not why and fixed["rating"] not in ("Standard", "High"):
        why.append("There is no rating.")
    return "You cannot approve yet. " + ". ".join(text.removesuffix(".") for text in why) + ("." if fixed["stop"] else "") if why else None


def to_settle(state):
    """The other findings: each needs one line from the approver before the review can be approved."""
    known = {*state["fixed"]["missing"], state["fixed"]["stop"], *(c["what"] for c in state["changes"] if c["kind"] == "finding")}
    return [line["finding"] for part in state["report"] if part["number"] in (3, 7) for line in part["lines"] if line["problem"] and line["finding"] not in known]


def decide(store, number, seen, changes, account, choice, reason, notes, asked=()):
    """Saves one choice. seen is how many choices the person's page showed, so that only the first of two people decides.

    asked: for a case from New clients, the papers and details that they must bring."""
    row = store.review(number)
    state, (name, status), reason = row["state"], CHOICES[choice], reason.strip()

    def refuse(why):
        store.note(row["client"], number, "Decision refused", shown(account), {"input": {"choice": name}, "result": why})
        raise Refused(why)

    if why := outdated(store, row):
        refuse(why)
    if why := cannot_decide(account["name"], row, store.mlro_away()):
        refuse(why)
    made = store.decisions(number)
    if len(made) != seen or is_closed(made):
        refuse(DECIDED)
    if len(state["changes"]) != changes:
        refuse(CHANGED)
    settled = {}
    if choice == "approve":
        if why := cannot_approve(state):
            refuse(why)
        findings = to_settle(state)
        settled = {finding: note.strip()[:MOST_IN_LINE] for finding, note in zip(findings, notes) if note.strip()}
        if len(settled) < len(set(findings)):
            raise NotComplete(WRITE_LINES)
    if choice == "ask" and store.case(row["client"]):
        if not asked:
            raise NotComplete(CHOOSE)
        settled = {ASKED: "; ".join(asked)}
    if not 10 <= len(reason) <= 500:
        raise NotComplete(WRITE_REASON)
    rating = state["fixed"]["rating"]
    due = checks.months_before(rules.TODAY, -rules.value("review_months")[rating]) if choice == "approve" else None
    if not store.save_decision(number, seen, changes, {
            "client": row["client"], "day": rules.TODAY.isoformat(), "choice": name, "status": status, "who": shown(account), "reason": reason, "notes": settled,
            "rating": rating, "next_review": due.isoformat() if due else None, "record": state.get("record"), "matches": sorted(m["id"] for m in state["matches"])}, kept=None if status == ASK else wealth.to_keep(state)):
        refuse(DECIDED)


def _automatic(store, number):
    """The automatic approval of this review that still counts."""
    found = next((a for a in store.automatic_approvals() if a["review"] == number and not a["opened_again"]), None)
    if found is None:
        raise NotPossible
    return found


def open_again(store, number, account, reason, name, last_rating):
    """Opens an automatic approval again, so that a person decides. The first result stays in the record."""
    row, reason, approval = store.review(number), reason.strip(), _automatic(store, number)
    if not 10 <= len(reason) <= 500:
        raise NotComplete(WRITE_REASON)
    if not store.save_decision(number, len(store.decisions(number)), len(row["state"]["changes"]), {
            "client": row["client"], "day": rules.TODAY.isoformat(), "choice": "Open again", "status": WAITING, "who": shown(account), "reason": reason, "notes": {},
            "rating": row["state"]["fixed"]["rating"], "next_review": None, "record": row["state"]["record"], "matches": []},
            after=(AUTO,), listed=(name, last_rating, approval["next_review"], row["state"]["fixed"]["approver"])):
        raise Refused(CHANGED)


def second_check(store, number, account, reason):
    """A person other than the one who started the review looks at an automatic approval."""
    row, reason, approval = store.review(number), reason.strip(), _automatic(store, number)
    if approval["second_check"] != "needed":
        raise NotPossible
    if row["started_by"] == account["name"]:
        store.note(row["client"], number, "Decision refused", shown(account), {"input": {"choice": "Second check"}, "result": CHECK_BY_ANOTHER})
        raise Refused(CHECK_BY_ANOTHER)
    if not 10 <= len(reason) <= 500:
        raise NotComplete(WRITE_REASON)
    if not store.save_second_check(approval, shown(account), reason):
        raise NotPossible


def second_check_until():
    """Two working days after today."""
    day, left = rules.TODAY, 2
    while left:
        day += timedelta(days=1)
        left -= day.weekday() < 5
    return day
