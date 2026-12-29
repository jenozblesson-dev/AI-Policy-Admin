"""Step 6: adds up the risk points and applies the rules that override the total. Fixed rules only."""
from app import rules


def _amount_points(amount):
    points = rules.value("amount_points")
    return points["under_100000"] if amount < 100000 else points["from_100000_to_500000"] if amount <= 500000 else points["above_500000"]


def rate(client, judgement, screen):
    """judgement is the source of wealth: Clear, Partly clear or Unclear. None means that a person must still judge it, and then no rating is possible."""
    table, risk, why = rules.value("points"), rules.value("country_risk").get(client["country"]), []
    if client["amount"] is None:
        why.append("The amount is missing.")
    if judgement not in table["Source of wealth"]:
        why.append("A person must judge the source of wealth first." if judgement is None else "The source of wealth is not known yet.")
    if risk is None:
        why.append(f"{client['country']} is not in document 17. Ask the AML team for the country risk.")
    if client["met"] not in table["How we met the client"]:
        why.append("Our record does not say how we met the client.")
    points, total = None, None
    if not why:
        points = {"Client type": table["Client type"][client["kind"]], "Country": table["Country"][risk], "Source of wealth": table["Source of wealth"][judgement],
                  "How we met the client": table["How we met the client"][client["met"]], "Amount": _amount_points(client["amount"])}
        total = sum(points.values())
    if screen["sanctions"]:
        return {"points": points, "total": total, "rating": "On hold", "why": ["There is a possible sanctions match. No rating until a person has checked it."]}
    if why:
        return {"points": None, "total": None, "rating": "Cannot rate yet", "why": why}
    if risk == "High":
        why.append(f"{client['country']} is a high risk country, so the rating is always High.")
    if screen["pep_outside_uk"]:
        why.append("A linked person may be a PEP from outside the UK, or a family member of one, so the rating is always High.")
    high = bool(why) or total >= rules.value("high_from")
    return {"points": points, "total": total, "rating": "High" if high else "Standard", "why": why}


def approver(rating, screen, company):
    """The role that decides. company is what the company register shows, or None."""
    if rating == "Cannot rate yet":
        return None
    closed = company is not None and company.strip().lower() != "active"
    return "MLRO" if rating in ("High", "On hold") or screen["pep"] or screen["sanctions"] or closed else "AML Analyst"
