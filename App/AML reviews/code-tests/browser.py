"""A small browser for the code tests: it opens the real pages of the app on a free port, and keeps the cookie of the person who signed in."""
import re
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener

import uvicorn

from helpers import LIBRARY, LISTS, PROJECT, RECORDS
from right_details import stand_in
from app import main, review
from app.store import Store


class Clock:
    now = 1_000_000.0

    def __call__(self):
        return self.now


class Browser:
    def __init__(self, address):
        self.address, self.open_page = address, build_opener(HTTPCookieProcessor(CookieJar()))

    def get(self, path, data=None):
        """The status and the text of a page. With data, it sends a form."""
        try:
            answer = self.open_page.open(Request(self.address + path, urlencode(data).encode() if data is not None else None), timeout=30)
        except HTTPError as error:
            answer = error
        with answer:
            return answer.status, answer.read().decode("utf-8")

    def upload(self, path, fields, content):
        """Sends a form with one file."""
        mark = "a-line-that-is-not-in-the-file"
        body = b"".join(f'--{mark}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items())
        body += f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="a paper.pdf"\r\nContent-Type: application/pdf\r\n\r\n'.encode() + content + f"\r\n--{mark}--\r\n".encode()
        try:
            answer = self.open_page.open(Request(self.address + path, body, {"Content-Type": f"multipart/form-data; boundary={mark}"}), timeout=30)
        except HTTPError as error:
            answer = error
        with answer:
            return answer.status, answer.read().decode("utf-8")

    def sign_in(self, name, password):
        return self.get("/sign-in", {"name": name, "password": password})


class AppTest(unittest.TestCase):
    """One running app with its accounts, for all tests of a class."""

    def setUp(self):
        self.forget()

    def forget(self):
        """The judgements that the tests before this one made are gone, and those of the client records count again."""
        with closing(sqlite3.connect(self.store.file)) as db, db:
            db.execute("DELETE FROM kept_judgements")

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.folder, cls.clock = Path(temp.name), Clock()
        cls.source = review.Source(RECORDS, LISTS, PROJECT / "data", LIBRARY)
        cls.store = Store(cls.folder / "aml.db")
        app = main.create_app(cls.source, cls.folder / "aml.db", cls.folder / "tests", main.STAFF, ask=stand_in, is_running=lambda: True, clock=cls.clock)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        while not server.started:
            time.sleep(0.02)
        cls.address = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
        cls.addClassCleanup(thread.join, 10)
        cls.addClassCleanup(setattr, server, "should_exit", True)
        cls.set_up_page = Browser(cls.address).get("/set-up", {})[1]
        cls.passwords = dict(re.findall(r"<td>(\w+)</td><td>[^<]*</td><td><code>([^<]+)</code>", cls.set_up_page))
        cls.browsers = {}

    def as_(self, name):
        if name not in self.browsers:
            self.browsers[name] = Browser(self.address)
            self.browsers[name].sign_in(name, self.passwords[name])
        return self.browsers[name]

    def reviewed(self, client, by, ask=stand_in):
        """A finished review, started by this person."""
        number = review.start(client, self.store, by)
        self.store.open_review(client, client, None, None, None, "Agent working")
        main.do_reviews(self.source, self.store, ask)
        return number

    def judge(self, client, by, to, reason="The papers and the words were read."):
        """This person judges the source of wealth of the last review, or corrects the judgement. Returns the page."""
        row = self.store.last_review(client)
        return self.as_(by).get(f"/client/{client}/change", {"review": row["id"], "changes": len(row["state"]["changes"]), "what": "wealth", "to": to, "reason": reason})[1]
