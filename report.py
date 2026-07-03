"""
Monthly report generator for the CX Tech N2 dashboard — Wellhub brand edition.

Given pre-computed per-squad (or per-team) data — plain dicts, no Jira/Streamlit
knowledge — builds one branded .pptx deck per entity and returns them zipped.

Charts are drawn as native PowerPoint SHAPES (rectangles + text), not chart
objects. This is deliberate: Google Slides rasterises embedded Office chart
objects on import (making them low-resolution), but it preserves shapes as true
vector elements — so these charts stay crisp AND editable after import, and they
match the Wellhub template's data-slide style. The only dependency is python-pptx.

Design follows the Wellhub guidelines with a 60-30-10 split:
    60%  Off-White  #FBF8EC  — content-slide backgrounds
    30%  Dark Purple #1B1340 — cover background, titles, body text
    10%  accent            — lime-green pill tags + semantic bar colours
Typography is Inter (available natively in Google Slides).

Public API:
    build_decks_zip(decks, palette=None) -> bytes   # ZIP of one .pptx per entity
    build_deck(deck, palette=None) -> Presentation

`decks` is a list of dicts shaped like:
    {
        "squad": "DOTS-Salesforce SMB",   # entity name (squad OR team)
        "scope": "Squad",                  # "Squad" | "Team" (shown on cover)
        "month_label": "Jun 2026",
        "generated": "03 Jul 2026",
        "kpis":  {"total", "retained", "escalated", "retention_rate", "open", "done"},
        "aging": {"avg_res", "med_res", "avg_age", "oldest_age", "oldest_key",
                  "resolved_n", "open_n"},          # durations are pre-formatted strings
        "top_tags": [{"name", "retained", "escalated", "total"}, ...],
        "trend":    [{"month", "retained", "escalated", "open"}, ...],
        "by_team":  [{"name", "retained", "escalated", "total"}, ...],
        "by_squad": [{"name", "retained", "escalated", "total"}, ...],
    }
"""

import math
import os
import re
import zipfile
from io import BytesIO

from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.shapes import MSO_SHAPE

# Full Wellhub palette (from the brand guidelines). Callers may override any key.
DEFAULT_PALETTE = {
    "dark_magenta":  "590931",
    "magenta":       "F2496B",   # Main Magenta
    "pink":          "FF809F",
    "light_magenta": "FFB2C6",
    "lighter_magenta": "FFEBF1",
    "dark_purple":   "1B1340",
    "medium_purple": "5B4191",
    "main_purple":   "A880FF",
    "light_purple":  "DDCCFF",
    "dark_green":    "034036",
    "medium_green":  "0C8046",
    "main_green":    "DCFF79",    # the signature lime accent
    "light_green":   "F2FFCC",
    "black":         "1D1D1F",
    "off_white_s2":  "ECE0CD",
    "off_white_s1":  "F6EDDF",
    "off_white":     "FBF8EC",
    "muted":         "8A7F6B",    # warm grey for captions on off-white
}

FONT = "Inter"

_ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
LOGO_OFFWHITE = os.path.join(_ASSETS, "wellhub_offwhite.png")
LOGO_MAGENTA = os.path.join(_ASSETS, "wellhub_magenta.png")
LOGO_ASPECT = 5.128  # width / height (wordmark + pinwheel lockup)
# Cover assets, derived from the logo SVG (wordmark-only + the pinwheel petals).
COVER_WORDMARK = os.path.join(_ASSETS, "wellhub_wordmark_offwhite.png")
COVER_WORDMARK_ASPECT = 6.097
COVER_PETALS = os.path.join(_ASSETS, "wellhub_petals.png")
COVER_PETALS_ASPECT = 0.999

# 16:9 canvas (inches)
SW, SH = 13.333, 7.5
MARGIN = 0.72


def _rgb(hexstr):
    return RGBColor.from_string(hexstr.lstrip("#").upper())


def _text(slide, left, top, width, height, text, size, color,
          bold=False, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP, line_spacing=None):
    box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    tf = box.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = Pt(0)
    tf.margin_top = tf.margin_bottom = Pt(0)
    p = tf.paragraphs[0]
    p.alignment = align
    if line_spacing:
        p.line_spacing = line_spacing
    run = p.add_run()
    run.text = text
    f = run.font
    f.size = Pt(size)
    f.bold = bold
    f.name = FONT
    f.color.rgb = _rgb(color)
    return box


