"""
PowerPoint export of the Year Wrapped story — one 16:9 slide per card.

Same split and same rule as report.py: plain stats dict in, .pptx out, no
Streamlit and no Jira knowledge, python-pptx only. Everything is drawn as native
SHAPES (rectangles, ovals and text boxes), never chart objects, SmartArt or
gradients: Google Slides rasterises Office chart objects on import but keeps shapes
as vector, editable elements, and a solid colour reads the same everywhere. Type is
Inter (Google Slides has it) at 14 pt or more, except the small footnotes.

The slides show the SAME facts, with the same wording, as the HTML cards of
wrapped.py: the stats dict is the only input and wrapped's own helpers (_num,
_signed, _plural, _span, _word_bucket, ...) do the formatting. The sentences
themselves are repeated here, so tests/test_wrapped_pptx.py compares every line of
every HTML card with the slide text; keep both in step when a card's wording changes.

Public API:
    build_wrapped_deck(stats, palette=None) -> Presentation
    build_wrapped_pptx(stats, palette=None) -> bytes

`stats` is what wrapped.compute_wrapped() returns (with the optional "yoy" block).
`palette` takes the same keys as wrapped.DEFAULT_PALETTE (dark, medium, main, ...),
so app.py can hand over WRAPPED_PALETTE as it is. A year with no tickets gives a
single "Nothing to wrap" slide, like the app's empty card.

Overflow rules (python-pptx cannot measure text, so every size is estimated with
per-character widths that lean wide, see _width): a single-line or few-line text is
first shrunk in 2 pt steps down to its minimum size, and only then cut with an
ellipsis, so a 40-character name never leaves its box. The word cloud scales all words
down together, then drops the rarest ones, until it fits.
"""

import re
import zlib
from collections import namedtuple
from datetime import datetime, timezone
from io import BytesIO

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE, MSO_SHAPE_TYPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

import report
import wrapped
import wrapped_words
from report import (COVER_PETALS, COVER_PETALS_ASPECT, COVER_WORDMARK, COVER_WORDMARK_ASPECT,
                    FONT, LOGO_MAGENTA, LOGO_OFFWHITE, SH, SW, _blank, _img, _logo, _rect, _rgb)

AUTHOR = "CX Tech N2 Dashboard"
MIN_BODY_PT = 14          # nothing is smaller than this ...
MIN_FOOTNOTE_PT = 12      # ... except footnotes (shapes named FOOTNOTE_NAME), which shrink to this if long
FOOTNOTE_NAME = "Footnote"

L = 0.8                   # left/right margin (in)
CW = SW - 2 * L           # content width
TOP, BOTTOM = 1.05, 6.85  # vertical region the content is centred in

# wrapped.DEFAULT_PALETTE keys -> report.DEFAULT_PALETTE keys (the deck uses report's names)
_PALETTE_KEYS = {
    "dark": "dark_purple", "medium": "medium_purple", "main": "main_purple",
    "light": "light_purple", "magenta": "magenta", "magenta_lt": "lighter_magenta",
    "green": "medium_green", "green_dark": "dark_green", "lime": "main_green",
    "bg": "off_white",
}

# card id -> background, text, accent (+ bar colours), as report-palette keys. Solid colours:
# the HTML cards use gradients, whose first stop is kept unless the text would not read on it.
_THEMES = {
    "intro":      dict(bg="magenta",       fg="off_white",   accent="main_green"),
    "total":      dict(bg="dark_purple",   fg="off_white",   accent="main_green"),
    "yoy":        dict(bg="medium_purple", fg="off_white",   accent="light_purple"),
    "month":      dict(bg="main_green",    fg="dark_purple", accent="magenta",
                       bar="medium_purple", bar_hi="magenta"),
    "retention":  dict(bg="dark_green",    fg="off_white",   accent="main_green"),
    "resolution": dict(bg="dark_purple",   fg="off_white",   accent="main_purple"),
    "sla":        dict(bg="medium_purple", fg="off_white",   accent="main_green"),
    "tag":        dict(bg="main_purple",   fg="dark_purple", accent="dark_magenta"),
    "squads":     dict(bg="dark_purple",   fg="off_white",   accent="main_green",
                       bar="main_purple", bar_hi="main_green"),
    "escalation": dict(bg="dark_green",    fg="off_white",   accent="light_purple",
                       bar="main_purple", bar_hi="main_purple"),
    "reporter":   dict(bg="magenta",       fg="off_white",   accent="main_green",
                       bar="off_white",   bar_hi="off_white"),
    "chaos":      dict(bg="light_purple",  fg="dark_purple", accent="magenta",
                       bar="medium_purple", bar_hi="magenta"),
    "words":      dict(bg="medium_purple", fg="off_white",   accent="main_green"),
    "recap":      dict(bg="dark_purple",   fg="off_white",   accent="main_green"),
    "empty":      dict(bg="dark_purple",   fg="off_white",   accent="main_green"),
}
assert set(wrapped.CARD_ORDER) | {"empty"} == set(_THEMES)

_EYEBROWS = {
    "intro": "Welcome", "total": "Total volume", "yoy": "Compared to last year",
    "month": "Busiest month", "retention": "Retention rate", "resolution": "Resolution speed",
    "sla": "SLA compliance", "tag": "Top issue tag", "squads": "Top squads",
    "escalation": "Who we asked for help the most", "reporter": "Who opens the most Jira",
    "chaos": "Day of Chaos", "words": "Your year in words", "recap": "That's a wrap",
    "empty": "Year Wrapped",
}

# Word cloud: the HTML's six size buckets (15..48 px) scaled up to slide points.
_WORD_PT = (16, 20, 26, 34, 44, 56)
_WORD_COLOR_KEYS = {"lime": "main_green", "light": "light_purple", "bg": "off_white",
                    "main": "main_purple", "magenta_lt": "lighter_magenta"}

R = namedtuple("R", "text color bold")     # one run of a paragraph; None = the box default
R.__new__.__defaults__ = (None, None)


# ─────────────────────────────────────────────────────────────────────────────
# Palette, colours, text safety
# ─────────────────────────────────────────────────────────────────────────────
def _palette(palette):
    pal = dict(report.DEFAULT_PALETTE)
    for key, value in (palette or {}).items():
        key = _PALETTE_KEYS.get(key, key)
        value = str(value or "").lstrip("#").upper()
        if key in pal and re.fullmatch(r"[0-9A-F]{6}", value):   # a bad colour is ignored, not fatal
            pal[key] = value
    return pal


