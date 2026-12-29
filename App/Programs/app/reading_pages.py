"""A text that comes in, and what the AI read in it: the words where it found each value, the correction, and the short form for the rest."""
from html import escape

from fastapi import File, Form, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app import model, request_pages, scan
from app.database import NotPossible
from app.model import is_on_this_computer
from app.pages import message, table
from app.reader import NAMES
from app.reading import READ
from app.requests import NEW, read_amount
from app.rules import text
from app.web import NotFound, Refused


def add(app, web):
    def reading_of(desk, number):
        """The request with this number, if this person may fill it in or correct it."""
        request = desk.tool.requests.one(number)
        if not desk.handles or not request or request["ended"] or not (desk.tool.reading.waits_for_the_form(number) or may_correct(desk, request)):
            raise NotFound(desk)
        return request

    @app.post("/requests/from-text")
    def from_text(how: str = Form(""), sender: str = Form(""), words: str = Form(""), letter: UploadFile = File(None), desk=web.reader()):
        if not desk.handles:
            raise NotFound(desk)
        tool, pictures = desk.tool, ()
        try:
            if letter and letter.filename:
                words, pictures = scan.open_letter(letter.filename, letter.file.read(scan.LARGEST_FILE + 1), tool.now())
                how = "letter"
            number = tool.reading.arrive(desk.name, words, how, sender.strip() or None, pictures=pictures)
        except NotPossible as problem:
            raise Refused(desk, str(problem), "/requests/new") from None
        return RedirectResponse(f"/requests/{number}", status_code=303)

    @app.get("/requests/{number}/scan/{page}")
    def scan_of(number: str, page: int, desk=web.reader("Q")):
        """It can hold a full account number."""
        pictures = desk.tool.reading.pictures(number)
        if not 1 <= page <= len(pictures):
            raise NotFound(desk)
        return Response(pictures[page - 1], media_type="image/jpeg")

    @app.get("/requests/{number}/short-form", response_class=HTMLResponse)
    def form(number: str, client: str = "", desk=web.reader()):
        request, tool = reading_of(desk, number), desk.tool
        correcting, address = may_correct(desk, request), f"/requests/{number}/short-form"
        if correcting:
            tool.looks.opened(f"Reading {number}", desk.name)
        fits = tool.requests.clients_that_fit(client or request["client_id"] or request["client_words"] or "")
        html = f"<h2>What the client said</h2>\n<blockquote>{escape(request['words'])}</blockquote>\n" + scan_links(desk, number)
        html += request_pages.short_form(tool, fits[0], request, correcting) if len(fits) == 1 else request_pages.choose_client(client or request["client_words"] or "", fits, address)
        return web.page(desk, f"{'Correct what the AI read' if correcting else 'Fill in the short form'}: {number}", html, "/requests")

    @app.post("/requests/{number}/short-form")
    def fill_in(number: str, client: str = Form(""), asker: str = Form(""), other_asker: str = Form(""), amount: str = Form(""), everything: str = Form(""), same_day: str = Form(""),
                bank: str = Form("held"), bank_name: str = Form(""), sort_code: str = Form(""), bank_number: str = Form(""), identity: str = Form(""), wise: str = Form(""), tax_told: str = Form(""),
                other_pension: str = Form(""), differs: str = Form(""), warning: str = Form(""), desk=web.reader()):
        request, reading = reading_of(desk, number), desk.tool.reading
        try:
            values = {"client_id": client, "asker": (other_asker or asker).strip(), "amount": None if everything else read_amount(amount, desk.today), "everything": bool(everything), "same_day": bool(same_day),
                      "identity_passed": bool(identity), "warning": warning.strip() or None,
                      "new_bank_account": None if bank != "new" else (bank_name, sort_code, bank_number) if any((bank_name.strip(), sort_code.strip(), bank_number.strip())) else ()}
            account = next(iter(desk.tool.book.accounts(client_id=client)), None)
            if account and account["product"] == "Personal Pension":
                values |= {"wise": bool(wise), "tax_told": bool(tax_told), "other_pension": other_pension or None}
            if may_correct(desk, request):
                if differs.strip() != (request["differs"] or ""):
                    values["differs"] = differs.strip() or None
                reading.correct(number, desk.name, held_bank_account=bank == "held", **values)
            else:
                address_differs = reading.differences(request, client, {})
                reading.fill_in_by_hand(number, desk.name, differs=" ".join(filter(None, [differs.strip(), address_differs])) or None, **values)
        except NotPossible as problem:
            raise Refused(desk, str(problem), f"/requests/{number}/short-form?client={client}") from None
        return RedirectResponse(f"/requests/{number}", status_code=303)

    @app.post("/requests/{number}/throw-away")
    def throw_away(number: str, desk=web.reader()):
        reading_of(desk, number)
        try:
            desk.tool.reading.throw_away(number, desk.name)
        except NotPossible as problem:
            raise Refused(desk, str(problem), f"/requests/{number}") from None
        return RedirectResponse(f"/requests/{number}", status_code=303)


