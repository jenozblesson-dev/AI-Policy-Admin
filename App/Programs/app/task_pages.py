"""The tasks that came from the payments tool. Each team sees its own ones in "Needs you", and nobody else can open them."""
from html import escape

from fastapi.responses import HTMLResponse, RedirectResponse

from app.access import PAYMENTS_MANAGER
from app.database import NotPossible
from app.pages import day, facts
from app.payments_link import CLIENT_CARE, PAYMENTS, SERVICE
from app.web import NotFound, Refused

DESK_LEAD = "Client Care desk lead"


def _mine(desk, task):
    return {SERVICE: desk.handles, CLIENT_CARE: desk.job == DESK_LEAD, PAYMENTS: desk.job == PAYMENTS_MANAGER}[task["team"]]


def needs(desk):
    return [(False, 0, task["text"], f"/tasks/{task['row']}") for task in desk.tool.payments_link.tasks(done_by=None) if _mine(desk, task)]


def add(app, web):
    def task_of(desk, row):
        task = next(iter(desk.tool.payments_link.tasks(row=row)), None)
        if not task or not _mine(desk, task):
            raise NotFound(desk)
        return task

    def finish(desk, row, pass_on=False):
        task_of(desk, row)
        try:
            desk.tool.payments_link.done(row, desk.name, pass_on)
        except NotPossible as problem:
            raise Refused(desk, str(problem), "/") from None
        return RedirectResponse("/", status_code=303)

    @app.get("/tasks/{row}", response_class=HTMLResponse)
    def one(row: int, desk=web.reader()):
        task = task_of(desk, row)
        client = desk.tool.crm.client(task["client_id"]) if task["client_id"] else None
        html = f"<p>{escape(task['text'])}</p>\n" + facts([("Came on", day(task["at"]))] + ([("Client", f"{escape(client['client_name'])}, {client['client_id']}")] if client else [])
                                                         + ([("Done by", escape(task["done_by"]))] if task["done_by"] else []))
        if not task["done_by"]:
            alive = f'<form method="post" action="/tasks/{row}/pass-on"><button>The client is alive. Customer Services can go on</button></form>' if task["payment"] else ""
            html += f'<div class="side">{alive}<form method="post" action="/tasks/{row}/done"><button{" class=quiet" if alive else ""}>This is done</button></form></div>\n'
        return web.page(desk, "Task", html, "/")

    @app.post("/tasks/{row}/done")
    def done(row: int, desk=web.reader()):
        return finish(desk, row)

    @app.post("/tasks/{row}/pass-on")
    def pass_on(row: int, desk=web.reader()):
        return finish(desk, row, pass_on=True)
