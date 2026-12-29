"""The parts that every page shares. The frame and the look are the ones of all staff tools (project files, shared-design/staff-pages), and nothing comes from
the internet. In the policy admin system, section.py puts that system's own header and menu around the pages."""
import re
from html import escape
from pathlib import Path

STATIC = Path(__file__).parent / "static"
STYLE = "".join((STATIC / name).read_text(encoding="utf-8") for name in ("base.css", "staff.css", "aml.css"))  # the first two are the same in every staff tool
SCRIPT = (STATIC / "staff.js").read_text(encoding="utf-8")  # the menu and the lists on a phone. Every page also works without it
LOGO = re.sub(r"<metadata>.*?</metadata>", "", (STATIC / "logo-green.svg").read_text(encoding="utf-8"), flags=re.S).strip().replace("<svg ", '<svg aria-hidden="true" focusable="false" ', 1)
MADE_UP = "Made-up data. Not for checking real people."
WHO, MENU = "<!--who-->", "<!--menu-->"  # with_menu fills these in for the signed-in person


def page(title, body, refresh=None):
    """refresh is a number of seconds. The page then opens itself again, and that does not count as activity of the person."""
    again = f'<meta http-equiv="refresh" content="{refresh};url=?refresh=1">' if refresh else ""
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">{again}<title>{escape(title)}</title>'
            f'<style>{STYLE}</style></head><body><a class="skip" href="#main">Go to the content</a>'
            f'<header><a class="brand" href="/"><span class="logo">{LOGO}</span><span><strong>Fernhaven Wealth</strong><span>AML agent</span></span></a>{WHO}</header>'
            f'<div class="desk alone">{MENU}<main id="main" tabindex="-1"><h1>{escape(title)}</h1>{body}</main></div><footer>{MADE_UP}</footer><script>{SCRIPT}</script></body></html>')


def menu_links(links, here):
    return "".join(f'<a href="{address}"{" aria-current=" + chr(34) + "page" + chr(34) if address == here else ""}>{escape(words)}</a>' for address, words in links)


def with_menu(html, account, links, here=""):
    """The page with the links that this person can open. links is a list of (address, words), and here is the address of this page."""
    person, job, menu = escape(account["person"]), escape(account["job"]), menu_links(links, here)
    sign_out = '<form method="post" action="/sign-out"><button class="quiet">Sign out</button></form>'
    opens = '<button id="open" type="button" aria-expanded="false" aria-controls="pages">Menu</button>' if menu else ""
    html = html.replace(WHO, f'<div class="who">{person}<span>{job}</span></div>{sign_out}{opens}', 1)
    if not menu:
        return html.replace(MENU, "", 1)
    me = f'<div class="me"><strong>{person}</strong><br><span class="note">{job}</span>{sign_out}</div>'
    return html.replace(f'<div class="desk alone">{MENU}', f'<div class="desk"><nav class="menu" id="pages" aria-label="Pages"><div class="own">{menu}</div>{me}</nav>', 1)


def bullets(lines):
    return "<ul>" + "".join(f"<li>{escape(line)}</li>" for line in lines) + "</ul>" if lines else "Nothing"


def alert(message):
    return f'<p class="alert" role="status"><strong>{escape(message)}</strong></p>' if message else ""
