"""Compares names, so that money goes only to a bank account in the client's own name."""
import re
from itertools import permutations

TITLES = {"mr", "mrs", "ms", "miss", "mx", "dr", "sir", "dame", "prof"}


def plain(name):
    """Without titles, capitals and punctuation."""
    parts = re.sub(r"[^\w\s]", " ", name.casefold().replace("&", " and ").replace("'", "")).split()
    return " ".join("ltd" if part == "limited" else part for part in parts if part not in TITLES)


def own_names(client, people):
    """The names that count as the client's own. For joint clients: the name of all, or of one of them (document 11)."""
    names = {plain(client["client_name"])}
    if client["client_type"] in ("Individual", "Joint clients"):
        owners = [plain(person["full_name"]) for person in people if person["role"] == "Client"]
        names |= set(owners)
        for order in permutations(owners):
            names.add(" and ".join(order))
            if len({name.split()[-1] for name in order}) == 1:  # one family name: Tom and Nadia Fairclough
                names.add(" and ".join(name.rsplit(" ", 1)[0] for name in order) + " " + order[0].split()[-1])
    return names


def is_own(name, client, people):
    return plain(name) in own_names(client, people)


def may_be_own(name, client, people):
    """The last name fits, but a first name is only an initial or a middle name is missing, such as "A Penhallow". The person who calls
    the client back asks for the full name and decides."""
    if client["client_type"] not in ("Individual", "Joint clients") or is_own(name, client, people):
        return False
    return any(shorter(plain(name).split(), own.split()) for own in own_names(client, people))


def shorter(given, own):
    if len(given) < 2 or given[-1] != own[-1] or not _fits(given[0], own[0]):
        return False
    if "and" in own:  # all joint clients together: only initials are shorter
        return len(given) == len(own) and all(map(_fits, given, own))
    rest = iter(own[1:-1])
    return all(any(_fits(one, other) for other in rest) for one in given[1:-1])


def _fits(given, own):
    return given == own or (len(given) == 1 and own.startswith(given))
