"""The switches. The team leader has two: reading requests, and automatic messages. The emergency switch stops all money that leaves: one of
two people can stop it, and only both together can start it again."""
from app.access import HEAD_OF_SERVICE, PAYMENTS_MANAGER, TEAM_LEADER
from app.database import NotPossible
from app.rules import text

READING, MESSAGES = "Reading requests", "Automatic messages"
LEADERS = (READING, MESSAGES)
MONEY = "All money that leaves"
REASONS = ("The cause was put right and tested", "The check was wrong", "It was a test")


class Switches:
    def __init__(self, tool):
        self.tool, self.database = tool, tool.database
        # One line for each use, so that nothing is lost: on, off, or "agreed" as long as the second person is missing
        self.database.make("CREATE TABLE IF NOT EXISTS switch_uses (row INTEGER PRIMARY KEY, switch TEXT, turned TEXT, who TEXT, job TEXT, at TEXT, reason TEXT)")

    def uses(self, switch=MONEY):
        return self.database.rows("SELECT * FROM switch_uses WHERE switch = ? ORDER BY row DESC", [switch])

    def _last(self):
        return next(iter(self.uses()), None)

    def money_is_stopped(self):
        last = self._last()
        return bool(last and last["turned"] != "on")

    def waits_for_second(self):
        """The use of the first person who wants to start again, with the reason."""
        last = self._last()
        return last if last and last["turned"] == "agreed" else None

    def _use(self, db, turned, who, job, reason=None, switch=MONEY):
        db.execute("INSERT INTO switch_uses (switch, turned, who, job, at, reason) VALUES (?, ?, ?, ?, ?, ?)", [switch, turned, who, job, f"{self.tool.now():%Y-%m-%d %H:%M:%S}", reason])
        self.tool.note(db, who, f"Switch: {turned}", switch, reason or "")
        self.tool.jobs.switch(db, switch, turned, who, reason)

    def is_on(self, switch):
        """One of the two switches of the team leader."""
        last = next(iter(self.uses(switch)), None)
        return not last or last["turned"] == "on"

    def turn_off(self, switch, who, job):
        self._turn(switch, "off", who, job)

    def turn_on(self, switch, who, job, reason):
        if job == TEAM_LEADER and reason not in REASONS:
            raise NotPossible(text("choose_the_reason", self.tool.now()))
        self._turn(switch, "on", who, job, reason)

    def _turn(self, switch, turned, who, job, reason=None):
        """What is waiting stays with the people. The tool does not catch up by itself."""
        if job != TEAM_LEADER or switch not in LEADERS:
            raise NotPossible(text("only_leader_switch", self.tool.now(), job=TEAM_LEADER))
        with self.database.change() as db:
            if self.is_on(switch) == (turned == "on"):
                raise NotPossible(text("already_done", self.tool.now()))
            self._use(db, turned, who, job, reason, switch)

    def _may(self, job):
        if job not in (PAYMENTS_MANAGER, HEAD_OF_SERVICE):
            raise NotPossible(text("only_two_switch", self.tool.now()))

    def stop(self, who, job):
        self._may(job)
        with self.database.change() as db:
            last = self._last()
            if last and last["turned"] == "off":
                raise NotPossible(text("already_done", self.tool.now()))
            self._use(db, "off", who, job)

    def switch_on(self, who, job, reason=None):
        """The first person chooses the reason. The second one sees it and agrees."""
        self._may(job)
        with self.database.change() as db:
            if not self.money_is_stopped():
                raise NotPossible(text("already_done", self.tool.now()))
            first = self.waits_for_second()
            if not first:
                if reason not in REASONS:
                    raise NotPossible(text("choose_the_reason", self.tool.now()))
                self._use(db, "agreed", who, job, reason)
            elif first["job"] == job:
                raise NotPossible(text("you_agreed_already", self.tool.now(), job=HEAD_OF_SERVICE if job == PAYMENTS_MANAGER else PAYMENTS_MANAGER))
            else:
                self._use(db, "on", who, job, first["reason"])