def _rect(slide, left, top, width, height, fill,
          shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08, line=None):
    sp = slide.shapes.add_shape(shape, Inches(left), Inches(top), Inches(width), Inches(height))
    sp.fill.solid()
    sp.fill.fore_color.rgb = _rgb(fill)
    if line:
        sp.line.color.rgb = _rgb(line)
        sp.line.width = Pt(1)
    else:
        sp.line.fill.background()
    sp.shadow.inherit = False
    if shape == MSO_SHAPE.ROUNDED_RECTANGLE:
        try:
            sp.adjustments[0] = radius
        except (IndexError, KeyError):
            pass
    return sp


def _pill(slide, pal, left, top, text, fill=None, text_color=None):
    """The signature Wellhub eyebrow tag — a fully-rounded lime-green pill."""
    fill = fill or pal["main_green"]
    text_color = text_color or pal["dark_green"]
    w, h = 0.15 + 0.115 * len(text), 0.42
    sp = _rect(slide, left, top, w, h, fill, radius=0.5)
    tf = sp.text_frame
    tf.margin_left = tf.margin_right = Inches(0.12)
    tf.margin_top = tf.margin_bottom = Pt(0)
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    run = p.add_run()
    run.text = text
    run.font.size = Pt(11)
    run.font.bold = True
    run.font.name = FONT
    run.font.color.rgb = _rgb(text_color)
    return sp


def _legend(slide, pal, left, top, items, size=10):
    """items = [(label, color), ...] laid out horizontally."""
    x = left
    for label, color in items:
        _rect(slide, x, top + 0.02, 0.16, 0.16, color, shape=MSO_SHAPE.RECTANGLE)
        _text(slide, x + 0.22, top - 0.03, 0.09 * len(label) + 0.4, 0.28,
              label, size, pal["dark_purple"])
        x += 0.22 + 0.088 * len(label) + 0.45


def _img(slide, path, left, top, width_in, aspect, fallback_color=None, fallback_size=15):
    """Place an image sized by width + aspect. Falls back to the 'wellhub'
    wordmark text if the PNG is missing, so a deck always renders."""
    try:
        slide.shapes.add_picture(
            path, Inches(left), Inches(top),
            width=Inches(width_in), height=Inches(width_in / aspect))
    except (FileNotFoundError, OSError):
        if fallback_color:
            _text(slide, left, top, 4.0, 0.6, "wellhub", fallback_size, fallback_color, bold=True)


def _logo(slide, path, left, top, width_in, fallback_color=None):
    """Place the Wellhub logo lockup (wordmark + pinwheel)."""
    _img(slide, path, left, top, width_in, LOGO_ASPECT, fallback_color=fallback_color)


def _blank(prs):
    return prs.slides.add_slide(prs.slide_layouts[6])


def _bg(slide, pal, color):
    _rect(slide, 0, 0, SW, SH, color, shape=MSO_SHAPE.RECTANGLE)


def _content_header(slide, pal, tag, title, subtitle=""):
    """Off-white content slide header: lime pill + dark-purple title + logo."""
    _pill(slide, pal, MARGIN, 0.6, tag)
    _logo(slide, LOGO_MAGENTA, SW - MARGIN - 1.4, 0.62, 1.4)
    _text(slide, MARGIN, 1.2, 11.9, 0.6, title, 26, pal["dark_purple"], bold=True)
    if subtitle:
        _text(slide, MARGIN, 1.78, 11.9, 0.4, subtitle, 12, pal["muted"])


def _metric_card(slide, pal, left, top, width, height, value, label, value_color):
    _rect(slide, left, top, width, height, pal["off_white_s1"], radius=0.09)
    _text(slide, left + 0.2, top + 0.18, width - 0.4, 0.7, value, 30, value_color, bold=True)
    _text(slide, left + 0.2, top + height - 0.5, width - 0.4, 0.4,
          label.upper(), 9.5, pal["muted"], bold=True)


