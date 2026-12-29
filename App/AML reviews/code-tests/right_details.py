"""Copies the practice papers with ordinary code. The tests use it in place of the AI model, and to mark what the model read."""
import json
import re


def stand_in(messages, schema, most_tokens):
    """Copies the papers with ordinary code, so that the page can be tested without the AI model."""
    text = messages[1]["content"]
    fields = schema["properties"]
    if "kind" in fields and "line" in fields:
        found = re.search(r"^Paper seen (.+)$|^(.*(?: bill|Bank statement))$|^(Certificate of incorporation|Company register check|Regulator register check|List of directors|List of owners|Trust deed).*$", text, re.M)
        kind = next(filter(None, found.groups())) if found else "Source of wealth evidence"
        return json.dumps({"line": found[0] if found else text.split("<<<\n")[1].splitlines()[2], "kind": "Proof of address" if found and found[2] else kind})
    if "kind" in fields:
        return '{"kind": "FACT"}'
    if "step" in fields:
        return '{"step": "NONE", "target": "", "about": "", "why": ""}'
    if "sentences" in fields:
        return json.dumps({"sentences": [{"number": int(n), "sentence": s} for n, s in re.findall(r"^(\d+)\. (.+)$", text, re.M)]})
    if "reason" in fields:
        return json.dumps({"reason": ""})
    paper = text.split("<<<\n")[1].split("\n>>>")[0]
    labels = {"name": "Full name|Name", "born": "Date of birth", "nationality": "Nationality", "issued": "Issue date",
              "expires": "Expiry date", "address": "Address", "company": "Company(?! register)|Firm", "country": "Country", "status": "Status|Permission",
              "regulator": "Regulator(?! register)", "trust": "Trust(?! deed)", "date": "Date of this list:|Date of this copy|Date|Checked on"}
    answer = {"orders": []}
    if "title" in fields:
        title = paper.splitlines()[2]
        answer["title"] = {"line": title, "value": title}
    for field in set(fields) - {"title"}:
        if field == "owners":
            answer[field] = [{"line": m[0], "name": m[1], "share": m[2]} for m in re.finditer(r"^([^\d\n]+) (\d+%)$", paper, re.M)]
        elif field == "people" and "trust" in fields:
            answer[field] = [{"line": m[0], "role": m[1], "name": m[2]} for m in re.finditer(r"^(Settlor|Trustee|Beneficiary) (.+)$", paper, re.M)]
        elif field == "people":
            answer[field] = [{"line": m[0], "name": m[1], "born": m[2], "nationality": m[3]}
                             for m in re.finditer(r"^([^\d\n]+) (\d+ \w+ \d{4}) ([^\d\n]+)$", paper, re.M)]
        elif field in ("amounts", "dates"):
            value = r"[\d,]+ pounds" if field == "amounts" else r"\d{1,2} [A-Z][a-z]+ \d{4}"
            answer[field] = [{"line": m[0], "label": m[1].strip(), "value": m[2]} for m in re.finditer(rf"^(.*?)({value})$", paper, re.M)]
        elif field != "orders":
            m = re.search(rf"^(?:{labels.get(field, 'no such label')}) ?(.*)$", paper, re.M)
            answer[field] = {"line": m[0], "value": m[1] or m[0]} if m else {"line": "", "value": None}
    return json.dumps(answer)
