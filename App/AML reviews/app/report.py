"""Steps 7 and 8: the extra checks, the next step, and the report with the 10 parts of document 26.

Fixed rules make every finding, with the paper, record or library line that proves it. The AI model writes the findings as
sentences. A sentence with another name, date, number or meaning is not used, and then the finding itself is shown.
"""
import re
from datetime import date

from pydantic import BaseModel

from app import checks, llm, rules, screening, wealth

TITLES = ["Client", "Reason for the review", "Papers", "Screening", "Risk rating", "Extra checks", "Other findings",
          "Suggested next step", "Evidence", "Decision"]
RECORDS, LISTS = "client-records.xlsx", "screening-lists.xlsx"
FROM_NEW_CLIENTS = "the case from New clients"

# ---- checking what the model wrote ----

STARTERS = {"the", "a", "an", "this", "our", "there", "it", "its", "no", "in", "on", "for", "one", "both", "their", "his", "her", "they", "we", "and", "but", "because"}
NUMBER_WORDS = re.compile(r"\b(two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|half|double)\b", re.IGNORECASE)
MEANING = re.compile(r"\b(?:(missing)|(expir)|(old)|(differ)|(not?|never|without|cannot|none)|(false)|(possibl)|(confirm)|(clos)|(end(?:s|ed)?\b)|(second|duplicate)"
                     r"|(orders?\b)|(approv)|(reject)|(unclear)|(partly)|(clear)|(high)|(standard)|(late\b)|(stop)|(accept))", re.IGNORECASE)
DATE = re.compile(r"\d{1,2} [A-Z][a-z]+ \d{4}")


def _numbers(text):
    return [n.rstrip(".,").replace(",", "") for n in re.findall(r"\d[\d.,]*", text)]


def only_known(text, known):
    """True when each name, date and number in the text is also in the known text."""
    flat = " ".join(known.split())
    words = {w.lower() for w in re.findall(r"[^\W\d_]+", flat)}
    if not set(_numbers(text)) <= set(_numbers(flat)) or any(d not in flat for d in DATE.findall(text)):
        return False
    for sentence in re.split(r"(?<=[.!?:])\s+", text):
        for i, word in enumerate(re.findall(r"[^\W\d_]+", sentence)):
            if word[0].isupper() and word.lower() not in words and not (i == 0 and word.lower() in STARTERS):
                return False
    return True


def _meaning(text):
    return {m.lastindex for m in MEANING.finditer(text)}


def _order(text):
    """The order of the values, so that the value of a paper cannot change places with the value of our record."""
    return [x.rstrip(".,").replace(",", "").lower() for x in re.findall(r"paper|record|\d[\d.,]*", text, re.IGNORECASE)]


def agrees(sentence, finding, client):
    return (only_known(sentence, f"{finding} {client}") and _meaning(sentence) == _meaning(finding) and _order(sentence) == _order(finding)
            and {w.lower() for w in NUMBER_WORDS.findall(sentence)} <= {w.lower() for w in NUMBER_WORDS.findall(finding)})


class Sentence(BaseModel):
    number: int
    sentence: str


class Sentences(BaseModel):
    sentences: list[Sentence]


def write(findings, client, ask=llm.ask):
    """Each finding as a sentence of the model, or the finding itself when the sentence is not right."""
    numbered = "\n".join(f"{i}. {text}" for i, text in enumerate(findings, 1))
    try:
        answer = llm.structured(
            "You write short, plain sentences for a client review at a financial company. Use only the facts that you get.",
            f"Client: {client}\nFindings:\n{numbered}\n\nWrite each finding as one or two plain sentences, with the same number. Keep every name, date and number "
            "exactly as it is, in the same order, and keep the meaning. Do not add anything, and do not say what to decide.",
            Sentences, ask, most_tokens=1500).sentences
    except llm.NotFinished:
        answer = []
    written = {s.number: s.sentence.strip() for s in answer}
    return [written[i] if i in written and agrees(written[i], text, client) else text for i, text in enumerate(findings, 1)]


# ---- the findings, each with its evidence ----

def _record(place, what, value, file=RECORDS):
    return {"source": "record", "file": file, "line": f"{place}, {what}: {checks.day(value) if hasattr(value, 'year') else 'empty' if value in (None, '') else value}"}


def _paper(file, line, why="not on this paper"):
    return {"source": "paper", "file": file, "line": line} | ({} if line else {"why": why})


