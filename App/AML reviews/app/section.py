"""The AML part behind the section "AML reviews" of the policy admin system (core admin, tool 6). It is the same app, without a sign-in of its own.

Core admin signs people in, checks who may open the section, and passes on who asks. It proves itself with a key that it makes new at each start and
gives to this program in AML_SECTION_KEY. The key is never saved. Start: python -m app.section
"""
import base64
import hashlib
import hmac
import json
import os
import re
import sys
import threading
from contextlib import closing
from pathlib import Path

import uvicorn
from fastapi.responses import JSONResponse, PlainTextResponse, Response

from app import accounts, checks, llm, main, newclients, nightly, onlyone, pages, reading, records, reviewpage, rules, screening
from app.store import Store

AT, LINK, APPROVED = "/aml", "/aml-link/stopped", "/aml-link/approved"  # core admin uses the same addresses
CASES = "/aml-link/new-clients/cases"  # what core admin passes on for New clients
KEY_NAME, SHORTEST_KEY = "AML_SECTION_KEY", 20
STAFF_NAME = "AML_STAFF_FILE"  # the list that core admin signs people in with. Our own list does not have the Head of New Business
PORT = 8011  # not 8001, so that the app of its own can never answer in our place
LOCKED = "AML information is not shown here. If you need it, phone the Money Laundering Reporting Officer on extension 4310."
OF_THE_APP_ALONE = {"/sign-in", "/sign-out", "/set-up"}
_ADDRESS = re.compile(r'((?:href|action|src)=")/')  # what people typed is escaped, so it has no such quote
_HEADER = re.compile(r"<header>.*?</header>", re.S)
_MENU = re.compile(r'<nav class="menu"[^>]*><div class="own">(.*?)</div>.*?</nav>', re.S)
_HERE = re.compile(r'<a href="/aml"[^>]*>([^<]*)</a>')  # the section in the menu of core admin
FRAME = "X-Frame"  # core admin's own header and menu for this person, so that the section looks like every other page there
_SCRIPTS = " ".join(f"'sha256-{base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()}'"
                    for script in (pages.SCRIPT, reviewpage.PANEL, reviewpage.SWITCH.partition("<script>")[2].partition("</script>")[0]))
# The browser refuses anything from another address, and every script that is not one of our three
ONLY_OURS = (f"default-src 'none'; style-src 'unsafe-inline'; script-src {_SCRIPTS}; connect-src 'self'; img-src 'self'; form-action 'self'; "
             "frame-ancestors 'none'; base-uri 'none'")


def _is_stopped(client, listed, source, store, closed, added):
    """Yes while a sanctions match is possible or confirmed, and when the company has closed. A match ends only when it was marked as false in the MLRO's place."""
    matches = screening.settle(screening.screen(client, listed), store.marks(client["id"]), records.fingerprint(client), listed)
    if screening.result(matches)["sanctions"]:
        return True
    client = records.after_decision(client, closed, added)
    return nightly._ended(checks.register_status(client, "Company register check", lambda file: reading.text_of(store.folder_of(file, source.folder) / file)))


def stopped(source, store):
    """The clients whose payments are stopped, and all clients that this part knows. Fixed rules, without a review and without the AI model.

    When one client cannot be read, this fails. A shorter list would let money out."""
    clients, listed, closed, added = newclients.everybody(source.records, store), records.load_lists(source.lists), store.closed(), store.added_papers()
    return {"stopped": [c["id"] for c in clients if _is_stopped(c, listed, source, store, closed, added)], "known": [c["id"] for c in clients]}


async def _body(request, most):
    """What was sent, but never much more than what is allowed."""
    parts, size = [], 0
    async for part in request.stream():
        size += len(part)
        if size > most:
            raise newclients.Refused(413, "This is too large.")
        parts.append(part)
    return b"".join(parts)


async def _new_clients(request, store):
    """The case, its files and the answer. Nobody is signed in here, and nothing in an error repeats what was sent."""
    steps = request.url.path.removeprefix(CASES).split("/")[1:]
    try:
        match request.method, steps:
            case "POST", []:
                return JSONResponse(newclients.take(store, await _body(request, newclients.MOST_IN_CASE)))
            case "POST", [client, "papers", paper]:
                return JSONResponse(newclients.take_file(store, client, paper, request.headers.get("content-type", ""), await _body(request, newclients.MOST_BYTES)))
            case "GET", [client, "answer"]:
                return JSONResponse(newclients.answer(store, client))
    except newclients.Refused as why:
        return PlainTextResponse(str(why), why.status)
    return PlainTextResponse("", 404)


