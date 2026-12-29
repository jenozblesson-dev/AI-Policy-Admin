"""Explains the figures on the pages, and keeps each explanation, so that the AI is asked only once for the same steps."""
import hashlib
import threading

from app import figures, model
from app.explainer import Explainer, steps_as_text
from app.model import ModelStopped, NoUsableAnswer, is_on_this_computer
from app.rules import VERSION

JOB = "ADM-4"


class Explaining:
    def __init__(self, tool, one_model):
        self.tool, self.database, self.explainer = tool, tool.database, Explainer(one_model)
        self.one_at_a_time = threading.Lock()  # so that two windows do not ask for the same figure twice
        self.database.make("CREATE TABLE IF NOT EXISTS explanations (steps TEXT PRIMARY KEY, sentences TEXT, model TEXT NOT NULL, seconds REAL, at TEXT NOT NULL)")

    def words(self, key):
        """The sentences for a figure that stands on a page, or None, always when they are switched off. Then the page keeps its table without them."""
        figure = figures.get(key)
        if not model.ai_sentences() or not figure or not self.tool.jobs.may_work(JOB):
            return None
        # A check can name a person, such as somebody who had to agree. No name goes to a model on another computer
        if figure.checks and not is_on_this_computer():
            return None
        with self.one_at_a_time:
            try:
                return self._sentences(figure)
            except ModelStopped:
                return None

    def _sentences(self, figure):
        name = self.explainer.model.name
        steps = hashlib.sha256(f"{name}\n{VERSION}\n{figure.checks}\n{steps_as_text(figure)}".encode()).hexdigest()
        known = self.database.rows("SELECT sentences FROM explanations WHERE steps = ?", [steps])
        if known:
            return known[0]["sentences"]
        try:
            sentences, seconds = self.explainer.explain(figure, self.names())
        except NoUsableAnswer:
            sentences, seconds = None, None
        with self.database.change() as db:
            db.execute("INSERT OR IGNORE INTO explanations VALUES (?, ?, ?, ?, ?)", [steps, sentences, name, seconds, f"{self.tool.now():%Y-%m-%d %H:%M}"])
        return sentences

    def names(self):
        """The names of our clients and the people around them, which an explanation never needs."""
        return {part for name in self.tool.crm.names() for part in name.split()}

    def days(self):
        """ADM-4 is only counted for each day. Each text counts once, on the day the AI wrote it, however often it is opened."""
        return self.database.rows("SELECT SUBSTR(at, 1, 10) AS day, COUNT(sentences) AS shown, COUNT(*) - COUNT(sentences) AS not_shown FROM explanations GROUP BY day ORDER BY day")
