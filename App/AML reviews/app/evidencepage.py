"""One piece of evidence: the paper, the record or the rule, with the exact line marked."""
from html import escape

from app import reading
from app.library import Library
from app.pages import page

AROUND = 3  # lines of a library document before and after the quoted one


def _passage(lines, wanted):
    """The lines, with the quoted ones marked. A quote can run over several lines of a paper."""
    quote, shown = reading.flat(wanted), []
    first, last = next(((i, j) for size in range(1, len(lines) + 1) for i in range(len(lines) - size + 1) for j in [i + size]
                        if quote and quote in reading.flat("\n".join(lines[i:j]))), (0, 0))
    for i, line in enumerate(lines):
        shown.append(f"<p><mark>{escape(line)}</mark></p>" if first <= i < last else f"<p>{escape(line)}</p>")
    return "".join(shown)


def evidence_page(client_id, e, source, store):
    name, about = e["file"].rsplit("/", 1)[-1], ""
    if e["source"] == "document":
        library = Library(source.library)
        lines = library.lines(e["number"])
        place = lines.index(e["line"]) if e["line"] in lines else None
        lines = lines[max(place - AROUND, 0):place + AROUND + 1] if place is not None else [e["line"]]
        name, about = f"Document {name}", f"<p>Company document, version {escape(e['version'])}.</p>"
    elif e["source"] == "paper":
        lines = reading.text_of(store.folder_of(e["file"], source.folder) / e["file"]).splitlines()
        about = "<p>Client paper.</p>" if e["line"] else f"<p>Client paper: {escape(e['why'])}.</p>"
    else:
        lines, about = [e["line"] or e["why"]], "<p>Our record.</p>"
    return page(name, f'{about}<div class="passage">{_passage(lines, e["line"] or "")}</div><p><a href="/client/{escape(client_id)}">Back to the review</a></p>').replace("<main>", '<main class="evidence">')
