"""The frame of every page, the same in all staff tools: the white bar with the search, and the menu at the left."""
from datetime import date
from html import escape
from pathlib import Path

from app import figures, model
from app.dates import in_words
from app.rules import in_document, text
from app.sums import money

STATIC = Path(__file__).parent / "static"
TOOL = "Policy admin"
FIND = "Find an account, a client or a request"
MADE_UP = "Made-up company and data. Personal project."
# The browser itself refuses anything from another address, so nothing can come from the internet
ONLY_OURS = "default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"


def header_and_menu(account=None, tabs=(), tab="", banner="", find=None):
    """The top of every page, and the menu at the left. The pages of the AML part get the same ones. find is what stands in the search, and None is for a person
    without one."""
    sign_out = '<form method="post" action="/sign-out"><button class="quiet">Sign out</button></form>'
    name, job = (escape(account["person"]), escape(account["job"])) if account else ("", "")
    who = f'<div class="who">{name}<span>{job}</span></div>{sign_out}' if account else ""
    search = f"""<form class="find" action="/accounts"><input type="search" name="find" value="{escape(find)}" aria-label="{FIND}" placeholder="{FIND}"><button>Find</button></form>
""" if find is not None else ""
    links = "".join(f'<a href="{address}"{' aria-current="page"' if address == tab else ""}>{escape(words)}</a>' for address, words in tabs)
    menu = f"""<nav class="menu" id="pages" aria-label="Pages">{links}
<div class="me"><strong>{name}</strong><br><span class="note">{job}</span>{sign_out}</div></nav>
""" if links else ""
    opens = '<button id="open" type="button" aria-expanded="false" aria-controls="pages">Menu</button>' if links else ""
    header = f"""{banner}<header><a class="brand" href="/"><span class="logo"></span><span><strong>Fernhaven Wealth</strong><span>{TOOL}</span></span></a>
{search}{who}{opens}</header>"""
    return header, menu


def page(title, body, account=None, tabs=(), tab="", banner="", find=None, heading=""):
    """The frame of all staff tools. The template is in the project files, shared-design/staff-pages. heading is what stands above the content when it is not
    the title, and "none" is for a page whose green panel has it."""
    header, menu = header_and_menu(account, tabs, tab, banner, find)
    top = "" if heading == "none" else f"<h1>{escape(heading or title)}</h1>\n"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title><link rel="stylesheet" href="/static/base.css"><link rel="stylesheet" href="/static/staff.css"><link rel="stylesheet" href="/static/core.css"><link rel="icon" href="/static/logo-green.svg"><script src="/static/staff.js" defer></script>{'<script src="/static/explain.js" defer></script>' if model.ai_sentences() else ""}</head><body>
<a class="skip" href="#main">Go to the content</a>
{header}
<div class="desk{"" if menu else " alone"}">
{menu}<main id="main" tabindex="-1">
{top}{body}</main></div>
<footer>{MADE_UP}</footer></body></html>"""


def panel(over, main, lines="", acts="", tag="p"):
    """The green panel: the one main thing of a page. The parts are already safe HTML, and tag is h1 on a page that has no other heading."""
    return (f'<section class="green"><{tag} class="over">{over}</{tag}>\n<p class="main">{main}</p>\n{lines}'
            f'{f"""<div class="acts">{acts}</div>""" if acts else ""}</section>\n')


def steps(done, now, later):
    """The way of a request, with small leaves. The words are already safe HTML."""
    return ('<ol class="way">' + "".join(f'<li class="done">{words}<span class="unseen">, done</span></li>' for words in done)
            + (f'<li class="now" aria-current="step">{now}</li>' if now else "") + "".join(f"<li>{words}</li>" for words in later) + "</ol>\n")


def sign_in_page(problem=""):
    """The one sign-in page of all tools. It loads only its own look. The template is in the project files, shared-design/sign-in."""
    wrong = f'<p class="wrong" role="alert">{escape(problem)}</p>\n' if problem else ""
    return f"""<!doctype html>
