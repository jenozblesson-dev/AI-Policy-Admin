"""Asks the AI model on this laptop, through Ollama. The same way as in the CRM, and the model that the CRM's settings name."""
import base64
import json
import threading
import urllib.parse
import urllib.request
from pathlib import Path

from app import refusals

PROJECT = Path(__file__).resolve().parent.parent
CRM_SETTINGS = PROJECT.parent / "CRM" / "settings.json"
OUR_SETTINGS = PROJECT / "settings.json"
TRIES = 3  # the first answer, and two corrections
KEEP, ROOM = "30m", 4096  # how long the model stays loaded, and how much text it can hold


class ModelStopped(Exception):
    """Ollama is not running, or did not answer."""
    stop = refusals.MODEL


class NoUsableAnswer(Exception):
    """The model answered, but the answer did not fit after all tries. answer is the last one, and the message says what was against it."""
    def __init__(self, problem, answer=None):
        super().__init__(problem)
        self.answer = answer


def settings():
    """One place names the model for all tools. A practice file stands in until the CRM is there."""
    file = CRM_SETTINGS if CRM_SETTINGS.exists() else PROJECT / "data" / "practice-model.json"
    return json.loads(file.read_text(encoding="utf-8"))


def ai_sentences():
    """If the AI writes sentences about figures. They are "off" in version 1, because they did not reach their pass mark. Only the word "on" is on."""
    return _is_on("ai_sentences")


def phone_notes_confirm():
    """If the words of a phone note can confirm the client. With "off", a person confirms the client for every phone note."""
    return _is_on("phone_notes_confirm")


def aml_reviews():
    """If the AML part is joined to the section "AML reviews". It stays "off" until the joined test has passed."""
    return _is_on("aml_reviews")


def aml_program():
    """(the folder of the AML part, the Python program that runs it). Without the second one, it is the Python of this tool."""
    found = json.loads(OUR_SETTINGS.read_text(encoding="utf-8"))
    return PROJECT / found["aml_folder"], found["aml_python"]


def new_clients():
    """"off", "practice" (the approvals are prepared answers) or "on" (the AML part is asked). Anything else is "off"."""
    found = _setting("new_clients")
    return found if found in ("practice", "on") else "off"


def crm_link():
    """If the client records come from the CRM itself, over its link. It stays "off" until the joined test has passed."""
    return _is_on("crm_link")


def payments_link():
    """If the payments tool sends the payments and holds the money that came in. It stays "off" until the joined test has passed."""
    return _is_on("payments_link")


def portal_inbox():
    """The folder in which the client portal looks for our files, or None as long as nobody has named one."""
    folder = _setting("portal_inbox")
    return PROJECT / folder if folder else None


def _is_on(name):
    return _setting(name) == "on"


def _setting(name):
    try:
        return json.loads(OUR_SETTINGS.read_text(encoding="utf-8"))[name]
    except (OSError, ValueError, KeyError, TypeError) as problem:
        if refusals.why(problem):
            refusals.note(refusals.FILE, problem)
        return None


def ollama(body):
    """Sends a question to Ollama on this laptop. It never goes to the internet."""
    request = urllib.request.Request(settings()["address"] + "/api/chat", headers={"Content-Type": "application/json"}, data=json.dumps(body).encode())
    no_proxy = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with no_proxy.open(request, timeout=300) as answer:
            return json.load(answer)
    except (OSError, ValueError) as error:
        raise ModelStopped(str(error)) from error


class NotOnThisComputer(Exception):
    """A picture can hold a full bank account number, so it never goes to a model on another computer."""


def is_on_this_computer():
    return urllib.parse.urlparse(settings()["address"]).hostname in ("127.0.0.1", "localhost", "::1")


class Model:
    pretend = False  # a test uses a pretend model, and then no run of a set can pass

    def __init__(self, send=ollama):
        self.send, self.one_at_a_time = send, threading.Lock()

    @property
    def name(self):
        return settings()["model"]

    def get_ready(self):
        """Loads the model without asking it anything. A model that does not run raises ModelStopped."""
        with self.one_at_a_time:
            self.send({"model": self.name, "messages": [], "stream": False, "keep_alive": KEEP, "options": {"num_ctx": ROOM}})

    def ask(self, question, fields, check, most_words=400, pictures=()):
        """Asks until check() accepts the filled in form. check() gives the problem in words, or nothing."""
        if pictures and not is_on_this_computer():
            raise NotOnThisComputer
        talk = [{"role": "user", "content": question} | ({"images": [base64.b64encode(picture).decode() for picture in pictures]} if pictures else {})]
        problem = ""
        for _ in range(TRIES):
            with self.one_at_a_time:
                reply = self.send({"model": self.name, "messages": talk, "stream": False, "think": False, "keep_alive": KEEP, "format": fields,
                                   "options": {"temperature": 0, "seed": 1, "num_ctx": ROOM, "num_predict": most_words}})["message"]["content"]
            try:
                answer = json.loads(reply)
                problem = check(answer)
            except (ValueError, KeyError, TypeError, AttributeError):
                answer, problem = None, "This is not a complete answer in the form that was asked."
            if not problem:
                return answer
            talk += [{"role": "assistant", "content": reply}, {"role": "user", "content": f"{problem} Please answer again."}]
        raise NoUsableAnswer(problem, answer)
