"""The door through which the section "New clients" of the CRM asks for an account, or takes one back. 

An answer never says why something is not possible.

The same door passes the case of a new client on to the AML part, which answers only this tool. Nothing of a case or of an answer is saved, shown or logged here.
"""
import json
import re

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, PlainTextResponse, Response

from app import door, model
from app.aml_link import Silent
from app.stand_in import NoAnswer

KEY = "FERNHAVEN_CORE_ADMIN_KEY_ONBOARDING"
LARGEST, LARGEST_FILE = 1_000_000, 20 * 1024 * 1024  # bytes
CLIENT, PAPER = re.compile(r"FW\d{4,}"), re.compile(r"[A-Za-z0-9-]{1,60}")


def key_from_the_environment():
    key = door.key_from_the_environment(KEY)
    return key if is_open(model.new_clients(), key) else None


def is_open(mode, key):
    return mode in ("practice", "on") and door.is_long_enough(key)


def add(app, tool, key):
    async def answer(request, work, largest=LARGEST):
        if not door.fits(request, key):
            return PlainTextResponse("", 401)
        body = b""
        async for part in request.stream():
            body += part
            if len(body) > largest:
                return PlainTextResponse("", 413)
        try:
            return await run_in_threadpool(work, body)
        except ValueError:  # also new_clients.WrongForm, and what is not JSON
            return PlainTextResponse("", 422)
        except (NoAnswer, Silent):
            return PlainTextResponse("", 503)

    @app.post("/link/new-accounts")
    async def make(request: Request):
        return await answer(request, lambda body: JSONResponse(tool.new_clients.make(json.loads(body))))

    @app.post("/link/new-accounts/take-back")
    async def take_back(request: Request):
        return await answer(request, lambda body: JSONResponse({"taken_back": tool.new_clients.take_back(json.loads(body))}))

    # The way to the AML part

    def pass_on(request, rest):
        def work(body):
            if not tool.aml.link:
                raise Silent
            found = tool.aml.link.new_client(request.method, rest, request.headers.get("Content-Type"), body or None)
            if found.status != 200:
                return PlainTextResponse("", found.status)  # the reason stays with the AML part
            return Response(found.content, found.status, media_type="application/json")
        return work

    @app.post("/link/new-clients/cases")
    async def case(request: Request):
        return await answer(request, pass_on(request, "cases"))

    @app.post("/link/new-clients/cases/{client_id}/papers/{paper_id}")
    async def paper(request: Request, client_id: str, paper_id: str):
        return await answer(request, pass_on(request, f"cases/{client_id}/papers/{paper_id}") if CLIENT.fullmatch(client_id) and PAPER.fullmatch(paper_id) else no_such, LARGEST_FILE)

    @app.get("/link/new-clients/cases/{client_id}/answer")
    async def the_answer(request: Request, client_id: str):
        return await answer(request, pass_on(request, f"cases/{client_id}/answer") if CLIENT.fullmatch(client_id) else no_such)


def no_such(body):
    return PlainTextResponse("", 404)
