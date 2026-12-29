"""The client records of the CRM itself, over its link. It has the same questions as the stand-in in crm.py.

Each question asks for the whole list, so that none names a client. The answer stays in memory for a few seconds and is never saved. Everything but a clear and complete answer
counts as none, and then nothing is approved or sent.
"""
import http.client
import json
import threading
import time
from datetime import date

from app import door, model, refusals
from app.crm import TABLES, Crm
from app.stand_in import NoAnswer, StandIn

HERE, PORT, ADDRESS = "127.0.0.1", 8003, "/link/core-admin"
KEY = "FERNHAVEN_CRM_KEY_CORE_ADMIN_SYSTEM"  # the CRM's name for it
WAIT, KEEP = 3, 5  # seconds: for an answer, and how long it counts
MUST, MAY = ("client_id", "client_name", "client_type", "product", "main_contact"), ("email", "email_before", "phone", "phone_before")
DAYS = ("email_changed_on", "phone_changed_on", "letters_paused_until")


class Silent(Exception):
    pass


class Link:
    def __init__(self, port, key, seconds=time.monotonic):
        self.port, self._key, self.seconds, self.kept, self.one_at_a_time = port, key, seconds, None, threading.Lock()

    def clients(self):
        """{client ID: the record}, not older than a few seconds."""
        with self.one_at_a_time:
            if not self.kept or self.seconds() - self.kept[0] > KEEP:
                self.kept = None
                self.kept = self.seconds(), self._ask()
            return self.kept[1]

    def _ask(self):
        connection = http.client.HTTPConnection(HERE, self.port, timeout=WAIT)
        try:
            connection.request("GET", ADDRESS, headers={"Authorization": f"Bearer {self._key}"})
            answer = connection.getresponse()
            content = answer.read()
        except (OSError, http.client.HTTPException) as problem:
            refusals.note(refusals.STAND_IN, problem)
            raise Silent from None
        finally:
            connection.close()
        try:
            if answer.status != 200:
                raise ValueError
            return {row["client_id"]: row for row in map(_read, json.loads(content)["clients"])}
        except (ValueError, KeyError, TypeError):
            raise Silent from None


def from_the_environment():
    """The link, or None for the stand-in. With the setting on and without a key, the tool gets no answer. It never takes the practice records in silence."""
    key = door.key_from_the_environment(KEY)
    return Link(PORT, key or "") if model.crm_link() else None


def _text(value, empty=False):
    if empty and value in (None, ""):
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError
    return value


def _yes_or_no(value):
    if not isinstance(value, bool):
        raise ValueError
    return int(value)


def _day(value):
    return value if value is None else date.fromisoformat(value).isoformat()


def _list(value):
    if not isinstance(value, list):
        raise ValueError
    return value


def _read(given):
    """One record in the form of the stand-in. A detail that nobody agreed on is left out."""
    number = _text(given["client_id"])
    return ({name: _text(given[name]) for name in MUST} | {name: _text(given[name], empty=True) for name in MAY} | {name: _day(given[name]) for name in DAYS} | {"open_complaint": _yes_or_no(given["open_complaint"])}
            | {"people": [{"person_id": _text(who["person_id"]), "client_id": number, "role": _text(who["role"]), "full_name": _text(who["full_name"]), "date_of_birth": _day(who["date_of_birth"])} for who in _list(given["people"])],
               "support_notes": [{"client_id": number, "what_we_do": _text(note["what_we_do"]), "confirmed": _yes_or_no(note["confirmed"])} for note in _list(given["support_notes"])],
               "permissions": [{"client_id": number, "full_name": _text(one["full_name"], empty=one["confirmed"] is False), "kind": _text(one["kind"]), "confirmed": _yes_or_no(one["confirmed"])} for one in _list(given["permissions"])]})


LISTS = "people", "support_notes", "permissions"


class JoinedCrm:
    changed_lately = staticmethod(Crm.changed_lately)

    def __init__(self, link, file, silent, ours):
        """file keeps the details from the application of a new client, until the CRM shows this client. ours() gives the numbers of all clients with an account here."""
        self.link, self.silent, self.ours = link, silent, ours
        self.database = StandIn(file, silent)
        self.database.make(*TABLES)

    def _all(self):
        try:
            found = self.link.clients()
        except Silent:
            raise NoAnswer(self.silent()) from None
        new = {row["client_id"]: row for row in self.database.rows("SELECT * FROM clients") if row["client_id"] not in found}
        if self.ours() - set(found) - set(new):
            raise NoAnswer(self.silent())  # a list with a gap. A support need could be missing without a word
        people = self.database.rows("SELECT * FROM people ORDER BY person_id") if new else []
        return found | {number: row | {"people": [who for who in people if who["client_id"] == number], "support_notes": [], "permissions": []} for number, row in new.items()}

    def _of(self, client_id, part):
        return list(self._all().get(client_id, {}).get(part, []))

    def problem(self):
        try:
            self._all()
        except NoAnswer as problem:
            return str(problem)
        return None

    def clients(self):
        return {number: _alone(row) for number, row in sorted(self._all().items())}

    def client(self, client_id):
        found = self._all().get(client_id)
        return found and _alone(found)

    def names(self):
        return [who["full_name"] for row in self._all().values() for who in row["people"]]

    def people(self, client_id):
        return sorted(self._of(client_id, "people"), key=lambda who: who["person_id"])

    def support_notes(self, client_id):
        return self._of(client_id, "support_notes")

    def permissions(self, client_id):
        return self._of(client_id, "permissions")

    def permission(self, client_id, full_name):
        return next((one for one in self.permissions(client_id) if one["confirmed"] and one["full_name"] == full_name), None)

    def waiting_permissions(self, client_id):
        return [one for one in self.permissions(client_id) if not one["confirmed"]]

    take_new_client = Crm.take_new_client


def _alone(row):
    return {name: value for name, value in row.items() if name not in LISTS}
