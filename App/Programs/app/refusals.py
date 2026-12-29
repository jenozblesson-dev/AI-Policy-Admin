"""Tells a stop from a mistake of the tool (section 10, "If the run stops"). The computer can refuse a file for a moment, and the tool can do nothing about it.

Some parts of the tool go on without what was refused, so they note it here.
"""
import shutil
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar

FILE, DATA, MODEL, STAND_IN, ENDED = "file", "data", "model", "stand_in", "ended"  # the words for each are in texts.json: final_why_...
NOT_OPENED = (sqlite3.SQLITE_PERM, sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_READONLY, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_FULL,
              sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_PROTOCOL, sqlite3.SQLITE_NOTADB)
_noted = ContextVar("noted", default=None)


class Refused(Exception):
    """Something was refused, and the tool went on without it. stop says what it was."""
    def __init__(self, stop, problem):
        super().__init__(str(problem))
        self.stop, self.__cause__ = stop, problem


@contextmanager
def watching():
    """Gives the list of what is refused from now on."""
    noted = []
    before = _noted.set(noted)
    try:
        yield noted
    finally:
        _noted.reset(before)


def note(stop, problem):
    """For a part of the tool that goes on after this problem."""
    if _noted.get() is not None and not _is_wrong_order(problem):
        _noted.get().append(Refused(stop, problem))


def why(problem):
    """What stopped the run, also when it is the cause behind another mistake. None for a mistake of the tool."""
    if isinstance(problem, KeyboardInterrupt):
        return ENDED
    for one in chain(problem):
        if stop := getattr(one, "stop", None):  # RunStopped, ModelStopped, NoAnswer and Refused
            return None if stop == STAND_IN and _is_wrong_order(one.__cause__ or one.__context__) else stop
        if isinstance(one, sqlite3.Error) and _is_not_opened(one):
            return DATA
        if isinstance(one, OSError) and _is_refused(one):
            return FILE
    return None


def chain(problem):
    """The problem, what caused it, what caused that, and so on."""
    while problem:
        yield problem
        problem = problem.__cause__ or problem.__context__


def kind(problem):
    """The name of the problem in Python, for somebody who looks for its cause."""
    return type(problem.__cause__ if isinstance(problem, Refused) else problem).__name__


def _is_refused(problem):
    """The computer gives a number with each refusal. shutil.Error is a list of them. A picture that cannot be read is an OSError too, and has no number."""
    return problem.errno is not None or isinstance(problem, shutil.Error)


def _is_not_opened(problem):
    return getattr(problem, "sqlite_errorcode", 0) & 0xFF in NOT_OPENED


def _is_wrong_order(problem):
    """A mistake of the tool. A table that is not there is one too: SQLite makes an empty file when the tool has lost the one with the tables."""
    return isinstance(problem, sqlite3.Error) and not _is_not_opened(problem)
