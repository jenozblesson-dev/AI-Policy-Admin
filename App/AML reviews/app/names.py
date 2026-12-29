"""Decides if two names are similar, with fixed name rules."""
import re
import unicodedata

from rapidfuzz import fuzz

from app import rules

TITLES = {"mr", "mrs", "ms", "miss", "dr", "sir", "dame", "lord", "lady", "prof", "professor"}
COMPANY_ENDINGS = {"ltd", "limited", "plc", "llp", "co", "company", "inc", "corp", "sa", "ab", "ag", "bv", "nv", "gmbh", "fze", "llc", "spa", "srl", "sarl"}


def _plain(name):
    """Small letters, without accents. Hyphens stay for now, because they mark the parts of a family name."""
    text = unicodedata.normalize("NFKD", name.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return [w for w in re.sub(r"[^\w\s-]", " ", text).split() if w not in TITLES]


def family_parts(name):
    return [p for p in _plain(name)[-1].split("-") if p]


def in_order(name):
    return " ".join(sorted(" ".join(_plain(name)).replace("-", " ").split()))


def similar(one, other):
    if not one or not other or not _plain(one) or not _plain(other):
        return False
    family = max(fuzz.ratio(a, b) for a in family_parts(one) for b in family_parts(other))
    return family >= rules.value("family_name_percent") or fuzz.ratio(in_order(one), in_order(other)) >= rules.value("whole_name_percent")


def is_company(name):
    return (_plain(name) or [""])[-1] in COMPANY_ENDINGS


def similar_companies(one, other):
    """The full names, in any word order, without endings such as "Ltd"."""
    def core(name):
        words = _plain(name)
        while len(words) > 1 and words[-1] in COMPANY_ENDINGS:
            words.pop()
        return in_order(" ".join(words))
    if not one or not other:
        return False
    return fuzz.ratio(core(one), core(other)) >= rules.value("whole_name_percent")


def starts_with_initial(name):
    return len(_plain(name)[0]) == 1


def first_name_differs(name, listed):
    """True only when no word of the name looks like the listed first name. An initial never counts as different."""
    first = _plain(listed)[0]
    for word in _plain(name):
        if word[0] == first[0] and 1 in (len(word), len(first)):
            return False
        if fuzz.ratio(word, first) >= rules.value("family_name_percent"):
            return False
    return True
