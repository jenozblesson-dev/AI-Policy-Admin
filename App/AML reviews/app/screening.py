"""Step 5: compares every linked name with the sanctions list and the PEP list, with the name rules in section 4.

The rules only suggest "false match" or "possible match". Only a person can confirm a match.
"""
from app import names, records

OPEN = ("possible match", "confirmed match")  # a confirmed match counts like a possible one, and more


def _spellings(entry):
    return [entry["name"], *entry["others"]]


def _suggestion(person, entry):
    """A false match needs two known dates of birth that differ, and another first name or nationality."""
    if not person["born"] or not entry["born"] or person["born"] == entry["born"]:
        return "possible match"
    # "J. Marlowe" says nothing more when the list also gives the full first name, Jonathan
    full = [n for n in _spellings(entry) if not names.starts_with_initial(n)] or _spellings(entry)
    first_name = all(names.first_name_differs(person["name"], n) for n in full)
    nationality = bool(person["nationality"] and entry["nationality"] and person["nationality"] != entry["nationality"])
    return "false match" if first_name or nationality else "possible match"


def _match(who, entry, suggestion):
    return {"who": who, "id": entry["id"], "list": entry["list"], "name": entry["name"], "suggestion": suggestion,
            "outside_uk": entry["outside_uk"], "role": entry["role"], "link": entry["link"]}


def screen(client, listed):
    """Every similar name, with a suggestion. The client company itself is compared too."""
    found = []
    for person in client["people"]:
        if not person["name"]:
            continue
        for entry in listed:
            alike = names.similar_companies if names.is_company(entry["name"]) else names.similar
            if any(alike(person["name"], n) for n in _spellings(entry)):
                found.append(_match(person["name"], entry, _suggestion(person, entry)))
    if client["kind"] == "Company":
        for entry in listed:
            if any(names.similar_companies(client["name"], n) for n in _spellings(entry)):
                found.append(_match(client["name"], entry, "possible match"))
    return found


def settle(matches, marks, record, listed):
    """Uses what a person decided about a match before, as long as the client's record and the list entry have not changed."""
    codes, held = {e["id"]: records.fingerprint(e) for e in listed}, {(m["who"], m["entry"]): m for m in marks}
    for match in matches:
        mark = held.get((match["who"], match["id"]))
        if mark and mark["record"] == record and mark["entry_code"] == codes[match["id"]]:
            match.update(suggestion=mark["result"], was=mark["was"], by=mark["by"], because=mark["reason"])
    return matches


def result(matches):
    """What the matches mean for the review. A possible sanctions match puts it on hold for the MLRO."""
    possible = {m["list"] for m in matches if m["suggestion"] in OPEN}
    hold = "Sanctions" in possible
    return {"sanctions": hold, "pep": "PEP" in possible,
            "pep_outside_uk": any(m["outside_uk"] and m["list"] == "PEP" and m["suggestion"] in OPEN for m in matches),
            "status": "On hold" if hold else None, "approver": "MLRO" if hold else None}