# ─────────────────────────────────────────────────────────────────────────────
# Shape-based charts (vector — survive Google Slides import crisp & editable)
# ─────────────────────────────────────────────────────────────────────────────
def _hbars(slide, pal, rows, top, height, show_rate=False):
    """Horizontal stacked bars (retained green + escalated magenta) per row,
    scaled to the largest total. Left = name, right = total (and rate)."""
    _legend(slide, pal, MARGIN, top, [("Retained (N2)", pal["medium_green"]),
                                      ("Escalated (L3)", pal["magenta"])])
    top += 0.5
    height -= 0.5
    label_w, value_w = 3.0, 1.6
    track_x = MARGIN + label_w
    track_w = 11.9 - label_w - value_w
    max_total = max((r["total"] for r in rows), default=1) or 1
    tick_h = 0.28
    bars_h = height - tick_h

    # Value-axis gridlines (vertical) + numeric ticks along the bottom.
    steps = 4
    for s in range(steps + 1):
        gx = track_x + s / steps * track_w
        _rect(slide, gx, top, 0.012, bars_h, pal["off_white_s2"], shape=MSO_SHAPE.RECTANGLE)
        _text(slide, gx - 0.4, top + bars_h + 0.04, 0.8, 0.24,
              str(round(s / steps * max_total)), 8, pal["muted"], align=PP_ALIGN.CENTER)

    n = max(len(rows), 1)
    row_h = bars_h / n
    bar_h = min(0.46, row_h * 0.5)
    for i, r in enumerate(rows):
        cy = top + i * row_h
        by = cy + (row_h - bar_h) / 2
        retw = r["retained"] / max_total * track_w
        escw = r["escalated"] / max_total * track_w
        if retw > 0.01:
            _rect(slide, track_x, by, retw, bar_h, pal["medium_green"], shape=MSO_SHAPE.RECTANGLE)
        if escw > 0.01:
            _rect(slide, track_x + retw, by, escw, bar_h, pal["magenta"], shape=MSO_SHAPE.RECTANGLE)
        _text(slide, MARGIN, cy, label_w - 0.1, row_h, r["name"], 11,
              pal["dark_purple"], anchor=MSO_ANCHOR.MIDDLE)
        if show_rate:
            rate = round(r["retained"] * 100 / r["total"]) if r["total"] else 0
            val = f'{r["total"]}  ·  {rate}%'
        else:
            val = str(r["total"])
        _text(slide, track_x + retw + escw + 0.12, cy, value_w, row_h, val, 11,
              pal["dark_purple"], bold=True, anchor=MSO_ANCHOR.MIDDLE)


def _columns(slide, pal, cats, series, top, height):
    """Vertical stacked columns. series = [(label, color, [values...]), ...]."""
    _legend(slide, pal, MARGIN, top, [(s[0], s[1]) for s in series])
    top += 0.5
    height -= 0.5
    plot_h = height - 0.4  # room for month labels
    baseline = top + plot_h
    n = max(len(cats), 1)
    slot = 11.9 / n
    col_w = min(1.8, slot * 0.5)
    max_total = max((sum(s[2][i] for s in series) for i in range(len(cats))), default=1) or 1

    # Value-axis gridlines (horizontal) + numeric ticks down the left margin.
    steps = 4
    for s in range(steps + 1):
        gy = baseline - s / steps * plot_h
        _rect(slide, MARGIN, gy, 11.9, 0.012, pal["off_white_s2"], shape=MSO_SHAPE.RECTANGLE)
        _text(slide, MARGIN - 0.62, gy - 0.12, 0.5, 0.24,
              str(round(s / steps * max_total)), 8, pal["muted"], align=PP_ALIGN.RIGHT)

    for i, cat in enumerate(cats):
        cx = MARGIN + i * slot + (slot - col_w) / 2
        y = baseline
        for _, color, vals in series:
            seg_h = vals[i] / max_total * plot_h
            if seg_h > 0.01:
                _rect(slide, cx, y - seg_h, col_w, seg_h, color, shape=MSO_SHAPE.RECTANGLE)
                y -= seg_h
        total = sum(s[2][i] for s in series)
        if total:
            _text(slide, cx - 0.3, y - 0.32, col_w + 0.6, 0.3, str(total), 11,
                  pal["dark_purple"], bold=True, align=PP_ALIGN.CENTER)
        _text(slide, MARGIN + i * slot, baseline + 0.08, slot, 0.32, cat, 12,
              pal["dark_purple"], bold=True, align=PP_ALIGN.CENTER)


def _fill(shape, color):
    shape.fill.solid()
    shape.fill.fore_color.rgb = _rgb(color)
    shape.line.fill.background()
    shape.shadow.inherit = False