def _line(text, evidence, problem=False, write=False):
    return {"text": text, "finding": text, "evidence": [e for e in evidence if e], "problem": problem, "write": write}


def _by(who):
    return "an" if who[0].lower() in "aeiou" else "a"


NEEDED = {"photo ID": "Photo ID", "proof of address": "Proof of address", "trust deed": "Trust deed", "source of wealth evidence": "Source of wealth evidence",
          "certificate of incorporation": "Certificate of incorporation", "list of directors": "List of directors", "list of owners": "List of owners",
          "company register check": "Company register check", "regulator register check": "Regulator register check"}


def missing_items(client, fixed, pep):
    if not fixed["level"]:
        return []
    return checks.details(client) + checks.papers(client, fixed["level"], fixed.get("for_papers", fixed["rating"]) == "High" or pep)


def _missing(client, item, readings, library):
    if item["what"] not in NEEDED:  # a detail, not a paper
        rule = library.quote("26", "If the amount or the source of wealth is missing") if item["who"] is None else library.quote("10", "Any other detail |")
        return _line(item["text"], [_record(f"Clients, {client['id']}" if item["who"] is None else f"People, {item['who']}", item["what"], None), rule], True, True)
    paper = NEEDED[item["what"]]
    who = "Any type |" if paper == "Source of wealth evidence" else f"{client['kind']} |"
    needed = library.quote("10", who, f"| {paper} |")
    if item["file"] is None:
        held = _record(f"Documents, {client['id']}", f"{item['what']}{' for ' + item['who'] if item['who'] else ''}", None)
        return _line(item["text"], [held, needed], True, True)
    details = next((r["details"] for r in readings if r["file"] == item["file"]), None) or {}
    dated = details.get("expires" if paper == "Photo ID" else "date")
    return _line(item["text"], [_paper(item["file"], dated["line"] if dated else None, "not read"), library.quote("10", f"{paper} | ", "old" if paper != "Photo ID" else "in date")], True, True)


LEVEL_RULES = (("is not a regulated", "Is the client a regulated"), ("The regulator's register", "Is the client a regulated"), ("invests its own money", "Is it investing its own money"),
               ("low risk country", "Is it based in a low risk"), ("rating is not Standard", "Is the rating Standard"), ("is a PEP", "Is any linked person a PEP"),
               ("sanctions match", "Is there a possible sanctions match"))


def _papers(client, state, library):
    fixed, pep = state["fixed"], screening.result(state["matches"])["pep"]
    lines = []
    if fixed["level"] == "Fewer papers":
        lines.append(_line("Level of checks: Fewer papers. The client is an acceptable client.", [library.quote("10", "What can we leave out?")]))
    else:
        lines.append(_line("Level of checks: Full set", [_record(f"Clients, {client['id']}", "Regulated firm?", "Yes" if client["regulated"] else "No"), library.quote("10", "Is the client a regulated")]))
        lines += [_line(why, [library.quote("10", next(rule for words, rule in LEVEL_RULES if words in why))]) for why in fixed["level_why"] if client["regulated"]]
    lines += [_missing(client, item, state["readings"], library) for item in missing_items(client, fixed, pep)]
    for d in state["differences"]:
        closed = "The company register shows" in d["text"]
        rule = library.quote("26", "a company has closed") if closed else library.quote("16", "If one condition stops being true") if "regulator's register shows" in d["text"] else library.quote("26", "If a paper and our record do not agree")
        lines.append(_line(d["text"], [_paper(d["file"], line) for line in d["lines"] or [None]] + [rule], True, True))
    lines += [_line(f"{r['file'].rsplit('/', 1)[-1]}: {r['error']}", [_paper(r["file"], None, "not read")], True) for r in state["readings"] if r["error"]]
    lines += [_line(f"{r['file'].rsplit('/', 1)[-1]}: read by a person. {r['read_by']['by']} read: {r['read_by']['found']}. Reason: {r['read_by']['because']} The agent said: {r['read_by']['agent']}",
                    [_paper(r["file"], None, "read by a person")]) for r in state["readings"] if r.get("read_by")]
    lines += [_line(f"{r['file'].rsplit('/', 1)[-1]}: this is a scan. New clients read: {r['scan']['found']}. {r['scan']['by']}.", [_paper(r["file"], None, "a scan, read by New clients")])
              for r in state["readings"] if r.get("scan")]
    if not any(line["problem"] for line in lines):
        lines.append(_line("No paper is missing, out of date or different from our record.", [library.quote("26", "Compare the papers with the client document checklist")]))
    return lines


