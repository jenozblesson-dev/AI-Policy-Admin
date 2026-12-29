"""The link to the AML part, a second program on this computer. This tool starts it and gives it a key that is made new
at each start and never saved. Every question carries the key. Nothing of an answer is saved or logged here."""
import base64
import http.client
import json
import os
import re
import secrets
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from app import refusals

HERE = "127.0.0.1"
PORT = 8011
KEY, STAFF = "AML_SECTION_KEY", "AML_STAFF_FILE"  # the names in the environment of the AML part
WAIT_FOR_THE_LIST, WAIT_FOR_A_CASE, WAIT_FOR_A_PAGE = 3, 9, 330  # seconds. Behind a page the AI can be at work
CLIENT = re.compile(r"FW\d{4,}")
APPLICATION = re.compile(r"AP-\d{4,}")
REFUSED = 409, 413, 415, 422  # a case or a file that the AML part never takes
INSIDE = re.compile(r"/aml([/?#].*)?")
PASSED_ON, PASSED_BACK = ("Content-Type", "Accept"), ("Content-Type", "Content-Disposition", "Content-Security-Policy", "Location")


class Silent(Exception):
    """The AML part does not answer, or not in the way that was agreed."""


@dataclass
class Answer:
    status: int
    headers: dict
    content: bytes


def leaves_the_section(address):
    return any(part in (".", "..") for part in address.split("?")[0].split("/"))


class Link:
    def __init__(self, port, key):
        self.port, self._key = port, key

    def _ask(self, way, address, headers, body, wait):
        connection = http.client.HTTPConnection(HERE, self.port, timeout=wait)
        try:
            connection.request(way, address, body=body, headers=headers | {"X-Section-Key": self._key})
            answer = connection.getresponse()
            return Answer(answer.status, {name: answer.headers[name] for name in PASSED_BACK if name in answer.headers}, answer.read())
        except (OSError, http.client.HTTPException) as problem:
            refusals.note(refusals.STAND_IN, problem)
            raise Silent from None
        finally:
            connection.close()

    def clients(self):
        """(whose payments are stopped, whom the AML part knows). The question names no client. Everything but a clear answer counts as none."""
        answer = self._ask("GET", "/aml-link/stopped", {}, None, WAIT_FOR_THE_LIST)
        try:
            found = json.loads(answer.content)
            stopped, known = found["stopped"], found["known"]
        except (ValueError, KeyError, TypeError):
            raise Silent from None
        clear = answer.status == 200 and known and all(isinstance(one, list) and all(isinstance(client, str) and CLIENT.fullmatch(client) for client in one) for one in (stopped, known))
        if not clear:
            raise Silent
        return set(stopped), set(known)

    def approved(self):
        """{(application, client)} of the new clients whose application is approved now. Everything but a clear answer counts as none."""
        answer = self._ask("GET", "/aml-link/approved", {}, None, WAIT_FOR_THE_LIST)
        try:
            found = [(one["application_id"], one["client_id"]) for one in json.loads(answer.content)["approved"]]
            clear = answer.status == 200 and all(APPLICATION.fullmatch(application) and CLIENT.fullmatch(client) for application, client in found)
        except (ValueError, KeyError, TypeError):
            clear = False
        if not clear:
            raise Silent
        return set(found)

    def new_client(self, way, rest, kind, body):
        """Passes a case of a new client on, or asks for its answer. Only a clear answer goes back, or the number that says that a case or a file is refused for good."""
        answer = self._ask(way, f"/aml-link/new-clients/{rest}", {"Content-Type": kind} if kind else {}, body, WAIT_FOR_A_CASE)
        if answer.status not in (200, 404, *REFUSED):
            raise Silent
        return answer

    def page(self, way, rest, query, person, headers, body, frame=("", "")):
        """A page of the AML part for somebody who may open it. Of the browser's headers only the kind of the content goes on, and no cookie.
        frame is our own header and menu for this person, which the AML part puts around its page."""
        address = "/aml" + (f"/{quote(rest)}" if rest else "") + (f"?{query}" if query else "")
        answer = self._ask(way, address, {name: headers[name] for name in PASSED_ON if name in headers} | {"X-Person": person, "X-Frame": base64.b64encode(json.dumps(dict(zip(("header", "menu"), frame))).encode()).decode()}, body, WAIT_FOR_A_PAGE)
        place = answer.headers.get("Location")
        if answer.status >= 500 or place is not None and (not INSIDE.fullmatch(place) or leaves_the_section(place)):
            raise Silent
        return answer


# The part ends when this tool is gone, also when this tool was stopped at once from outside: then the pipe between the two closes
ENDS_WITH_US = """import os, runpy, sys, threading
def wait():
    while os.read(0, 1):
        pass
    os._exit(0)
threading.Thread(target=wait, daemon=True).start()
runpy.run_module(sys.argv.pop(1), run_name="__main__", alter_sys=True)
"""


class Program:
    """The AML part as a program that this tool starts and ends."""
    def __init__(self, folder, python="", module="app.section", staff=None):
        """staff: our list of staff, so that both programs know the same people."""
        self.folder, self.key, self.running = Path(folder), secrets.token_urlsafe(32), None
        self.given = {KEY: self.key} | ({STAFF: str(staff)} if staff else {})
        self.order = [python or sys.executable, "-c", ENDS_WITH_US, module]

    def look(self):
        """Starts it when it does not run. When that is not possible, the link gets no answer, and no money leaves."""
        if self.running and self.running.poll() is None:
            return
        try:
            self.running = subprocess.Popen(self.order, cwd=self.folder, env=os.environ | self.given, stdin=subprocess.PIPE)
        except OSError as problem:
            refusals.note(refusals.STAND_IN, problem)

    def stop(self):
        if self.running and self.running.poll() is None:
            self.running.terminate()
            self.running.wait(10)
            self.running.stdin.close()