<html lang="en-GB">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in - {TOOL}</title>
<link rel="stylesheet" href="/static/sign-in.css"><link rel="icon" href="/static/logo-green.svg">
</head>
<body>
<div class="back" aria-hidden="true"><svg viewBox="80 40 132 180"><path class="stem" d="M92 212V96C92 66 112 48 146 48H204C204 78 184 96 152 96H122V212Z"/><path class="fern" d="M134 158C134 132 150 116 176 116H190C190 142 174 158 148 158Z"/></svg></div>
<div class="top"><svg viewBox="0 0 256 256" aria-hidden="true"><rect width="256" height="256" rx="58" fill="#1f5b3f"/><g transform="translate(-14 -2)"><path d="M92 212V96C92 66 112 48 146 48H204C204 78 184 96 152 96H122V212Z" fill="#fff"/><path d="M134 158C134 132 150 116 176 116H190C190 142 174 158 148 158Z" fill="#8fd0ae"/></g></svg><strong>Fernhaven Wealth</strong></div>
<main class="gate first"><div class="hello"><h2>Every account, request and charge in one place</h2></div><form class="leaf" method="post" action="/sign-in">
<h1>{TOOL}</h1>
{wrong}<label>Sign-in name<input name="name" required autofocus autocomplete="username"></label>
<div class="pass"><label>Password<input id="password" name="password" type="password" required autocomplete="current-password"></label><button type="button" id="show" hidden>Show</button></div>
<button class="go">Sign in</button>
</form></main>
<footer class="foot"><p>{MADE_UP}</p></footer>
<script src="/static/sign-in.js"></script>
</body>
</html>"""


def table(heading, rows, label="", numbers=()):
    """The cells in the rows are already safe HTML. The columns named in numbers are right-aligned. A wide list gets a label, and then the
    keyboard can scroll it. A table without one is short, and stays a table on a phone."""
    right = [' class="n"' if place in numbers else "" for place in range(len(heading))]
    heads = "".join(f'<th scope="col"{align}>{escape(h)}</th>' for h, align in zip(heading, right))
    body = "".join("<tr>" + "".join(f"<td{align}>{cell}</td>" for cell, align in zip(row, right)) + "</tr>\n" for row in rows)
    region = f' tabindex="0" role="region" aria-label="{escape(label)}"' if label else ""
    return f'<div class="wide"{region}><table class="list{"" if label else " short"}"><thead><tr>{heads}</tr></thead>\n<tbody>{body}</tbody></table></div>\n'


def facts(rows):
    """Names and values. The values are already safe HTML."""
    return '<dl class="facts">' + "".join(f"<dt>{escape(name)}</dt><dd>{value}</dd>\n" for name, value in rows) + "</dl>\n"


def why(found, name, today, client_id=None, answer=False, tax=None):
    """The steps of a sum in a small table, with the rule and its document. It opens without any script. When the AI's sentences are
    switched on, a small script puts them above it, with the fixed sentence about the document right below them. answer is for a person who may answer this client."""
    key = figures.remember(figures.Figure(name, found, client_id, tax))
    rows = [[escape(step.what), escape(step.how), escape(step.result)] for step in found.steps]
    link = f'<p><a href="/answers/new?figure={key}">Answer a client about this figure</a></p>' if answer else ""
    document = in_document(found.source, today)
    counts = f"<p>{escape(text('what_counts', today))}</p><ul>{''.join(f'<li>{escape(part.words)}</li>' for part in found.counts)}</ul>" if found.counts else ""
    return (f'<details class="why"{asks_the_ai(key)}><summary>Why?</summary>{f"<p>{escape(document)}</p>" if document else ""}{table(["Step", "How", "Result"], rows, numbers={2})}'
            f'<p>{escape(found.rule)}</p>{counts}<p class="note">Source: {escape(found.source)}.</p>{link}</details>')


def asks_the_ai(key):
    """The mark for the small script, which then asks the AI for its sentences. Without it the script does nothing."""
    return f' data-explain="{key}"' if model.ai_sentences() else ""


def message(text):
    return f'<p class="message" role="alert">{escape(text)}</p>\n' if text else ""


def day(text):
    """2027-01-04 becomes 4 January 2027."""
    return in_words(date.fromisoformat(str(text)[:10]))


def pounds(amount):
    return f"{money(amount)} pounds"


def request_words(tool, request):
    client = tool.crm.client(request["client_id"]) if request["client_id"] else None
    name = f"{client['client_name']} ({request['client_id']})" if client else request["client_words"]
    amount = "everything" if request["everything"] else f"{money(request['amount'])} pounds" if request["amount"] is not None else "an amount that we do not know yet"
    return f"{request['number']}, {name} asks for {amount}"


def late_words(days):
    return f"{days} working day{'' if days == 1 else 's'} late." if days else ""


def times(results, what):
    """The middle and the longest time of reading and explaining."""
    seconds = sorted(row["seconds"] for row in results if row.get("seconds") is not None)
    return f" Time for one {what}: {seconds[len(seconds) // 2]:.1f} seconds in the middle, {seconds[-1]:.1f} seconds at most." if seconds else ""
