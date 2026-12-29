"""Finds the client and the person who asks, from the names in a text. More than one that fits is nobody: then a person chooses."""
import re
from dataclasses import dataclass

from app.names import plain, shorter
from app.phone_note import Caller

# Words that say nothing about which client it is
COMMON = set("a the of and my his her their our client clients ltd co ab trust family company business asset management mgmt services holdings joint account accounts investment investments isa pension personal savings".split())
COMMON |= set("us we me i you your with it fernhaven wealth".split())  # the one who writes, and ourselves
# Words about the call or the greeting, which can stand beside a name. "For", "son" or "behalf" are not here: then somebody else asks
ABOUT_THE_CALL = set("rang ringing called calling calls phoned phoning phones telephoned wrote writes emailed speaking here again just now today hello hi hey this is it its on the phone line".split())


@dataclass(frozen=True)
class Found:
    client_id: str | None
    asker: str | None


def _names(crm, client):
    """Everyone who may be named in a request of this client, with the full name as the CRM has it."""
    return [person["full_name"] for person in crm.people(client["client_id"])] + [row["full_name"] for row in crm.permissions(client["client_id"]) if row["full_name"]]


def name_fits(given, full):
    """The whole name, one with an initial or without the middle name, or only the last name, such as "mr ashcombe"."""
    given, full = plain(given).split(), plain(full).split()
    return bool(given) and (given == full or shorter(given, full) or given == full[-1:])


def _is_named(words, asker, client, names):
    """If words such as "the Ellerby trust" mean this client."""
    said = [word for word in plain(words).split() if word not in COMMON and word not in plain(asker).split()]
    return any(name_fits(words, name) for name in names) or set(said) <= set(plain(client["client_name"]).split())


def _only_the_name(words):
    """Without the words about the call before and after the name. When nothing else is there, the words stay as they are."""
    parts = words.split()
    said = [plain(part) in ABOUT_THE_CALL for part in parts]
    if all(said):
        return words
    return " ".join(parts[said.index(False):len(said) - said[::-1].index(False)]).strip(" ,.;:")


def caller(crm, found, asker):
    """Which names in a phone note are those of the person who asks. Another person of the same client, such as the other one of a joint account, is not."""
    client = crm.client(found.client_id) if found.client_id else None
    own = set(plain(f"{_only_the_name(asker or '')} {found.asker or ''}").split())
    others = {plain(name).split()[0] for name in _names(crm, client) if plain(name)} - own if client else set()
    return Caller(frozenset((own | set(plain(f"{client['client_name']} {client['client_id']}").split()) if client else own) - others), frozenset(others))


def find(crm, asker, client_words, text):
    asker, client_words = _only_the_name(asker or ""), client_words or ""
    clients = {client_id: (client, _names(crm, client)) for client_id, client in crm.clients().items()}
    askers = {client_id for client_id, (client, names) in clients.items() if any(name_fits(asker, name) for name in names)}
    numbers = {number.upper() for number in re.findall(r"\bFW\d{4}\b", text, re.I)}
    says_something = set(plain(client_words).split()) - COMMON - set(plain(asker).split())
    if numbers:
        fits = numbers if len(numbers) == 1 else set()
    elif says_something:
        fits = {client_id for client_id, (client, names) in clients.items() if _is_named(client_words, asker, client, names)}
        fits = fits & askers or fits
    else:
        fits = askers
    client_id = next(iter(fits)) if len(fits) == 1 and fits <= clients.keys() else None
    full = [name for name in clients[client_id][1] if name_fits(asker, name)] if client_id else []
    return Found(client_id, full[0] if len(set(full)) == 1 else asker or None)
