"""What a phone note of our own staff can confirm: that the client passed the security questions, that Pension Wise was offered, and that the tax was
explained. The AI only points at the words. These fixed rules read the whole note around them and decide, because the AI
could miss a "not". When it is not clear, nothing is confirmed, and a person asks. The one who asks must also be the one who passed: nobody can pass
the security questions for the client."""
import re
from dataclasses import dataclass

from app.client_words import even, sentences
from app.names import plain

# Somebody says no, failed or not sure
NO = re.compile(r"""\b(no|not|never|nobody|none|nothing|neither|without|cannot|cant|wont|(do|does|did|is|was|has|have|had|could|would|should|were|are)n?'?t|won't|can't|fail(s|ed|ing|ure)?|wrong|incorrect(ly)?
    |only|unsure|uncertain|refused?|refuses|declined|forgot|skipped|missed|unable)\b|\?|\bnot\s*sure\b""", re.I | re.X)
# Another time, or somebody who is not sure or only repeats what was said
NOT_NOW = re.compile(r"""\b(still|to\ do|todo|to\ be|will|yet|yesterday|tomorrow|later|previously|before|last\ (time|week|month|year|call)|next|needs?|must|should|if|when|until|unless|once
    |think|maybe|perhaps|probably|nearly|almost|half|partly|says|said|claims?|claimed)\b""", re.I | re.X)

UNSURE = re.compile(r"\b(think|maybe|perhaps|probably)\b", re.I)

# Somebody who is not the client, in general words
OTHER = r"""\b(?:(?:step|grand|god)?(?:son|daughter|child|mother|father|mum|mom|dad|parent)|husband|wife|spouse|partner|boyfriend|girlfriend|fianc[e\u00e9]e?|brother|sister|sibling|cousin|uncle|aunt|auntie|nephew|niece
    |relative|family\ member|friend|mate|neighbou?r|flatmate|housemate|carer|caretaker|nurse|helper|assistant|secretary|receptionist|pa|colleague|representative|rep|accountant|solicitor|lawyer|attorney|guardian|agent|broker
    |advis[eo]r|interpreter|translator|someone|somebody)s?\b"""
SPEAKS = r"""\b(?:rang|rings|ringing|call(?:s|ing)|called(?!\s+(?-i:[A-Z]))|phoned|phones|answer(?:ed|s|ing)|did|does|done|pass(?:ed|es)(?!\s+away)|took|gave|got|went|handled|dealt|completed|confirmed|spoke|speaking|talked
    |replied|helped|sorted|on\ the\ (?:phone|line))\b"""
SOMEBODY = re.compile(OTHER, re.I | re.X)
SPEAKING = re.compile(SPEAKS, re.I | re.X)
# In any sentence of the note: "her son rang", "spoke to her wife"
SOMEBODY_SPOKE = re.compile(rf"{OTHER}[^,;.]{{0,40}}?{SPEAKS}|\b(?:spoke|spoken|speaking|talked|talking)\ (?:to|with)\ (?:\w+\ ){{0,2}}{OTHER}", re.I | re.X)
FOR_THE_CLIENT = re.compile(r"""\bbehalf\b|\binstead\b|\bin\ (?:her|his|their|the\ client's)\ (?:place|stead)\b|\bwith\ help\b|\bfor\ the\ (?:client|caller|customer)\b
    |\bfor\ (?:her|him|them)(?=\s*(?:$|[^\w\s]|(?:and|as|because|since|today|too|again)\b))""", re.I | re.X)
HELPED_BY = re.compile(rf"\b(?:by|via|through|with|for)\ (?:\w+\ )?{OTHER}", re.I | re.X)
DONE_BY = re.compile(r"\b(?:by|via)\s+(.*)", re.I)
# Said after the security words: "Ewelina went through it with me"
ANSWERED = re.compile(r"\b(?:answered|went\s+through|passed(?!\s+away)|handled|dealt\s+with|(?:did|took)\s+(?:it|them|that|the|all))\b", re.I)
# Questions that the client had, and not the security questions: "had two questions", "questions about the charges"
OWN_QUESTIONS = re.compile(r"""\b(?:had|has|have|having|some|few|any|more|other|several|couple\ of|answered\ (?:her|his|their))\ (?:(?:a|an|\d+|one|two|three|four|five|few|some|more|other|quick|couple|of|own|general|several)\ ){0,3}(?:questions?|q'?s|answers?)\b
    |\b(?:questions?|q'?s|answers?)\ (?:about|on|re|regarding|around|over)\b""", re.I | re.X)
# Words that can stand before "passed security" and name nobody
NAMES_NOBODY = set("""she he they her him them his their client caller customer director trustee the a an this it is was has have had been just now then so also and of at on in with through to from phone telephone line call calls calling called rang
    rings phoned phones spoke speaking here again today name names all full fully id i we got get gets went goes did took asked answered correctly both two three every each check checks checked himself herself""".split())