def frame_of(request):
    """(header, menu) of core admin. Without them, or when they are not clear, the page has a plain header with the way back."""
    try:
        found = json.loads(base64.b64decode(request.headers.get(FRAME, ""), validate=True))
        return str(found["header"]), str(found["menu"])
    except (ValueError, KeyError, TypeError):
        return ('<header><a class="brand" href="/"><span><strong>Fernhaven Wealth</strong><span>Policy admin</span></span></a></header>',
                '<nav class="menu" id="pages" aria-label="Pages"><a href="/">Policy admin</a><a href="/aml">AML reviews</a></nav>')


def _in_the_section(html, header, menu):
    """The page with all its addresses under /aml, inside the frame of core admin. Its own menu stands below "AML reviews". A person signs out there."""
    html = _ADDRESS.sub(rf"\1{AT}/", html)
    own = _MENU.search(html)
    if own:
        under = _HERE.sub(lambda here: f'<a href="/aml" aria-current="true">{here[1]}</a><div class="under">{own[1]}</div>', menu, count=1)
        html = html[:own.start()] + under + html[own.end():]
    return _HEADER.sub(lambda _: header, html, count=1)


def create(key, source, database, runs, staff_file, ask=llm.ask, is_running=llm.is_running, **more):
    def who(request):
        """The account of the person that core admin names, or None. The staff file is read each time, so a closed account counts at once."""
        name = request.headers.get("X-Person")
        return next(({"name": n, "person": person, "job": job, "team": team} for n, person, job, team, status in accounts.staff_list(staff_file)
                     if n == name and status == "Active" and n in main.WITH_ACCESS), None)

    app, store = main.create_app(source, database, runs, staff_file, ask, is_running, who=who, **more), Store(database)

    async def answer(request, call_next):
        path = request.url.path
        if not hmac.compare_digest(request.headers.get("X-Section-Key", "").encode(), key.encode()):
            return PlainTextResponse(LOCKED, 403)
        if path == LINK:
            if request.method != "GET":
                return PlainTextResponse("", 405)
            return JSONResponse(stopped(source, store))
        if path == APPROVED and request.method == "GET":
            return JSONResponse(newclients.approved(store))
        if path == CASES or path.startswith(CASES + "/"):
            given = await _new_clients(request, store)
            if request.method == "POST" and given.status_code == 200 and store.unfinished_reviews() and not rules.problems(source.library) and is_running():
                threading.Thread(target=main.do_reviews, args=(source, store, ask), name="review", daemon=True).start()
            return given
        if who(request) is None:
            return PlainTextResponse(LOCKED, 403)
        inside = path.removeprefix(AT) or "/"
        if not path.startswith(AT + "/") and path != AT or inside in OF_THE_APP_ALONE:
            return PlainTextResponse("", 404)
        request.scope["path"], request.scope["raw_path"] = inside, inside.encode()
        given = await call_next(request)
        headers = {name: value for name, value in given.headers.items() if name != "content-length"}
        if headers.get("location", "").startswith("/"):
            headers["location"] = AT + headers["location"]
        body = b"".join([part async for part in given.body_iterator])
        if headers.get("content-type", "").startswith("text/html"):
            body = _in_the_section(body.decode("utf-8"), *frame_of(request)).encode("utf-8")
            headers["content-security-policy"] = ONLY_OURS
        return Response(body, given.status_code, headers)

    @app.middleware("http")
    async def section(request, call_next):
        given = await answer(request, call_next)
        given.headers["Cache-Control"] = "no-store"
        return given

    return app


def staff_file():
    return Path(os.environ.get(STAFF_NAME) or main.STAFF)


def serve():
    key = os.environ.pop(KEY_NAME, "")
    if len(key) < SHORTEST_KEY:
        sys.exit(f"This program is started by the policy admin system, which gives it a key in {KEY_NAME}.")
    with closing(onlyone.hold_or_stop(main.DATABASE)):
        app = create(key, main.SOURCE, main.DATABASE, main.RUNS, staff_file())
        threading.Thread(target=main._every_day, args=(main.SOURCE, Store(main.DATABASE)), daemon=True).start()
        uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    serve()
