"""The fixed checks of steps 1 to 4: product, second record, level of checks, and papers.

The AI model takes no part in these checks.
"""
import calendar
import re
from datetime import date

from app import names, rules
from app.rules import TODAY

OWN_MONEY = re.compile(r"\bown (reserves|money|funds|capital|profits)\b", re.IGNORECASE)

NOT_READ = "not read"
STATUS_LINE = {"Company register check": "Status", "Regulator register check": "Permission"}


def day(d):
    return f"{d.day} {d:%B %Y}"


def months_before(d, months):
    year, month = divmod(d.year * 12 + d.month - 1 - months, 12)
    return date(year, month + 1, min(d.day, calendar.monthrange(year, month + 1)[1]))


def age(born):
    return TODAY.year - born.year - ((TODAY.month, TODAY.day) < (born.month, born.day))


def next_review(client):
    """The day the next review is due, or None for a client who was never reviewed."""
    if client["last_review"] is None:
        return None
    months = rules.value("review_months")
    return months_before(client["last_review"], -months.get(client["last_rating"], months["High"]))


def register_status(client, kind, text_of):
    """What the newest check of a register says. None when we hold no such check, and NOT_READ when the line is not there."""
    held = [p for p in client["papers"] if p["kind"] == kind and p["issued"]]
    if not held:
        return None
    found = re.search(rf"^{STATUS_LINE[kind]} (.+)$", text_of(max(held, key=lambda p: p["issued"])["file"]), re.MULTILINE)
    return found.group(1).strip() if found else NOT_READ


def product(client):
    """The reason why this client type cannot hold the product, or None."""
    if client["product"] in rules.value("products").get(client["kind"], []):
        return None
    who = client["kind"] if client["kind"].startswith("Joint") else f"A {client['kind'].lower()}"
    return f"{who} cannot hold a {client['product']}."


def second_records(client, clients):
    """Other client records with the same date of birth and a similar name."""
    found = []
    for person in client["people"]:
        if person["role"] != "Client" or person["born"] is None:
            continue
        for other in clients:
            if other["id"] == client["id"]:
                continue
            for theirs in other["people"]:
                if theirs["role"] == "Client" and theirs["born"] == person["born"] and names.similar(person["name"], theirs["name"]):
                    found.append({"client": other["id"], "name": theirs["name"], "person": person["name"], "born": person["born"]})
    return found


def level(client, facts):
    """"Fewer papers" or "Full set", and every condition for an acceptable client that is not true.

    facts: permission (what the regulator's register shows), rating, pep and sanctions (True or False).
    """
    reasons = []
    if not client["regulated"]:
        reasons.append("The client is not a regulated financial firm.")
        return "Full set", reasons
    if facts["permission"] is None:
        reasons.append("The regulator's register check has not been read yet.")
    elif facts["permission"] != "Active":
        reasons.append(f"The regulator's register does not show an active permission: {facts['permission']}.")
    if not OWN_MONEY.search(client["wealth"] or ""):
        reasons.append("Our record does not show that the firm invests its own money.")
    if rules.value("country_risk").get(client["country"]) != "Low":
        reasons.append(f"{client['country']} is not a low risk country.")
    if facts["rating"] != "Standard":
        reasons.append("The rating is not Standard.")
    if facts["pep"]:
        reasons.append("A linked person is a PEP, or a family member of one.")
    if facts["sanctions"]:
        reasons.append("There is a possible sanctions match.")
    return ("Full set" if reasons else "Fewer papers"), reasons


def problem(paper):
    """Why a paper does not count today, or None if it does. The last valid day still counts."""
    if paper.get("unread"):  # the approver checks this paper, and must write a line about it
        return None
    name = paper["kind"].lower()
    if paper["kind"] in rules.value("photo_id"):
        if paper["expires"] is None:
            return f"{name} has no expiry date"
        return None if paper["expires"] >= TODAY else f"{name} expired {day(paper['expires'])}"
    months = rules.value("papers_months").get(paper["kind"])
    if months:
        if paper["issued"] is None:
            return f"{name} has no date"
        return None if paper["issued"] >= months_before(TODAY, months) else f"{name} too old ({day(paper['issued'])})"
    return None


def _text(who, problem):
    return f"{who}: {problem}" if who else problem[0].upper() + problem[1:]


def _needed(client, level, wealth_evidence):
    """Each needed paper: the person it is for (or None), their person ID, its name, and the kinds of paper that count."""
    needed = []
    photo_id = rules.value("photo_id")
    if client["kind"] == "Company":
        kinds = rules.value("company_papers") + (["Regulator register check"] if client["regulated"] else [])
        needed += [(None, None, kind.lower(), [kind]) for kind in kinds]
        people = [p for p in client["people"] if (p["share"] or 0) > rules.value("owner_share_above")]
        if level == "Fewer papers":
            people = []
    else:
        if client["kind"] == "Trust":
            needed.append((None, None, "trust deed", ["Trust deed"]))
        people = client["people"]
    for person in people:
        child = person["role"] == "Beneficiary" and person["born"] and age(person["born"]) < rules.value("child_under")
        needed.append((person["name"], person["id"], "photo ID", photo_id + (["Birth certificate"] if child else [])))
        needed.append((person["name"], person["id"], "proof of address", ["Proof of address"]))
    if wealth_evidence:
        needed.append((None, None, "source of wealth evidence", ["Source of wealth evidence"]))
    return needed


def papers(client, level, wealth_evidence):
    """Each needed paper that is missing or out of date. wealth_evidence is True for a High client, a PEP or a PEP's family."""
    found = []
    for who, person, what, kinds in _needed(client, level, wealth_evidence):
        held = [p for p in client["papers"] if p["person"] == person and p["kind"] in kinds]
        if any(problem(p) is None for p in held):
            continue
        newest = max(held, key=lambda p: p["expires"] or p["issued"] or date.min, default=None)
        found.append({"who": who, "what": what, "person": person, "kinds": kinds, "file": newest["file"] if newest else None,
                      "text": _text(who, problem(newest) if newest else f"{what} missing")})
    return found


def details(client):
    """Each detail that our record does not hold."""
    missing = [(p["name"] or p["id"], what) for p in client["people"]
               for key, what in (("name", "full name"), ("born", "date of birth"), ("nationality", "nationality")) if not p[key]]
    if client["amount"] is None:
        missing.append((None, "amount"))
    if not client["wealth"] or client["wealth"].lower().startswith("not given"):
        missing.append((None, "source of wealth"))
    return [{"who": who, "what": what, "file": None, "text": _text(who, f"{what} missing")} for who, what in missing]
