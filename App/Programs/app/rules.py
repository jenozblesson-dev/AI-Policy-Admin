"""The numbers that the fixed rules need, from rules.json, and the fixed texts, from texts.json. Both have start dates: an old request keeps
its old rule. No number of a rule stands anywhere else in the code, also not in a comment. A comment names the rule."""
import json
from datetime import date
from pathlib import Path

from app.database import NotPossible

PROJECT = Path(__file__).resolve().parent.parent
_file = json.loads((PROJECT / "rules.json").read_text(encoding="utf-8"))
RULES, VERSION, DOCUMENTS, NAMES = _file["rules"], _file["rules_version"], _file["documents"], _file["document_names"]
TEXTS = json.loads((PROJECT / "texts.json").read_text(encoding="utf-8"))


class RulesMissing(NotPossible):
    """rules.json has no value for this day yet. The tool never goes on with the old one."""
    def __init__(self, name, day):
        self.name = name
        super().__init__(text("rules_missing", day, day=_in_words(day), what=RULES[name]["what"]))


def _in_words(day):
    day = date.fromisoformat(f"{day}"[:10])
    return f"{day.day} {day:%B %Y}"


def _counting(entries, day):
    """The entry that counts on this day, or None. Without a start date it counts from the beginning."""
    begun = [entry for entry in entries if (entry["from"] or "") <= f"{day}"[:10]]
    return max(begun, key=lambda entry: entry["from"] or "", default=None)


def rule(name, day):
    """The value of a rule on this day. "counts_by" in rules.json says which day that must be."""
    found = _counting(RULES[name]["values"], day)
    if not found or found["value"] is None:
        raise RulesMissing(name, day)
    return found["value"]


def start(name, day):
    """The first day of the value that counts on this day, and the value before it. Both are None when there was no other one."""
    found = _counting(RULES[name]["values"], day)
    earlier = [entry for entry in RULES[name]["values"] if (entry["from"] or "") < (found["from"] or "")]
    return found["from"], max(earlier, key=lambda entry: entry["from"] or "")["value"] if earlier else None


def ends(name, day):
    """The first day for which rules.json has no value, seen from this day. None when there is always one."""
    empty = [entry["from"] for entry in RULES[name]["values"] if entry["value"] is None]
    now = _counting(RULES[name]["values"], day)
    return next((start for start in sorted(empty) if start >= (now["from"] or "")), None)


def text(name, day, /, **gaps):
    """A fixed text in the words of this day. A gap with the name of a rule takes the value of this day, unless the caller gives another one."""
    numbers = {used: rule(used, day) for used in TEXTS[name]["uses"] if used not in gaps}
    return _counting(TEXTS[name]["words"], day)["text"].format(**{used: f"{number:,}" if isinstance(number, int) and used != "mlro_extension" else number for used, number in numbers.items()}, **gaps)


def number_of_the_document(source):
    """Two digits, such as 07. None for a source that is not one of the company's documents."""
    return source[:2] if source[:2] in NAMES else None


def documents_of(*names):
    """The numbers of the company's documents behind these rules."""
    return {cite["document"] for name in names for cite in RULES[name]["cites"] if cite["document"] in NAMES}


def in_document(source, day):
    """The fixed sentence that names the document of a rule, so that people see the right one whatever the AI writes."""
    number = number_of_the_document(source)
    return text("in_document", day, number=number, title=NAMES[number]) if number else ""


def named(name):
    """Where a rule comes from, as it is shown on a page."""
    source = RULES[name]["cites"][0]
    number = source["document"]
    return f"{number} {NAMES[number]}, version {DOCUMENTS[number]}, {source['section']}" if number in NAMES else f"{number}, {source['section']}"
