"""Opens a letter that came as a scan or photo. The second reading tool reads the words. The AI model gets the picture, and what it says counts
only when these words have it too. The CRM uses the same tool (RapidOCR), with its reading models inside, so nobody installs anything."""
import io
import logging
import re
import threading
from functools import cache
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from app.database import NotPossible
from app.rules import text

PICTURES, PDF = (".jpg", ".jpeg", ".png"), ".pdf"
LARGEST_FILE, MOST_PAGES = 10 * 1024 * 1024, 5
FOR_READING, FOR_THE_MODEL = 2000, 1600  # the longest side, in dots
_one_at_a_time = threading.Lock()


def open_letter(name, data, day):
    """(the words, the pictures for the AI model). A PDF with real text has no pictures."""
    ending = Path(name).suffix.lower()
    if ending not in (*PICTURES, PDF):
        raise NotPossible(text("wrong_kind_of_file", day))
    if len(data) > LARGEST_FILE:
        raise NotPossible(text("file_too_large", day))
    try:
        found = _pages_of_a_pdf(data, day) if ending == PDF else [("", Image.open(io.BytesIO(data)))]
        words, pictures = [], []
        for written, picture in found:
            if picture:
                picture = _large_enough(ImageOps.exif_transpose(picture).convert("RGB"))
                written = second_reading(picture)
                pictures.append(_as_file(picture))
            words.append(written)
    except (UnidentifiedImageError, Image.DecompressionBombError, PyPdfError, OSError, ValueError, KeyError, SyntaxError) as problem:
        raise NotPossible(text("nothing_read", day)) from problem
    words = "\n\n".join(words).strip()
    if not words:
        raise NotPossible(text("nothing_read", day))
    return words, pictures


def _pages_of_a_pdf(data, day):
    """(text, picture) of each page. A scanned page is one large picture."""
    reader = PdfReader(io.BytesIO(data))
    if len(reader.pages) > MOST_PAGES:
        raise NotPossible(text("too_many_pages", day))
    pages = []
    for page in reader.pages:
        written, pictures = page.extract_text() or "", [one.image for one in page.images]
        if len(re.sub(r"\W", "", written)) >= 20 or not pictures:
            pages.append((written, None))
        else:
            pages.append(("", max(pictures, key=lambda one: one.width * one.height)))
    return pages


def _large_enough(picture):
    longest = max(picture.size)
    share = FOR_READING / longest if longest > FOR_READING or longest < FOR_READING / 2 else 1
    return picture.resize((round(picture.width * share), round(picture.height * share)), Image.Resampling.LANCZOS) if share != 1 else picture


def _as_file(picture):
    small, data = picture.copy(), io.BytesIO()
    small.thumbnail((FOR_THE_MODEL, FOR_THE_MODEL), Image.Resampling.LANCZOS)
    small.save(data, "JPEG", quality=90)
    return data.getvalue()


@cache
def _engine():
    from rapidocr import RapidOCR

    logging.getLogger("RapidOCR").setLevel(logging.ERROR)
    return RapidOCR(params={"Global.log_level": "error"})


def get_ready():
    """Loads the reading models of the second reading tool, so that no letter waits for them."""
    _engine()


def second_reading(picture):
    """The words of a picture, in the order of the lines. This tool knows nothing of what the AI model reads."""
    import numpy

    with _one_at_a_time:
        found = _engine()(numpy.array(picture))
    lines = []
    for box, words in sorted(zip(found.boxes if found.txts else (), found.txts or ()), key=lambda one: one[0][:, 1].mean()):
        top, bottom, left = box[:, 1].min(), box[:, 1].max(), box[:, 0].min()
        if lines and (top + bottom) / 2 < lines[-1][0]:  # its middle is above the lower edge of the line before
            lines[-1][1].append((left, words))
        else:
            lines.append((bottom, [(left, words)]))
    return " ".join(words for _, line in lines for _, words in sorted(line))