def _mix(a, b, t):
    """Colour `t` of the way from hex a to hex b (stands in for CSS opacity)."""
    ca = [int(a[i:i + 2], 16) for i in (0, 2, 4)]
    cb = [int(b[i:i + 2], 16) for i in (0, 2, 4)]
    return "".join(f"{round(x + (y - x) * t):02X}" for x, y in zip(ca, cb))


def _theme(pal, card_id):
    raw = _THEMES[card_id]
    th = {k: pal[v] for k, v in raw.items()}
    th.setdefault("bar", th["fg"])
    th.setdefault("bar_hi", th["accent"])
    th["dim"] = _mix(th["bg"], th["fg"], 0.72)
    th["track"] = _mix(th["bg"], th["fg"], 0.18)
    th["tile"] = _mix(th["bg"], th["fg"], 0.12)
    th["logo"] = LOGO_MAGENTA if card_id in ("month", "tag", "chaos") else LOGO_OFFWHITE
    return th


# python-pptx raises on (or escapes) control characters, and lone surrogates cannot be encoded
_ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff￾￿]")


def _clean(value):
    """Plain, single-line text: XML-illegal characters dropped, any whitespace run (newlines
    included) collapsed to one space, like wrapped._esc does for the HTML cards."""
    return " ".join(_ILLEGAL.sub("", str(value)).split())


# ─────────────────────────────────────────────────────────────────────────────
# Text measuring (estimates, deliberately on the wide side)
# ─────────────────────────────────────────────────────────────────────────────
_NARROW = set("iljtf.,;:!|'`()[]/\\-’·")


def _char_em(ch, bold):
    """Estimated width of one character in em. Average text comes out near 0.55."""
    o = ord(ch)
    if ch == " ":
        w = 0.28
    elif ch in _NARROW:
        w = 0.30
    elif ch in "MWmw@%":
        w = 0.95
    elif ch in "—–":
        w = 1.0
    elif o >= 0x2E80 or o >= 0x1F000 or 0x2190 <= o <= 0x27BF:   # CJK, emoji, arrows, dingbats
        w = 1.2
    elif ch.isupper():
        w = 0.78          # Q, O, G, D ... are this wide in a bold sans; a name in capitals must not overflow
    elif ch.isdigit():
        w = 0.60
    else:
        w = 0.55
    return w * (1.07 if bold else 1.0)


def _width(text, size, bold=False):
    """Estimated width in points: per-character widths, but never under the 0.55 em average
    that this module promises not to go below (bold: +7%), plus 4% of safety."""
    floor = 0.55 * len(text) * (1.07 if bold else 1.0)
    return max(sum(_char_em(c, bold) for c in text), floor) * size * 1.04


def _wrap(text, width_in, size, bold=False):
    """Greedy word wrap with the estimator above; words wider than a line break by character."""
    limit = width_in * 72
    space = _width(" ", size, bold)
    lines, cur, cur_w = [], "", 0.0
    for word in text.split(" "):
        w = _width(word, size, bold)
        if w > limit:
            if cur:
                lines.append(cur)
                cur, cur_w = "", 0.0
            for ch in word:
                cw = _width(ch, size, bold)
                if cur and cur_w + cw > limit:
                    lines.append(cur)
                    cur, cur_w = "", 0.0
                cur, cur_w = cur + ch, cur_w + cw
        elif cur and cur_w + space + w > limit:
            lines.append(cur)
            cur, cur_w = word, w
        elif cur:
            cur, cur_w = cur + " " + word, cur_w + space + w
        else:
            cur, cur_w = word, w
    lines.append(cur)
    return lines