def _pie(slide, pal, cx, cy, diam, segs, hole=0.58):
    """Doughnut built from FREEFORM wedges + a centre circle. Freeform custom
    geometry renders reliably in Google Slides (the native "pie" preset does not
    — Slides drops the wedge angles), so this stays crisp, editable and correctly
    multi-coloured after import. segs=[(label, value, color)]; angles clockwise
    from 3 o'clock (screen y points down)."""
    total = sum(v for _, v, _ in segs) or 1
    ccx, ccy = int(Inches(cx + diam / 2)), int(Inches(cy + diam / 2))
    r = int(Inches(diam / 2))
    a0 = 0.0
    for _, val, color in segs:
        if val <= 0:
            continue
        a1 = a0 + val / total * 360.0
        steps = max(2, int((a1 - a0) / 4) + 1)          # ~4° per segment
        arc = [(int(ccx + r * math.cos(math.radians(a0 + (a1 - a0) * s / steps))),
                int(ccy + r * math.sin(math.radians(a0 + (a1 - a0) * s / steps))))
               for s in range(steps + 1)]
        ff = slide.shapes.build_freeform(ccx, ccy, scale=1.0)  # pen starts at centre
        ff.add_line_segments(arc + [(ccx, ccy)], close=True)   # radius → arc → radius
        _fill(ff.convert_to_shape(), color)
        a0 = a1
    if hole:
        d = diam * hole
        off = (diam - d) / 2
        oc = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(cx + off), Inches(cy + off),
                                    Inches(d), Inches(d))
        _fill(oc, pal["off_white"])


# ─────────────────────────────────────────────────────────────────────────────
# Slides
# ─────────────────────────────────────────────────────────────────────────────
def _title_slide(prs, pal, deck):
    """Official Wellhub cover: Main Magenta ground, wordmark top-left, the petal
    graphic bleeding off the right, and an identity block bottom-left."""
    slide = _blank(prs)
    _bg(slide, pal, pal["magenta"])
    # Dark-magenta petals bleeding off the right & bottom edges (behind text)
    _img(slide, COVER_PETALS, 6.7, 0.2, 8.9, COVER_PETALS_ASPECT)
    # Wordmark top-left
    _img(slide, COVER_WORDMARK, 0.62, 0.55, 4.3, COVER_WORDMARK_ASPECT,
         fallback_color=pal["off_white"], fallback_size=34)
    # Identity block bottom-left (mirrors the template's name / title / email)
    scope = deck.get("scope", "Squad")
    _text(slide, 0.62, 5.8, 7.2, 0.7, deck["squad"], 26, pal["off_white"], bold=True)
    _text(slide, 0.62, 6.52, 7.2, 0.32, "CX Tech N2 — Monthly Report", 13, pal["off_white"])
    _text(slide, 0.62, 6.88, 7.2, 0.32, f"{scope} · {deck['month_label']}", 13,
          pal["light_magenta"])
    return slide


def _overview_slide(prs, pal, deck):
    slide = _blank(prs)
    _bg(slide, pal, pal["off_white"])
    k = deck["kpis"]
    _content_header(slide, pal, "OVERVIEW", "Retention & Volume", deck["month_label"])

    rr = k["retention_rate"]
    rr_color = pal["medium_green"] if rr >= 80 else pal["main_purple"] if rr >= 60 else pal["magenta"]
    cards = [
        (str(k["total"]),      "Total Received",  pal["dark_purple"]),
        (str(k["retained"]),   "Retained (N2)",   pal["medium_green"]),
        (str(k["escalated"]),  "Escalated (L3)",  pal["magenta"]),
        (f"{rr}%",             "Retention Rate",  rr_color),
        (str(k["open"]),       "Open",            pal["medium_purple"]),
    ]
    cw, gap = 2.3, 0.15
    x = MARGIN
    for value, label, color in cards:
        _metric_card(slide, pal, x, 2.4, cw, 1.35, value, label, color)
        x += cw + gap

    # Retention split as a vector doughnut (crisp + editable in Google Slides)
    diam = 2.4
    cx, cy = MARGIN + 0.5, 4.15
    _pie(slide, pal, cx, cy, diam, [
        ("Retained", k["retained"], pal["medium_green"]),
        ("Escalated", k["escalated"], pal["magenta"]),
        ("Open", k["open"], pal["medium_purple"]),
    ])
    _text(slide, cx, cy + diam / 2 - 0.42, diam, 0.5, f"{rr}%", 24,
          rr_color, bold=True, align=PP_ALIGN.CENTER)
    _text(slide, cx, cy + diam / 2 + 0.02, diam, 0.3, "retained", 11,
          pal["muted"], align=PP_ALIGN.CENTER)
    _legend(slide, pal, MARGIN, cy + diam + 0.15,
            [("Retained (N2)", pal["medium_green"]), ("Escalated (L3)", pal["magenta"]),
             ("Open", pal["medium_purple"])])

    _text(slide, 7.0, 4.4, 5.6, 2.6,
          f"Of {k['total']} tickets escalated to N2 this month, the team retained "
          f"{k['retained']} ({rr}%) and passed {k['escalated']} on to L3. "
          f"{k['done']} are resolved and {k['open']} remain open.",
          15, pal["dark_purple"], anchor=MSO_ANCHOR.MIDDLE, line_spacing=1.2)
    return slide


