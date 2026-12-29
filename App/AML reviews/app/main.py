"""The app and its pages."""
import logging
import secrets
import threading
import time
from contextlib import closing
from datetime import datetime
from html import escape
from pathlib import Path
from urllib.parse import quote

import uvicorn
from fastapi import Depends, FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app import accounts, approval, calls, checks, corrections, decisions, evidencepage, llm, newclients, newpapers, nightly, onlyone, paperspage, recordpage, records, review, reviewpage, rules, screening, testpages, testruns, wealth, workpage
from app.pages import alert, bullets, page, with_menu
from app.store import Replaced, Store

PROJECT = Path(__file__).resolve().parent.parent
LIBRARY = PROJECT.parent / "Shared" / "Library"
RECORDS = PROJECT / "data" / "client-records.xlsx"
LISTS = PROJECT / "data" / "screening-lists.xlsx"
RUNS = PROJECT / "app-data" / "tests"
DATABASE = PROJECT / "app-data" / "aml.db"
STAFF = PROJECT.parent / "Shared" / "staff-accounts.xlsx"
SOURCE = review.Source(RECORDS, LISTS, RECORDS.parent, LIBRARY)
PORT = 8001  # the company assistant uses 8000, and the complaints agent 8002

SIGNED_OUT_AFTER = 30 * 60  # seconds without activity
COOKIE = "aml_signed_in"  # each of the three tools has its own, because a browser shares cookies between ports

NOT_CORRECT = "The sign-in name or password is not correct."
NO_ACCESS = "You do not have access to the AML agent."
NOT_THIS_PAGE = "You do not have access to this page."

# Who can open each page
AML = set(decisions.ROLES)
NEW_BUSINESS, HEAD, RECORD, TESTS = {"newbusiness"}, {"headnewbusiness"}, {"mlro", "senioraml"}, {"mlro"}
WITH_ACCESS = AML | NEW_BUSINESS | HEAD
MENU = [("/", "Work list", AML), ("/clients", "Find a client", AML), ("/papers", "Papers needed", NEW_BUSINESS), ("/calls", "Calls", HEAD), ("/record", "Record", RECORD)]

one_at_a_time = threading.Lock()  # the laptop has room for one reading by the AI model


def _match_line(m):
    return f"{m['who']}: {m['suggestion']} with {m['id']}, {m['name']} ({m['list']})" + (f". {m['link']}" if m["link"] else "")


def checks_page(records_file, lists_file, library, store=None):
    problems = rules.problems(library)
    if problems:
        return page("Client checks", bullets(problems))
    closed, added = (store.closed(), store.added_papers()) if store else ({}, {})
    clients = [records.after_decision(c, closed, added) for c in newclients.everybody(records_file, store)]
    listed = records.load_lists(lists_file)
    rows = []
    for client in clients:
        stop = checks.product(client)
        level, reasons, missing, second, matches, rated = "Not checked", [], [], [], [], "Not rated"
        if not stop:
            found = screening.screen(client, listed)
            result = screening.result(found)
            matches = [_match_line(m) for m in found] + (["On hold. Send to the MLRO today"] if result["status"] else [])
            done = store.last_review(client["id"]) if store else None
            if done:
                read = done["state"]
                level, reasons, missing = read["fixed"]["level"], read["fixed"]["level_why"], read["fixed"]["missing"]
                made = store.decisions(done["id"])
                decided = decisions.is_closed(made)
                rated = (decisions.NOT_JUDGED if wealth.waits(read) and not decided
                         else f"{read['fixed']['rating']}, " + (f"{made[-1]['status'].lower()} by {made[-1]['who']}" if decided else "suggested by the agent"))
            else:
                level, reasons = checks.level(client, {"permission": None, "rating": client["last_rating"], **result})
                missing = [p["text"] for p in checks.details(client) + checks.papers(client, level, client["last_rating"] == "High" or result["pep"])]
                rated = f"{client['last_rating'] or 'None'}, from the last review"
            second = [f"Possible second record: {s['client']}, {s['name']}, born {checks.day(s['born'])}"
                      for s in checks.second_records(client, clients)]
        why = bullets(reasons) if client["regulated"] and reasons else ""
        rows.append(f'<tr id="{escape(client["id"])}"><td><a href="/client/{escape(client["id"])}">{escape(client["id"])}</a></td><td>{escape(client["name"])}<br>{escape(client["kind"])}</td>'
                    f"<td>{escape(client['product'])}</td><td>{bullets(([stop] if stop else []) + second)}</td>"
                    f"<td>{level}{why}</td><td>{'Not checked' if stop else bullets(missing)}</td>"
                    f"<td>{'Not checked' if stop else bullets(matches)}</td><td>{escape(rated)}</td></tr>")
    return page("Client checks", f"<p>Today is {checks.day(rules.TODAY)}. These are fixed rules. Open a client to start a review.</p>"
                 "<p>Until the agent has reviewed a client, the row shows the rating from the last review. Only a person can confirm a match.</p><div class=wide><table class=list><thead><tr><th>Client</th><th>Name and type</th><th>Product</th>"
                 "<th>Not allowed, or a second record</th><th>Level of checks</th><th>Missing or out of date</th><th>Similar names on the lists</th><th>Rating</th></tr></thead>"
                 f"<tbody>{''.join(rows)}</tbody></table></div>")


