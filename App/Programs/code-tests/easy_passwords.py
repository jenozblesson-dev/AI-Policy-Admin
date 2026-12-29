"""Makes the password of every made-up account the same as its sign-in name. This is a
test app on one laptop. Never do this in an app that real people use. The app itself has not changed: its own setup page still makes long random passwords.

Start it in the project folder: python code-tests/easy_passwords.py
Without accounts it creates them. With accounts it replaces only the passwords, and ends a lock after wrong tries.
"""
import secrets
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from app import accounts, main  # noqa: E402


def make_easy(staff):
    if not staff.are_set_up():
        staff.set_up(accounts.staff_list(main.staff_file()))
    with closing(sqlite3.connect(staff.database)) as db, db:
        names = [row[0] for row in db.execute("SELECT name FROM accounts")]
        for name in names:
            salt = secrets.token_bytes(16)
            db.execute("UPDATE accounts SET salt = ?, password = ?, wrong = 0, locked_until = 0 WHERE name = ?", [salt, accounts._scramble(name, salt), name])
    return names


if __name__ == "__main__":
    folder = PROJECT / "app-data"
    folder.mkdir(exist_ok=True)
    print(f"{len(make_easy(accounts.Accounts(folder / 'accounts.sqlite')))} accounts now have their sign-in name as the password.")
