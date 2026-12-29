"""Two searches for the tests: rule numbers and fixed texts that were typed into the code, and lines of rules.json that the
company documents do not hold any more. They need no AI model."""
import ast
import re
import zipfile
from xml.etree import ElementTree

import openpyxl
from pypdf import PdfReader

ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "- - twenty thirty forty fifty sixty seventy eighty ninety".split()
ORDINALS = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth"}
PARTS = {25: "quarter", 50: "half", 20: "fifth", 10: "tenth"}
UNITS = {"working days": r"(working[ -]+)?days?", "days": r"(calendar[ -]+)?days?", "pounds": r"pounds?", "percent": r"(%|percent|per cent)", "years": r"years?", "years old": r"(years?|\(document)"}
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def in_letters(number):
    """25 as "twenty-five", 3 as "three", 25,000 as "twenty-five thousand"."""
    if number < 20:
        return ONES[number]
    if number < 100:
        return TENS[number // 10] + (f"-{ONES[number % 10]}" if number % 10 else "")
    if number < 1000:
        return f"{ONES[number // 100]} hundred" + (f" and {in_letters(number % 100)}" if number % 100 else "")
    return f"{in_letters(number // 1000)} thousand" + (f" {in_letters(number % 1000)}" if number % 1000 else "")


def _numbers(value):
    """Each single number inside a value, also inside a table."""
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [number for part in value for number in _numbers(part)]
    return [] if value is None or isinstance(value, bool) else [value]


def _patterns(rule):
    unit = rule["unit"]
    for value in {number for entry in rule["values"] for number in _numbers(entry["value"])}:
        if unit in ("time", "tax code", "extension"):
            yield rf"(?<!\d){re.escape(str(value))}(?!\d)"
        elif unit == "messages":
            yield rf"\bevery ({ORDINALS[value]}|{value}(st|nd|rd|th))\b"
        elif unit in UNITS:
            letters = in_letters(value).replace("-", "[ -]")
            yield rf"(?<![\d.,]|£)({value}|{value:,}|\b{letters})(\.00)?[ -]*{UNITS[unit]}(?!\w)"
            if unit == "pounds":
                yield rf"£ ?({value}|{value:,})(?![\d,]*\d)"
            if unit == "percent" and value in PARTS:
                yield rf"\ba {PARTS[value]} (is|of)\b"
        elif unit == "table of a tax year" and isinstance(value, int):
            yield rf"(?<![\d.,]){value}[ -]*(%|percent|per cent)"
        elif unit in ("table of a tax year", "table of rates") and isinstance(value, str):
            yield rf"(?<![\d.,]){re.escape(value)}(?!\d)"


def _pieces(text):
    """The words between two gaps, when there are enough of them to know the text again."""
    return [piece.strip() for piece in re.split(r"\{\w+\}", text) if len(piece.strip().split()) >= 4]


def typed_in(folder, rules, texts):
    """Each place in the code and the pages with a number of a rule and its unit, or with a fixed text: (file, line, words)."""
    numbers = [re.compile(pattern, re.I) for rule in rules.values() for pattern in _patterns(rule)]
    pieces = [piece for entry in texts.values() for one in entry["words"] for piece in _pieces(one["text"])]
    found = []
    for file in sorted(path for path in folder.rglob("*") if path.suffix in (".py", ".html", ".js", ".txt", ".md")):
        for no, line in enumerate(file.read_text(encoding="utf-8").splitlines(), 1):
            found += [(file.name, no, hit[0]) for hit in (pattern.search(line) for pattern in numbers) if hit]
            found += [(file.name, no, piece) for piece in pieces if piece in line]
    return sorted(set(found))


RULE_WORDS = re.compile(r"\b(only|never|nobody|no money|not count|not part|not in (its|the) value|cannot|can use|can be used|can cancel|wait until|approves|decides|flexible|at today's price|at the price|price of the day|day of asking"
                        r"|stays|checks and approvals|yearly rate|security questions|that we hold|it came from|working day of the month|still open|with the bank first)\b", re.I)


def rules_typed_in(folder):
    """Sentences on the pages that sound like a rule of the company, and do not come from texts.json: (file, line, sentence)."""
    found = []
    for file in sorted(folder.glob("*.py")):
        tree = ast.parse(file.read_text(encoding="utf-8"))
        notes = {id(node.body[0].value) for node in ast.walk(tree) if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)) and node.body and isinstance(node.body[0], ast.Expr)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in notes:
                found += [(file.name, node.lineno, words.strip()) for words in re.split(r"<[^>]*>|\n", node.value) if RULE_WORDS.search(words) and re.search(r"\w.*\s.*\w.*\s.*\w", words)]
    return sorted(set(found))


# The company documents, section by section

def _shown(cell):
    """A cell as the screen shows it."""
    value, look = cell.value, cell.number_format
    if value is None:
        return ""
    if isinstance(value, (int, float)) and look.endswith("%"):
        return f"{value:.{look.count('0', look.find('.')) if '.' in look else 0}%}"
    if isinstance(value, (int, float)) and look.startswith("#,##0"):
        return f"{value:,.{look.count('0', look.find('.')) if '.' in look else 0}f}"
    return str(value)


def _sections(file):
    """Pairs of a section and its words. In a table, the cells of a row are joined with " | "."""
    if file.suffix == ".xlsx":
        for sheet in openpyxl.load_workbook(file):
            yield sheet.title, "\n".join(" | ".join(_shown(cell) for cell in row).rstrip(" |") for row in sheet.iter_rows())
    elif file.suffix == ".docx":
        with zipfile.ZipFile(file) as word:
            body = ElementTree.fromstring(word.read("word/document.xml")).find(WORD + "body")
        read = lambda part: "".join(text.text or "" for text in part.iter(WORD + "t")).strip()
        name, lines = "", []
        for part in body:
            if part.tag == WORD + "tbl":
                lines += [" | ".join(read(cell) for cell in row.iter(WORD + "tc")) for row in part.iter(WORD + "tr")]
            elif (style := part.find(f"{WORD}pPr/{WORD}pStyle")) is not None and "Heading" in style.get(WORD + "val"):
                yield name, "\n".join(lines)
                name, lines = read(part), []
            else:
                lines.append(read(part))
        yield name, "\n".join(lines)
    elif file.suffix == ".pdf":
        parts = [["", ""]]

        def visit(text, _matrix, _text_matrix, font, size):
            if text.strip() and size > 12 and "Bold" in (font or {}).get("/BaseFont", ""):
                parts.append([text.strip(), ""])
            else:
                parts[-1][1] += text
        for page in PdfReader(file).pages:
            page.extract_text(visitor_text=visit)
        yield from parts


def _plain(text):
    return re.sub(r"\s+", " ", text).strip()


def lines_not_found(library, rules):
    """The names of the rules with a line that their document does not hold in the section they name. The program's own rules and public pages are not compared."""
    sections, wrong = {}, []
    for name, rule in rules.items():
        for cite in rule["cites"]:
            number = cite["document"]
            if not re.fullmatch(r"\d\d", number):
                continue
            if number not in sections:
                sections[number] = [(_plain(title), _plain(words)) for title, words in _sections(next(iter(sorted(library.glob(f"{number} *")))))]
            if not any(title == cite["section"] and _plain(cite["line"]) in words for title, words in sections[number]) and name not in wrong:
                wrong.append(name)
    return wrong
