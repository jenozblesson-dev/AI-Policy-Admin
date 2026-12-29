"""Step 5: the AI model writes why a similar name is a false match or a possible match.

Fixed rules compare the details and choose the suggestion. The text of the model is used only when it names every detail
that is different or missing, and adds nothing. If not, a plain text is used.
"""
import re

from pydantic import BaseModel

from app import llm, names


class ReasonAnswer(BaseModel):
    reason: str


def details(person, entry):
    """Which details are the same, similar, different or missing."""
    def compare(ours, listed):
        return "missing" if not ours or not listed else "same" if ours == listed else "different"
    spellings = [names.in_order(n) for n in [entry["name"], *entry["others"]]]
    return {"name": "same" if names.in_order(person["name"]) in spellings else "similar",
            "date of birth": compare(person["born"], entry["born"]), "nationality": compare(person["nationality"], entry["nationality"])}


def _plain(result):
    return " ".join(f"The {what} is {how}." for what, how in result.items())


def _problems(text, result):
    wrong = [f"the {what} is {how}, and that is not in the reason" for what, how in result.items() if what not in text.lower()]
    wrong += [f'the word "{how}" is not in the reason' for how in set(result.values()) - {"similar"} if how not in text.lower()]
    if re.search(r"\d|confirm", text, re.IGNORECASE):
        wrong.append("leave out numbers and the word confirmed")
    return wrong


def write(person, entry, suggestion, ask=llm.ask):
    result = details(person, entry)
    facts = "\n".join(f"- {what}: {how}" for what, how in result.items())
    try:
        return llm.structured(
            "You write short, plain reasons for a screening result at a financial company. Use only the facts that you get.",
            f"We compared a client with a person on a list. The suggestion is: {suggestion}.\n{facts}\n\nWrite the reason in one or two "
            "sentences. Name each of these details, and say if it is the same, similar, different or missing. Do not write any name, "
            "date or number, and do not say that a match is confirmed.", ReasonAnswer, ask,
            lambda a: _problems(a.reason, result), 150).reason.strip()
    except llm.NotFinished:
        return _plain(result)