@dataclass(frozen=True)
class Caller:
    """The words of the names that the caller may have, and the first names of the other people of the same client."""
    known: frozenset
    others: frozenset = frozenset()


@dataclass(frozen=True)
class Subject:
    about: re.Pattern
    done: re.Pattern
    whole_sentence: bool  # if a "no" counts in the whole sentence, or only between two commas


def _any(pattern):
    return re.compile(rf"(?<!\w)({pattern})(?!\w)", re.I)


IDENTITY = Subject(_any(r"security|sec|questions?|q'?s|answers?"), _any(r"pass(ed)?|ok|okay|fine|done|good|correct|right|completed?|cleared|confirmed|verified"), True)
PENSION_WISE = Subject(_any(r"pension\s?wise"), _any(r"offer(ed)?|told|explained|mentioned"), False)
TAX = Subject(_any(r"tax(?![\s-]*free)"), _any(r"told|explained|mentioned|comes\s+off"), False)


def confirmed(subject, quote, note, caller=None):
    """The exact words of the note that confirm it, or None. quote is what the AI pointed at. caller is needed only for the security questions."""
    note, quote = even(note), " ".join(even(quote).split())
    found = None
    if subject is IDENTITY and (SOMEBODY_SPOKE.search(note) or any(_a_name_answered(part, caller) for sentence in sentences(note) for part in _parts(sentence))):
        return None
    for sentence in sentences(note):
        if subject.whole_sentence and (NO.search(sentence) or UNSURE.search(sentence)) and (subject.about.search(sentence) or re.search(r"\bfail", sentence, re.I)):
            return None  # one doubt anywhere in the note is enough
        if subject is IDENTITY and subject.about.search(sentence) and _somebody_else(sentence, caller):
            return None
        for part in _parts(sentence):
            if not _about(subject, part):
                continue
            if NOT_NOW.search(part) or not subject.whole_sentence and NO.search(part):
                return None
            if not found and subject.done.search(part) and _touch(quote, part):
                found = part.strip(" .!")
    return found


def _parts(sentence):
    return re.split(r",\s+|;\s*", sentence)


def _a_name_answered(part, caller):
    """If a name that is not the caller's stands first, and this person answered."""
    first, answered = part.split(), ANSWERED.search(part)
    first = plain(first[0]) or plain(first[1] if len(first) > 1 else "") if first else ""
    return bool(answered and answered.start() and part[0].isupper() and not IDENTITY.about.fullmatch(first) and not IDENTITY.done.fullmatch(first) and _names_somebody(first, caller))


def _about(subject, part):
    """Where the part is about the subject. The client's own questions are no security questions."""
    own = [found.span() for found in OWN_QUESTIONS.finditer(part)] if subject is IDENTITY else []
    return [found.span() for found in subject.about.finditer(part) if not any(start <= found.start() < end for start, end in own)]


def _somebody_else(sentence, caller):
    """If somebody else is named before the security words, or answered for the client. Who is named only later changes nothing."""
    if FOR_THE_CLIENT.search(sentence):
        return True
    before = ""
    for part in _parts(sentence):
        words = _about(IDENTITY, part)
        if not words:
            speaks = SPEAKING.search(part)
            if speaks and _names_somebody(part[:speaks.start()], caller):
                return True
            before += part + " "
            continue
        words += [found.span() for found in IDENTITY.done.finditer(part)]
        start, end = min(words)[0], max(end for _, end in words)
        between = " ".join(word for word in part[start:end].split() if word[0].isupper() and not IDENTITY.about.fullmatch(plain(word)) and not IDENTITY.done.fullmatch(plain(word)))
        by = DONE_BY.search(part[start:])
        return bool(SOMEBODY.search(before + part[:end]) or HELPED_BY.search(part[start:]) or caller and set(plain(before).split()) & caller.others
                    or _names_somebody(part[:start], caller) or _names_somebody(between, caller) or by and _names_somebody(by[1], caller)
                    or caller and re.search(rf"\bfor\s+(?:mrs?|ms|miss|dr)?\.?\s*(?:{'|'.join(map(re.escape, caller.known | caller.others)) or '(?!)'})\b", part[start:], re.I))
    return False


def _names_somebody(words, caller):
    """If a word stands there that is neither the caller's name nor one that names nobody."""
    return bool(caller) and any(word in caller.others or word not in caller.known and word not in NAMES_NOBODY and not re.search(r"\d", word) for word in plain(words).split())


def _touch(quote, part):
    """If the words of the AI stand in this part, or a piece of them."""
    quote, part = quote.casefold().strip(" .!,"), part.casefold().strip(" .!,")
    return quote in part or part in quote or any(piece and piece in part for piece in re.split(r",\s+", quote))
