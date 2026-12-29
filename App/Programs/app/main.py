"""The web pages: signing in and the home page. Every text from a record is made safe before it reaches the browser."""
import threading
import time
from datetime import datetime
from html import escape
from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import account_pages, accounts, aml_link, aml_pages, approval_pages, charge_pages, crm_link, documents_door, door, explain_pages, message_pages, mistake_pages, model, money_in_pages, needs, new_clients_door, pages, payment_pages, payments_door, portal_requests, reading_pages, record_page, request_pages, stop_pages, task_pages, tests_page, updates
from app.pages import pounds, table
from app.rules import text
from app.starting import FIRST_WORKING_DAY
from app.test_copy import TestCopy
from app.tool import Tool
from app.web import COOKIE, Web

PROJECT = Path(__file__).resolve().parent.parent
PORT = 8005  # 8000 to 8004 belong to the other tools


def staff_file():
    """The CRM makes the company's one list. Until it is there, this tool uses its practice copy with the same columns."""
    shared = PROJECT.parent / "Shared" / "company-staff.xlsx"
    return shared if shared.exists() else PROJECT / "data" / "practice-staff.xlsx"


def create_app(tool, staff, seconds=time.time, copy=None, door_key=None, portal_key=None, crm_key=None, calls_key=None, payments_key=None):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=pages.STATIC))
    web = Web(app, tool, staff, seconds, copy)
    web.handle_errors()

    @app.middleware("http")
    async def only_our_own_files(request, call_next):
        answer = await call_next(request)
        if request.method == "GET" and answer.status_code == 200 and hasattr(request.state, "desk"):
            if not request.url.path.startswith("/aml/static/"):
                await run_in_threadpool(web.note_the_view, request)
        answer.headers.setdefault("Content-Security-Policy", pages.ONLY_OURS)  # only a page of the AML part brings its own, just as strict
        answer.headers["X-Content-Type-Options"] = "nosniff"
        if not request.url.path.startswith("/static"):
            answer.headers["Cache-Control"] = "no-store"  # so that nobody sees a client with the Back button after signing out
        return answer

    # Signing in

    @app.get("/set-up", response_class=HTMLResponse)
    def set_up_page():
        if staff.are_set_up():
            return RedirectResponse("/sign-in", status_code=303)
        return pages.page("Set up the accounts", """<div class="small"><p>This creates a password for each made-up person. The passwords are shown
once, on the next page. Have your password manager or a sheet of paper ready.</p>
<form method="post" action="/set-up"><button>Create the passwords</button></form></div>""")

    @app.post("/set-up", response_class=HTMLResponse)
    def set_up():
        listed = accounts.staff_list(staff_file())
        try:
            passwords = staff.set_up(listed)
        except accounts.AlreadySetUp:
            return RedirectResponse("/sign-in", status_code=303)
        jobs = {row[0]: row[2] for row in listed}
        rows = [[escape(name), escape(jobs[name]), f"<code>{password}</code>"] for name, password in passwords.items()]
        return pages.page("The passwords", """<p><strong>This page cannot be opened again.</strong> Copy the passwords to a safe place now, not into a
file in the project folder. The app keeps only a scrambled form of them.</p>
""" + table(["Sign-in name", "Job", "Password"], rows) + '<p><a href="/sign-in">Go to Sign in</a></p>')

    @app.get("/sign-in", response_class=HTMLResponse)
    def sign_in_page():
        return pages.sign_in_page() if staff.are_set_up() else RedirectResponse("/set-up", status_code=303)

    @app.post("/sign-in", response_class=HTMLResponse)
    def sign_in(name: str = Form(""), password: str = Form("")):
        account = staff.sign_in(name.strip(), password)
        if not account:
            return pages.sign_in_page(text("sign_in_refused", tool.now()))
        answer = RedirectResponse("/", status_code=303)
        answer.set_cookie(COOKIE, web.sign_in(account), httponly=True, samesite="strict")
        return answer

    @app.post("/sign-out")
    def sign_out(request: Request):
        web.signed_in.pop(request.cookies.get(COOKIE), None)
        return RedirectResponse("/sign-in", status_code=303)

    # Home

    @app.get("/", response_class=HTMLResponse)
    def home(desk=web.desk()):
        hello = f"Good day, {desk.account['person'].split()[0]}"
        date = f'<p class="note">{desk.today:%A} {pages.in_words(desk.today)}</p>\n'
        if "D" not in desk.may.groups:
            return web.page(desk, "Home", date + f"<p>{text('no_client_accounts', desk.today)}</p>\n", heading=hello)
        if desk.may.one_at_a_time:
            return web.page(desk, "Home", date + f"<p>{account_pages.ONE_AT_A_TIME}</p>\n", heading=hello)
        to_copy = '<form method="post" action="/test-copy"><button class="quiet">Open the test copy</button></form>' if copy and copy.tool and not desk.in_copy else ""
        book = f'<section><h2>The accounts</h2>\n{state_of_the_book(desk)}{to_copy}</section>\n'
        return web.page(desk, "Home", date + (pages.message(problem) + book if (problem := desk.tool.not_answering()) else needs.page_part(desk, book)), heading=hello)

    @app.post("/test-copy")
    def to_the_copy(request: Request, desk=web.desk()):
        if copy and copy.tool:
            web.go_to_copy(request, True)
        return RedirectResponse("/", status_code=303)

    @app.post("/real-data")
    def to_the_real_data(request: Request, desk=web.desk()):
        web.go_to_copy(request, False)
        return RedirectResponse("/", status_code=303)

    account_pages.add(app, web)
    reading_pages.add(app, web)
    request_pages.add(app, web)
    approval_pages.add(app, web, request_pages.body, mistake_pages.waits_for, mistake_pages.body)
    payment_pages.add(app, web)
    money_in_pages.add(app, web)
    task_pages.add(app, web)
    charge_pages.add(app, web)
    mistake_pages.add(app, web)
    stop_pages.add(app, web)
    aml_pages.add(app, web)
    message_pages.add(app, web)
    explain_pages.add(app, web)
    record_page.add(app, web)
    tests_page.add(app, web)
    new_clients_door.add(app, tool, door_key)
    documents_door.add(app, tool, portal_key)
    updates.add(app, tool, crm_key)
    portal_requests.add(app, tool, calls_key)
    payments_door.add(app, tool, payments_key)
    return app


