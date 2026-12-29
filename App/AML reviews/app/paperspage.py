"""The pages of New Business. They show only which papers and details a client still needs."""
from html import escape

from app.pages import alert, page

WITH_AML = "With the AML team"


def list_page(clients):
    """clients is a list of (client, what it needs). An empty list means that the case is with the AML team."""
    rows = "".join(f'<tr><td><a href="/papers/{escape(c["id"])}">{escape(c["id"])}</a></td><td>{escape(c["name"])}</td>'
                   f"<td>{'<ul>' + ''.join(f'<li>{_text(m)}</li>' for m in missing) + '</ul>' if missing else WITH_AML}</td></tr>" for c, missing in clients)
    return page("Papers needed", f"<div class=wide><table class=list><thead><tr><th>Client</th><th>Name</th><th>Papers needed</th></tr></thead><tbody>{rows}</table></div>" if rows else "<p>No client needs a paper now.</p>")


def _text(item):
    return escape(item["text"] if item.get("kinds") else f"Missing detail: {item['label']}")


def client_page(client, missing, message=""):
    if missing is None:
        body = "<p>No paper is needed for this client.</p>"
    elif not missing:
        body = f"<p>{WITH_AML}</p>"
    else:
        body = "<ul>" + "".join(f"<li>{_text(item)}{_form(client, item) if item.get('kinds') else ''}</li>" for item in missing) + "</ul>"
    return page(f"{client['id']}, {client['name']}", f'{alert(message)}{body}<p><a href="/papers">Back to Papers needed</a></p>')


def _form(client, item):
    return f"""<form method="post" action="/papers/{escape(client['id'])}" enctype="multipart/form-data"><input type="hidden" name="paper" value="{escape(item['label'])}">
<p><label>One PDF of up to 20 MB<br><input type="file" name="file" accept="application/pdf" required></label></p><button>Add paper</button> The agent reads it, which takes up to a minute.</form>"""