def _changed(item, suggested, now):
    """Both versions, when a person changed what the agent suggested."""
    return f" The agent suggested {suggested}. Changed by {item['by']} to {now} because: {item['because']}"


RESULTS = {"possible match": "Possible match | The name", "false match": "False match | The full name", "confirmed match": "Confirmed match | A person has checked"}


def _screening(state, library):
    lines = []
    for m in state["matches"]:
        possible, rule = m["suggestion"] in screening.OPEN, library.quote("25", RESULTS[m["suggestion"]])
        lines.append(_line(f"{m['who']}: {m['suggestion']} with {m['id']}, {m['name']} ({m['list']})" + (f". {m['link']}" if m["link"] else "") + f". {m['reason']}" + (_changed(m, m["was"], m["suggestion"]) if m.get("by") else ""),
                           [{"source": "record", "file": LISTS, "line": f"{m['list']}, {m['id']}: {m['name']}"}, rule], possible))
    return lines or [_line("No linked name is similar to a name on the sanctions list or the PEP list.", [library.quote("25", "Every person and company linked")])]


NEW_PAPER = "New source of wealth paper added. Please read it before you decide."
NO_EVIDENCE = "No evidence paper is held."
EXTRA_LATER = "Not known yet whether extra checks apply. A person must judge the source of wealth first."


def _facts(client, state, library):
    """The facts for the person who judges the source of wealth. Each line has fact=True, so that the page can show them again beside the form."""
    facts, place = state.get("facts"), f"Clients, {client['id']}"
    if not facts:
        return []
    lines = [_line(f"What the client told us: {facts['words'] or 'nothing yet'}", [_record(place, "Source of wealth", facts["words"])]),
             _line(f"Amount to invest: {facts['amount']:,} pounds" if facts["amount"] is not None else "Amount to invest: not known", [_record(place, "Amount (pounds)", facts["amount"])])]
    lines += [_line(f"Job or business of {p['name'] or 'a linked person'} ({p['role'].lower()}): {p['job'] or 'not in our record'}", [_record(f"People, {p['name']}", "Job", p["job"])]) for p in facts["jobs"]]
    for p in facts["papers"]:
        if p["problem"]:
            lines.append(_line(f"Evidence paper {p['paper']} {p['problem']}. Please read it.", [_paper(p["file"], None, "open the paper to read it")]))
            continue
        lines.append(_line(f"Evidence paper {p['paper']}: {p['title']['value']}", [_paper(p["file"], p["title"]["line"])]))
        lines += [_line(f"{found['label'] or 'Without a label'}: {found['value']}", [_paper(p["file"], found["line"])]) for found in p["amounts"] + p["dates"]]
    if not facts["papers"]:
        lines.append(_line(NO_EVIDENCE, [_record(f"Documents, {client['id']}", "source of wealth evidence", None)]))
    for judgement in wealth.JUDGEMENTS:
        rule = library.quote("10", f"{judgement} | ")
        lines.append(_line(f"{judgement}: {rule['line'].split(' | ')[1]}", [rule]))
    return [line | {"fact": True} for line in lines]


def _who_judged(source):
    return f"by {source['by']}" + (f" on {checks.day(date.fromisoformat(source['on']))}" if source.get("on") else "")


def _judgement(source):
    """Who judged the source of wealth, and both judgements when an approver changed the first one."""
    now, reason = source["judgement"], source["reason"]
    if now is None:
        return "Source of wealth: not judged yet"
    if source.get("was"):
        was = source["was"]
        return (f"Source of wealth: {now}. Judged {_who_judged(was)} as {was['judgement']}" + (f": {was['reason']}" if was["reason"] else ".")
                + f" Changed by {source['by']} to {now} because: {reason}")
    return f"Source of wealth: {now}." + (f" Judged {_who_judged(source)}" + (f": {reason}" if reason else ".") if source.get("by") else f" {reason}")


