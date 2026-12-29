"""The sentences of the AI about a figure, and the answers to clients about figures, which only a person sends."""
from html import escape

from fastapi import Form
from fastapi.responses import HTMLResponse, RedirectResponse

from app import figures, model
from app.answers import NOT_SENT, OPEN, SENT
from app.database import NotPossible
from app.pages import asks_the_ai, day, facts, message, table
from app.rules import text
from app.web import NotFound, Refused


def add(app, web):
    def figure_of(desk, key):
        figure = figures.get(key)
        if not desk.handles or not figure or not figure.client_id:
            raise NotFound(desk)
        return figure

    def answer_of(desk, row):
        found = desk.tool.answers.one(row)
        if not desk.handles or not found:
            raise NotFound(desk)
        return found

    @app.get("/explain/{key}")
    def explain(key: str, desk=web.reader()):
        return {"sentences": desk.tool.explaining.words(key)}

    @app.get("/answers/new", response_class=HTMLResponse)
    def ask(figure: str = "", desk=web.reader()):
        return web.page(desk, "Answer a client", question_form(figure, figure_of(desk, figure), desk.today), "/accounts")

    @app.post("/answers/new", response_class=HTMLResponse)
    def make(figure: str = Form(""), question: str = Form(""), desk=web.reader()):
        about = figure_of(desk, figure)
        try:
            row = desk.tool.answers.draft(figure, question, desk.name)
        except NotPossible as problem:
            return web.page(desk, "Answer a client", message(str(problem)) + question_form(figure, about, desk.today), "/accounts")
        return RedirectResponse(f"/answers/{row}", status_code=303)

    @app.get("/answers/{row}", response_class=HTMLResponse)
    def answer(row: int, desk=web.reader()):
        found = answer_of(desk, row)
        desk.about = found["client_id"]
        if found["state"] == OPEN:
            desk.tool.looks.opened(f"Answer {row}", desk.name)
        return web.page(desk, f"Answer to {desk.tool.crm.client(found['client_id'])['main_contact']}", answer_page(desk, found), "/accounts")

    def decide(desk, row, work):
        answer_of(desk, row)
        try:
            work(desk.tool.answers)
        except NotPossible as problem:
            raise Refused(desk, str(problem), f"/answers/{row}") from None
        return RedirectResponse(f"/answers/{row}", status_code=303)

    @app.post("/answers/{row}/sent")
    def sent(row: int, words: str = Form(""), desk=web.reader()):
        return decide(desk, row, lambda answers: answers.send(row, desk.name, words))

    @app.post("/answers/{row}/not-sent")
    def not_sent(row: int, desk=web.reader()):
        return decide(desk, row, lambda answers: answers.not_sent(row, desk.name))


def question_form(key, figure, today):
    note = "The AI reads only this question and the steps of the sum. It can take half a minute. You read the draft, change it, and send it." if model.ai_sentences() else text("before_a_draft", today)
    return f"""<p>About: <strong>{escape(figure.name)}</strong></p>
<form method="post" action="/answers/new" class="small"><input type="hidden" name="figure" value="{escape(key)}">
<p><label>What does the client ask?<textarea name="question" rows="3" required></textarea></label></p>
<button>Draft an answer</button></form>
<p class="note">{escape(note)}</p>
"""


def answer_page(desk, found):
    client, today = desk.tool.crm.client(found["client_id"]), desk.today
    html = f'<p class="stage">{escape(found["state"])}</p>\n' + facts([("Client", f'{escape(client["client_name"])}, {client["client_id"]}'), ("To", escape(client["email"] or "No address")), ("About", escape(found["figure"]))]
        + ([("Decided by", f'{escape(desk.person(found["decided_by"]))}, {day(found["decided_at"])}')] if found["decided_by"] else []))
    html += f"<h2>What the client asks</h2>\n<blockquote>{escape(found['question'])}</blockquote>\n"
    if found["state"] == OPEN:
        html += "".join(f"<p><strong>{escape(warning)}</strong></p>\n" for warning in desk.tool.messages.warnings(client, today))
        html += "<h2>The draft</h2>\n" + (f'<p class="note">The AI ({escape(found["model"])}) wrote the sentences about the figure. Each number in them is in the steps. The other words are fixed.</p>\n' if found["sentences"]
                                          else f"<p><strong>{escape(text('no_sentences', today))}</strong></p>\n" if model.ai_sentences() else f'<p class="note">{escape(text("fixed_draft", today))}</p>\n')
        html += f"""<form method="post" action="/answers/{found["row"]}/sent" class="answer"><p><label for="words">The words to send</label><textarea id="words" name="words" rows="14" required>{escape(found["draft"])}</textarea></p>
<div class="side"><button>Send this answer</button></div></form>
<form method="post" action="/answers/{found["row"]}/not-sent"><button class="quiet">Do not send it</button></form>
"""
    elif found["state"] == SENT:
        html += f"<h2>What was sent</h2>\n<blockquote>{escape(found['sent_words'])}</blockquote>\n"
    else:
        html += f"<h2>{NOT_SENT}</h2>\n<blockquote>{escape(found['draft'])}</blockquote>\n"
    return html + f"<h2>The steps</h2>\n<blockquote>{escape(found['steps'])}</blockquote>\n"


def settled_part(desk, request):
    """What did not pass when the request was new, for the person who approves it."""
    figure = desk.tool.requests.what_was_settled(request["number"])
    if not figure or not {"Q", "R"} <= desk.may.groups:
        return ""
    lines = "".join(f"<dt>{escape(step.what)}</dt><dd>{escape(step.how)}<br><strong>{escape(step.result)}</strong></dd>\n" for step in figure.sum.steps)
    return f'<h2>What did not pass at first</h2>\n<div{" data-now" + asks_the_ai(figures.remember(figure)) if model.ai_sentences() else ""}><dl class="facts">{lines}</dl></div>\n'


def needs(desk):
    if not desk.handles:
        return []
    return [(False, 0, f"An answer to {desk.tool.crm.client(row['client_id'])['main_contact']} waits for you: {row['figure']}.", f"/answers/{row['row']}") for row in desk.tool.answers.all(state=OPEN)]


def explained_part(desk):
    """ADM-4 is only counted for each day. Nothing is there when the sentences are switched off."""
    if not model.ai_sentences():
        return ""
    days = desk.tool.explaining.days()
    return "<h2>Figures explained by the AI</h2>\n" + (table(["Day", "Shown", "Not shown, because a check did not pass"], [
        [day(row["day"]), str(row["shown"]), str(row["not_shown"])] for row in reversed(days)], "Figures explained", numbers={1, 2}) if days else "<p>None yet.</p>\n")
