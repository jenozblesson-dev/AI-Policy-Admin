"""Finished files for the page "My documents" of the client portal. The kinds are a closed list, and today it has one entry: the confirmation of a payment.

A file is made only after the tool itself has sent the message, and it holds the same words. When a person writes to the client instead, there is no file, and nothing here says so.
A file never changes and is never made twice.
"""
import io
import logging
from html import escape

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, SimpleDocTemplate

from app.messages import LARGE_PRINT, SENT
from app.pages import MADE_UP

KINDS = {"N4": "Payment confirmation"}  # the message, and the kind of file that it makes
EDGE = 64  # points
SIZE, LARGE = 11.5, 18


class Documents:
    def __init__(self, tool):
        self.tool, self.database = tool, tool.database
        self.database.make("""CREATE TABLE IF NOT EXISTS documents (row INTEGER PRIMARY KEY, message INTEGER NOT NULL UNIQUE, client_id TEXT NOT NULL, account TEXT NOT NULL, kind TEXT NOT NULL,
            made_on TEXT NOT NULL, file BLOB NOT NULL)""")

    def look(self):
        """Makes each file that is missing. Safe to repeat. One that can't be made holds up nothing else, and the next run tries it again."""
        made = {row["message"] for row in self.database.rows("SELECT message FROM documents")}
        for message in (one for kind in KINDS for one in self.tool.messages.all(kind=kind, state=SENT) if one["row"] not in made):
            account, day = self.tool.requests.one(message["request"])["account"], message["at"][:10]
            try:
                file = pdf(KINDS[message["kind"]], message["words"], message["made_as"] == LARGE_PRINT)
            except Exception as problem:  # the window shows only which message it was, never its words
                logging.error("No file could be made for message %s: %s", message["row"], type(problem).__name__)
                continue
            with self.database.change() as db:
                db.execute("INSERT OR IGNORE INTO documents (message, client_id, account, kind, made_on, file) VALUES (?, ?, ?, ?, ?, ?)",
                           [message["row"], message["client_id"], account, KINDS[message["kind"]], day, file])

    def all(self):
        """Always the whole list, so that no question names a client. It holds no state, and it never says that something waits."""
        return [{"document_id": f"D-{row.pop('row'):04d}", **row} for row in self.database.rows("SELECT row, client_id, account, kind, made_on FROM documents ORDER BY row")]

    def file(self, number):
        row = next((no for no, one in enumerate(self.all()) if one["document_id"] == number), None)
        return None if row is None else self.database.rows("SELECT file FROM documents ORDER BY row LIMIT 1 OFFSET ?", [row])[0]["file"]


def pdf(title, words, large=False):
    """The words of a message as a letter. The same words always give the same file."""
    size, kept = LARGE if large else SIZE, io.BytesIO()
    body = ParagraphStyle("body", fontName="Helvetica", fontSize=size, leading=size * 1.5, spaceAfter=size)
    heading = ParagraphStyle("title", parent=body, fontName="Helvetica-Bold", fontSize=size * 1.5, leading=size * 2, spaceAfter=size * 1.5)

    def foot(canvas, paper):
        canvas.setFont("Helvetica", 14 if large else 9)
        canvas.drawString(EDGE, 36, MADE_UP)

    paper = SimpleDocTemplate(kept, pagesize=A4, leftMargin=EDGE, rightMargin=EDGE, topMargin=EDGE, bottomMargin=EDGE, title=title, author="Fernhaven Wealth", lang="en", invariant=1)
    paper.build([Paragraph("Fernhaven Wealth", body), Paragraph(escape(title), heading), *(Paragraph(escape(part), body) for part in words.split("\n\n"))], onFirstPage=foot, onLaterPages=foot)
    return kept.getvalue()
