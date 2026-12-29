"""The section "AML reviews". Everybody who signs in sees that it is there. Who may not open it gets one and the same page for every address, every
client and every way to ask, and nothing of the question goes any further."""
import logging
import re

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, Response
from starlette.convertors import Convertor, register_url_convertor

from app import pages
from app.access import HEAD_OF_NEW_BUSINESS, NEW_BUSINESS, sees_stops
from app.aml_link import Silent, leaves_the_section
from app.rules import text
from app.web import NotFound

SECTION = "/aml"
NEW_CLIENTS = "/link/new-clients"  # the door for a new client, whose address names the client too
EVERY_WAY = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
ONLY = {NEW_BUSINESS: re.compile(r"(papers(/[A-Za-z0-9]+)?)?"),  # the papers that are needed
        HEAD_OF_NEW_BUSINESS: re.compile(r"(calls(/[A-Za-z0-9]+)?)?")}  # the calls that the AML team asks for


class Anything(Convertor):
    """The rest of an address, also with a line break in it. The usual kind leaves those out, and then the answer would not be the locked page."""
    regex = r"[\s\S]*"

    def convert(self, value):
        return value

    def to_string(self, value):
        return value


register_url_convertor("anything", Anything())


class OnlyTheSection(logging.Filter):
    """The web server writes the address of each page into its window. An address in the section can name a client, so only the section stays."""
    def filter(self, record):
        found = isinstance(record.args, tuple) and len(record.args) > 2 and re.match(rf"({SECTION}|{NEW_CLIENTS})[/?]", str(record.args[2]))
        if found:
            record.args = (*record.args[:2], found[1], *record.args[3:])
        return True


ONLY_THE_SECTION = OnlyTheSection()


def may_open(job, rest):
    return sees_stops(job) or job in ONLY and bool(ONLY[job].fullmatch(rest))


def add(app, web):
    logging.getLogger("uvicorn.access").addFilter(ONLY_THE_SECTION)
    web.tabs.append((SECTION, "AML reviews", lambda desk: True))

    @app.api_route(SECTION, methods=EVERY_WAY)
    @app.api_route(SECTION + "/{rest:anything}", methods=EVERY_WAY)
    async def section(request: Request, rest: str = "", desk=web.desk()):
        if not may_open(desk.job, rest):
            return HTMLResponse(web.page(desk, "AML reviews", f"<p>{text('aml_locked', desk.today)}</p>\n", SECTION), status_code=403)
        return await run_in_threadpool(behind, desk, request, rest, await request.body())

    def behind(desk, request, rest, body):
        aml = desk.tool.aml
        if desk.in_copy or not aml.link:
            return say(desk, "aml_not_in_copy" if desk.in_copy else "aml_silent" if aml.problem() else "aml_not_joined", 200)
        if leaves_the_section(rest):
            raise NotFound(desk)
        try:
            answer = aml.link.page(request.method, rest, request.url.query, desk.name, request.headers, body, web.header_and_menu(desk, SECTION))
        except Silent:
            return say(desk, "aml_silent", 503)
        return Response(answer.content, answer.status, answer.headers)

    def say(desk, words, status):
        return HTMLResponse(web.page(desk, "AML reviews", pages.message(text(words, desk.today)), SECTION), status_code=status)
