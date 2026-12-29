"""An answer to a client who asks about a figure. In version 1 it has only fixed words: the steps, the rule, what counts and the document. When the
AI's sentences are switched on, the AI writes the ones about the figure. Only a person sends it. "Sent" is a made-up sending: no message leaves this computer."""
import re

from app import figures, model
from app.database import NotPossible
from app.explainer import steps_as_text, steps_in_lines, with_its_result
from app.jobs import MODEL, NOT_USED, TAKEN
from app.model import ModelStopped, NoUsableAnswer
from app.rules import in_document, text
from app.sums import money
from app.suspicion import keep_out

OPEN, SENT, NOT_SENT = "Not sent yet", "Sent by a person", "Not sent"
JOB = "ADM-5"
ASKS_ADVICE = re.compile(r"\bshould (I|we)\b|\b(better|best|worth|wise|good idea|good time|sensible)\b|\b(advi[sc]e|recommend|suggest)|\bwhat would you\b|\bwould you (do|take|wait|leave)\b|\bdo you think\b", re.I)
# A question about a payment that does not arrive. The answer could give a stop away, so the AI never sees it, whoever the client is
ABOUT_A_DELAY = re.compile(r"\bon hold\b|\b(block|froz|freez|stopp|suspend|delay|held (up|back)|stuck)|\b(late|overdue|not (yet )?arrived|still waiting|taking so long)\b|\bwhere('s| is) (my|the) (money|payment)\b|\bwhen (will|do) I (get|receive)\b", re.I)

TO_THE_CLIENT = (("the client gets", "you get"), ("For the client", "For you"))  # our names of a figure and of a step, as a client reads them


def fixed_words(figure, day):
    """The parts of a draft without the AI."""
    parts = [text("draft_about", day, figure=with_its_result(figure)), "\n".join([text("draft_steps", day), *steps_in_lines(figure)]), " ".join(filter(None, [figure.sum.whole_rule, in_document(figure.sum.source, day)]))]
    for ours, theirs in TO_THE_CLIENT:
        parts = [part.replace(ours, theirs) for part in parts]
    return parts


class Answers:
    def __init__(self, tool):
        self.tool, self.database = tool, tool.database
        self.database.make("""CREATE TABLE IF NOT EXISTS answers (row INTEGER PRIMARY KEY, client_id TEXT NOT NULL, figure TEXT NOT NULL, steps TEXT NOT NULL, question TEXT NOT NULL,
            sentences TEXT, model TEXT, draft TEXT NOT NULL, state TEXT NOT NULL, sent_words TEXT, made_by TEXT NOT NULL, at TEXT NOT NULL, decided_by TEXT, decided_at TEXT)""")

    def all(self, **which):
        where = " AND ".join(f'"{name}" = ?' for name in which) or "1"
        return self.database.rows(f"SELECT * FROM answers WHERE {where} ORDER BY row", list(which.values()))

    def one(self, row):
        return next(iter(self.all(row=row)), None)

    def draft(self, key, question, who):
        """Makes a draft and gives its row. When the AI writes nothing usable, the draft has only the fixed words, and a person writes the rest."""
        figure, question, now = figures.get(key), question.strip(), self.tool.now()
        if not question:
            raise NotPossible(text("no_question", now))
        keep_out(now, question)
        if ABOUT_A_DELAY.search(question):
            raise NotPossible(text("asks_about_a_delay", now))
        explainer, sentences = self.tool.explaining.explainer, None
        if model.ai_sentences() and self.tool.jobs.may_work(JOB):
            try:
                sentences, _ = explainer.explain(figure, self.tool.explaining.names(), question)
            except (ModelStopped, NoUsableAnswer):
                pass
        client = self.tool.crm.client(figure.client_id)
        about = [" ".join(filter(None, [sentences, in_document(figure.sum.source, now)]))] if model.ai_sentences() else fixed_words(figure, now)
        parts = [text("message_start", now, name=client["main_contact"]), *about, text("n4_tax", now, tax=money(figure.tax)) if figure.tax else None,
                 text("no_advice", now) if ASKS_ADVICE.search(question) else None, text("message_person", now)]
        with self.database.change() as db:
            self.tool.note(db, who, "Question about a figure", figure.client_id, figure.name, sums=[figure.sum])
            return db.execute("INSERT INTO answers (client_id, figure, steps, question, sentences, model, draft, state, made_by, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                              [figure.client_id, figure.name, steps_as_text(figure), question, sentences, explainer.model.name if sentences else None, "\n\n".join(filter(None, parts)), OPEN, who, f"{now:%Y-%m-%d %H:%M}"]).lastrowid

    def send(self, row, who, words):
        words = "\n".join(line.rstrip() for line in words.strip().splitlines())
        if not words:
            raise NotPossible(text("no_words_to_send", self.tool.now()))
        keep_out(self.tool.now(), words)
        self._decide(row, who, SENT, words)

    def not_sent(self, row, who):
        self._decide(row, who, NOT_SENT, None)

    def _decide(self, row, who, state, words):
        now = self.tool.now()
        with self.database.change() as db:
            found = self.one(row)
            if not found or found["state"] != OPEN:
                raise NotPossible(text("already_done", now))
            db.execute("UPDATE answers SET state = ?, sent_words = ?, decided_by = ?, decided_at = ? WHERE row = ?", [state, words, who, f"{now:%Y-%m-%d %H:%M}", row])
            self.tool.note(db, who, "Answer sent by a person" if state == SENT else "Answer not sent", found["client_id"], found["figure"])
            if found["sentences"]:  # only what the AI wrote is a suggestion
                decision = NOT_USED if state == NOT_SENT else TAKEN if words == found["draft"] else "Changed: sent with other words"
                self.tool.jobs.suggestion(db, JOB, f"Answer {row} for {found['client_id']}", f"An answer about: {found['figure']}", "The steps of the sum", decision, who, f"Answer {row}", MODEL, found["model"])
