"""Staff accounts: who can sign in. The same code as in the CRM, with the same list for the whole company.

A password is stored only in a scrambled form (scrypt with a random salt) that cannot be turned back.
"""
import hashlib
import hmac
import secrets
import sqlite3
import time
from contextlib import closing

import openpyxl

MOST_WRONG = 5
LOCKED_FOR = 15 * 60  # seconds
LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"  # without letters and numbers that look alike


class AlreadySetUp(Exception):
    pass


def _scramble(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1)


def _new_password():
    return "-".join("".join(secrets.choice(LETTERS) for _ in range(4)) for _ in range(4))


def staff_list(file):
    """Everyone in the company's list: sign-in name, name, job, team, and if the account is active or closed."""
    book = openpyxl.load_workbook(file, read_only=True, data_only=True)
    rows = [row[:5] for row in book["Staff"].iter_rows(min_row=2, values_only=True) if row[0]]
    book.close()
    return rows


class Accounts:
    def __init__(self, database, clock=time.time):
        self.database = database
        self.clock = clock
        with closing(self._open()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS accounts (
                name TEXT PRIMARY KEY, person TEXT, job TEXT, team TEXT, status TEXT, salt BLOB, password BLOB,
                wrong INTEGER DEFAULT 0, locked_until REAL DEFAULT 0)""")

    def _open(self):
        db = sqlite3.connect(self.database)
        db.row_factory = sqlite3.Row
        return db

    def are_set_up(self):
        with closing(self._open()) as db:
            return db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] > 0

    def passwords_are_the_names(self):
        """If every account has its sign-in name as the password, as in a practice copy."""
        with closing(self._open()) as db:
            rows = db.execute("SELECT name, salt, password FROM accounts").fetchall()
        return bool(rows) and all(hmac.compare_digest(_scramble(row["name"], row["salt"]), row["password"]) for row in rows)

    def set_up(self, staff):
        """Creates the accounts in the list. Gives the new passwords, which cannot be shown again."""
        passwords, rows = {}, []
        for name, person, job, team, status in staff:
            salt = secrets.token_bytes(16)
            passwords[name] = _new_password()
            rows.append((name, person, job, team, status, salt, _scramble(passwords[name], salt)))
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]:
                raise AlreadySetUp
            db.executemany("INSERT INTO accounts (name, person, job, team, status, salt, password)"
                           " VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        return passwords

    def get(self, name):
        """The account as it is now, or None when it is closed or unknown."""
        with closing(self._open()) as db:
            row = db.execute("SELECT name, person, job, team FROM accounts WHERE name = ? AND status = 'Active'",
                             [name]).fetchone()
        return dict(row) if row else None

    def sign_in(self, name, password):
        """Gives the account, or None. The reason is not given, so nobody can find out which names exist."""
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM accounts WHERE name = ?", [name]).fetchone()
            scrambled = _scramble(password, row["salt"] if row else b"no such account.")
            if not row or row["locked_until"] > self.clock():
                return None
            if not hmac.compare_digest(scrambled, row["password"]):
                wrong = row["wrong"] + 1
                locked = self.clock() + LOCKED_FOR if wrong >= MOST_WRONG else 0
                db.execute("UPDATE accounts SET wrong = ?, locked_until = ? WHERE name = ?",
                           [0 if locked else wrong, locked, name])
                return None
            db.execute("UPDATE accounts SET wrong = 0, locked_until = 0 WHERE name = ?", [name])
        return self.get(name)
