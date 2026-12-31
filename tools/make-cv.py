"""Build the CV PDF from public/cv.html, so the page and the PDF always say the same.

    pip install reportlab==5.2.0
    python tools/make-cv.py             # after editing cv.html: rebuild the PDF
    python tools/make-cv.py --refresh   # first update the live figures in cv.html

Writes public/Ogan_Bayril_CV_EN.pdf and its copy public/cv.pdf. --refresh reads the
Germany real estate figures from that project's /model and puts them in the
data-live="..." spans of cv.html, by the same rules as public/assets/js/live.js
(change both together). .github/workflows/update-cv.yml runs it every Saturday.

It stops without writing anything if a figure is missing or implausible, or if the
text no longer fits on one page: an old CV is better than a broken one. If nothing
visible changed, the PDFs are left alone.

What it understands in cv.html, inside <div class="wrap cv">: h1, h2, h3, p, ul/li,
strong, br and links. class="no-print" is skipped; in an h3, class="cv-tools" or
"cv-plain" is regular weight (the rest is bold).
"""
import argparse
import hashlib
import io
import json
import math
import re
import sys
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "public" / "cv.html"
PDFS = [ROOT / "public" / "Ogan_Bayril_CV_EN.pdf", ROOT / "public" / "cv.pdf"]
SITE = "https://oganbayril.com/"
MODEL_URL = "https://germany-real-estate.oganbayril.com/model"

# Layout, in points from the top left of an A4 page.
WIDTH, HEIGHT = 595.2756, 841.8898
LEFT, RIGHT, INDENT = 40.016, 555.26, 51.016
LAST_BASELINE = 815
LEADING = 11.2245
INK, GREY, BLUE = 0x111111, 0x444444, 0x1A4FA0
SANS, BOLD = "LiberationSans", "LiberationSans-Bold"


# --- live figures -------------------------------------------------------------

def percent(value):
    if not 3 <= value <= 50:
        raise ValueError(f"implausible error figure: {value}")
    return str(math.floor(value + 0.5))  # rounds like Math.round in live.js


def figures(model):
    rows, cities, metrics = model["n_rows_total"], model["cities"], model["metrics"]
    if not rows >= 1000:
        raise ValueError(f"implausible listing count: {rows}")
    if not cities:
        raise ValueError("no cities")
    return {
        "error": percent(metrics["holdout"]["median_ape_pct"]),
        "error-city": percent(metrics["holdout_city_only_no_details"]["median_ape_pct"]),
        "error-mean": percent(metrics["holdout"]["mape_pct"]),
        "listings": f"{rows // 100 * 100:,}+",
        "cities": str(len(cities)),
    }


def fill(html, values):
    for name, text in values.items():
        html, found = re.subn(
            rf'(<span data-live="{name}">)[^<]*(</span>)', rf"\g<1>{text}\g<2>", html
        )
        if not found:
            raise ValueError(f'cv.html has no <span data-live="{name}">')
    return html


# --- reading cv.html ------------------------------------------------------------