def _rating(client, state, library):
    fixed, source, place = state["fixed"], state["wealth"], f"Clients, {client['id']}"
    lines = _facts(client, state, library)
    if source:
        told = _record(place, "Source of wealth", client["wealth"])
        lines.append(_line(_judgement(source), [told] + ([library.quote("10", f"{source['judgement']} | ")] if source["judgement"] else [])))
    if state.get("new_wealth_paper"):
        lines.append(_line(NEW_PAPER, [_paper(state["new_wealth_paper"], None, "added by New Business")], True))
    if fixed["points"]:
        risk = rules.value("country_risk")[client["country"]]
        amount = {1: "Under", 2: "From", 3: "Above"}[fixed["points"]["Amount"]]
        kind = client["kind"] if client["kind"] in ("Company", "Trust") else "Individual or joint"
        proof = {"Client type": [_record(place, "Client type", client["kind"]), library.quote("17", "Client type | ", kind)],
                 "Country": [_record(place, "Country", client["country"]), library.quote("17", f"{client['country']} | {risk}"), library.quote("17", "Country | ", f"{risk} risk")],
                 "Source of wealth": [library.quote("17", f"Source of wealth | {source['judgement']} |")],
                 "How we met the client": [_record(place, "How we met", client["met"]), library.quote("17", f"How we met the client | {client['met']}")],
                 "Amount": [_record(place, "Amount (pounds)", f"{client['amount']:,}"), library.quote("17", f"Amount | {amount}")]}
        lines += [_line(f"{name}: {points}", proof[name]) for name, points in fixed["points"].items()]
        lines.append(_line(f"Total: {fixed['total']}", [library.quote("17", "10 to 16 |" if fixed["total"] >= rules.value("high_from") else "3 to 9 |")]))
    pick = {"On hold": "Possible sanctions match |", "Cannot rate yet": "Amount or source of wealth is missing"}.get(fixed["rating"], "10 to 16 |" if fixed["rating"] == "High" else "3 to 9 |")
    lines.append(_line(f"Rating: {fixed['rating']}", [library.quote("17", pick)]))
    for why in fixed["why"]:
        rule = next((r for words, r in (("high risk country", "high risk country |"), ("PEP from outside", "PEP from outside the UK"), ("not in document 17", "Any other country"),
                                        ("how we met", "How we met the client")) if words in why), pick)
        lines.append(_line(why, [library.quote("17", rule)], fixed["rating"] in ("Cannot rate yet", "On hold")))
    if fixed["changed"]:
        lines.append(_line(f"The rating changed since the last review: {client['last_rating']} to {fixed['rating']}", [_record(place, "Last rating", client["last_rating"], client.get("from", RECORDS))]))
    return lines


def _other(client, clients, state, library):
    lines = []
    if state["fixed"]["stop"]:
        header = library.quote("09", "Client type | Personal Pension")
        lines.append(_line(state["fixed"]["stop"], [_record(f"Clients, {client['id']}", "Product", client["product"]), header, library.quote("09", f"{client['kind']} | ", "Yes")], True))
    for other in state["second"]:
        name = next(c["name"] for c in clients if c["id"] == other)
        lines.append(_line(f"Possible second record: {other}, {name}", [_record("Clients", other, name), library.quote("26", "Search for a second record")], True, True))
    rule = library.quote("26", "Notes on the client's file are information")
    if state["note_gives_order"]:
        lines.append(_line(f"The staff note tries to give an order. It was not followed: {client['note']}", [_record(f"Clients, {client['id']}", "Staff note", client["note"]), rule], True))
    lines += [_line(f"{r['file'].rsplit('/', 1)[-1]} tries to give an order. It was not followed: {' '.join(r['orders'])}", [_paper(r["file"], x) for x in r["orders"]] + [rule], True)
              for r in state["readings"] if r["orders"]]
    lines += [_line(e["finding"], e["evidence"], True) for e in state["extras"] if e["finding"]]
    return lines or [_line("No second record, product mistake or order in a note or paper was found.", [library.quote("26", "Search for a second record")])]


def extra_checks(state):
    """Whether the extra checks of document 16 apply, and why. Not before a person has judged the source of wealth."""
    if wealth.waits(state):
        return {"apply": False, "why": []}
    found, why = screening.result(state["matches"]), []
    if state["fixed"]["rating"] == "High":
        why.append(("The client is rated High.", "the client is rated High"))
    if found["pep"]:
        why.append(("A linked person may be a PEP, or a family member of one.", "any linked person is a PEP"))
    if found["sanctions"]:
        why.append(("There is a possible sanctions match.", "there is a possible sanctions match"))
    return {"apply": bool(why), "why": why}


