"""Compares what the AI model read with our record. These are fixed rules. Both values are reported, and neither is chosen."""
from app import names, rules
from app.checks import day
from app.reading import as_date


def same_name(one, other):
    return names.in_order(one) == names.in_order(other)


def _finding(who, what, paper, record, reading, lines, text=None):
    text = text or f"{who + ': ' if who else ''}{what} on the paper is {paper}, and in our record {record}"
    return {"who": who, "what": what, "paper": paper, "record": record, "file": reading["file"], "lines": lines, "text": text[0].upper() + text[1:]}


def _value(who, what, found, record, reading):
    """One detail. A detail that our record does not hold is reported as missing elsewhere, so it is not a difference."""
    if record is None or found["value"] is None:
        return []
    if hasattr(record, "year"):
        same, shown = as_date(found["value"]) == record, day(record)
    else:
        same, shown = same_name(found["value"], str(record)), record
    return [] if same else [_finding(who, what, found["value"], shown, reading, [found["line"]])]


def _people(rows, people, role, list_name, reading, compare):
    """Compares a list on a paper with the people who have that role in our record."""
    article = "an" if role[0] in "aeiou" else "a"
    on = f"on the {list_name}" + (f" as {article} {role}" if list_name == "trust deed" else "")
    found, left = [], [p for p in people if role in p["role"].lower()]
    for row in rows:
        person = next((p for p in left if same_name(p["name"], row["name"])), None)
        if person is None:
            found.append(_finding(row["name"], role, row["name"], None, reading, [row["line"]],
                                  f"{row['name']}: {on}, but not in our record as {article} {role}"))
            continue
        left.remove(person)
        found += compare(row, person)
    return found + [_finding(p["name"], role, None, p["name"], reading, [],
                             f"{p['name']}: in our record as {article} {role}, but not on the {list_name}") for p in left]


def _share(row, person, reading):
    number = float(row["share"].replace("%", "").strip())
    if person["share"] is None or number == person["share"]:
        return []
    return [_finding(person["name"], "share", f"{number:g}%", f"{person['share']:g}%", reading, [row["line"]])]


def _one(client, reading):
    kind, d = reading["kind"], reading["details"]
    found = []
    if kind in rules.value("photo_id") + ["Birth certificate", "Proof of address"]:
        person = next(p for p in client["people"] if p["id"] == reading["person"])
        held = next((p for p in client["papers"] if p["id"] == reading["paper"]), {})
        pairs = [("name", "name", person["name"]), ("address", "address", person["address"]), ("born", "date of birth", person["born"]),
                 ("nationality", "nationality", person["nationality"]), ("issued", "issue date", held.get("issued")),
                 ("expires", "expiry date", held.get("expires")), ("date", "date", held.get("issued"))]
        for field, what, record in pairs:
            if field in d:
                found += _value(person["name"], what, d[field], record, reading)
    elif kind != "Source of wealth evidence":
        held = next((p for p in client["papers"] if p["id"] == reading["paper"]), {})
        found += _value(None, f"date of the {kind.lower()}", d["date"], held.get("issued"), reading)
    if "company" in d:
        found += _value(None, "company name", d["company"], client["name"], reading)
        if "country" in d:
            found += _value(None, "country", d["country"], client["country"], reading)
    if kind in ("Company register check", "Regulator register check") and d["status"]["value"].strip().lower() != "active":
        register = "The company register" if kind == "Company register check" else "The regulator's register"
        found.append(_finding(None, "status", d["status"]["value"], None, reading, [d["status"]["line"]], f"{register} shows: {d['status']['value']}"))
    if kind == "List of directors":
        found += _people(d["people"], client["people"], "director", "list of directors", reading, lambda row, p: [
            x for field, what in (("born", "date of birth"), ("nationality", "nationality"))
            for x in _value(p["name"], what, {"line": row["line"], "value": row[field]}, p[field], reading)])
    if kind == "List of owners":
        found += _people(d["owners"], client["people"], "owner", "list of owners", reading, lambda row, p: _share(row, p, reading))
    if kind == "Trust deed":
        found += _value(None, "name of the trust", d["trust"], client["name"], reading)
        for role in ("settlor", "trustee", "beneficiary"):
            found += _people([r for r in d["people"] if r["role"].lower().startswith(role)], client["people"], role, "trust deed", reading, lambda row, p: [])
    return found


def _typed(client, reading):
    """The name that an approver typed for a paper that the agent could not read. The dates are checked like those of every paper."""
    typed, person = reading["read_by"]["name"], next((p for p in client["people"] if p["id"] == reading["person"]), None)
    others = [p["name"] for p in client["people"]] if reading["kind"] == "Source of wealth evidence" else []
    known = [name for name in ([person["name"]] if person else [client["name"], *others]) if name]
    return [] if not known or any(same_name(typed, name) for name in known) else [_finding(person and person["name"], "name", typed, known[0], reading, [])]


def _scanned(client, reading):
    """The values that New clients read from a scan."""
    values, person = reading["scan"]["values"], next((p for p in client["people"] if p["id"] == reading["person"]), None)
    held = next((p for p in client["papers"] if p["id"] == reading["paper"]), {})
    who = person["name"] if person else None
    pairs = [("issue_date", "issue date", held.get("issued")), ("expiry_date", "expiry date", held.get("expires")), ("company", "company name", client["name"]), ("trust", "name of the trust", client["name"])]
    if person:
        pairs += [("full_name", "name", person["name"]), ("date_of_birth", "date of birth", person["born"]), ("nationality", "nationality", person["nationality"]), ("address", "address", person["address"])]
    found = [x for name, what, record in pairs for x in _value(who, what, {"value": values.get(name), "line": None}, record, reading)]
    names_held = [client["name"], *(p["name"] for p in client["people"] if p["name"])]
    if not person and values.get("full_name") and not any(same_name(values["full_name"], name) for name in names_held):
        found.append(_finding(None, "name", values["full_name"], client["name"], reading, [None]))
    return found


def differences(client, readings):
    return [x for reading in readings if reading["details"] or reading.get("read_by") or reading.get("scan")
            for x in (_one if reading["details"] else _typed if reading.get("read_by") else _scanned)(client, reading)]


def _newest_status(readings, kind):
    checks = [r for r in readings if r["kind"] == kind and r["details"]]
    return max(checks, key=lambda r: as_date(r["details"]["date"]["value"]))["details"]["status"]["value"] if checks else None


def permission(readings):
    """What the regulator's register shows, or None when it was not read."""
    return _newest_status(readings, "Regulator register check")


def company_status(readings):
    """What the company register shows, or None when it was not read."""
    return _newest_status(readings, "Company register check")
