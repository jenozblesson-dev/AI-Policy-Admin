"""The test copy: the same tool with its own data and a clock that can be moved forward. The real data always stays on 4 January 2027."""
import shutil
from datetime import datetime, time

from app.starting import FIRST_WORKING_DAY
from app.tool import Tool

START = datetime.combine(FIRST_WORKING_DAY, time(10))


class CannotMove(Exception):
    pass


class TestCopy:
    __test__ = False  # not a test itself

    def __init__(self, folder):
        self.folder, self.tool, self.job_of = folder, None, lambda name: None
        if (folder / "core-admin.sqlite").exists():
            self._open()

    def _open(self):
        self.tool = Tool(self.folder, clock=self.now, job_of=lambda name: self.job_of(name))
        self.tool.database.make("CREATE TABLE IF NOT EXISTS clock (one INTEGER PRIMARY KEY CHECK (one = 1), at TEXT)", f"INSERT OR IGNORE INTO clock VALUES (1, '{START:%Y-%m-%d %H:%M}')")

    def now(self):
        """While the copy is being opened, its clock table may not be there yet."""
        if not self.tool:
            return START
        return datetime.strptime(self.tool.database.rows("SELECT at FROM clock")[0]["at"], "%Y-%m-%d %H:%M")

    def start_again(self):
        """Throws the old copy away and starts a new one from the starting data."""
        self.tool = None
        shutil.rmtree(self.folder, ignore_errors=True)
        self._open()
        self.tool.run()

    def move_to(self, at):
        last = datetime.combine(self.tool.last_day_with_a_price(), time(23, 59))
        if at <= self.now():
            raise CannotMove("The clock can only be moved forward.")
        if at > last:
            raise CannotMove(f"The last day with a price is {last:%d %B %Y}.")
        with self.tool.database.change() as db:
            db.execute("UPDATE clock SET at = ?", [f"{at:%Y-%m-%d %H:%M}"])
        self.tool.run()
