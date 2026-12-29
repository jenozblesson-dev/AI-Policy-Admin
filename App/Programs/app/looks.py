"""When a person opened a page before deciding something. The seconds are real ones, also in the test copy, where the clock stands still."""
import time


class Looks:
    def __init__(self, tool, seconds=time.time):
        self.tool, self.database, self.seconds = tool, tool.database, seconds
        self.database.make("CREATE TABLE IF NOT EXISTS pages_opened (about TEXT, who TEXT, at TEXT, seconds REAL, PRIMARY KEY (about, who))")

    def opened(self, about, who):
        with self.database.change() as db:
            db.execute("INSERT OR REPLACE INTO pages_opened VALUES (?, ?, ?, ?)", [about, who, f"{self.tool.now():%Y-%m-%d %H:%M:%S}", self.seconds()])

    def at(self, db, about, who):
        """When this person opened the page last, or None."""
        found = db.execute("SELECT at FROM pages_opened WHERE about = ? AND who = ?", [about, who]).fetchone()
        return found and found["at"]

    def seconds_since(self, db, about, who):
        found = db.execute("SELECT seconds FROM pages_opened WHERE about = ? AND who = ?", [about, who]).fetchone()
        return found and max(0, round(self.seconds() - found["seconds"]))