class CV(HTMLParser):
    """Collects blocks: (tag, classes, [(text, bold, href), ...]), "\\n" for <br>."""

    BLOCKS = {"h1", "h2", "h3", "p", "li"}
    INLINE = {"strong", "span", "a", "br"}
    WRAPPERS = {"div", "ul"}
    VOID = {"br", "img", "meta", "link", "input", "hr"}

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.blocks, self.stack, self.block = [], [], None
        self.feed(html)
        self.close()
        if not self.blocks:
            raise ValueError('nothing found in <div class="wrap cv">')

    def _inside(self):
        return any("cv" in classes for _, classes, _ in self.stack)

    def _hidden(self):
        return any("no-print" in classes for _, classes, _ in self.stack)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag not in self.VOID:
            self.stack.append((tag, classes, attrs.get("href")))
        if not self._inside() or self._hidden():
            return
        if tag in self.BLOCKS:
            self.block = (tag, classes, [])
            self.blocks.append(self.block)
        elif tag == "br" and self.block:
            self.block[2].append(("\n", False, None))
        elif tag not in self.INLINE | self.WRAPPERS:
            raise ValueError(f"cv.html: <{tag}> is not something make-cv.py can draw")

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if not self.stack or self.stack[-1][0] != tag:
            raise ValueError(f"cv.html: unexpected </{tag}> on line {self.getpos()[0]}")
        self.stack.pop()
        if tag in self.BLOCKS:
            self.block = None

    def handle_data(self, data):
        if not self._inside() or self._hidden():
            return
        if self.block is None:
            if data.strip():
                raise ValueError(f"cv.html: text outside a paragraph: {data.strip()[:60]!r}")
            return
        inline = self.stack[[t for t, _, _ in self.stack].index(self.block[0]):]
        classes = {c for _, cs, _ in inline for c in cs}
        heading = self.block[0] in ("h1", "h2", "h3")
        bold = (heading or any(t == "strong" for t, _, _ in inline)) and not (
            classes & {"cv-tools", "cv-plain"}
        )
        href = next((h for t, _, h in inline if t == "a"), None)
        self.block[2].append((re.sub(r"\s+", " ", data), bold, href))


# --- layout ---------------------------------------------------------------------

def wrap(runs, size, x):
    """Split styled runs into lines of [(text, font, colour, href), ...]."""
    words, glue = [], False      # a word is a list of pieces with no space between them
    for text, *style in runs:
        if text == "\n":
            words.append(None)
            glue = False
            continue
        for part in re.findall(r" |[^ ]+", text):
            if part == " ":
                glue = False
            elif glue:
                words[-1].append((part, *style))
            else:
                words.append([(part, *style)])
                glue = True

    def width(pieces):
        return sum(pdfmetrics.stringWidth(p[0], p[1], size) for p in pieces)

    lines, line = [], []
    for word in words:
        if word is None:
            lines.append(line)
            line = []
            continue
        if line:
            # the space takes the style both sides share, so a link stays in one piece
            last = line[-1]
            space = (" ", *(last[1:] if last[1:] == word[0][1:] else (SANS, last[2], None)))
            if x + width([*line, space, *word]) > RIGHT:
                lines.append(line)
                line = []
            else:
                line.append(space)
        line += word
    lines.append(line)

    merged = []
    for line in lines:
        out = []
        for text, *style in line:
            if out and out[-1][1:] == tuple(style):
                out[-1] = (out[-1][0] + text, *style)
            else:
                out.append((text, *style))
        merged.append(out)
    return merged


def layout(blocks):
    """Drawing operations: ("text", x, baseline, size, font, colour, text, href) and
    ("rule", baseline)."""
    ops, y, previous = [], 0.0, None

    def put(runs, size, x, colour=INK, links=True):
        nonlocal y
        styled = []
        for text, bold, href in runs:
            # mail addresses and headings stay plain text
            link = urljoin(SITE, href) if links and href and not href.startswith("mailto:") else None
            styled.append((text, BOLD if bold else SANS, BLUE if link else colour, link))
        for i, line in enumerate(wrap(styled, size, x)):
            y += LEADING if i else 0
            at = x
            for text, font, col, link in line:
                ops.append(("text", round(at, 2), round(y, 2), size, font, col, text, link))
                at += pdfmetrics.stringWidth(text, font, size)

    for i, (tag, classes, runs) in enumerate(blocks):
        after = previous
        if tag == "h1":
            y = 54.35
            put(runs, 20, LEFT, links=False)
        elif "cv-tagline" in classes:
            y += 13.70
            put([(t, False, h) for t, _, h in runs], 9.7, LEFT, GREY)
        elif tag == "h2":
            y += 20.23
            put(runs, 11.2, LEFT, links=False)
            ops.append(("rule", round(y + 3.5, 2)))
        elif tag == "h3":
            has_details = i + 1 < len(blocks) and blocks[i + 1][0] in ("p", "li")
            y += (17.70 if has_details else 14.70) if after == "h2" else 16.22
            put(runs, 9.2, LEFT, links=False)
        elif tag == "li":
            y += {"h2": 14.70, "meta": 12.72}.get(after, 12.02)
            ops.append(("text", LEFT, round(y, 2), 9.2, SANS, 0, "●", None))
            put(runs, 9.2, INDENT)
        elif after == "h3":
            y += 10.73
            put(runs, 8.7, LEFT)
            tag = "meta"
        else:
            y += {"h2": 14.70, "tagline": 11.72}.get(after, 12.02)
            put(runs, 9.2, LEFT)
        previous = "tagline" if "cv-tagline" in classes else tag

    if y > LAST_BASELINE:
        raise ValueError(f"the CV no longer fits on one page ({y - LAST_BASELINE:.0f} pt too long)")
    return ops


