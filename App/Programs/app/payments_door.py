"""The door for the payments tool: one key, and the exact form of each message. The page contract.md of the payments tool describes it.

200 is an answer. 401: not the right key. 409: the event does not fit our record, and a person looks at it. 422: another form than agreed. 503: not now, send the same again.
"""
import json
import re
from datetime import date
from decimal import Decimal

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, PlainTextResponse

from app import door, model
from app.payments_link import KINDS, TEAMS, DoesNotFit, NotNow, moment
from app.rules import RulesMissing
from app.stand_in import NoAnswer

KEY = "FERNHAVEN_CORE_ADMIN_KEY_PAYMENTS"
LARGEST = 1_000_000  # bytes


class WrongForm(ValueError):
    """The message has another form than the one that was agreed."""


def key_from_the_environment():
    key = door.key_from_the_environment(KEY)
    return key if model.payments_link() else None


def _text(largest):
    def read(value):
        if not isinstance(value, str) or not 0 < len(value.strip()) <= largest:
            raise WrongForm
        return value
    return read


def _one_of(*words):
    def read(value):
        if value not in words:
            raise WrongForm
        return value
    return read


def _pounds(value, below_zero=False):
    if not isinstance(value, str) or not re.fullmatch(r"-?\d{1,12}\.\d\d", value, re.ASCII):
        raise WrongForm
    pounds = Decimal(value)
    if not pounds or pounds < 0 and not below_zero:
        raise WrongForm
    return pounds


def _parts(value):
    if not isinstance(value, list) or not value or not all(isinstance(part, list) and len(part) == 2 for part in value):
        raise WrongForm
    return [(SHORT(client), _pounds(amount)) for client, amount in value]


def _at(value):
    return moment(SHORT(value))


def _day(value):
    return date.fromisoformat(SHORT(value))


SHORT, LONG = _text(200), _text(2000)
MONEY = {"line": SHORT, "client_id": SHORT, "amount": _pounds, "arrived": _day}
BOOK = MONEY | {"sender": SHORT, "at": _at}
PAYMENT = {"payment": SHORT}
EVENTS = {
    "released": PAYMENT, "sent": PAYMENT, "refused": PAYMENT | {"text": lambda value: value if value == "" else LONG(value)},
    "came_back": PAYMENT | {"kind": _one_of(*KINDS)}, "return_reason": PAYMENT | {"kind": _one_of(*KINDS)}, "not_paid": PAYMENT | {"amount": _pounds, "difference": SHORT},
    "moved": PAYMENT | {"pot": _one_of("charges", "tax"), "amount": lambda value: _pounds(value, below_zero=True), "what": SHORT}, "relief": {"line": SHORT, "parts": _parts},
    "task": {"team": _one_of(*TEAMS), "client_id": lambda value: value if value is None else SHORT(value), "text": LONG}}


def read(given, fields, today):
    if not isinstance(given, dict) or set(given) != set(fields):
        raise WrongForm
    found = {name: right(given[name]) for name, right in fields.items()}
    if "at" in found and found["at"].date() > today or "arrived" in found and found["arrived"] > today:
        raise WrongForm
    return found


def event(given, today):
    kind = given.get("event") if isinstance(given, dict) else None
    if not isinstance(kind, str) or kind not in EVENTS:
        raise WrongForm
    return read(given, {"id": SHORT, "event": SHORT, "at": _at} | EVENTS[kind], today)


def add(app, tool, key):
    async def answer(request, work):
        if not door.fits(request, key):
            return PlainTextResponse("", 401)
        body = b""
        async for part in request.stream():
            body += part
            if len(body) > LARGEST:
                return PlainTextResponse("", 413)
        try:
            return JSONResponse(await run_in_threadpool(work, body))
        except DoesNotFit as problem:
            return JSONResponse({"done": False, "words": str(problem)}, 409)
        except ValueError:  # also WrongForm, Unknown, and what is not JSON
            return PlainTextResponse("", 422)
        except (NotNow, NoAnswer, RulesMissing):
            return PlainTextResponse("", 503)

    def today():
        return tool.now().date()

    def take(body):
        tool.payments_link.take(event(json.loads(body), today()))
        return {"done": True}

    @app.get("/link/payments")
    async def now(request: Request):
        return await answer(request, lambda _: tool.payments_link.now())

    @app.get("/link/payments/days/{day}")
    async def one_day(request: Request, day: str):
        return await answer(request, lambda _: tool.payments_link.day(date.fromisoformat(day)))

    @app.post("/link/payments/events")
    async def events(request: Request):
        return await answer(request, take)

    @app.post("/link/payments/money-in/check")
    async def check(request: Request):
        return await answer(request, lambda body: tool.payments_link.check_money(read(json.loads(body), MONEY, today())))

    @app.post("/link/payments/money-in/book")
    async def book(request: Request):
        return await answer(request, lambda body: tool.payments_link.book_money(read(json.loads(body), BOOK, today())))
