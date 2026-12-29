"""What every page needs: who is signed in, what this person may see, and the frame around the page."""
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from html import escape

from fastapi import Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app import access, model, pages
from app.access import TEAM_LEADER
from app.rules import RulesMissing, text
from app.stand_in import NoAnswer
from app.tool import Tool

SIGNED_OUT_AFTER = 30 * 60  # seconds without activity
COOKIE = "core_admin_signed_in"  # the apps share one address, so each has a cookie name of its own


HANDLERS = {"New joiner in Customer Services", "Customer Services adviser", "Client Care desk lead", TEAM_LEADER}


class SignInNeeded(Exception):
    pass


class NotOpen(Exception):
    def __init__(self, desk):
        self.desk = desk


class Refused(Exception):
    """A person may not do this, or it is not possible now. The words are shown on the page they came from."""
    def __init__(self, desk, words, back="/"):
        super().__init__(words)
        self.desk, self.back = desk, back


class NotFound(Exception):
    """Also used for what a person may not see, so that nobody can find out that it exists."""
    def __init__(self, desk):
        self.desk = desk


@dataclass
class Desk:
    """One person at work: who it is, what this person may see, and the tool."""
    account: dict
    may: access.Access
    tool: Tool
    in_copy: bool = False  # this person is looking at the test copy
    job_of: Callable = lambda name: None  # the job of another person, by sign-in name
    person: Callable = lambda name: name  # the full name
    about: str = ""  # the client, account or request on this page, for the record

    @property
    def name(self):
        return self.account["name"]

    @property
    def job(self):
        return self.account["job"]

    @property
    def handles(self):
        """Customer Services handles the requests of clients."""
        return self.job in HANDLERS

    @property
    def leads(self):
        return self.job == TEAM_LEADER

    @property
    def today(self):
        return self.tool.now().date()


class Web:
    def __init__(self, app, tool, staff, seconds, copy):
        self.app, self.tool, self.staff, self.seconds, self.copy = app, tool, staff, seconds, copy
        for one in filter(None, (tool, copy)):
            one.job_of = self._job_of
        self.signed_in = {}  # {secret in the browser's cookie: [sign-in name, time of the last activity, if this person is in the test copy]}
        self.tabs = [("/", "Home", lambda desk: True)]  # each part of the app adds its own

    def page(self, desk, title, body, tab="/", find="", heading=""):
        return pages.page(title, body, *self._frame(desk, tab, find), heading)

    def header_and_menu(self, desk, tab):
        """For the pages of the AML part."""
        return pages.header_and_menu(*self._frame(desk, tab, ""))

    def _frame(self, desk, tab, find):
        tabs = [(address, name) for address, name, open_to in self.tabs if open_to(desk)]
        return desk.account, tabs, tab, self._banner(desk), find if "D" in desk.may.groups else None

    def _banner(self, desk):
        """Nobody should mix up the test copy and the real data. When nobody has entered the bank holidays of this year, every page says that no
        job runs and no money moves."""
        now, html = desk.tool.now(), ""
        stopped = desk.tool.no_calendar(now)
        if stopped:
            html = f'<div class="strip" role="alert">{escape(stopped)} {escape(text("nothing_runs", now))}</div>\n'
        if model.new_clients() == "practice":
            html += f'<div class="strip">{escape(text("approvals_are_practice", now))}</div>\n'
        if desk.in_copy:
            html += (f'<div class="strip"><span>Test copy. Its clock is on {now:%A} {pages.in_words(now.date())}, {now:%H:%M}.</span>'
                    '<form method="post" action="/real-data"><button class="quiet">Back to the real data</button></form></div>\n')
        return html

    def sign_in(self, account):
        key = secrets.token_urlsafe(32)
        self.signed_in[key] = [account["name"], self.seconds(), False]
        return key

    def go_to_copy(self, request, in_copy):
        self.signed_in[request.cookies.get(COOKIE)][2] = in_copy

    def desk(self):
        """The person behind the cookie. A closed account, or a new job, counts at once."""
        def find(request: Request):
            key = request.cookies.get(COOKIE)
            name, last, in_copy = self.signed_in.get(key, (None, 0, False))
            account = self.staff.get(name) if name and self.seconds() - last <= SIGNED_OUT_AFTER else None
            if not account:
                self.signed_in.pop(key, None)
                raise SignInNeeded
            in_copy = in_copy and bool(self.copy and self.copy.tool)
            self.signed_in[key] = [name, self.seconds(), in_copy]
            request.state.desk = Desk(account, access.of(account), self.copy.tool if in_copy else self.tool, in_copy, self._job_of, self._person)
            return request.state.desk
        return Depends(find)

    def note_the_view(self, request):
        """Who saw what. It is called after a page was shown, and not for a page that this person may not see."""
        desk, parts = request.state.desk, request.url.path.strip("/").split("/")
        name = next((name for address, name, _ in self.tabs if address == f"/{parts[0]}"), parts[0].capitalize())
        about = desk.about or (parts[1] if len(parts) > 1 and parts[1][:1].isupper() else "")
        find = request.query_params.get("find", "").strip()
        if name == "AML reviews":
            about = find = ""  # the AML part has its own record. This one names the section and never a client
        with desk.tool.database.change() as db:
            desk.tool.note(db, desk.name, "Stops opened" if name == "Stops" else "Page opened", about, name + (f", searched for: {find}" if find else ""))

    def _person(self, name):
        account = self.staff.get(name)
        return account["person"] if account else name

    def _job_of(self, name):
        account = self.staff.get(name)
        return account and account["job"]

    def reader(self, group="D"):
        """A person who may see this group of data."""
        def find(desk=self.desk()):
            if group not in desk.may.groups:
                raise NotOpen(desk) if group == "D" else NotFound(desk)
            return desk
        return Depends(find)

    def handle_errors(self):
        @self.app.exception_handler(SignInNeeded)
        def sign_in_needed(request, error):
            return RedirectResponse("/sign-in" if self.staff.are_set_up() else "/set-up", status_code=303)

        @self.app.exception_handler(NotOpen)
        def not_open(request, error):
            return HTMLResponse(self.page(error.desk, "Accounts", f"<p>{text('no_client_accounts', error.desk.today)}</p>\n"), status_code=403)

        @self.app.exception_handler(RulesMissing)
        def rules_missing(request, error):
            """A page needs a number that nobody has put into rules.json yet."""
            return HTMLResponse(pages.page("Rules need checking", pages.message(str(error)) + '<p><a href="/">Home</a></p>\n'), status_code=409)

        @self.app.exception_handler(NoAnswer)
        def no_answer(request, error):
            """The CRM does not answer. The part of the page that needs no client is there, so people can still go somewhere else."""
            return HTMLResponse(self.page(request.state.desk, "Not possible now", pages.message(str(error)) + '<p><a href="/">Home</a></p>\n'), status_code=503)

        @self.app.exception_handler(Refused)
        def refused(request, error):
            return HTMLResponse(self.page(error.desk, "Not possible", pages.message(str(error)) + f'<p><a href="{error.back}">Go back</a></p>\n'), status_code=409)

        @self.app.exception_handler(NotFound)
        def not_found(request, error):
            return HTMLResponse(self.page(error.desk, "Not found", f"<p>{escape(text('nothing_found', error.desk.today))}</p>\n"), status_code=404)
