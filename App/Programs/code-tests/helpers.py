"""Shared by the tests: the whole tool in a folder that is thrown away afterwards. The starting data is loaded once, and each test gets its own copy."""
import re
import shutil
import sys
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from html import unescape
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
from app import accounts, main, rules, tool  # noqa: E402

FIRST_DAY = datetime(2027, 1, 4, 10, 0)
_copy = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)


def switched_on(test):
    """The AI's sentences about figures, which are "off" in version 1. Their code stays, and so do its tests."""
    on = patch("app.model.ai_sentences", return_value=True)
    on.start()
    test.addCleanup(on.stop)


def notes_confirm(test):
    """The words of a phone note confirm the client. This is "off" in version 1, and the rules and their tests stay."""
    on = patch("app.model.phone_notes_confirm", return_value=True)
    on.start()
    test.addCleanup(on.stop)


def aml_joined(test):
    """The section "AML reviews" is switched on, with a stand-in for the AML part. Call it before the tool opens."""
    on = patch("app.model.aml_reviews", return_value=True)
    on.start()
    test.addCleanup(on.stop)


def finished_copy():
    """A folder with the starting data on Monday 4 January 2027 at 10:00."""
    folder = Path(_copy.name) / "started"
    if not folder.exists():
        tool.Tool(folder).run(FIRST_DAY)
    return folder


def pounds(text):
    return Decimal(str(text))


class ToolTest(unittest.TestCase):
    def setUp(self):
        place = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(place.cleanup)
        self.folder = Path(place.name) / "app-data"
        shutil.copytree(finished_copy(), self.folder)
        self.open()

    def open(self, **parts):
        """Opens the tool. Called again, it is the same tool after it was closed."""
        self.tool = tool.Tool(self.folder, **parts)
        self.book = self.tool.book


class AppTest(ToolTest):
    """The pages too. Making 20 scrambled passwords for each test would be slow, so they are made once."""
    def setUp(self):
        super().setUp()
        self.seconds, self.now = 1_000_000.0, FIRST_DAY
        self.start()

    def start(self):
        """Starts the app. Called again, it is the same app after it was closed."""
        self.open(clock=lambda: self.now)
        self.staff = accounts.Accounts(self.folder / "accounts.sqlite", clock=lambda: self.seconds)
        self.app = main.create_app(self.tool, self.staff, seconds=lambda: self.seconds)

    def browser(self):
        browser = TestClient(self.app).__enter__()  # one open browser is much quicker than a new one for each page
        self.addCleanup(browser.__exit__, None, None, None)
        return browser

    def set_up(self):
        """Passwords exist only while a test runs."""
        if not hasattr(_copy, "passwords"):
            page = self.browser().post("/set-up").text
            _copy.passwords = dict(re.findall(r"<td>(\w+)</td><td>[^<]*</td><td><code>([^<]+)</code></td>", page))
            shutil.copyfile(self.folder / "accounts.sqlite", Path(_copy.name) / "accounts.sqlite")
        shutil.copyfile(Path(_copy.name) / "accounts.sqlite", self.folder / "accounts.sqlite")
        self.passwords = _copy.passwords

    def sign_in(self, name):
        if not self.staff.are_set_up():
            self.set_up()
        browser = self.browser()
        browser.post("/sign-in", data={"name": name, "password": self.passwords[name]}, follow_redirects=False)
        return browser


def words(page):
    """What a person reads on a page, without the code around it."""
    text = page if isinstance(page, str) else page.text
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", text.split("<body>")[-1]))).strip()


@contextmanager
def holidays_end_in_2027():
    """Inside, the list of bank holidays is as short as in a copy of rules.json where nobody has entered 2028 yet."""
    short = [one for one in rules.RULES["bank_holidays_england"]["values"] if one["from"] < "2028-01-01"] + [{"from": "2028-01-01", "value": None}]
    with patch.dict(rules.RULES, bank_holidays_england=rules.RULES["bank_holidays_england"] | {"values": short}):
        yield


@contextmanager
def new_values(start, **values):
    """Inside, each of these rules has a new value from this day on, as if somebody had added it to rules.json. It stands in for a value
    with the same start date, so that these tests can also run with a changed rules.json."""
    changed = {name: rules.RULES[name] | {"values": [*(one for one in rules.RULES[name]["values"] if one["from"] != start), {"from": start, "value": value}]} for name, value in values.items()}
    with patch.dict(rules.RULES, changed):
        yield