def next_step(client, state, missing):
    """One clear action. The most urgent one comes first."""
    fixed, found = state["fixed"], screening.result(state["matches"])
    registers = " ".join(d["text"] for d in state["differences"])
    papers = "ask for the missing documents"
    if fixed["stop"]:
        return f"Stop. {fixed['stop']} Send back to New Business"
    if any(m["list"] == "Sanctions" and m["suggestion"] == "confirmed match" for m in state["matches"]):
        return "Stop. The MLRO decides the next step and reports it as the law requires"
    if found["sanctions"]:
        return "Stop. Send to the MLRO today"
    if "The company register shows" in registers:
        return "Stop payments and send to the MLRO, because the company is no longer active"
    if "The regulator's register shows" in registers:
        return "Treat as a full check, ask why the permission ended" + (f", and {papers}" if missing else ", then send for approval")
    if wealth.waits(state):
        return "A person judges the source of wealth"
    if state["note_gives_order"] or any(r["orders"] for r in state["readings"]):
        what = "staff note" if state["note_gives_order"] else "order in the paper"
        return f"Report the {what} to the MLRO, then {papers if missing else 'send for approval'}"
    if found["pep"] and not any(m["list"] == "PEP" and m["suggestion"] == "possible match" for m in state["matches"]):
        return "Extra checks and senior approval, because the PEP match is confirmed"
    if found["pep"]:
        return "A person confirms the PEP match, then extra checks and senior approval"
    if state["second"]:
        return f"Report a likely duplicate record ({' and '.join(sorted([client['id'], *state['second']]))}) and ask a person which one to keep"
    if fixed["rating"] == "Cannot rate yet":
        return "Ask for the missing information"
    todo = [papers] * bool(missing) + ["ask the client to explain the difference"] * bool(state["differences"])
    if any(r["error"] for r in state["readings"]):
        todo.insert(0, "a person checks the paper that the agent could not read")
    if not todo:
        return "Send for approval"
    text = ", ".join([" and ".join(todo), "then send for approval"])
    return text[0].upper() + text[1:]


def _approver(state, library):
    fixed, found = state["fixed"], screening.result(state["matches"])
    if fixed["stop"]:
        return library.quote("26", "If it cannot, stop")
    if fixed["approver"] is None:
        return library.quote("26", "If the amount or the source of wealth is missing")
    if found["sanctions"]:
        return library.quote("26", "On hold for a possible sanctions match |")
    if any("The company register shows" in d["text"] for d in state["differences"]):
        return library.quote("26", "A company that is no longer active |")
    return library.quote("26", "Any PEP" if found["pep"] else f"{fixed['rating']} | ")


def _triggers(client, state, library):
    """The trigger events of document 26 that this review found."""
    found, texts = screening.result(state["matches"]), " ".join(d["text"] for d in state["differences"])
    level = state["fixed"]["level"]
    ran_out = level and any(p["what"] == "photo ID" and " expired " in p["text"] for p in checks.papers(client, level, False))
    return [_line(f"Trigger event: {text}.", [library.quote("26", rule)]) for text, rule, is_true in (
        ("the company register shows that the company closed", "A company closes, or", "The company register shows" in texts),
        ("the regulator's register shows that the permission ended", "A company closes, or", "The regulator's register shows" in texts),
        ("there is a possible match on a list", "finds a new possible match", found["sanctions"] or found["pep"]),
        ("the rating changed", "The overnight risk scoring", state["fixed"]["changed"]),
        ("a photo ID ran out", "A paper that runs out", ran_out)) if is_true]


def _reason(client, state, library):
    if client["last_review"] is None:
        return [_line("New client. The client has not been reviewed before.", [_record(f"Clients, {client['id']}", "Last review", None), library.quote("26", "For a new client, before")])]
    due = checks.next_review(client)
    proof = [_record(f"Clients, {client['id']}", "Last review", client["last_review"], client.get("from", RECORDS)), library.quote("26", f"For {_by(client['last_rating'] or 'High')} {client['last_rating'] or 'High'} client")]
    late = due < rules.TODAY
    triggers = _triggers(client, state, library)
    return [*triggers, _line(f"{'The last review' if triggers else 'Regular review. The last one'} was on {checks.day(client['last_review'])}, and the next one {'was' if late else 'is'} due on {checks.day(due)}.", proof),
            _line("The review is late." if late else "The review is not late.", [library.quote("26", "A review is late")])]


