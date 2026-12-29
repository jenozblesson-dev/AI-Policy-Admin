"""Cases from "New clients" (tool 5), passed on by the policy admin system. This part takes a case and its files, and gives one of 4 answers.

An answer never holds a rating, a match, a hold, a reason or a name. A person always decides: no fixed rule approves a case from here.
The National Insurance number must never come here. A case or a file that holds one is refused, and not kept.
"""
import hashlib
import io
import json
import re
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app import reading, records, report, rules, screening
from app.store import APPROVED, ASK, ASKED, NEW, REJECTED

MOST_BYTES, MOST_IN_CASE = 20 * 1024 * 1024, 2 * 1024 * 1024
STARTS = {"application/pdf": (b"%PDF-", "pdf"), "image/jpeg": (b"\xff\xd8\xff", "jpg"), "image/png": (b"\x89PNG\r\n\x1a\n", "png")}
CHECKING, MORE, PHONE = "Being checked", "More papers needed", "Phone the AML team"
WAITS = "Some files of this case are still on their way from New clients. The review starts by itself when they are here."
NI_NUMBER = re.compile(r"(?<![A-Za-z0-9])(?:[A-CEGHJ-PR-TW-Z][A-CEGHJ-NPR-TW-Z]|QQ)\s?\d{2}\s?\d{2}\s?\d{2}\s?[A-D](?![A-Za-z0-9])", re.IGNORECASE)
# What the AML team can ask for, in the words that New clients knows, and what our own list of missing things calls it
CAN_ASK = {"Photo ID": "photo ID", "Proof of address": "proof of address", "Source of wealth evidence": "source of wealth evidence",
           "Certificate of incorporation": "certificate of incorporation", "List of directors": "list of directors", "List of owners": "list of owners", "Trust deed": "trust deed",
           "Total amount": "amount", "Source of the money": "source of wealth", "Country where the company or trust is based": None, "Date of birth": "date of birth",
           "Nationality": "nationality", "Full name": "full name", "Address with postcode": None}


class Refused(Exception):
    """status is the number of the answer. The text never repeats what was sent."""

    def __init__(self, status, why):
        super().__init__(why)
        self.status = status


Number = Annotated[str, Field(pattern=r"^[A-Za-z0-9-]{1,40}$")]  # it becomes part of a file name
Text = Annotated[str, Field(max_length=2000)]