def _find(client_id, records_file, store):
    client = next((c for c in newclients.everybody(records_file, store) if c["id"] == client_id), None)
    return records.after_decision(client, store.closed(), store.added_papers()) if client else None


def client_page(client_id, records_file, store, name=None, problem="", typed=None):
    client = _find(client_id, records_file, store)
    return reviewpage.review_page(client, store, name, problem, typed) if client else None


def do_reviews(source, store, ask=llm.ask):
    """Goes on with each review that is not finished, one at a time. Also after the app was closed in the middle of one."""
    with one_at_a_time:
        for number in store.unfinished_reviews():
            client = store.review(number)["client"]
            try:
                state = review.go_on(number, source, store, ask)
            except Replaced:  # New clients passed the case on again
                continue
            except Exception as error:  # the page must show why it stopped, and the other reviews go on
                logging.exception("The review of %s stopped", client)
                store.stop_review(number, llm.NOT_RUNNING_NOW if isinstance(error, OSError) else llm.NOT_FINISHED)
                continue
            if approval.finish(number, store):
                continue
            store.set_status(client, decisions.status(state, store.decisions(number)), state["fixed"]["approver"], number)


def start_review(client_id, source, store, account, ask=llm.ask, is_running=llm.is_running):
    """Opens a review and lets the agent work on it. Returns a page with a message if that is not possible, and None when it worked."""
    client = _find(client_id, source.records, store)
    if client is None:
        return page("Client not found", "")
    if client.get("case", {}).get("waits"):
        return page(client_id, f"<p>{newclients.WAITS}</p>")
    if not is_running():
        return page(client_id, f'<p>{llm.NOT_RUNNING}</p><p><a href="/client/{escape(client_id)}">Back to the client</a></p>')
    review.start(client_id, store, account["name"], decisions.shown(account))
    store.open_review(client_id, client["name"], client["last_rating"], checks.next_review(client), None, "Agent working")
    threading.Thread(target=do_reviews, args=(source, store, ask), name="review", daemon=True).start()
    return None


def work_page(store, library, message="", name=None, model_runs=True):
    return workpage.work_page(store, rules.problems(library), message, name, model_runs)


def _nightly(source, store, scheduled):
    with one_at_a_time:
        now = datetime.now()
        if not scheduled or nightly.is_due(store, now):
            nightly.run(source.records, source.lists, source.folder, store, now, scheduled)