def _fit(text, width_in, max_size, min_size, max_lines=1, bold=False, max_h=None):
    """(text, size, lines): the biggest size (2 pt steps) at which `text` fits `max_lines` lines
    (and `max_h` inches, at 1.1 line height); at min_size it is cut with an ellipsis instead.
    One line is preferred: it is tried first, down to 70% of max_size, before the text wraps."""
    text = _clean(text) or "\u2014"

    def fits(size, lines):
        return lines <= max_lines and (max_h is None or _h(size, lines, 1.1) <= max_h)

    for floor, allowed in ((max(min_size, int(max_size * 0.7)), 1), (min_size, max_lines)):
        size = max_size
        while size >= floor:
            n = len(_wrap(text, width_in, size, bold))
            if n <= allowed and fits(size, n):
                return text, size, n
            size -= 2
    size = min_size
    limit = max_lines
    if max_h is not None:
        limit = max(1, min(max_lines, int(max_h // _h(size, 1, 1.1))))
    cut = text
    while cut and len(_wrap(cut + "\u2026", width_in, size, bold)) > limit:
        cut = cut[:-1].rstrip()
    cut = (cut + "\u2026") if cut else "\u2026"
    return cut, size, len(_wrap(cut, width_in, size, bold))


def _lines(content, width_in, size, bold=False):
    """Estimated line count of a paragraph given as text or runs."""
    text = content if isinstance(content, str) else "".join(r.text for r in content)
    return len(_wrap(_clean(text) or "—", width_in, size, bold))


def _h(size, lines=1, factor=1.2):
    """Height in inches of `lines` lines at `size` pt."""
    return lines * size * factor / 72


# ─────────────────────────────────────────────────────────────────────────────
# Drawing primitives
# ─────────────────────────────────────────────────────────────────────────────
def _tb(slide, left, top, width, height, content, size, color, bold=False,
        align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP, name=None, spacing=None):
    """One text box, one paragraph. `content` is text or a list of R runs (own colour/bold)."""
    box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    if name:
        box.name = name
    tf = box.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    p = tf.paragraphs[0]
    p.alignment = align
    if spacing:
        p.line_spacing = spacing
    runs = [R(content)] if isinstance(content, str) else list(content)
    # collapse whitespace inside each run but keep the single spaces between runs
    cleaned = [(re.sub(r"\s+", " ", _ILLEGAL.sub("", str(r.text))), r) for r in runs]
    cleaned = [(t, r) for t, r in cleaned if t]
    if cleaned:
        cleaned[0] = (cleaned[0][0].lstrip(), cleaned[0][1])
        cleaned[-1] = (cleaned[-1][0].rstrip(), cleaned[-1][1])
    cleaned = [(t, r) for t, r in cleaned if t.strip()] or [("\u2014", runs[0])]   # never an empty box
    for text, r in cleaned:
        run = p.add_run()
        run.text = text
        f = run.font
        f.name = FONT
        f.size = Pt(size)
        f.bold = bool(bold if r.bold is None else r.bold)
        f.color.rgb = _rgb(r.color or color)
    return box


def _hero(slide, th, text, top, max_size, min_size, max_lines=1, width=CW, left=L,
          color=None, align=PP_ALIGN.LEFT, runs=None):
    """A big number or name, shrunk to fit; returns its bottom edge. `runs` (optional) styles
    parts of `text` when given as the same text split in runs."""
    text, size, n = _fit(text, width, max_size, min_size, max_lines, bold=True)
    content = runs if (runs and text == _clean("".join(r.text for r in runs))) else text
    h = _h(size, n, 1.1)
    _tb(slide, left, top, width, h, content, size, color or th["fg"], bold=True,
        align=align, name="Hero", spacing=0.9)
    return top + h


def _line(slide, th, content, top, size, bold=False, color=None, width=CW, left=L,
          align=PP_ALIGN.LEFT, name=None):
    """A wrapped line/paragraph of fixed size; returns its bottom edge."""
    n = _lines(content, width, size, bold)
    h = _h(size, n)
    _tb(slide, left, top, width, h, content, size, color or th["fg"], bold=bold,
        align=align, name=name)
    return top + h


def _chip(slide, pal, left, top, text="no tag set"):
    """The lime "no tag set" style pill; returns its width."""
    w = _width(text, MIN_BODY_PT, True) / 72 + 0.4
    sp = _rect(slide, left, top, w, 0.36, pal["main_green"], radius=0.5)
    sp.name = "Chip"
    tf = sp.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = Inches(0.08)
    tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    run = p.add_run()
    run.text = text
    run.font.name = FONT
    run.font.size = Pt(MIN_BODY_PT)
    run.font.bold = True
    run.font.color.rgb = _rgb(pal["dark_purple"])
    return w


def _center(slide, start, top=TOP, bottom=BOTTOM):
    """Move the shapes added since index `start` so the group sits in the middle of the region."""
    shapes = list(slide.shapes)[start:]
    if not shapes:
        return
    lo = min(s.top for s in shapes)
    hi = max(s.top + s.height for s in shapes)
    delta = int(Inches((top + bottom) / 2) - (lo + hi) / 2)
    for s in shapes:
        s.top += delta


def _cover_art(slide, th):
    """Magenta cover of report.py: petals bleeding off the right, wordmark top-left. The petals
    picture is cropped to the slide instead of hanging off it, so every shape stays inside."""
    left, top, width = 6.7, 0.2, 8.9
    height = width / COVER_PETALS_ASPECT
    vis_w, vis_h = SW - left, SH - top
    _img(slide, COVER_PETALS, left, top, width, COVER_PETALS_ASPECT)
    for pic in (s for s in slide.shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE):
        pic.crop_right = 1 - vis_w / width
        pic.crop_bottom = 1 - vis_h / height
        pic.width, pic.height = Inches(vis_w), Inches(vis_h)
        pic.name = "Petals"
    _img(slide, COVER_WORDMARK, 0.62, 0.55, 4.3, COVER_WORDMARK_ASPECT,
         fallback_color=th["fg"], fallback_size=34)
    slide.shapes[len(slide.shapes) - 1].name = "Wordmark"


def _new_slide(prs, pal, th, card_id, index, count):
    """Background, eyebrow, "n / N" counter, progress dots and logo (the cover has its own art)."""
    slide = _blank(prs)
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = _rgb(th["bg"])
    if card_id == "intro":
        _cover_art(slide, th)
        _tb(slide, 0.8, 1.55, 5.0, 0.35, _EYEBROWS[card_id].upper(), MIN_BODY_PT, th["accent"],
            bold=True, name="Eyebrow")
    else:
        _tb(slide, L, 0.42, 8.0, 0.35, _EYEBROWS[card_id].upper(), MIN_BODY_PT, th["accent"],
            bold=True, name="Eyebrow")
        _logo(slide, th["logo"], L, 6.95, 1.1)
        slide.shapes[len(slide.shapes) - 1].name = "Logo"
    if count:
        _tb(slide, SW - L - 1.6, 0.42, 1.6, 0.35, f"{index + 1} / {count}", MIN_BODY_PT,
            th["fg"] if card_id == "intro" else th["dim"], bold=True, align=PP_ALIGN.RIGHT,
            name="Counter")
        d, gap = 0.11, 0.12
        x = (SW - (count * d + (count - 1) * gap)) / 2
        for k in range(count):
            dot = _rect(slide, x + k * (d + gap), 7.0, d, d,
                        th["fg"] if k <= index else _mix(th["bg"], th["fg"], 0.3),
                        shape=MSO_SHAPE.OVAL)
            dot.name = "Dot"
    return slide


def _emoji(slide, th, glyph, top, size):
    """A big decorative emoji (as in the HTML cards); returns its bottom edge."""
    _tb(slide, L, top, CW, _h(size), glyph, size, th["fg"], name="Emoji")
    return top + _h(size)


def _notes(slide, text):
    slide.notes_slide.notes_text_frame.text = _clean(text)


def _bars(slide, th, labels, values, hi, left, top, width, bar_h, bar_w):
    """Vertical bars with a count above and a label below each; the `hi` index is highlighted.
    Returns the bottom edge. Block height = value row + bars + label row."""
    peak = max(values) if values else 0
    n = max(len(values), 1)
    slot = width / n
    base_y = top + 0.34 + bar_h
    for i, (lab, v) in enumerate(zip(labels, values)):
        h = max(v * bar_h / peak, 0.06) if peak else 0.06
        cx = left + i * slot + (slot - bar_w) / 2
        bar = _rect(slide, cx, base_y - h, bar_w, h, th["bar_hi"] if i == hi else th["bar"],
                    shape=MSO_SHAPE.RECTANGLE)
        bar.name = "Bar"
        if v:
            _tb(slide, left + i * slot, base_y - h - 0.32, slot, 0.28, wrapped._num(v),
                MIN_BODY_PT, th["fg"], bold=True, align=PP_ALIGN.CENTER, name="Bar value")
        _tb(slide, left + i * slot, base_y + 0.08, slot, 0.28, lab, MIN_BODY_PT, th["fg"],
            bold=i == hi, align=PP_ALIGN.CENTER, name="Bar label")
    rule = _rect(slide, left, base_y, width, 0.014, th["dim"], shape=MSO_SHAPE.RECTANGLE)
    rule.name = "Axis"
    return base_y + 0.08 + 0.28


# ─────────────────────────────────────────────────────────────────────────────
# Ranking rows (squads and the two people cards)
# ─────────────────────────────────────────────────────────────────────────────
def _rank_rows(slide, pal, th, rows, top, row_h, left=L, width=CW, name_pt=22, hi_first=False,
               start_rank=1):
    """rows = [(name, count, share, unknown)], bar widths relative to the first row.
    Returns the bottom edge. Layout per row: rank | name + track | count over share."""
    if not rows:
        return top
    num_w, val_w = 0.7, 1.3
    main_x = left + num_w
    main_w = width - num_w - val_w - 0.2
    peak = max((r[1] for r in rows), default=1) or 1
    for i, (name, count, share, unknown) in enumerate(rows):
        y = top + i * row_h
        rank = start_rank + i
        _tb(slide, left, y, num_w, _h(34), str(rank), 34, th["accent"], bold=True, name="Rank")
        text, size, n = _fit(name, main_w, name_pt, MIN_BODY_PT, 1, bold=True)
        name_w = main_w
        if unknown:        # the chip sits right after the name, so the name box ends where the text does
            name_w = _width(text, size, True) / 72 + 0.1
        _tb(slide, main_x, y + 0.02, name_w, _h(size), text, size, th["fg"], bold=True,
            name="Name")
        if unknown:
            chip_x = main_x + name_w + 0.15
            if chip_x + 2.8 < main_x + main_w:
                _chip(slide, pal, chip_x, y + 0.02 + (_h(size) - 0.36) / 2, "no squad set on ticket")
        ty = y + 0.02 + _h(size) + 0.08
        track = _rect(slide, main_x, ty, main_w, 0.14, th["track"], radius=0.5)
        track.name = "Track"
        fill_w = max(count / peak, 0.04) * main_w
        fill = _rect(slide, main_x, ty, fill_w, 0.14,
                     th["bar_hi"] if (hi_first and i == 0) else th["bar"], radius=0.5)
        fill.name = "Bar"
        _tb(slide, left + width - val_w, y, val_w, _h(26), wrapped._num(count), 26, th["fg"],
            bold=True, align=PP_ALIGN.RIGHT, name="Count")
        _tb(slide, left + width - val_w, y + _h(26), val_w, _h(MIN_BODY_PT), f"{share}%",
            MIN_BODY_PT, th["dim"], bold=True, align=PP_ALIGN.RIGHT, name="Share")
    return top + len(rows) * row_h


def _tile(slide, th, left, top, width, height, value, label, max_pt=28, value_lines=2,
          chip=None, pal=None, label_lines=2):
    """Rounded tile: a value (shrunk to fit) over an optional chip, and an uppercase label at the bottom."""
    tile = _rect(slide, left, top, width, height, th["tile"], radius=0.09)
    tile.name = "Tile"
    inner = width - 0.4
    label = _clean(label).upper()
    ltext, lsize, ln = _fit(label, inner, MIN_BODY_PT, MIN_BODY_PT, label_lines, bold=True)
    label_h = _h(MIN_BODY_PT, ln)
    avail = height - 0.16 - (0.36 + 0.08 if chip else 0) - label_h - 0.16 - 0.08
    text, size, n = _fit(value, inner, max_pt, 20, value_lines, bold=True, max_h=avail)
    vh = _h(size, n, 1.1)
    _tb(slide, left + 0.2, top + 0.16, inner, vh, text, size, th["fg"], bold=True,
        name="Tile value", spacing=0.9)
    if chip:
        _chip(slide, pal, left + 0.2, top + 0.16 + vh + 0.08, chip)
    _tb(slide, left + 0.2, top + height - 0.16 - label_h, inner, label_h, ltext, lsize, th["dim"],
        bold=True, name="Tile label")


# ─────────────────────────────────────────────────────────────────────────────
# Slides (one function per card, same order of facts as the HTML cards)
# ─────────────────────────────────────────────────────────────────────────────
def _intro(prs, pal, th, stats, index, count):
    slide = _new_slide(prs, pal, th, "intro", index, count)
    text_w, start = 5.8, len(slide.shapes)
    year = wrapped._esc(stats["year"])
    y = _emoji(slide, th, "\U0001F381", 2.0, 56) + 0.1
    # the HTML breaks the title after the year, so the slide does too
    y = _hero(slide, th, f"Your {year}", y, 60, 44, width=text_w)
    y = _hero(slide, th, "N2 Wrapped", y, 60, 44, width=text_w) + 0.25
    sub = (f"{wrapped._num(stats['total'])} tickets handled {wrapped._span(stats)} {year}. "
           "Let's look back.") if stats["total"] else f"Let's look back at {year}."
    y = _line(slide, th, sub, y, 22, width=text_w) + 0.15
    audience = "CX Tech N2 \u00b7 Wellhub" + (f" \u00b7 {stats['scope']}" if stats.get("scope") else "")
    atext, asize, _ = _fit(audience, text_w, 18, MIN_BODY_PT, 2)
    _line(slide, th, atext, y, asize, color=pal["light_magenta"], width=text_w, name="Audience")
    _center(slide, start, 2.0, 6.7)
    scope = f" ({stats['scope']})" if stats.get("scope") else ""
    _notes(slide, f"Welcome the room to the N2 Wrapped {year}{scope}. "
                  + (f"The team handled {wrapped._num(stats['total'])} tickets {wrapped._span(stats)} {year}; "
                     "the next slides look back at how that went." if stats["total"]
                     else "There are no tickets to show yet."))
    return slide


def _total(prs, pal, th, stats, index, count):
    slide = _new_slide(prs, pal, th, "total", index, count)
    start, year = len(slide.shapes), wrapped._esc(stats["year"])
    y = _hero(slide, th, wrapped._num(stats["total"]), TOP, 150, 90) + 0.1
    y = _line(slide, th, f"tickets handled {wrapped._span(stats)} {year}", y, 30, bold=True) + 0.15
    label = (stats.get("ticket_interval") or {}).get("label")
    if label:
        _line(slide, th, [R("That's one ticket every "), R(label, th["accent"], True),
                          R(", day and night.")], y, 24)
    _center(slide, start)
    _notes(slide, f"{wrapped._num(stats['total'])} tickets {wrapped._span(stats)} {year}"
                  + (f", which is one ticket every {label}, day and night." if label else "."))
    return slide


def _yoy(prs, pal, th, stats, index, count):
    slide = _new_slide(prs, pal, th, "yoy", index, count)
    start = len(slide.shapes)
    y = stats.get("yoy") or {}
    vol = y.get("volume") or {}
    pct = vol.get("pct") or 0
    arrow = {"up": "↑", "down": "↓"}.get(vol.get("direction"), "→")
    prev_year = y.get("prev_year")
    if y.get("partial"):
        window = f'{y.get("window", "")}, vs the same days in {prev_year}'
    else:
        window = f'The full year {y.get("year")}, vs the full year {prev_year}'
    ret = y.get("retention") or {}
    dpp = ret.get("delta_pp", 0)
    tiles = [("0 pp" if not dpp else f"{wrapped._signed(dpp)} pp",
              f'Retention · {ret.get("prev", 0)}% → {ret.get("cur", 0)}%', False)]
    res = y.get("resolution") or {}
    rp = res.get("pct")
    if rp is None:
        res_txt = "—"
    elif rp == 0:
        res_txt = "about the same"
    else:
        res_txt = f'{abs(rp)}% {"faster" if rp < 0 else "slower"}'
    tiles.append((res_txt, "Median resolution", False))
    tag = y.get("top_tag") or {}
    if tag.get("cur"):
        if tag.get("new_top_tag"):
            label = "New #1 issue tag"
        elif tag.get("cur") == tag.get("prev"):
            label = "Top issue tag, same as last year"
        else:
            label = "Top issue tag"
        tiles.append((tag["cur"], label, bool(tag.get("cur_unknown"))))

    hero_text = f'{arrow} {"0" if not pct else wrapped._signed(pct)}%'
    yy = _hero(slide, th, hero_text, TOP, 96, 60,
               runs=[R(arrow + " ", th["accent"]), R(hero_text[2:])]) + 0.08
    yy = _line(slide, th, "tickets compared to last year", yy, 28, bold=True) + 0.1
    yy = _line(slide, th, [R(wrapped._num(vol.get("cur", 0)), th["accent"], True), R(" vs "),
                           R(wrapped._num(vol.get("prev", 0)), th["accent"], True),
                           R(f" tickets ({wrapped._signed(vol.get('delta', 0))})")], yy, 22) + 0.04
    yy = _line(slide, th, window, yy, MIN_BODY_PT + 2, color=th["dim"], name="Window") + 0.25
    gap = 0.25
    tw = (CW - gap * (len(tiles) - 1)) / len(tiles)
    for k, (value, lab, chip) in enumerate(tiles):
        _tile(slide, th, L + k * (tw + gap), yy, tw, 1.95, value, lab,
              value_lines=1 if chip else 2, chip="no tag set" if chip else None, pal=pal)
    _center(slide, start)
    cur_word = "so far this year" if y.get("partial") else "this year"
    words = {"up": "more", "down": "fewer"}.get(vol.get("direction"), "about the same number of")
    _notes(slide, f"{cur_word.capitalize()} the team handled {words} tickets than the year before "
                  f"({wrapped._num(vol.get('cur', 0))} vs {wrapped._num(vol.get('prev', 0))}, "
                  f"{wrapped._signed(pct) if pct else '0'}%). Window: {window}. "
                  "More tickets is neither good nor bad on its own.")
    return slide


def _month(prs, pal, th, stats, index, count):
    slide = _new_slide(prs, pal, th, "month", index, count)
    start = len(slide.shapes)
    bm = stats.get("busiest_month")
    if bm:
        y = _hero(slide, th, bm["name"], TOP, 100, 54) + 0.1
        y = _line(slide, th, [R(wrapped._num(bm["count"]), th["accent"], True),
                              R(" tickets — your busiest month")], y, 28, bold=True) + 0.25
        _bars(slide, th, wrapped.MONTH_ABBR, list(stats["monthly"]), bm["index"] - 1,
              L, y, CW, 2.1, 0.6)
    else:
        _line(slide, th, "No tickets yet — no busiest month to crown.", TOP, 28, bold=True)
    _center(slide, start)
    _notes(slide, (f"{bm['name']} was the busiest month, with {wrapped._num(bm['count'])} tickets. "
                   "Ask the room what happened that month." if bm
                   else "No tickets yet, so there is no busiest month."))
    return slide


def _retention(prs, pal, th, stats, index, count):
    slide = _new_slide(prs, pal, th, "retention", index, count)
    start = len(slide.shapes)
    r = stats["retention"]
    y = _hero(slide, th, f'{r["rate"]}%', TOP, 150, 90) + 0.1
    y = _line(slide, th, "of tickets were retained by N2", y, 30, bold=True) + 0.15
    y = _line(slide, th, [R(wrapped._num(r["retained"]), th["accent"], True), R(" retained · "),
                          R(wrapped._num(r["escalated"]), th["accent"], True), R(" escalated")],
              y, 24) + 0.3
    total = (r["retained"] + r["escalated"]) or 1
    track = _rect(slide, L, y, CW, 0.3, th["track"], radius=0.5)
    track.name = "Track"
    if r["retained"]:
        fill = _rect(slide, L, y, max(r["retained"] / total * CW, 0.3), 0.3, th["accent"], radius=0.5)
        fill.name = "Bar"
    _center(slide, start)
    _notes(slide, f'N2 retained {r["rate"]}% of the tickets ({wrapped._num(r["retained"])}) and '
                  f'escalated {wrapped._num(r["escalated"])}.')
    return slide


def _resolution(prs, pal, th, stats, index, count):
    slide = _new_slide(prs, pal, th, "resolution", index, count)
    start = len(slide.shapes)
    r = stats["resolution"]
    if r["resolved_n"]:
        y = _hero(slide, th, r["median_label"], TOP, 150, 80) + 0.1
        y = _line(slide, th, "median time to resolve a ticket", y, 30, bold=True) + 0.15
        _line(slide, th, [R("Fastest fix: "), R(r["fastest_label"], th["accent"], True),
                          R(f" · across {wrapped._num(r['resolved_n'])} resolved tickets")], y, 24)
        note = (f'The median ticket took {r["median_label"]} to resolve; the fastest took '
                f'{r["fastest_label"]}, across {wrapped._num(r["resolved_n"])} resolved tickets.')
    else:
        y = _hero(slide, th, "—", TOP, 150, 80) + 0.1
        y = _line(slide, th, "No resolved tickets to time yet.", y, 30, bold=True) + 0.15
        _line(slide, th, "Check back once some tickets are closed.", y, 24)
        note = "No ticket has been resolved yet, so there is no resolution time to show."
    _center(slide, start)
    _notes(slide, note)
    return slide


def _sla(prs, pal, th, stats, index, count):
    slide = _new_slide(prs, pal, th, "sla", index, count)
    start = len(slide.shapes)
    s = stats["sla"]
    if s["compliance"] is not None:
        y = _hero(slide, th, f'{s["compliance"]}%', TOP, 150, 90) + 0.1
        y = _line(slide, th, "of tickets stayed within SLA", y, 30, bold=True) + 0.15
        _line(slide, th, [R(wrapped._num(s["met"]), th["accent"], True), R(" on time · "),
                          R(wrapped._num(s["breached"]), th["accent"], True), R(" breached · "),
                          R(f"{wrapped._num(s['available_n'])} tickets with an SLA")], y, 22)
        note = (f'{s["compliance"]}% of the tickets with an SLA stayed within it '
                f'({wrapped._num(s["met"])} on time, {wrapped._num(s["breached"])} breached).')
    else:
        y = _hero(slide, th, "No SLA data", TOP, 100, 54, max_lines=2) + 0.15
        y = _line(slide, th, f'No SLA was tracked on {wrapped._esc(stats["year"])} tickets.', y, 30,
                  bold=True) + 0.15
        _line(slide, th, "Nothing to measure here — on to the next one.", y, 24)
        note = "No SLA was tracked on these tickets, so there is nothing to measure."
    _center(slide, start)
    _notes(slide, note)
    return slide


def _tag(prs, pal, th, stats, index, count):
    slide = _new_slide(prs, pal, th, "tag", index, count)
    start = len(slide.shapes)
    tags = stats["tags"]
    if tags:
        top = tags[0]
        y = _hero(slide, th, top["name"], TOP, 66, 36, max_lines=2) + 0.1
        if top["unknown"]:
            _chip(slide, pal, L, y, "no tag set")
            y += 0.36 + 0.1
        y = _line(slide, th, [R(wrapped._num(top["count"]), th["accent"], True),
                              R(f' tickets · {top["share"]}% of everything')], y, 28,
                  bold=True) + 0.25
        for i, t in enumerate(tags[1:], start=2):
            rule = _rect(slide, L, y, CW, 0.014, th["dim"], shape=MSO_SHAPE.RECTANGLE)
            rule.name = "Rule"
            text, size, _ = _fit(f'{i}. {t["name"]}', CW - 1.6, 24, MIN_BODY_PT, 1)
            _tb(slide, L, y + 0.14, CW - 1.6, _h(size), text, size, th["fg"], name="Name")
            _tb(slide, L + CW - 1.5, y + 0.14, 1.5, _h(24), wrapped._num(t["count"]), 24,
                th["fg"], bold=True, align=PP_ALIGN.RIGHT, name="Count")
            y += 0.7
        note = (f'The most common issue tag was {top["name"]}, on {wrapped._num(top["count"])} tickets '
                f'({top["share"]}% of everything).'
                + (" Many tickets have no tag set, which is worth fixing." if top["unknown"] else ""))
    else:
        _line(slide, th, "No tags to rank yet.", TOP, 30, bold=True)
        note = "No tags to rank yet."
    _center(slide, start)
    _notes(slide, note)
    return slide


def _squads(prs, pal, th, stats, index, count):
    slide = _new_slide(prs, pal, th, "squads", index, count)
    start = len(slide.shapes)
    squads = stats["squads"]
    if squads:
        y = _line(slide, th, "Squads sending you the most work", TOP, 32, bold=True) + 0.3
        _rank_rows(slide, pal, th, [(s["name"], s["count"], s["share"], s["unknown"]) for s in squads],
                   y, 0.9, hi_first=True)
        top = squads[0]
        note = (f'{top["name"]} sent the most work: {wrapped._num(top["count"])} tickets, '
                f'{top["share"]}% of everything.'
                + (" (That is tickets with no squad set.)" if top["unknown"] else ""))
    else:
        _line(slide, th, "No squads to rank yet.", TOP, 32, bold=True)
        note = "No squads to rank yet."
    _center(slide, start)
    _notes(slide, note)
    return slide


def _people(prs, pal, th, card_id, index, count, people, tagline, unit, share_text, fallback,
            footnote, note):
    """Podium: the #1 person as a hero, then ranks 2-5 as bars."""
    slide = _new_slide(prs, pal, th, card_id, index, count)
    start = len(slide.shapes)
    if not people:
        title, sub = fallback
        y = _emoji(slide, th, "\U0001FAF6", TOP, 60) + 0.1
        y = _line(slide, th, title, y, 32, bold=True) + 0.1
        _line(slide, th, sub, y, 22)
    else:
        top = people[0]
        y = _hero(slide, th, top["name"], TOP, 60, 32, max_lines=2) + 0.1
        y = _line(slide, th, tagline, y, 26, bold=True) + 0.1
        y = _line(slide, th, [R(wrapped._num(top["count"]), th["accent"], True), R(f" {unit} · "),
                              R(f'{top["share"]}%', th["accent"], True), R(f" {share_text}")],
                  y, 22) + 0.25
        rows = [(p["name"], p["count"], p["share"], False) for p in people[1:]]
        y = _rank_rows(slide, pal, th, rows, y, 0.7, name_pt=20, start_rank=2)
        if footnote:
            ft, fs, _ = _fit(footnote, CW, MIN_BODY_PT, MIN_FOOTNOTE_PT, 2)
            _tb(slide, L, y + 0.1, CW, _h(fs, 2), ft, fs, th["dim"], name=FOOTNOTE_NAME)
    _center(slide, start)
    _notes(slide, note)
    return slide


def _escalation(prs, pal, th, stats, index, count):
    et = stats.get("escalation_targets") or {}
    total, unassigned = et.get("escalated_total", 0), et.get("unassigned", 0)
    if not et.get("available"):
        fallback = ("No assignee data", "Assignees weren't loaded for these tickets.")
    elif not total:
        fallback = (f"No escalations {wrapped._span(stats)} {stats['year']}",
                    "Nothing to hand off. The team kept it all in-house. \U0001F389")
    else:
        fallback = ("No named assignee on escalations",
                    f"None of the {wrapped._plural(total, 'escalated ticket', 'escalated tickets')} "
                    "went to a named person.")
    parts = []
    if unassigned:
        parts.append(f"{wrapped._plural(unassigned, 'escalated ticket', 'escalated tickets')} with no "
                     "assignee not ranked")
    automation = (et.get("app_assignees") or 0) + (et.get("ignored") or 0)
    if automation:
        parts.append(f"{wrapped._plural(automation, 'automation ticket', 'automation tickets')} not ranked")
    footnote = ("; ".join(parts) + ".") if parts else ""
    people = et.get("people") or []
    note = (f'{people[0]["name"]} was the person we escalated to most: '
            f'{wrapped._num(people[0]["count"])} tickets, {people[0]["share"]}% of everything we escalated. '
            "Say thanks." if people else fallback[0] + ". " + fallback[1])
    return _people(prs, pal, th, "escalation", index, count, people,
                   "was our most-called escalation partner \U0001F91D", "escalations", "of everything we escalated", fallback, footnote, note)


def _reporter(prs, pal, th, stats, index, count):
    tr = stats.get("top_reporters") or {}
    if not tr.get("available"):
        fallback = ("No reporter data", "Reporters weren't loaded for these tickets.")
    else:
        fallback = ("No named reporters", "None of these tickets has a person as reporter.")
    parts = []
    automation = (tr.get("app_reporters") or 0) + (tr.get("ignored") or 0)
    if automation:
        parts.append(f"{wrapped._plural(automation, 'automation ticket', 'automation tickets')} not ranked")
    if tr.get("no_reporter"):
        parts.append(f"{wrapped._plural(tr['no_reporter'], 'ticket', 'tickets')} with no reporter not ranked")
    footnote = ("; ".join(parts) + ".") if parts else ""
    people = tr.get("people") or []
    note = (f'{people[0]["name"]} opened the most tickets: {wrapped._num(people[0]["count"])}, '
            f'{people[0]["share"]}% of all tickets.' if people else fallback[0] + ". " + fallback[1])
    return _people(prs, pal, th, "reporter", index, count, people,
                   "keeps the queue interesting \U0001F3AB", "tickets opened", "of all tickets", fallback, footnote, note)


def _chaos(prs, pal, th, stats, index, count):
    slide = _new_slide(prs, pal, th, "chaos", index, count)
    c = stats.get("day_of_chaos")
    if not c:
        start = len(slide.shapes)
        _line(slide, th, "No tickets yet — no day of chaos to crown.", TOP, 30, bold=True)
        _center(slide, start)
        _notes(slide, "No tickets yet, so there is no day of chaos.")
        return slide
    ratio = wrapped._ratio_text(c.get("ratio"))
    left_w = 6.0
    # left column: the date, the count, what it means
    start = len(slide.shapes)
    date_text, dsize, dn = _fit(c["label"], left_w, 44, 28, 2, bold=True)
    y = TOP
    _tb(slide, L, y, left_w, _h(dsize, dn, 1.1), date_text, dsize, th["fg"], bold=True,
        name="Date", spacing=0.9)
    y += _h(dsize, dn, 1.1) + 0.1
    y = _hero(slide, th, wrapped._num(c["count"]), y, 130, 80, width=left_w, color=th["accent"]) + 0.1
    runs = [R("tickets in a single day", None, True)] + ([R(f" · {ratio}", None, False)] if ratio else [])
    _line(slide, th, runs, y, 24, width=left_w)
    _center(slide, start)
    # right column: top tag / squad tiles, tickets by weekday, the weekday sentence
    start = len(slide.shapes)
    rx, rw = L + left_w + 0.5, CW - left_w - 0.5
    y = TOP
    for what, key in (("Top tag", "top_tag"), ("Top squad", "top_squad")):
        top = c.get(key)
        if top:
            _tile(slide, th, rx, y, rw, 1.0, top["name"],
                  f'{what} · {wrapped._plural(top["count"], "ticket", "tickets")}',
                  max_pt=24, value_lines=1, label_lines=1)
            y += 1.0 + 0.12
    bw = stats.get("busiest_weekday")
    if bw:
        y += 0.1
        _tb(slide, rx, y, rw, 0.3, "TICKETS BY WEEKDAY", MIN_BODY_PT, th["dim"], bold=True,
            name="Chart title")
        y = _bars(slide, th, wrapped.WEEKDAY_ABBR, list(stats["weekdays"]), bw["index"],
                  rx, y + 0.3, rw, 1.4, 0.5) + 0.12
        _line(slide, th, f'{bw["name"]}s are your busiest weekday '
                         f'({wrapped._plural(bw["count"], "ticket", "tickets")})', y, 16,
              color=th["dim"], width=rw, left=rx)
    _center(slide, start)
    drivers = [f'{what} {top["name"]}' for what, key in (("top tag", "top_tag"), ("top squad", "top_squad"))
               for top in [c.get(key)] if top]
    _notes(slide, f'The busiest single day was {c["label"]}, with {wrapped._num(c["count"])} tickets'
                  + (f", {ratio}" if ratio else "")
                  + (f' ({"; ".join(drivers)})' if drivers else "") + "."
                  + (f' {bw["name"]}s are the busiest weekday overall.' if bw else ""))
    return slide


def _pack_words(words, pal, width, height):
    """Flow layout for the cloud: [(word, size_pt, color, left, top, width, height)], centred row by row.
    All sizes shrink together (never below 14 pt), then the rarest words drop, until it fits."""
    counts = [x["count"] for x in words]
    lo, hi = (min(counts), max(counts)) if counts else (0, 0)
    shuffled = sorted(words, key=lambda x: (zlib.crc32(x["word"].encode("utf-8")), x["word"]))
    gap_x, gap_y = 0.28, 0.08
    keep = list(shuffled)
    scale = 1.0
    while True:
        items = []
        for x in keep:
            word = _clean(x["word"])
            bucket = wrapped._word_bucket(x["count"], lo, hi, len(word))
            size = max(MIN_BODY_PT, int(_WORD_PT[bucket] * scale))
            text, size, _ = _fit(word, width, size, MIN_BODY_PT, 1, bold=True)
            color = pal[_WORD_COLOR_KEYS[wrapped._WORD_COLORS[zlib.crc32(x["word"].encode("utf-8"))
                                                              % len(wrapped._WORD_COLORS)]]]
            items.append((text, size, color, _width(text, size, True) / 72 * 1.08 + 0.14))
        rows, cur, cur_w = [], [], 0.0
        for it in items:
            need = it[3] + (gap_x if cur else 0)
            if cur and cur_w + need > width:
                rows.append(cur)
                cur, cur_w = [], 0.0
                need = it[3]
            cur.append(it)
            cur_w += need
        if cur:
            rows.append(cur)
        heights = [max(_h(it[1], 1, 1.2) for it in row) for row in rows]
        total_h = sum(heights) + gap_y * max(len(rows) - 1, 0)
        if total_h <= height:
            break
        if scale > 0.5 and any(it[1] > MIN_BODY_PT for it in items):
            scale *= 0.92
        elif len(keep) > wrapped_words.MIN_WORDS_TO_SHOW:
            # drop the rarest (least frequent) word still shown
            rare = min(range(len(keep)), key=lambda i: (keep[i]["count"], -i))
            keep.pop(rare)
        else:
            break
    out, y = [], 0.0
    for row, rh in zip(rows, heights):
        row_w = sum(it[3] for it in row) + gap_x * (len(row) - 1)
        x = (width - row_w) / 2
        for text, size, color, w in row:
            out.append((text, size, color, x, y + (rh - _h(size)) / 2, w, _h(size)))
            x += w + gap_x
        y += rh + gap_y
    return out, y - gap_y if rows else 0.0


def _words(prs, pal, th, stats, index, count):
    slide = _new_slide(prs, pal, th, "words", index, count)
    w = stats.get("words") or {}
    top = wrapped._words_to_draw(w.get("top") or [])
    cloud_h = 4.4
    placed, used = _pack_words(top, pal, CW, cloud_h)
    y0 = TOP + (cloud_h - used) / 2
    for text, size, color, x, y, bw, bh in placed:
        _tb(slide, L + x, y0 + y, bw, bh, text, size, color, bold=True, align=PP_ALIGN.CENTER,
            name="Word")
    best = top[0] if top else None
    if best:
        _line(slide, th, [R("The word of the year: "), R(best["word"], th["accent"], True),
                          R(f', in {wrapped._plural(best["count"], "ticket", "tickets")}')],
              TOP + cloud_h + 0.35, 26, bold=True, align=PP_ALIGN.CENTER)
    _notes(slide, (f'The word of the year was "{_clean(best["word"])}", in '
                   f'{wrapped._plural(best["count"], "ticket", "tickets")}. '
                   "The cloud shows the words that most ticket summaries have in common; "
                   "bigger means in more tickets." if best else "No words to show."))
    return slide


def _recap(prs, pal, th, stats, index, count):
    slide = _new_slide(prs, pal, th, "recap", index, count)
    start = len(slide.shapes)
    bm = stats.get("busiest_month")
    comp = stats["sla"]["compliance"]
    top_squad = stats["squads"][0]["name"] if stats["squads"] else "—"
    tiles = [
        (wrapped._num(stats["total"]), "tickets"),
        (f'{stats["retention"]["rate"]}%', "retained"),
        (stats["resolution"]["median_label"], "median resolution"),
        (f"{comp}%" if comp is not None else "—", "within SLA"),
        (bm["name"] if bm else "—", "busiest month"),
        (top_squad, "top squad"),
    ]
    year = stats["year"]
    y = _line(slide, th, f"Your {wrapped._esc(year)} in numbers", TOP, 36, bold=True) + 0.3
    gap, th_ = 0.25, 1.75
    tw = (CW - 2 * gap) / 3
    for k, (value, lab) in enumerate(tiles):
        _tile(slide, th, L + (k % 3) * (tw + gap), y + (k // 3) * (th_ + gap), tw, th_, value, lab,
              max_pt=44)
    y += 2 * th_ + gap + 0.3
    closing = (f"Thank you — here's to the rest of {wrapped._esc(year)}! \U0001F942" if stats["partial"]
               else f"Thank you — here's to {wrapped._esc(year + 1)}! \U0001F942")
    _line(slide, th, closing, y, 26, bold=True, align=PP_ALIGN.CENTER)
    _center(slide, start)
    _notes(slide, f"That is the year in six numbers: {wrapped._num(stats['total'])} tickets, "
                  f"{stats['retention']['rate']}% retained, a median of {stats['resolution']['median_label']} "
                  "to resolve. Thank the team and close.")
    return slide


def _empty(prs, pal, stats):
    """The single slide of a year with no tickets (mirrors wrapped.card_empty)."""
    th = _theme(pal, "empty")
    slide = _new_slide(prs, pal, th, "empty", 0, 0)
    start = len(slide.shapes)
    year = wrapped._esc(stats["year"])
    if stats.get("scope"):
        text = (f'No {wrapped._esc(stats["scope"])} tickets were created in this year. '
                'Check the squad names in Jira, or try another year from the sidebar.')
    else:
        text = 'No tickets were created in this year. Try another year from the sidebar.'
    y = _emoji(slide, th, "\U0001F331", TOP, 64) + 0.1
    y = _hero(slide, th, f"Nothing to wrap for {year} yet", y, 60, 36, max_lines=2) + 0.2
    _line(slide, th, text, y, 22)
    _center(slide, start)
    _notes(slide, f"There are no tickets to wrap for {year}. " + text)
    return slide


_BUILDERS = {
    "intro": _intro, "total": _total, "yoy": _yoy, "month": _month, "retention": _retention,
    "resolution": _resolution, "sla": _sla, "tag": _tag, "squads": _squads,
    "escalation": _escalation, "reporter": _reporter, "chaos": _chaos, "words": _words,
    "recap": _recap,
}
assert set(_BUILDERS) == set(wrapped.CARD_ORDER)


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────
def _core_properties(prs, stats):
    cp = prs.core_properties
    scope = stats.get("scope")
    cp.title = _clean(f"N2 Wrapped {stats['year']}" + (f" - {scope}" if scope else ""))
    cp.subject = "Year Wrapped"
    cp.author = AUTHOR
    cp.last_modified_by = AUTHOR
    cp.comments = ""
    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    cp.created = cp.modified = now


def build_wrapped_deck(stats, palette=None):
    """One slide per card of wrapped.card_sequence(stats), in the same order."""
    pal = _palette(palette)
    prs = Presentation()
    prs.slide_width = Inches(SW)
    prs.slide_height = Inches(SH)
    if not stats.get("total"):
        _empty(prs, pal, stats)
    else:
        seq = wrapped.card_sequence(stats)
        for i, cid in enumerate(seq):
            _BUILDERS[cid](prs, pal, _theme(pal, cid), stats, i, len(seq))
    _core_properties(prs, stats)
    return prs


def build_wrapped_pptx(stats, palette=None):
    """The deck as .pptx bytes."""
    buf = BytesIO()
    build_wrapped_deck(stats, palette).save(buf)
    return buf.getvalue()
