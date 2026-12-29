"""The file of a stand-in, in the place of another tool. When it cannot be read, the other tool "does not answer"."""
import sqlite3

from app import refusals
from app.database import Database


class NoAnswer(Exception):
    """Another tool does not answer. The words are shown on the page."""
    stop = refusals.STAND_IN


class StandIn(Database):
    def __init__(self, file, silent):
        """silent() gives the words for a page when there is no answer."""
        super().__init__(file)
        self.silent = silent

    def rows(self, order, values=()):
        try:
            return super().rows(order, values)
        except sqlite3.Error as problem:
            refusals.note(refusals.STAND_IN, problem)
            raise NoAnswer(self.silent()) from None

    def problem(self, table):
        """The words for a page when there is no answer now, or None."""
        try:
            self.rows(f"SELECT 1 FROM {table} LIMIT 1")
        except NoAnswer as problem:
            return str(problem)
        return None
