"""The five jobs that the tool does or prepares by itself, the one place that is asked before each of them, and the numbered list of all
that the AI did.

A stop of a client, and that a request is on hold, are never written into this list."""
import json

from app.rules import VERSION
from app.switches import MESSAGES, READING

JOBS = {  # what it does, and the switch of the team leader
    "ADM-1": ("Fills in a request from the client's words", READING),
    "ADM-2": ("Sends messages N1 to N4", MESSAGES),
    "ADM-3": ("Prepares the monthly run, one-off charges and corrections", None),
    "ADM-4": ("Explains a figure", None),
    "ADM-5": ("Drafts an answer to a client about a figure", None),
}
ALONE, SUGGESTION, SECOND_CHECK, SWITCH = "Alone", "Suggestion", "Second check", "Switch"
RULE, MODEL = "Fixed rule", "AI model"
TAKEN, NOT_USED = "Taken", "Not used"


class Jobs:
    def __init__(self, tool):
        self.tool, self.database = tool, tool.database
        refuse = "BEGIN SELECT RAISE(ABORT, 'A line of this list cannot be changed or deleted'); END"
        self.database.make(
            """CREATE TABLE IF NOT EXISTS job_lines (number INTEGER PRIMARY KEY, kind TEXT NOT NULL, job TEXT, made_by TEXT, model TEXT, rules_version TEXT NOT NULL,
                at TEXT NOT NULL, about TEXT, lines TEXT NOT NULL)""",
            f"CREATE TRIGGER IF NOT EXISTS job_lines_no_change BEFORE UPDATE ON job_lines {refuse}",
            f"CREATE TRIGGER IF NOT EXISTS job_lines_no_delete BEFORE DELETE ON job_lines {refuse}")

    def may_work(self, job):
        """The one place that is asked before a job starts."""
        switch = JOBS[job][1]
        return switch is None or self.tool.switches.is_on(switch)

    def _add(self, db, kind, job, about, lines, made_by=None, model=None):
        """The number goes up by one. When the change around it is not saved, the number is not used either, so there is no gap."""
        number = db.execute("SELECT COALESCE(MAX(number), 0) + 1 FROM job_lines").fetchone()[0]
        db.execute("INSERT INTO job_lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   [number, kind, job, made_by, model, VERSION, f"{self.tool.now():%Y-%m-%d %H:%M:%S}", about, json.dumps(lines)])
        return number

    def alone(self, db, job, about, did, source, checks, second_check, made_by=RULE, model=None):
        """Something that the tool did alone: the 8 lines of the CRM's format."""
        return self._add(db, ALONE, job, about, {
            "Tool": "Core admin", "When": f"{self.tool.now():%Y-%m-%d %H:%M}", "What the AI did": did, "For which client or item": about, "From what": source, "Which fixed checks were true": checks,
            "Second check": second_check, "Undone": "No"}, made_by, model)

    def second_check(self, db, job, about, result, kind, who):
        return self._add(db, SECOND_CHECK, job, about, {"About which item": about, "Result": result, "Kind": kind, "Who": who, "When": f"{self.tool.now():%Y-%m-%d %H:%M}"})

    def suggestion(self, db, job, about, suggested, source, decision, who, page, made_by=RULE, model=None, seconds=None):
        """What a person decided about something that the tool prepared: the 7 lines of the CRM's second format."""
        seconds = self.tool.looks.seconds_since(db, page, who) if seconds is None else seconds
        return self._add(db, SUGGESTION, job, about, {
            "Tool and model": f"Core admin, {model or 'fixed rule'}", "When": f"{self.tool.now():%Y-%m-%d %H:%M}", "About which item": about, "What it suggested": suggested,
            "From which words or rule": source, "What the person decided": decision,
            "Who, and after how many seconds": who + ("" if seconds is None else f", {seconds} seconds after opening the item")}, made_by, model)

    def switch(self, db, switch, turned, who, reason):
        return self._add(db, SWITCH, None, switch, {"Switch": switch, "Turned": turned, "Who": who, "When": f"{self.tool.now():%Y-%m-%d %H:%M}", "Reason": reason})

    def lines(self, **which):
        where = " AND ".join(f'"{name}" IS ?' for name in which) or "1"
        return [row | {"lines": json.loads(row["lines"])} for row in self.database.rows(f"SELECT * FROM job_lines WHERE {where} ORDER BY number", list(which.values()))]