def _every_day(source, store):
    """Runs the daily check at 02:00, or as soon as the app is open again, and goes on with reviews that were cut off. It looks once a minute."""
    while True:
        try:
            if nightly.is_due(store, datetime.now()) and not rules.problems(source.library):
                _nightly(source, store, scheduled=True)
            if store.unfinished_reviews() and not rules.problems(source.library) and llm.is_running():
                do_reviews(source, store)
        except Exception:  # one failed check must not end the clock
            logging.exception("The nightly check stopped")
        time.sleep(60)


class SignInNeeded(Exception):
    pass


class NotAllowed(Exception):
    def __init__(self, account, message):
        self.account, self.message = account, message


def create_app(source, database, runs, staff_file, ask=llm.ask, is_running=llm.is_running, clock=time.time, who=None):
    """The web app. The code tests give their own database, clock and stand-in for the AI model.

    who is for the section in the policy admin system (section.py), which signs people in itself: it gives the account of the person who asks."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    store, staff = Store(database), accounts.Accounts(database, clock)
    signed_in = {}  # {secret in the browser's cookie: [sign-in name, time of the last activity]}

    # ---- signing in ----

    def allowed(names):
        """Lets only these people in. A closed account counts at once."""
        def person(request: Request):
            if who:
                account = who(request)
                if account["name"] not in names:
                    raise NotAllowed(account, NOT_THIS_PAGE)
                return account
            key = request.cookies.get(COOKIE)
            name, last = signed_in.get(key, (None, 0))
            account = staff.get(name) if name and clock() - last <= SIGNED_OUT_AFTER else None
            if not account:
                signed_in.pop(key, None)
                raise SignInNeeded
            if "refresh" not in request.query_params:  # a page that opens itself again is not activity
                signed_in[key] = [name, clock()]
            if name not in names:
                raise NotAllowed(account, NOT_THIS_PAGE if name in WITH_ACCESS else NO_ACCESS)
            return account
        return Depends(person)

    def show(html, account, status=200, here=""):
        return HTMLResponse(with_menu(html, account, [(address, words) for address, words, names in MENU if account["name"] in names], here), status)

    def not_found(title, account):
        return show(page(title, ""), account, 404)

    @app.exception_handler(SignInNeeded)
    def sign_in_needed(request, error):
        return RedirectResponse("/sign-in" if staff.are_set_up() else "/set-up", 303)

    @app.exception_handler(NotAllowed)
    def not_allowed(request, error):
        return show(page("No access", f"<p>{error.message}</p>"), error.account, 403)

    @app.get("/set-up")
    def set_up_page():
        if staff.are_set_up():
            return RedirectResponse("/sign-in", 303)
        return HTMLResponse(page("Set up the accounts", """<p>This creates a password for each made-up person. The passwords are shown once, on the next page.</p>
<form method="post" action="/set-up"><button>Create the passwords</button></form>"""))

    @app.post("/set-up")
    def set_up():
        people = accounts.staff_list(staff_file)
        try:
            passwords = staff.set_up(people)
        except accounts.AlreadySetUp:
            return RedirectResponse("/sign-in", 303)
        rows = "".join(f"<tr><td>{escape(name)}</td><td>{escape(job)}</td><td><code>{passwords[name]}</code></td></tr>" for name, _, job, _, _ in people)
        return HTMLResponse(page("The passwords", f"""<p><strong>This page cannot be opened again.</strong> Copy the passwords to a safe place now, not into a file in the
project folder. The app keeps only a scrambled form of them.</p><div class=wide><table class=list><thead><tr><th>Sign-in name</th><th>Job</th><th>Password</th></tr></thead><tbody>{rows}</table></div>
<p><a href="/sign-in">Go to Sign in</a></p>"""), headers={"Cache-Control": "no-store"})

    def sign_in_form(message=""):
        return HTMLResponse(page("Sign in", alert(message) + """<form class="small" method="post" action="/sign-in">