class Part(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a field that nobody agreed on is refused


class Client(Part):
    client_id: Number
    client_name: Text
    client_type: Literal["Individual", "Joint clients", "Company", "Trust"]
    product: Text
    amount: int | None
    country: Text | None
    how_met: Text | None
    regulated: Literal["Yes", "No"] | None
    source_of_wealth: Text | None


class Person(Part):
    person_id: Number
    role: Text
    full_name: Text | None
    date_of_birth: date | None
    nationality: Text | None
    country: Text | None
    address: Text | None
    share_owned: float | None
    job: Text | None


class Read(Part):
    full_name: Text | None = None
    date_of_birth: date | None = None
    nationality: Text | None = None
    address: Text | None = None
    issue_date: date | None = None
    expiry_date: date | None = None
    company: Text | None = None
    trust: Text | None = None


class Paper(Part):
    paper_id: Number
    person_id: Number | None
    type: Literal["Passport", "Driving licence", "Birth certificate", "Proof of address", "Certificate of incorporation", "List of directors", "List of owners",
                  "Company register check", "Regulator register check", "Trust deed", "Source of wealth evidence"]
    issue_date: date | None
    expiry_date: date | None
    file: Text
    read: Read
    confirmed_by: Text | None


class Case(Part):
    application_id: Number
    client_id: Number
    pass_number: Annotated[int, Field(ge=1, strict=True)]
    client: Client
    people: list[Person]
    papers: list[Paper]


def _read_case(body):
    if len(body) > MOST_IN_CASE:
        raise Refused(413, "The case is too large.")
    try:
        case = Case.model_validate_json(body)
    except ValidationError:
        raise Refused(422, "The case has another form than agreed.") from None
    people, papers = [p.person_id for p in case.people], [p.paper_id for p in case.papers]
    if (case.client.client_id != case.client_id or len(set(people)) < len(people) or len(set(p.lower() for p in papers)) < len(papers)
            or any(p.person_id is not None and p.person_id not in people for p in case.papers)
            or any(p.person_id is None and p.type in ("Passport", "Driving licence", "Birth certificate", "Proof of address") for p in case.papers)):
        raise Refused(422, "The numbers in the case do not fit together.")
    if NI_NUMBER.search(json.dumps(case.model_dump(mode="json"), ensure_ascii=False)):
        raise Refused(422, "The case holds a National Insurance number, so it was not kept.")
    return case


def take(store, body):
    """Keeps a new case, or a higher pass of a known one. Anything else changes nothing. The review starts in the same moment when all files are here already."""
    case = _read_case(body)
    store.take_case(case.model_dump(mode="json"), rules.TODAY)
    return {"taken": True}


def take_file(store, client_id, paper_id, kind, content):
    case = store.case(client_id)
    if case is None or paper_id not in [p["paper_id"] for p in case["body"]["papers"]]:
        raise Refused(404, "There is no such paper in a case.")
    if len(content) > MOST_BYTES:
        raise Refused(413, "The file is larger than 20 MB.")
    start, ending = STARTS.get(kind.split(";")[0].strip().lower(), (None, None))
    if start is None or not content.startswith(start):
        raise Refused(415, "The file is not a PDF, JPG or PNG.")
    code = hashlib.sha256(content).hexdigest()
    if (held := case["files"].get(paper_id)) is not None:
        if held["code"] != code:
            raise Refused(409, "Another file is here under this number.")
        return {"taken": True}
    if ending == "pdf":
        try:
            text = reading.text_of(io.BytesIO(content))
        except Exception:  # a broken or locked file can fail in many ways. It is kept, and treated like a scan
            text, ending = "", "unreadable"
        if NI_NUMBER.search(text):
            store.note_once(client_id, "File refused", "New clients", {"input": {"paper": paper_id}, "result": "A National Insurance number is in this file, so it was not kept."})
            raise Refused(422, "The file holds a National Insurance number, so it was not kept.")
    file = f"{NEW}/{client_id}/{paper_id}.{ending}"
    place = store.file.parent / file
    place.parent.mkdir(parents=True, exist_ok=True)
    place.write_bytes(content)
    store.take_file(client_id, paper_id, file, code)
    return {"taken": True}


def missing_files(case):
    return [p["paper_id"] for p in case["body"]["papers"] if p["paper_id"] not in case["files"]]


def answer(store, client_id):
    """One of the 4 answers, or the files that are still missing. "Being checked" is the answer whenever nothing else is true."""
    case = store.case(client_id)
    if case is None:
        raise Refused(404, "There is no such case.")
    if missing := missing_files(case):
        return {"files_wanted": missing}
    status, number = case["status"], {"pass_number": case["body"]["pass_number"]}
    if status == REJECTED or store.call_wanted(client_id):  # a later answer waits until the call is recorded
        return {"answer": PHONE, **number}
    if status == APPROVED:
        return {"answer": APPROVED, **number, "approval_number": f"AML-{case['decision']}"}
    if status == ASK and (asked := json.loads(case["notes"]).get(ASKED)):
        return {"answer": MORE, **number, "papers": asked.split("; ")}
    return {"answer": CHECKING, **number}


def approved(store):
    """The applications with an approval of a person that counts for the last pass. None that still waits for the call with New Business."""
    waiting = {one["client"] for one in store.calls_wanted()}
    return {"approved": [{"application_id": c["body"]["application_id"], "client_id": c["client"]} for c in store.cases() if c["status"] == APPROVED and not missing_files(c) and c["client"] not in waiting]}


def _day(text):
    return date.fromisoformat(text) if text else None


def as_client(case):
    """The case in the form of a client in client-records.xlsx (records.py). A paper counts from the moment when its file is here."""
    body, number = case["body"], case["client"]
    c = body["client"]
    return {"id": number, "name": c["client_name"], "kind": c["client_type"], "regulated": c["regulated"] == "Yes", "country": c["country"], "product": c["product"], "amount": c["amount"],
            "met": c["how_met"], "wealth": c["source_of_wealth"], "since": None, "last_review": None, "last_rating": None, "note": None, "judged": None,
            "people": [{"id": p["person_id"], "client": number, "role": p["role"], "name": p["full_name"], "born": _day(p["date_of_birth"]), "nationality": p["nationality"], "country": p["country"],
                        "address": p["address"], "share": p["share_owned"], "job": p["job"]} for p in body["people"]],
            "papers": [{"id": p["paper_id"], "client": number, "person": p["person_id"], "kind": p["type"], "issued": _day(p["issue_date"]), "expires": _day(p["expiry_date"]),
                        "file": case["files"][p["paper_id"]]["file"], "scan": {"values": {k: v for k, v in p["read"].items() if v}, "confirmed_by": p["confirmed_by"]}}
                       for p in body["papers"] if p["paper_id"] in case["files"]],
            "case": {"application": body["application_id"], "pass_number": body["pass_number"], "waits": bool(missing_files(case))}}


def everybody(file, store):
    """The clients of the file, and those that New clients passed on. A case takes the place of the old details of the same client."""
    new = {case["client"]: as_client(case) for case in (store.cases() if store else [])}
    return [new.pop(client["id"], client) for client in records.load(file)] + list(new.values())


def passed_on(client):
    return "Passed on by New clients" if client["case"]["pass_number"] == 1 else "Passed on again by New clients"


def suggested(client, state):
    """What the AML team probably wants to ask for: what the fixed rules found missing."""
    if not state["fixed"]["level"]:
        return []
    missing = {m["what"] for m in report.missing_items(client, state["fixed"], screening.result(state["matches"])["pep"])}
    return [name for name, ours in CAN_ASK.items() if ours in missing]
