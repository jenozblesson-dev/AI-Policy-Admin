"""Puts all clients back to the start, and keeps the old record in a dated folder. Nothing is deleted.

The accounts and the test runs stay. What people judged about the source of wealth goes with the old record, and the judgements of client-records.xlsx count again.
"""
import shutil
import sqlite3
from contextlib import closing
from datetime import datetime

from app import nightly, onlyone
from app.store import ADDED, NEW, Store

OPEN = "The AML agent is open, on its own or in the policy admin system. Please close it first, and then start Reset demo again."


def reset(database, source, now):
    """Returns the folder with the old record."""
    old = database.parent / "old" / now.strftime("%Y-%m-%d %H-%M-%S")
    fresh = database.with_name(f"aml-new {now:%Y-%m-%d %H-%M-%S}.db")
    store = Store(fresh)
    with closing(sqlite3.connect(fresh)) as db:
        db.execute("ATTACH ? AS old", (str(database),))
        with db:
            made = db.execute("SELECT sql FROM old.sqlite_master WHERE name = 'accounts'").fetchone()
            if made:
                db.execute(made[0])
                db.execute("INSERT INTO main.accounts SELECT * FROM old.accounts")
        db.execute("DETACH old")
    nightly.run(source.records, source.lists, source.folder, store, now, False)
    old.mkdir(parents=True)
    database.rename(old / database.name)
    for papers in (ADDED, NEW):
        if (database.parent / papers).exists():
            shutil.move(database.parent / papers, old / papers)
    fresh.rename(database)
    return old


def main(is_open, ask=input, say=print):
    from app.main import DATABASE, SOURCE
    held = None if is_open() else onlyone.hold(DATABASE)
    if held is None:
        say(OPEN)
        return
    with closing(held):
        _ask_and_reset(DATABASE, SOURCE, ask, say)


def _ask_and_reset(database, source, ask, say):
    if not database.exists():
        say("There is nothing to put back yet.")
        return
    say("This puts all clients back to the start. The reviews, the decisions, the record and the added papers move to a dated folder.\nThe accounts and the test runs stay.")
    if ask("Type yes to go on: ").strip().lower() != "yes":
        say("Nothing was changed.")
        return
    say(f"Done. The old record is in {reset(database, source, datetime.now())}")


if __name__ == "__main__":
    from app.start import is_open
    main(is_open)
