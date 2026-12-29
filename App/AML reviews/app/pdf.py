"""Makes a plain PDF: headings and lines of text on A4 pages, with a line at the foot of each page. It needs no extra tool."""
import unicodedata

WIDTHS = dict(zip(map(chr, range(32, 127)), (  # of Helvetica, a font that every PDF reader has, in thousandths of the letter size
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
    1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
    333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584)))
WIDE, HIGH, EDGE = 595, 842, 50
STYLES = {"title": ("F2", 16, 0, 6), "heading": ("F2", 13, 0, 12), "strong": ("F2", 10, 0, 6), "text": ("F1", 10, 0, 2), "more": ("F1", 9, 14, 1),
          "head": ("F2", 8.5, 0, 4), "row": ("F1", 8.5, 0, 3)}  # font, size, indent, space above. head and row are the rows of a table


def _plain(text):
    """The text in the letters that the font has. Ł becomes L, and anything else that is unknown becomes a question mark."""
    def letter(c):
        if c.encode("cp1252", "ignore"):
            return c
        base = {"Ł": "L", "ł": "l"}.get(c) or unicodedata.normalize("NFD", c)[0]
        return base if base.encode("cp1252", "ignore") else "?"
    return "".join(letter(c) for c in " ".join(str(text).split()))


def _width(text, size, bold):
    return sum(WIDTHS.get(c, 600) for c in text) * size / 1000 * (1.08 if bold else 1)  # bold letters are up to 8% wider


def _wrap(text, size, bold, room):
    lines, line = [], ""
    for word in text.split(" "):
        if line and _width(f"{line} {word}", size, bold) > room:
            lines.append(line)
            line = ""
        while _width(word, size, bold) > room:  # one word that is longer than a line
            cut = next(i for i in range(1, len(word) + 1) if _width(word[:i + 1], size, bold) > room)
            lines.append(word[:cut])
            word = word[cut:]
        line = f"{line} {word}" if line else word
    return lines + [line]


def _show(font, size, x, y, text):
    safe = text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
    return f"BT /{font} {size} Tf {x} {y:.1f} Td ({safe}) Tj ET"


def make(title, lines, foot):
    """The bytes of the PDF. lines is a list of (style, text), with the styles above.

    For the rows of a table, the text is a list of (width, words), one for each cell."""
    pages, y = [[]], HIGH - EDGE
    for style, text in [("title", title), *lines]:
        font, size, indent, above = STYLES[style]
        if style in ("head", "row"):
            cells = [_wrap(_plain(words), size, font == "F2", width - 6) for width, words in text]
            high = max(map(len, cells)) * size * 1.25
            if y - above - high < EDGE + 15 and high < HIGH - 2 * EDGE - 15:  # a row stays on one page
                pages.append([])
                y = HIGH - EDGE
            y -= above
            x = EDGE
            for (width, _), cell in zip(text, cells):
                pages[-1] += [_show(font, size, x, y - size * 1.25 * (i + 1), line) for i, line in enumerate(cell)]
                x += width
            y -= high
            continue
        wrapped = _wrap(_plain(text), size, font == "F2", WIDE - 2 * EDGE - indent)
        y -= above
        if style in ("heading", "strong") and y < EDGE + 60:  # a heading does not stand alone at the foot of a page
            y = 0
        for line in wrapped:
            y -= size * 1.35
            if y < EDGE + 15:
                pages.append([])
                y = HIGH - EDGE - size
            pages[-1].append(_show(font, size, EDGE + indent, y, line))
    parts = [b"<</Type/Catalog/Pages 2 0 R>>", b"", b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>",
             b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica-Bold/Encoding/WinAnsiEncoding>>", b"<</Title(" + _plain(title).translate({40: None, 41: None, 92: None}).encode("cp1252") + b")>>"]
    kids = []
    for number, shown in enumerate(pages, 1):
        shown += [_show("F1", 9, EDGE, 30, _plain(foot)), _show("F1", 9, WIDE - EDGE - 70, 30, f"Page {number} of {len(pages)}")]
        words = "\n".join(shown).encode("cp1252")
        kids.append(f"{len(parts) + 1} 0 R")
        parts += [f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 {WIDE} {HIGH}]/Contents {len(parts) + 2} 0 R/Resources<</Font<</F1 3 0 R/F2 4 0 R>>>>>>".encode(),
                  f"<</Length {len(words)}>>stream\n".encode() + words + b"\nendstream"]
    parts[1] = f"<</Type/Pages/Kids[{' '.join(kids)}]/Count {len(kids)}>>".encode()
    file, places = b"%PDF-1.4\n", []
    for number, part in enumerate(parts, 1):
        places.append(len(file))
        file += f"{number} 0 obj".encode() + part + b"endobj\n"
    table = "".join(f"{place:010} 00000 n \n" for place in places)
    return file + f"xref\n0 {len(parts) + 1}\n0000000000 65535 f \n{table}trailer<</Size {len(parts) + 1}/Root 1 0 R/Info 5 0 R>>\nstartxref\n{len(file)}\n%%EOF".encode()
