"""Only one program at a time uses a data file: the app alone, the section in the policy admin system, or the reset."""
import sqlite3
import sys

ALREADY_OPEN = "The AML agent is already open with this data, on its own or in the policy admin system. Close it there first."


def hold(database):
    """Keeps the data file for this program until the answer is closed. None when another program has it. When a program ends in any way, its hold ends too."""
    database.parent.mkdir(parents=True, exist_ok=True)
    held = sqlite3.connect(database.with_name("in-use.lock"), timeout=0, check_same_thread=False)
    try:
        held.execute("BEGIN EXCLUSIVE")
    except sqlite3.OperationalError:
        held.close()
        return None
    return held


def hold_or_stop(database):
    return hold(database) or sys.exit(ALREADY_OPEN)
