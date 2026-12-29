"""The figures that stand on a page with their "Why?". The browser gets only a key that nobody can guess, so it can ask for the explanation of a figure
that this person saw, and for nothing else."""
import hashlib
import hmac
import secrets
from collections import OrderedDict
from dataclasses import dataclass
from decimal import Decimal

from app.sums import Sum

AFTER_TAX = "What the client gets after tax"  # the name of the sum of the tax, because it ends with this amount
MOST = 20_000
_secret, _seen = secrets.token_bytes(32), OrderedDict()


@dataclass(frozen=True)
class Figure:
    name: str  # what it is, such as "Charge for December 2026"
    sum: Sum
    client_id: str | None = None  # for an answer to this client. It never goes to the AI
    tax: Decimal | None = None  # the tax in it, because the client can ask HMRC for it
    checks: bool = False  # not a figure, but the checks of a request that did not pass at first


def remember(figure):
    key = hmac.new(_secret, repr(figure).encode(), hashlib.sha256).hexdigest()
    _seen[key] = figure
    _seen.move_to_end(key)
    while len(_seen) > MOST:
        _seen.popitem(last=False)
    return key


def get(key):
    return _seen.get(key)