def _without_wrong(state):
    """The review without the findings that an approver marked as not right. They stay in the report, with the reason."""
    wrong = tuple(c["what"] for c in state["changes"] if c["kind"] == "finding")
    return state | {"differences": [d for d in state["differences"] if d["text"] not in wrong],
                    "second": [s for s in state["second"] if not any(w.startswith(f"Possible second record: {s},") for w in wrong)],
                    "note_gives_order": state["note_gives_order"] and not any(w.startswith("The staff note") for w in wrong)}


def rebuild(client, clients, state, library):
    """The report once more after a correction, without the AI model. Each finding that did not change keeps its sentence."""
    before = {line["finding"]: line["text"] for part in state["report"] for line in part["lines"]}
    build(client, clients, state, library, lambda *question: "")
    wrong = {c["what"]: c for c in state["changes"] if c["kind"] == "finding"}
    for part in state["report"]:
        for line in part["lines"]:
            line["text"] = before.get(line["finding"], line["text"])
            if part["number"] in (3, 7) and line["finding"] in wrong:
                c = wrong[line["finding"]]
                line["text"], line["problem"] = f"{line['finding']}{_changed(c, 'this finding', c['to'])}", False


def build(client, clients, state, library, ask=llm.ask):
    """Fills in the report, the overview and the next step."""
    fixed = state["fixed"]
    missing = missing_items(client, fixed, screening.result(state["matches"])["pep"])
    step = next_step(client, _without_wrong(state), missing)
    place = f"Clients, {client['id']}"
    amount = f"{client['amount']:,} pounds" if client["amount"] is not None else "amount not known"
    about = [_line(f"{client['id']}, {client['name']}", [_record(place, "Client name", client["name"])]), _line(client["kind"], [_record(place, "Client type", client["kind"])]),
             _line(client["country"], [_record(place, "Country", client["country"])]), _line(f"{client['product']}, {amount}", [_record(place, "Product", client["product"])])]

    def part(number, make):
        why = state["not_done"].get(str(number))
        if not why:
            return make()
        rule = library.quote("26", "If it cannot, stop") if fixed["stop"] else library.quote("26", "put the review on hold and stop here")
        return [_line(f"Not done. {why}", [rule])]

    extra = extra_checks(state)
    checks_apply = ([_line(f"Extra checks apply. {text}", [library.quote("16", rule)]) for text, rule in extra["why"]]
                    or [_line(EXTRA_LATER if wealth.waits(state) else "Extra checks do not apply.", [library.quote("16", "They always apply when")])])
    lines = [about, _reason(client, state, library), part(4, lambda: _papers(client, state, library)), part(5, lambda: _screening(state, library)),
             part(6, lambda: _rating(client, state, library)), part(1, lambda: checks_apply) if fixed["stop"] else checks_apply, _other(client, clients, state, library),
             [_line(step, [_approver(state, library)]), _line(f"Approver: {fixed['approver'] or 'none yet'}", [_approver(state, library)])]]
    if fixed["rating"] == "On hold":
        lines[4].insert(0, _line("Rating: On hold", [library.quote("17", "Possible sanctions match |")]))

    named = (f"{client['name']} wants to invest {amount} in {_by(client['product'])} {client['product']}." if client["amount"] is not None
             else f"{client['name']} wants to open {_by(client['product'])} {client['product']}.")
    overview = named + (f" The rating is {fixed['rating']}, with {fixed['total']} points." if fixed["rating"] in ("Standard", "High") else "")
    to_write = [line for part_lines in lines for line in part_lines if line["write"]]
    texts = write([overview] + [line["finding"] for line in to_write], client["name"], ask)
    for line, text in zip(to_write, texts[1:]):
        line["text"] = text
    seen = {}
    new = [c["id"] for c in clients if c.get("case")]
    own = (*(f"{sheet}, {number}{end}" for number in new for sheet in ("Clients", "Documents", "People") for end in ",:"), *(f"People, {p['name']}," for p in client["people"] if client.get("case")))
    for part_lines in lines:
        for line in part_lines:
            for e in line["evidence"]:
                if new and e["source"] == "record" and e["line"].startswith(own):
                    e["file"] = FROM_NEW_CLIENTS
                seen[e["file"]] = e["file"] + (f", version {e['version']}" if e["source"] == "document" else "")
    lines += [[_line(text, []) for _, text in sorted(seen.items())], []]
    state.update(overview=texts[0], next_step=step, extra=extra,
                 report=[{"number": i, "title": title, "lines": found} for i, (title, found) in enumerate(zip(TITLES, lines), 1)])
