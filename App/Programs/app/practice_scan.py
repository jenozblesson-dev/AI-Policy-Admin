"""Makes the scan of a practice letter from its text: a printed page, a little turned and grey, as it comes out of a scanner. Only for the Tests page."""
import io
import random
import textwrap

from PIL import Image, ImageDraw, ImageFont


def scan_of(words):
    page = Image.new("L", (1240, 1754), 250)
    draw, font = ImageDraw.Draw(page), ImageFont.load_default(size=30)
    for no, line in enumerate(textwrap.wrap(words, 62)):
        draw.text((130, 260 + no * 52), line, font=font, fill=45)
    page = page.rotate(0.6, fillcolor=250, resample=Image.Resampling.BICUBIC)
    grain, dots = random.Random(1), page.load()
    for _ in range(12000):
        dots[grain.randrange(page.width), grain.randrange(page.height)] = grain.randrange(170, 235)
    data = io.BytesIO()
    page.save(data, "PNG")
    return data.getvalue()