def draw(ops, creator):
    buffer = io.BytesIO()
    c = Canvas(buffer, pagesize=(WIDTH, HEIGHT))
    c.setTitle("Ogan Bayril - CV")
    c.setAuthor("Ogan Bayril")
    c.setSubject("Junior Data Analyst CV")
    c.setCreator(creator)
    for op in ops:
        if op[0] == "rule":
            c.setStrokeColorRGB(0x44 / 255, 0x44 / 255, 0x44 / 255)
            c.setLineWidth(0.5)
            c.line(LEFT, HEIGHT - op[1], RIGHT, HEIGHT - op[1])
            continue
        _, x, y, size, font, colour, text, link = op
        c.setFillColorRGB(*((colour >> s & 255) / 255 for s in (16, 8, 0)))
        c.setFont(font, size)
        c.drawString(x, HEIGHT - y, text)
        if link:
            right = x + pdfmetrics.stringWidth(text, font, size)
            c.linkURL(link, (x, HEIGHT - y - 0.2 * size, right, HEIGHT - y + size))
    c.save()
    return buffer.getvalue()


def up_to_date(creator):
    if not all(p.is_file() for p in PDFS):
        return False
    first, second = (p.read_bytes() for p in PDFS)
    return first == second and f"({creator})".encode() in first


def main():
    parser = argparse.ArgumentParser(description="Build the CV PDF from public/cv.html.")
    parser.add_argument("--refresh", action="store_true", help="update the live figures first")
    parser.add_argument("--url", default=MODEL_URL, help="where --refresh reads the figures")
    args = parser.parse_args()

    for font, file in ((SANS, "LiberationSans-Regular.ttf"), (BOLD, "LiberationSans-Bold.ttf")):
        pdfmetrics.registerFont(TTFont(font, str(ROOT / "tools" / "fonts" / file)))

    # work everything out before the first file is written
    try:
        before = html = PAGE.read_bytes().decode("utf-8")
        if args.refresh:
            with urllib.request.urlopen(args.url, timeout=30) as response:
                html = fill(html, figures(json.load(response)))
        ops = layout(CV(html).blocks)
        # A fingerprint of everything drawn, kept in the PDF's "creator" field: it tells
        # whether a rebuild would change anything (the bytes differ on every build).
        creator = "make-cv.py " + hashlib.sha256(repr(ops).encode()).hexdigest()[:12]
        pdf = None if up_to_date(creator) else draw(ops, creator)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        sys.exit(f"make-cv: nothing written: {type(exc).__name__}: {exc}")

    if html != before:
        PAGE.write_bytes(html.encode("utf-8"))
        print("updated public/cv.html")
    if pdf:
        for path in PDFS:
            path.write_bytes(pdf)
            print(f"wrote {path.relative_to(ROOT).as_posix()}")
    if html == before and not pdf:
        print("nothing changed")


if __name__ == "__main__":
    main()