def state_of_the_book(desk):
    """One line: how many accounts, what they are worth, and if the money book adds up."""
    tool = desk.tool
    open_ones = tool.book.accounts(status="Open")
    total = sum(tool.value(row["number"], desk.today).result for row in open_ones)
    line = f"{len(open_ones)} open accounts, worth {pounds(total)}."
    check = tool.checks.last()
    if not check:
        return f"<p>{line}</p>\n"
    at = datetime.strptime(check["at"], "%Y-%m-%d %H:%M")
    when = "today" if at.date() == desk.today else f"on {pages.day(check['at'])}"
    found = check["results"][3]["found"]
    if not check["money_may_move"]:
        return pages.message(tool.checks.stopped(tool.now())) + f"<p>{line}</p>\n"
    adds_up = "The money book adds up" + (f", except for this: {escape(' '.join(found))}" if found else ".")
    return f"<p>{line} {adds_up} Checked {when} at {at:%H:%M}.</p>\n"


def real_time():
    """The date of the real data is always Monday 4 January 2027. The time is the one of this computer, but never before 08:00, so that
    the price and the daily check are there."""
    now = datetime.now()
    return datetime.combine(FIRST_WORKING_DAY, max(now.time().replace(microsecond=0), datetime(2027, 1, 4, 8).time()))


def every_minute(tool, copy, part=None, inbox=None):
    while True:
        if part:
            part.look()
        tool.run()
        if inbox:
            tool.portal_files.write(inbox)
        if copy.tool:
            copy.tool.run()
        time.sleep(60)


def read_requests(tool, copy):
    """The AI reads each new text in a loop of its own, so that a slow answer never holds up the clock."""
    while True:
        for one in filter(None, (tool, copy.tool)):
            one.reading.look()
        time.sleep(2 if tool.reading.is_running() else 30)


if __name__ == "__main__":
    import uvicorn

    the_key, the_portal_key = new_clients_door.key_from_the_environment(), door.key_from_the_environment(documents_door.KEY)
    the_calls_key, the_inbox = door.key_from_the_environment(portal_requests.KEY), model.portal_inbox()
    the_news_key, the_crm = door.key_from_the_environment(updates.KEY), crm_link.from_the_environment()
    the_payments_key = payments_door.key_from_the_environment()
    the_part = aml_link.Program(*model.aml_program(), staff=staff_file()) if model.aml_reviews() else None
    the_tool = Tool(PROJECT / "app-data", clock=real_time, aml=the_part and aml_link.Link(aml_link.PORT, the_part.key), crm=the_crm, payments_joined=model.payments_link())
    the_copy = TestCopy(PROJECT / "app-data" / "test-copy")
    threading.Thread(target=every_minute, args=[the_tool, the_copy, the_part, the_inbox], daemon=True).start()
    threading.Thread(target=read_requests, args=[the_tool, the_copy], daemon=True).start()
    try:
        uvicorn.run(create_app(the_tool, accounts.Accounts(PROJECT / "app-data" / "accounts.sqlite"), copy=the_copy, door_key=the_key, portal_key=the_portal_key, crm_key=the_news_key, calls_key=the_calls_key, payments_key=the_payments_key), host="127.0.0.1", port=PORT)
    finally:
        if the_part:
            the_part.stop()
