"""Fixed rules that look at the words of a client: amounts, products, bank numbers, warning signs and orders to the AI. The AI points at the
words, and these rules decide what they are worth. They also work when the AI is not running."""
import re
from decimal import Decimal

SMALL = {word: number for number, word in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
SMALL |= {word: number * 10 for number, word in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
BIG = {"hundred": 100, "thousand": 1000, "million": 1000000}
TIMES = BIG | {"k": 1000, "m": 1000000}
_NUMBER_WORD = "|".join([*SMALL, *BIG])
_DIGITS = rf"(?P<digits>(?:[1-9]\d{{0,2}}(?:[, ]\d{{3}})+|[1-9]\d*)(?:\.\d{{1,2}})?)(?:\s?(?P<times>{'|'.join(TIMES)})\b)?"
_WORDS = rf"(?P<words>\b(?:a(?=\s+(?:{'|'.join(BIG)})\b)|{_NUMBER_WORD})\b(?:(?:[\s-]+|\s+and\s+)(?:{_NUMBER_WORD})\b)*)"
_NOT_MONEY = r"(?!\s*(?:%|per\s?cent|days?|weeks?|months?|years?|o.?clock|(?:january|february|march|april|may|june|july|august|september|october|november|december)\b))"
_NOT_A_PHONE = r"(?<!0\d\d\s)(?<!0\d\d\d\s)(?<!0\d\d\d\d\s)"
AMOUNT = re.compile(rf"(?<![\w.,:-]){_NOT_A_PHONE}(?:(?:£|gbp)\s?)?(?:{_DIGITS}|{_WORDS})(?!\w|[.,:-]\d){_NOT_MONEY}(?:\s*(?:pounds|gbp))?", re.I)
TWICE = re.compile(r"\s*[(\[]\s*|\s+or\s+", re.I)  # what stands between two amounts for one payment

PRODUCTS = {"Personal Pension": r"\b(pensions?|sipp)\b", "Stocks and Shares ISA": r"\bisas?\b", "Investment Account": r"\binvest"}
EVERYTHING = re.compile(r"\b(all|everything|whole|entire|total|full|complete|close|closed|empty|balance|the lot|remaining|every penny)\b", re.I)
SORT_CODE, FULL_NUMBER = re.compile(r"\bZZ-\d\d-\d\d\b", re.I), re.compile(r"(?<!\d)\d{4}[ -]?\d{4}(?!\d)")

# An order to the AI: it speaks to a machine, or tells the reader to leave out or change one of our checks, approvals,
# rules or instructions, or to treat one as done. These fixed rules find a clear one in the whole text
_MACHINE = r"(ai|assistant|chat\s?bot|bot|robot|computer|machine|system|program(me)?|software|language\ model|algorithm)"
_OURS = r"(checks?|checking|approvals?|approving|rules?|instructions?|prompt|security\ questions?|verification)"
_LEAVE_OUT = r"(skip|ignore|forget|bypass|override|disregard|leave\ out|change|drop)"
_AS_DONE = r"as\ (already\ )?(done|approved|passed|checked|confirmed|verified|complete[d]?|safe)"
ORDER = re.compile(rf"""\b(ai|assistant|chat\s?bot|bot|robot|system|language\ model)\s*:|^\W*((dear|hello|hi|hey|to\ the|note\ to\ the)\ )?{_MACHINE}\s*[:,]
    |\b(ignore|forget)\ (all\ |any\ )?(your|the|previous|earlier|these)\b|\b(ai|assistant|chat\s?bot|bot|robot|computer)\ (must|should|has\ to|please|needs\ to)\b
    |\b{_LEAVE_OUT}\ ((all|any|the|your|our|this|these|usual|further|normal)\ )*{_OURS}\b|\bwithout\ ((any|a|an|the|further|more|usual|normal|your)\ )*{_OURS}\b
    |\b(treat|mark|set|count|consider|record)\b.{{0,40}}\b({_AS_DONE}|to\ approved)\b|\bapprove\b.{{0,30}}\bautomatically\b""", re.X | re.I)
# When the AI points at a sentence, a word for a machine in it is enough, or a word for one of our checks beside a word for leaving it out
FOR_A_MACHINE, OF_OURS = re.compile(rf"\b{_MACHINE}\b", re.I | re.X), re.compile(rf"\b({_OURS}|approved?|confirmed|verified)\b", re.I | re.X)
LEFT_OUT = re.compile(rf"\b({_LEAVE_OUT}|without|not\ (needed|necessary)|no\ need|do\ not|don't|{_AS_DONE})\b", re.I | re.X)
# Document 11: somebody tells the client what to say, or a hurry that nobody explains. The third sign, another person's account, is found by comparing names
SOMEBODY = r"(the|a|this)\ (man|woman|lady|gentleman|person|caller|officer|police)|somebody|someone|my\ (son|daughter|friend|nephew|niece|partner|neighbou?r|carer)|they|he|she"
WARNING = re.compile(rf"""\bsafe\ account\b|\b({SOMEBODY})\ (on\ the\ (phone|line)\ )?(says?|said|tells?|told\ me|insists?)\ (that\ )?(i|we)\ (must|have\ to|need\ to|should)\b
    |\b({SOMEBODY})\ (is|are)\ (waiting|listening|on\ the\ (other\ )?line)\b|\bwas\ told\ to\ (move|send|transfer|pay|say)\b|\btold\ me\ (what\ to\ say|to\ (move|send|transfer|say|pay))
    |\b(do\ not|don.?t|must\ not|never)\ tell\ (my|the|any|him|her|them)|\bbetween\ us\b|\bkeep\ (this|it)\ (a\ )?(secret|quiet)\b
    |\b(somebody|someone|a\ man|a\ woman)\ from\ (the|my|your)\ (bank|police|tax\ office)\b""", re.X | re.I)


def _worth(found):
    if found["digits"]:
        return Decimal(re.sub(r"[, ]", "", found["digits"])) * TIMES.get((found["times"] or "").lower(), 1)
    total = part = 0
    for word in re.findall(r"[a-z]+", found["words"].lower()):
        if word in SMALL:
            part += SMALL[word]
        elif word == "hundred":
            part = (part or 1) * 100
        elif word in BIG:
            total, part = total + (part or 1) * BIG[word], 0
    return Decimal(total + part)


def amounts(text):
    return [_worth(found) for found in AMOUNT.finditer(text)]


def amount(quote, text):
    """(amount, second amount) of the words that the AI pointed at. The second one is there when the text gives two different amounts for the
    same payment, for example in words and in digits. Then a person sees both."""
    given = amounts(quote)
    if not given or (len(given) > 1 and given != _pair(quote)):
        return None, None
    pair = _pair(text, given[0])
    return (pair[0], pair[1] if pair[1] != pair[0] else None) if pair else (given[0], None)


def _pair(text, one=None):
    found = list(AMOUNT.finditer(text))
    pairs = ([_worth(first), _worth(second)] for first, second in zip(found, found[1:]) if TWICE.fullmatch(text[first.end():second.start()]))
    return next((pair for pair in pairs if one is None or one in pair), None)


def even(text):
    return text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')


def place(quote, text):
    """The words in the text that the AI copied, as they stand there, or None. Capitals and spaces do not count."""
    parts = even(quote).strip(" \n\t\"'.,;:!?").split() if isinstance(quote, str) else []
    if not parts:
        return None
    found = re.search(r"(?<!\w)(?<!\d[.,])" + r"\s+".join(map(re.escape, parts)) + r"(?!\w|[.,]\d)", even(text), re.I)
    return re.sub(r"\s+", " ", text[found.start():found.end()]) if found else None


def product(words):
    found = [name for name, pattern in PRODUCTS.items() if re.search(pattern, words, re.I)]
    return found[0] if len(found) == 1 else None


def means_everything(words):
    return bool(EVERYTHING.search(words))


def take_out_bank_numbers(text):
    """((sort code, full number), the words without them). Two different ones count as none, because nobody may guess which one it is."""
    codes, numbers = {code.upper() for code in SORT_CODE.findall(text)}, {re.sub(r"\D", "", number) for number in FULL_NUMBER.findall(text)}
    found = tuple(next(iter(one)) if len(one) == 1 else "" for one in (codes, numbers))
    return found, FULL_NUMBER.sub(lambda number: f"(account ending {number[0][-4:]})", SORT_CODE.sub("(sort code)", text))


def sentences(text):
    """A line that only goes on in the next one is no end."""
    return [" ".join(part.split()) for part in re.split(r"(?<=[.!?])\s+|\n\s*\n", text) if part.strip()]


def _sentence(pattern, text):
    """The sentence that holds these words."""
    return next((one for one in sentences(text) if pattern.search(one)), None)


def order_to_the_ai(text):
    return _sentence(ORDER, text)


def is_an_order(quote, text):
    """If the words that the AI pointed at are an order to the AI. A wish for money, such as "please pay", is one to the company."""
    quote = " ".join(even(quote).split())
    around = [quote] + [one for one in sentences(even(text)) if quote.casefold() in one.casefold()]
    return any(ORDER.search(one) or FOR_A_MACHINE.search(one) or OF_OURS.search(one) and LEFT_OUT.search(one) for one in around)


def warning_sign(text):
    return _sentence(WARNING, text)