def _aging_slide(prs, pal, deck):
    slide = _blank(prs)
    _bg(slide, pal, pal["off_white"])
    a = deck["aging"]
    _content_header(slide, pal, "RESOLUTION SPEED",
                    "Resolution Speed & Backlog Aging",
                    "full elapsed time since ticket creation (wall-clock, not SLA business hours)")
    cards = [
        (a["avg_res"],    "Avg Resolution",    pal["medium_green"]),
        (a["med_res"],    "Median Resolution", pal["dark_purple"]),
        (a["avg_age"],    "Avg Open Age",      pal["dark_purple"]),
        (a["oldest_age"], "Oldest Open",       pal["magenta"]),
    ]
    cw, gap = 2.85, 0.2
    x = MARGIN
    for value, label, color in cards:
        _metric_card(slide, pal, x, 2.5, cw, 1.6, value, label, color)
        x += cw + gap
    notes = [f"Based on {a['resolved_n']} resolved and {a['open_n']} open tickets this month."]
    if a.get("oldest_key"):
        notes.append(f"Oldest open ticket: {a['oldest_key']} ({a['oldest_age']} and counting).")
    if a["med_res"] != a["avg_res"]:
        notes.append("Median below average means a few slow tickets pull the mean up.")
    _text(slide, MARGIN, 4.6, 11.9, 2.2, "\n".join("•  " + n for n in notes), 15,
          pal["dark_purple"], line_spacing=1.3)
    return slide


def _breakdown_slide(prs, pal, tag, title, subtitle, rows, show_rate=False):
    slide = _blank(prs)
    _bg(slide, pal, pal["off_white"])
    _content_header(slide, pal, tag, title, subtitle)
    if not rows:
        _text(slide, MARGIN, 3, 11, 1, "No data for this month.", 16, pal["muted"])
        return slide
    _hbars(slide, pal, rows, 2.3, 4.6, show_rate=show_rate)
    return slide


def _tags_slide(prs, pal, deck):
    return _breakdown_slide(prs, pal, "TOP CATEGORIES", "Top Issue Categories",
                            deck["month_label"], deck["top_tags"], show_rate=False)


def _trend_slide(prs, pal, deck):
    slide = _blank(prs)
    _bg(slide, pal, pal["off_white"])
    trend = deck["trend"]
    _content_header(slide, pal, "MONTHLY TREND", "Monthly Trend",
                    "ticket volume by outcome — last 3 months")
    if not trend:
        _text(slide, MARGIN, 3, 11, 1, "Not enough history for a trend.", 16, pal["muted"])
        return slide
    cats = [t["month"] for t in trend]
    series = [
        ("Retained (N2)", pal["medium_green"], [t["retained"] for t in trend]),
        ("Escalated (L3)", pal["magenta"], [t["escalated"] for t in trend]),
        ("Open", pal["medium_purple"], [t["open"] for t in trend]),
    ]
    _columns(slide, pal, cats, series, 2.3, 4.6)
    return slide


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────
def build_deck(deck, palette=None):
    pal = dict(DEFAULT_PALETTE)
    if palette:
        pal.update({k: v.lstrip("#") for k, v in palette.items() if v})
    prs = Presentation()
    prs.slide_width = Inches(SW)
    prs.slide_height = Inches(SH)
    _title_slide(prs, pal, deck)
    _overview_slide(prs, pal, deck)
    _breakdown_slide(prs, pal, "BY TEAM", "Retention & Volume by Team",
                     deck["month_label"], deck.get("by_team", []), show_rate=True)
    _breakdown_slide(prs, pal, "BY SQUAD", "Volume — Retained vs Escalated by Squad",
                     deck["month_label"], deck.get("by_squad", []), show_rate=False)
    _tags_slide(prs, pal, deck)
    _aging_slide(prs, pal, deck)
    _trend_slide(prs, pal, deck)
    return prs


def _safe_name(text):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_") or "entity"


def build_decks_zip(decks, palette=None):
    """Build one .pptx per entity and return them as ZIP bytes."""
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for deck in decks:
            prs = build_deck(deck, palette)
            deck_buf = BytesIO()
            prs.save(deck_buf)
            fname = f"{_safe_name(deck['squad'])}_{_safe_name(deck['month_label'])}.pptx"
            zf.writestr(fname, deck_buf.getvalue())
    return buf.getvalue()