def may_correct(desk, request):
    """Until it is booked. After that, each change goes its normal way."""
    reading = desk.tool.reading.of(request["number"])
    return bool(desk.handles and reading and reading["state"] == READ and not request["booked"] and not request["ended"])


def why_not_running(tool, today):
    """Why the AI does not read now, in the words for the page, or None."""
    if not tool.jobs.may_work("ADM-1"):
        return text("reading_is_off", today)
    return None if tool.reading.is_running() else text("ai_not_running", today)


def paste_form(desk):
    problem = why_not_running(desk.tool, desk.today)
    return (message(problem) if problem else "") + f"""<h2>Paste what the client wrote, or your note</h2>
<form method="post" action="/requests/from-text" enctype="multipart/form-data" class="small">
<p><label>How did it come?{request_pages.HOW_FIELD}</label></p>
<p><label>Email address it came from, if it was an email<input name="sender" type="email"></label></p>
<p><label>The words<textarea name="words" rows="6"></textarea></label></p>
<p><label>Or a scan of a letter, as a PDF, JPG or PNG<input name="letter" type="file" accept=".pdf,.jpg,.jpeg,.png"></label></p>
<button>Let the AI fill it in</button></form>
<h2>Or fill in the short form yourself</h2>
"""


def next_step(desk, request):
    """What to do with a request that is not filled in yet, or an empty text."""
    number, tool = request["number"], desk.tool
    if not tool.reading.waits_for_the_form(number):
        return ""
    form = f'<p><a class="button" href="/requests/{number}/short-form">Fill in the short form</a></p>\n'
    if tool.requests.stage(request) == NEW:
        return f'<p>{text("ai_is_reading", desk.today)} <a href="/requests/{number}">Look again</a></p>\n{form}'
    why = why_not_running(tool, desk.today) or (text("scan_not_sent", desk.today) if tool.reading.pictures(number) and not is_on_this_computer() else "")
    return (f"<p>{why}</p>\n" if why else "") + form


def scan_links(desk, number):
    """The picture of the letter, until the request is paid or has ended."""
    pages = len(desk.tool.reading.pictures(number)) if "Q" in desk.may.groups else 0
    links = [f'<a href="/requests/{number}/scan/{page}">Open the scan{f", page {page}" if pages > 1 else ""}</a>' for page in range(1, pages + 1)]
    return f"<p>{' '.join(links)}</p>\n" if links else ""


def what_was_read(desk, request):
    """Each value with the words where the AI found it. It is shown beside the words of the client."""
    reading, number = desk.tool.reading.of(request["number"]), request["number"]
    if not reading or reading["state"] != READ:
        return ""
    hidden = {"warning", "order"} if "R" not in desk.may.groups else set()
    hidden |= {"new_account", "name_on_account"} if "Q" not in desk.may.groups else set()
    names = NAMES if model.phone_notes_confirm() else NAMES | {"identity": "Words about security"}
    rows = [[names[key], escape(words)] for key, words in desk.tool.reading.found(number).items() if key not in hidden]
    html = "<h2>What the AI read</h2>\n" + (table(["What", "The words in the text"], rows, "What the AI read") if rows else "<p>Nothing that counts.</p>\n")
    left_out = [names[key] for key in desk.tool.reading.left_out(number) if key not in hidden]
    html += f"<p>{text('left_empty', desk.today, names=', '.join(left_out))}</p>\n" if left_out else ""
    corrected = desk.tool.reading.corrected(number)
    html += f"<p>Corrected by {escape(reading['corrected_by'])}: {escape(', '.join(f'{name} to {value}' for name, value in corrected.items()))}.</p>\n" if corrected else ""
    if may_correct(desk, request):
        html += f"""<p><a href="/requests/{number}/short-form">Correct what the AI read</a></p>
<details class="why"><summary>Nearly everything is wrong</summary><p>{text('throw_away_rule', desk.today)}</p>
<form method="post" action="/requests/{number}/throw-away"><button class="quiet">Throw the reading away</button></form></details>
"""
    return html
