"""Nobody may write a suspicion of money laundering into this tool. A box for free text goes through here before anything is saved,
so the words are in no file, and also no line says that somebody tried."""
import re

from app.database import NotPossible
from app.rules import text

# The plainest words only. A word too many costs a new sentence, and one too few could warn a client
PLAIN_WORDS = re.compile(r"""launder|\baml\b|\bmlro\b|reporting\ officer|suspicio|\bsuspect|proceeds\ of\ crime|(dirty|criminal)\ (money|funds|cash)
    |(hid(e|es|ing|den)?|unclear|unknown|not\ say|not\ tell|won.t\ (say|tell))\b.{0,30}\bwhere\ (the|this|that|his|her|their)\ (money|funds|cash)""", re.X | re.I | re.S)


def keep_out(day, *texts):
    """Stops when one of these texts holds such a word."""
    if any(PLAIN_WORDS.search(one or "") for one in texts):
        raise NotPossible(text("suspicion", day))