<p><label>Sign-in name<br><input name="name" required autofocus autocomplete="username"></label></p>
<p><label>Password<br><input name="password" type="password" required autocomplete="current-password"></label></p><button>Sign in</button></form>"""))

    @app.get("/sign-in")
    def sign_in_page():
        return sign_in_form() if staff.are_set_up() else RedirectResponse("/set-up", 303)

    @app.post("/sign-in")
    def sign_in(name: str = Form(""), password: str = Form("")):
        account = staff.sign_in(name.strip(), password)
        if not account:
            return sign_in_form(NOT_CORRECT)
        key = secrets.token_urlsafe(32)
        signed_in[key] = [account["name"], clock()]
        answer = RedirectResponse("/", 303)
        answer.set_cookie(COOKIE, key, httponly=True, samesite="strict")
        return answer

    @app.post("/sign-out")
    def sign_out(request: Request):
        signed_in.pop(request.cookies.get(COOKIE), None)
        return RedirectResponse("/sign-in", 303)

    # ---- the work list and the clients ----

    def work_list(account, message=""):
        return show(work_page(store, source.library, message, account["name"], is_running()), account, here="/")

    @app.get("/")
    def home(account=allowed(WITH_ACCESS)):
        own = "/papers" if account["name"] in NEW_BUSINESS else "/calls" if account["name"] in HEAD else ""
        return RedirectResponse(own, 303) if own else work_list(account)

    @app.post("/nightly")
    def run_nightly(account=allowed(AML)):
        if rules.problems(source.library):
            return work_list(account)
        if one_at_a_time.locked():
            return work_list(account, "The agent is busy with a review or a test. Try again when it is done.")
        _nightly(source, store, scheduled=False)
        return RedirectResponse("/", 303)

    @app.post("/away")
    def mark_away(away: str = Form(""), account=allowed(decisions.SETS_AWAY)):
        if away in ("yes", "no") and (away == "yes") != store.mlro_away():
            store.set_mlro_away(away == "yes", decisions.shown(account))
        return RedirectResponse("/", 303)

    @app.post("/automatic")
    def switch_automatic(automatic: str = Form(""), account=allowed(AML)):
        if account["name"] != "mlro":
            store.note("", None, "Switch refused", decisions.shown(account), {"input": {"automatic approval": automatic}, "result": decisions.ONLY_MLRO_SWITCH})
            raise NotAllowed(account, decisions.ONLY_MLRO_SWITCH)
        if automatic in ("on", "off") and (automatic == "on") != store.automatic():
            store.set_automatic(automatic == "on", decisions.shown(account))
        return RedirectResponse("/", 303)

    @app.get("/clients")
    def all_clients(account=allowed(AML)):
        return show(checks_page(source.records, source.lists, source.library, store), account, here="/clients")

    @app.get("/client/{client_id}")
    def one_client(client_id: str, account=allowed(AML)):
        shown = client_page(client_id, source.records, store, account["name"])
        return show(shown, account, here="/clients") if shown else not_found("Client not found", account)

    @app.get("/client/{client_id}/evidence/{review_number}/{place}")
    def evidence(client_id: str, review_number: int, place: int, account=allowed(AML)):
        row = store.review(review_number)
        found = reviewpage.all_evidence(row["state"]) if row and row["client"] == client_id and row["finished"] else []
        if not 0 <= place < len(found):
            return not_found("This evidence was not found", account)
        return show(evidencepage.evidence_page(client_id, found[place], source, store), account, here="/clients")

    @app.post("/client/{client_id}/review")
    def new_review(client_id: str, account=allowed(AML)):
        problems = rules.problems(source.library)
        if problems:
            return show(page("Client checks", bullets(problems)), account)
        message = start_review(client_id, source, store, account, ask, is_running)
        return show(message, account) if message else RedirectResponse(f"/client/{client_id}", 303)

    def finished_review(client_id, typed):
        """The review that a form is about, or None."""
        number = typed.get("review", "")
        row = store.review(int(number)) if number.isdecimal() and typed.get("changes", "").isdecimal() else None
        return row if row and row["client"] == client_id and row["finished"] else None

    def not_possible(account):
        return show(page("This choice is not possible", ""), account, 400)

    @app.post("/client/{client_id}/change")
    async def correct(client_id: str, request: Request, account=allowed(AML)):
        typed = {name: value for name, value in (await request.form()).items() if isinstance(value, str)}
        row = finished_review(client_id, typed)
        if row is None:
            return not_possible(account)
        try:
            goes_on = corrections.change(store, source, row["id"], int(typed["changes"]), account, typed.get("what", ""), typed.get("to", ""), typed.get("reason", ""), typed)
        except decisions.NotPossible:
            return not_possible(account)
        except (decisions.Refused, decisions.NotComplete) as why:
            return show(client_page(client_id, source.records, store, account["name"], str(why)), account, here="/clients")
        if goes_on:
            threading.Thread(target=do_reviews, args=(source, store, ask), name="review", daemon=True).start()
        return RedirectResponse(f"/client/{client_id}", 303)

    @app.post("/client/{client_id}/decide")
    async def decide(client_id: str, request: Request, account=allowed(AML)):
        typed = {name: value for name, value in (await request.form()).items() if isinstance(value, str)}
        row, seen, choice = finished_review(client_id, typed), typed.get("seen", ""), typed.get("choice")
        if row is None or not seen.isdecimal() or choice not in decisions.CHOICES:
            return not_possible(account)
        notes = [typed.get(f"note{i}", "") for i in range(len(decisions.to_settle(row["state"])))]
        asked = [name for i, name in enumerate(newclients.CAN_ASK) if typed.get(f"need{i}")]
        try:
            decisions.decide(store, row["id"], int(seen), int(typed["changes"]), account, choice, typed.get("reason", ""), notes, asked)
        except (decisions.Refused, decisions.NotComplete) as why:
            return show(client_page(client_id, source.records, store, account["name"], str(why), typed), account, here="/clients")
        return RedirectResponse(f"/client/{client_id}", 303)

    def about_approval(do, client_id, number, account):
        """Runs one action on an automatic approval, and shows the page of the client."""
        row = finished_review(client_id, {"review": number, "changes": "0"})
        if row is None:
            return not_possible(account)
        try:
            do(row["id"])
        except decisions.NotPossible:
            return not_possible(account)
        except (decisions.Refused, decisions.NotComplete) as why:
            return show(client_page(client_id, source.records, store, account["name"], str(why)), account, here="/clients")
        return RedirectResponse(f"/client/{client_id}", 303)

    @app.post("/client/{client_id}/again")
    def open_again(client_id: str, review: str = Form(""), reason: str = Form(""), account=allowed(AML)):
        client = _find(client_id, source.records, store)
        return about_approval(lambda number: decisions.open_again(store, number, account, reason, client["name"], client["last_rating"]), client_id, review, account)

    @app.post("/client/{client_id}/second-check")
    def second_check(client_id: str, review: str = Form(""), reason: str = Form(""), account=allowed(AML)):
        return about_approval(lambda number: decisions.second_check(store, number, account, reason), client_id, review, account)

    # ---- New Business ----

    @app.get("/papers")
    def papers_needed(account=allowed(NEW_BUSINESS)):
        return show(paperspage.list_page(newpapers.waiting(store, source)), account, here="/papers")

    def papers_of(client_id, account, message=""):
        client = _find(client_id, source.records, store)
        if client is None:
            return not_found("Client not found", account)
        return show(paperspage.client_page(client, newpapers.needed(store, client), message), account, here="/papers")

    @app.get("/papers/{client_id}")
    def papers_of_one_client(client_id: str, account=allowed(NEW_BUSINESS)):
        return papers_of(client_id, account)

    @app.post("/papers/{client_id}")
    def add_paper(client_id: str, paper: str = Form(""), file: UploadFile = File(None), account=allowed(NEW_BUSINESS)):
        if _find(client_id, source.records, store) is None:
            return not_found("Client not found", account)
        if not is_running():
            return papers_of(client_id, account, newpapers.NOT_RUNNING)
        content = file.file.read(newpapers.MOST_BYTES + 1) if file else b""
        try:
            told = newpapers.add(store, source, client_id, account, paper, content, ask)
        except decisions.NotPossible:
            return not_possible(account)
        except decisions.Refused as why:
            return papers_of(client_id, account, str(why))
        return papers_of(client_id, account, told)

    @app.get("/calls")
    def calls_wanted(account=allowed(HEAD)):
        return show(calls.list_page(store, accounts.staff_list(staff_file)), account, here="/calls")

    @app.post("/calls/{client_id}")
    async def record_call(client_id: str, request: Request, account=allowed(HEAD)):
        typed, staff_now = {name: value for name, value in (await request.form()).items() if isinstance(value, str)}, accounts.staff_list(staff_file)
        try:
            if not calls.record(store, client_id, typed, account, staff_now):
                return not_found("The AML team is not waiting for this call", account)
        except calls.Refused as why:
            return show(calls.list_page(store, staff_now, str(why)), account, here="/calls")
        return RedirectResponse("/calls", 303)

    # ---- the record ----

    @app.get("/record")
    def record_page(request: Request, account=allowed(RECORD)):
        return show(recordpage.record_page(store, request.query_params, account["name"]), account, here="/record")

    @app.get("/record/{number}/pdf")
    def record_pdf(number: int, account=allowed(TESTS)):
        row = store.review(number)
        if not row or not row["finished"] or not decisions.is_closed(store.decisions(number)):
            return not_found("This review is not finished", account)
        name = next(c["name"] for c in newclients.everybody(source.records, store) if c["id"] == row["client"])
        return Response(recordpage.review_pdf(row, name, store), media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{row["client"]} review {number}.pdf"'})

    # ---- tests ----

    def run_test_now(name):
        with one_at_a_time:
            testruns.work(name, runs, source.library)

    @app.get("/tests")
    def tests(account=allowed(TESTS)):
        return show(testpages.list_page(runs), account, here="/tests")

    @app.post("/tests")
    def run_test(account=allowed(TESTS), folder: str = Form(), answers: str = Form()):
        chosen = (PROJECT / folder).resolve()
        problems = rules.problems(source.library)
        message = ("Choose a folder inside the project folder." if not chosen.is_relative_to(PROJECT) or "/" in answers or "\\" in answers
                   else " ".join(problems) if problems else "The AI model is not running. The test has not started." if not is_running() else "")
        if message:
            return show(testpages.list_page(runs, message), account, here="/tests")
        try:
            name = testruns.start(chosen, answers, runs)
        except ValueError as error:
            return show(testpages.list_page(runs, str(error)), account, here="/tests")
        threading.Thread(target=run_test_now, args=(name,), daemon=True).start()
        return RedirectResponse(f"/tests/{quote(name)}", 303)

    @app.get("/tests/{name}")
    def one_run(name: str, account=allowed(TESTS)):
        shown = testpages.run_page(name, runs)
        return show(shown, account, here="/tests") if shown else not_found("Test run not found", account)

    @app.get("/tests/{name}/pdf")
    def test_report(name: str, account=allowed(TESTS)):
        file = testpages.run_pdf(name, runs)
        if not file:
            return not_found("This test run has no results yet", account)
        return Response(file, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="Test report {name}.pdf"'})

    @app.post("/tests/{name}/decide")
    def mark(name: str, account=allowed(TESTS), client: str = Form(), part: str = Form(), owner: str = Form(), reason: str = Form("")):
        if testruns.load(name, runs) is None:
            return not_found("Test run not found", account)
        try:
            testruns.decide(name, runs, client, part, owner, reason)
        except ValueError as error:
            return show(testpages.run_page(name, runs, str(error)), account, here="/tests")
        return RedirectResponse(f"/tests/{quote(name)}", 303)

    return app


def serve():
    with closing(onlyone.hold_or_stop(DATABASE)):
        app = create_app(SOURCE, DATABASE, RUNS, STAFF)
        threading.Thread(target=_every_day, args=(SOURCE, Store(DATABASE)), daemon=True).start()
        uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    serve()
