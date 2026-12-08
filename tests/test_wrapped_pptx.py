"""Tests for wrapped_pptx: the Year Wrapped story as a PowerPoint deck.

The deck is checked structurally (python-pptx re-opens the bytes): slide count, 16:9,
every shape inside the slide, font sizes, estimated text fit, the facts on the slides, and
a line-by-line comparison with the HTML cards. Nothing here renders a slide, so how the
slides LOOK in PowerPoint or Google Slides is not covered.
"""

import copy
import html
import re
import unittest
from datetime import date
from io import BytesIO

import wrapped_fixtures as fx
import wrapped
import wrapped_pptx

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.util import Emu

MIN_PT, MIN_FOOTNOTE_PT = 14, 11
ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]")


# ── stats builders ───────────────────────────────────────────────────────────
def _words_stats(stats):
    stats["words"] = wrapped.compute_wrapped(fx.word_issues(), fx.YEAR, fx.ACC, today=fx.TODAY)["words"]
    return stats


def full_stats():
    """14 cards: YoY and the word cloud included."""
    return _words_stats(fx.stats_with_yoy())


def no_words_stats():
    return fx.stats_with_yoy()          # 13 cards


def no_yoy_stats():
    return wrapped.compute_wrapped(fx.sample_issues(), fx.YEAR, fx.ACC, today=fx.TODAY)   # 12 cards


def partial_stats():
    """2025 still in progress (today = Aug 15), with the same-dates comparison."""
    today = date(2025, 8, 15)
    cur = wrapped.compute_wrapped(fx.sample_issues(), 2025, fx.ACC, today=today)
    _, _, prev_today = wrapped.prior_year_window(2025, today)
    prev = wrapped.compute_wrapped(fx.prior_issues(), 2024, fx.ACC, today=prev_today,
                                   resolved_until=wrapped.prior_resolution_cutoff(2025, today))
    cur["yoy"] = wrapped.compute_yoy(cur, prev)
    return cur


def scoped_stats():
    stats = fx.stats_with_yoy()
    stats["scope"] = "Salesforce"
    return stats


def empty_stats():
    return wrapped.compute_wrapped([], fx.YEAR, fx.ACC, today=fx.TODAY)


def dispatcher_stats():
    """Tickets from the Salesforce Dispatcher automation: the people cards carry a footnote."""
    dispatcher = fx.user("acc-disp", "Infra SVC Salesforce Dispatcher")
    issues = fx.sample_issues() + [
        fx.issue(f"DISP{n}", f"2025-05-0{n + 1}T10:00:00.000+0000", squad="DOTS-Alpha",
                 reporter=dispatcher, assignee=dispatcher) for n in range(3)]
    return wrapped.compute_wrapped(issues, fx.YEAR, fx.ACC, today=fx.TODAY)


CASES = {
    "full": (full_stats, 14), "no_words": (no_words_stats, 13), "no_yoy": (no_yoy_stats, 12),
    "partial": (partial_stats, 13), "scoped": (scoped_stats, 13), "dispatcher": (dispatcher_stats, 12),
}


def stress_stats():
    """Long names everywhere: 40-character names, 5 people, long tags/squads/words, a long scope."""
    stats = _words_stats(fx.stats_with_yoy())
    names = ["W" * 40, "Alexandria-Maximiliana Quetzalcoatl-Fernandez", "x" * 40,
             "Jean-Baptiste Emmanuel Zorg de la Cruz Jr.", "Mmmm Wwww Mmmm Wwww Mmmm Wwww Mmmm"]
    people = [{"id": f"p{i}", "name": n, "count": 50 - i * 7, "share": 30 - i * 4}
              for i, n in enumerate(names)]
    stats["escalation_targets"].update(people=people, unassigned=12, ignored=3, app_assignees=2,
                                       escalated_total=400)
    stats["top_reporters"].update(people=copy.deepcopy(people), no_reporter=5, app_reporters=4, ignored=9)
    long = "Customer Success Operations Platform EMEA"            # 40 characters
    stats["squads"] = [{"name": long if i else "Q" * 40, "count": 90 - i * 10, "share": 20 - i,
                        "unknown": False} for i in range(5)]
    stats["squads"][4].update(name=wrapped.UNKNOWN, unknown=True)
    stats["tags"] = [{"name": "T" * 40, "count": 90, "share": 33, "unknown": False},
                     {"name": long, "count": 60, "share": 22, "unknown": False},
                     {"name": "y" * 40, "count": 30, "share": 11, "unknown": False}]
    stats["day_of_chaos"].update(top_tag={"name": "T" * 40, "count": 9},
                                 top_squad={"name": long, "count": 7},
                                 label="Wednesday, 30 September")
    stats["yoy"]["top_tag"].update(cur="Z" * 40, new_top_tag=True)
    stats["scope"] = "Salesforce Corporate Resellers Platform Extra"
    stats["resolution"]["median_label"] = "1,234.5d"
    stats["total"] = 123456789
    stats["words"]["top"] = [{"word": ("w%02d" % i) * (2 + i % 8), "count": 200 - i * 3}
                             for i in range(30)]
    return stats


# ── slide inspection ─────────────────────────────────────────────────────────
def open_deck(data):
    return Presentation(BytesIO(data))


def deck_for(stats, palette=None):
    return open_deck(wrapped_pptx.build_wrapped_pptx(stats, palette))


def text_shapes(slide):
    return [s for s in slide.shapes if s.has_text_frame]


def slide_lines(slide):
    return [p.text for s in text_shapes(slide) for p in s.text_frame.paragraphs if p.text.strip()]


def slide_text(slide):
    return "\n".join(slide_lines(slide))


def norm(text):
    return " ".join(str(text).split()).casefold()


def est_lines(text, size, width_in):
    """The task's estimate: every character is 0.55 x the font size wide; words wrap, long words break."""
    per_line = max(1, int(width_in * 72 / (0.55 * size)))
    n = 1
    cur = 0
    for word in text.split(" "):
        w = len(word)
        if cur and cur + 1 + w > per_line:
            n, cur = n + 1, 0
        cur = cur + (1 if cur else 0) + w
        while cur > per_line:
            n, cur = n + 1, cur - per_line
    return n


def layout_problems(prs):
    """Everything that is wrong with the layout of every slide, as readable strings."""
    out = []
    sw, sh = prs.slide_width, prs.slide_height
    for n, slide in enumerate(prs.slides, 1):
        boxes = []
        xml = slide._element.xml
        if "gradFill" in xml:
            out.append(f"slide {n}: gradient fill")
        for s in slide.shapes:
            where = f"slide {n} {s.name!r}"
            if s.left < 0 or s.top < 0 or s.left + s.width > sw or s.top + s.height > sh:
                out.append(f"{where}: outside the slide")
            if s.shape_type in (MSO_SHAPE_TYPE.CHART, MSO_SHAPE_TYPE.EMBEDDED_OLE_OBJECT) or \
                    getattr(s, "has_chart", False):
                out.append(f"{where}: chart or embedded object")
            if not s.has_text_frame:
                continue
            tf = s.text_frame
            text = tf.text
            if s.shape_type == MSO_SHAPE_TYPE.TEXT_BOX and not text.strip():
                out.append(f"{where}: empty text box")
            if not text.strip():
                continue
            if not tf.word_wrap:
                out.append(f"{where}: word wrap is off")
            runs = [r for p in tf.paragraphs for r in p.runs]
            size = min(r.font.size.pt for r in runs)
            limit = MIN_FOOTNOTE_PT if s.name == wrapped_pptx.FOOTNOTE_NAME else MIN_PT
            if size < limit:
                out.append(f"{where}: {size} pt text {text[:30]!r}")
            if any(r.font.name != "Inter" for r in runs):
                out.append(f"{where}: not Inter")
            spacing = tf.paragraphs[0].line_spacing or 1.0
            height_in = Emu(s.height).inches
            need = est_lines(text, size, Emu(s.width).inches) * size * 1.2 * spacing / 72
            if need > height_in + 0.03:
                out.append(f"{where}: text needs {need:.2f} in, box is {height_in:.2f} in: {text[:30]!r}")
            boxes.append((s, text))
        for i, (a, ta) in enumerate(boxes):
            for b, tb in boxes[i + 1:]:
                ox = min(a.left + a.width, b.left + b.width) - max(a.left, b.left)
                oy = min(a.top + a.height, b.top + b.height) - max(a.top, b.top)
                if ox > Emu(18288) and oy > Emu(18288):         # more than 0.02 in each way
                    out.append(f"slide {n}: {ta[:20]!r} overlaps {tb[:20]!r}")
    return out


def html_lines(card_html):
    """The visible text of an HTML card, one line per element (bold parts stay in their line)."""
    text = re.sub(r"</?b>", "", card_html)
    text = re.sub(r"<[^>]*>", "\n", text)
    return [" ".join(html.unescape(x).split()) for x in text.split("\n") if x.strip()]


class DeckShapeTests(unittest.TestCase):
    def test_one_slide_per_card_in_story_order_for_every_case(self):
        for name, (make, expected) in CASES.items():
            with self.subTest(case=name):
                stats = make()
                self.assertEqual(wrapped.card_count(stats), expected)
                prs = deck_for(stats)
                self.assertEqual(len(prs.slides), wrapped.card_count(stats))
                for i, card_id in enumerate(wrapped.card_sequence(stats)):
                    self.assertIn(f"{i + 1} / {expected}", slide_text(prs.slides[i]))
                    self.assertIn(wrapped_pptx._EYEBROWS[card_id].upper(), slide_text(prs.slides[i]))

    def test_empty_year_is_a_single_valid_slide(self):
        prs = deck_for(empty_stats())
        self.assertEqual(len(prs.slides), 1)
        text = slide_text(prs.slides[0])
        self.assertIn("Nothing to wrap for 2025 yet", text)
        self.assertIn("No tickets were created in this year", text)
        self.assertEqual(layout_problems(prs), [])
        self.assertTrue(prs.slides[0].notes_slide.notes_text_frame.text.strip())
        scoped = empty_stats()
        scoped["scope"] = "Salesforce"
        self.assertIn("No Salesforce tickets were created in this year", slide_text(deck_for(scoped).slides[0]))

    def test_bytes_reopen_and_are_16_by_9(self):
        data = wrapped_pptx.build_wrapped_pptx(full_stats())
        self.assertTrue(data.startswith(b"PK"))
        prs = open_deck(data)
        self.assertAlmostEqual(prs.slide_width / prs.slide_height, 16 / 9, places=2)
        again = BytesIO()
        prs.save(again)                                  # and it can be saved again
        self.assertEqual(len(open_deck(again.getvalue()).slides), 14)

    def test_layout_is_clean_for_every_case(self):
        for name, (make, _) in CASES.items():
            with self.subTest(case=name):
                self.assertEqual(layout_problems(deck_for(make())), [])

    def test_stress_data_with_long_names_stays_inside_the_slide(self):
        stats = stress_stats()
        self.assertEqual(len(stats["escalation_targets"]["people"]), 5)
        prs = deck_for(stats)
        self.assertEqual(len(prs.slides), 14)
        self.assertEqual(layout_problems(prs), [])
        # the names are on the slides: whole, or cut with an ellipsis after the first characters
        esc = slide_text(prs.slides[wrapped.card_sequence(stats).index("escalation")])
        for person in stats["escalation_targets"]["people"]:
            self.assertIn(person["name"][:8], esc)

    def test_long_name_shrinks_before_it_is_cut(self):
        text, size, lines = wrapped_pptx._fit("Ada Testperson", 11.7, 60, 32, 2, bold=True)
        self.assertEqual((text, size, lines), ("Ada Testperson", 60, 1))
        text, size, lines = wrapped_pptx._fit("W" * 40, 11.7, 60, 32, 2, bold=True)
        self.assertLess(size, 60)
        self.assertEqual(text, "W" * 40)                  # a smaller size was enough: not cut
        text, size, lines = wrapped_pptx._fit("W" * 400, 5.0, 60, 32, 2, bold=True)
        self.assertEqual(size, 32)
        self.assertTrue(text.endswith("…"))
        self.assertLessEqual(len(wrapped_pptx._wrap(text, 5.0, 32, True)), 2)

    def test_no_charts_gradients_or_fonts_other_than_inter(self):
        prs = deck_for(full_stats())
        for slide in prs.slides:
            xml = slide._element.xml
            self.assertNotIn("gradFill", xml)
            self.assertNotIn("graphicFrame", xml)
            self.assertNotIn("<c:chart", xml)
            for latin in re.findall(r'<a:latin typeface="([^"]+)"', xml):
                self.assertEqual(latin, "Inter")

    def test_footnote_is_the_only_text_below_14_pt(self):
        for make in (dispatcher_stats, stress_stats):
            prs = deck_for(make())
            small = [(s.name, r.font.size.pt) for sl in prs.slides for s in text_shapes(sl)
                     for p in s.text_frame.paragraphs for r in p.runs if r.font.size.pt < MIN_PT]
            for name, pt in small:
                self.assertEqual(name, wrapped_pptx.FOOTNOTE_NAME)
                self.assertGreaterEqual(pt, MIN_FOOTNOTE_PT)

    def test_word_cloud_is_sized_text_boxes_with_the_html_buckets(self):
        stats = full_stats()
        prs = deck_for(stats)
        slide = prs.slides[wrapped.card_sequence(stats).index("words")]
        words = [s for s in slide.shapes if s.name == "Word"]
        top = wrapped._words_to_draw(stats["words"]["top"])
        self.assertEqual(sorted(s.text_frame.text for s in words), sorted(x["word"] for x in top))
        counts = [x["count"] for x in top]
        lo, hi = min(counts), max(counts)
        by_word = {s.text_frame.text: s.text_frame.paragraphs[0].runs[0].font.size.pt for s in words}
        for x in top:                                    # same bucket -> same size, bigger bucket -> bigger
            bucket = wrapped._word_bucket(x["count"], lo, hi, len(x["word"]))
            self.assertEqual(by_word[x["word"]], wrapped_pptx._WORD_PT[bucket])
        self.assertGreater(len(set(by_word.values())), 3)


class DeckContentTests(unittest.TestCase):
    def slides(self, stats, **kw):
        prs = deck_for(stats, **kw)
        return {cid: prs.slides[i] for i, cid in enumerate(wrapped.card_sequence(stats))}

    def test_key_facts_of_the_full_story(self):
        stats = full_stats()
        s = {k: slide_text(v) for k, v in self.slides(stats).items()}
        self.assertIn("Your 2025", s["intro"])
        self.assertIn("N2 Wrapped", s["intro"])
        self.assertIn("CX Tech N2 · Wellhub", s["intro"])
        self.assertIn("5 tickets handled in 2025", s["intro"])
        self.assertIn("5\n", s["total"] + "\n")
        self.assertIn("one ticket every 73 days", s["total"])
        self.assertIn("+25%", s["yoy"])
        self.assertIn("↑", s["yoy"])
        self.assertIn("5 vs 4 tickets (+1)", s["yoy"])
        self.assertIn("The full year 2025, vs the full year 2024", s["yoy"])
        self.assertIn("−15 pp", s["yoy"])
        self.assertIn("50% faster", s["yoy"])
        self.assertIn("NEW #1 ISSUE TAG", s["yoy"])
        self.assertIn("March", s["month"])
        self.assertIn("60%", s["retention"])
        self.assertIn("3 retained · 2 escalated", s["retention"])
        self.assertIn("1.0d", s["resolution"])                # the median label
        self.assertIn("Fastest fix: 2h", s["resolution"])
        self.assertIn("67%", s["sla"])
        self.assertIn("Access Problem", s["tag"])
        self.assertIn("DOTS-Alpha", s["squads"])
        self.assertIn("no squad set on ticket", s["squads"])
        self.assertIn("Robin Fakename", s["escalation"])      # the #1 escalation target
        self.assertIn("Ada Testperson", s["reporter"])        # the #1 reporter
        self.assertIn("Bo Placeholder", s["reporter"])
        self.assertIn("Monday, 3 March", s["chaos"])
        self.assertIn("Mondays are your busiest weekday (3 tickets)", s["chaos"])
        self.assertIn("The word of the year:", s["words"])
        self.assertIn("1.0d", s["recap"])
        self.assertIn("DOTS-Alpha", s["recap"])
        self.assertIn("here's to 2026!", s["recap"])

    def test_scope_label_is_on_the_cover_only_when_scoped(self):
        self.assertIn("CX Tech N2 · Wellhub · Salesforce", slide_text(self.slides(scoped_stats())["intro"]))
        self.assertNotIn("Salesforce", slide_text(self.slides(full_stats())["intro"]))
        prs = deck_for(scoped_stats())
        self.assertEqual(prs.core_properties.title, "N2 Wrapped 2025 - Salesforce")

    def test_partial_year_uses_the_so_far_wording(self):
        stats = partial_stats()
        self.assertTrue(stats["partial"])
        s = {k: slide_text(v) for k, v in self.slides(stats).items()}
        self.assertIn("tickets handled so far in 2025", s["intro"])
        self.assertIn("tickets handled so far in 2025", s["total"])
        self.assertIn("Jan 1 - Aug 15, vs the same days in 2024", s["yoy"])
        self.assertIn("here's to the rest of 2025!", s["recap"])
        done = {k: slide_text(v) for k, v in self.slides(full_stats()).items()}
        self.assertNotIn("so far", done["total"])

    def test_dispatcher_exclusion_footnote_matches_the_html_card(self):
        stats = dispatcher_stats()
        self.assertEqual(stats["escalation_targets"]["ignored"] + stats["top_reporters"]["ignored"], 6)
        s = {k: slide_text(v) for k, v in self.slides(stats).items()}
        self.assertIn("3 automation tickets not ranked", s["escalation"])
        self.assertIn("4 automation tickets not ranked", s["reporter"])   # 3 dispatcher + 1 app account
        self.assertNotIn("Dispatcher", s["escalation"] + s["reporter"])

    def test_people_footnotes_sit_in_a_footnote_shape(self):
        slides = self.slides(dispatcher_stats())
        for cid in ("escalation", "reporter"):
            notes = [s.text_frame.text for s in slides[cid].shapes if s.name == wrapped_pptx.FOOTNOTE_NAME]
            self.assertEqual(len(notes), 1)
            self.assertIn("automation tickets not ranked", notes[0])

    def test_yoy_chip_for_an_unknown_top_tag(self):
        stats = fx.stats_with_yoy()
        stats["yoy"]["top_tag"].update(cur=wrapped.UNKNOWN, cur_unknown=True, new_top_tag=False)
        text = slide_text(self.slides(stats)["yoy"])
        self.assertIn("no tag set", text)

    def test_every_slide_has_speaker_notes(self):
        for name, (make, _) in CASES.items():
            with self.subTest(case=name):
                for i, slide in enumerate(deck_for(make()).slides):
                    self.assertTrue(slide.has_notes_slide, f"slide {i + 1}")
                    self.assertGreater(len(slide.notes_slide.notes_text_frame.text.strip()), 20, f"slide {i + 1}")
        notes = {k: v.notes_slide.notes_text_frame.text for k, v in self.slides(full_stats()).items()}
        self.assertIn("60%", notes["retention"])
        self.assertIn("Robin Fakename", notes["escalation"])
        self.assertIn("Ada Testperson", notes["reporter"])

    def test_core_properties(self):
        cp = deck_for(full_stats()).core_properties
        self.assertEqual(cp.title, "N2 Wrapped 2025")
        self.assertEqual(cp.author, "CX Tech N2 Dashboard")
        self.assertEqual(cp.last_modified_by, "CX Tech N2 Dashboard")
        self.assertNotIn("Canny", cp.last_modified_by + cp.comments)
        self.assertGreater(cp.created.year, 2024)

    def test_palette_override_uses_wrapped_palette_keys_and_ignores_bad_colours(self):
        prs = deck_for(full_stats(), palette={"dark": "#112233", "magenta": "not a colour", "bg": None})
        total_bg = prs.slides[1].background.fill.fore_color.rgb
        self.assertEqual(str(total_bg), "112233")                         # "total" uses the dark purple
        self.assertEqual(str(prs.slides[0].background.fill.fore_color.rgb), "F2496B")   # bad colour ignored

    def test_html_card_text_is_on_the_matching_slide(self):
        """Every line of every HTML card (same stats) is on the slide of that card."""
        exempt = {"month": set("JFMAMJJASOND")}
        for name, (make, _) in CASES.items():
            stats = make()
            prs = deck_for(stats)
            for i, card_id in enumerate(wrapped.card_sequence(stats)):
                text = norm(slide_text(prs.slides[i]))
                for line in html_lines(wrapped.render_card(i, stats)):
                    if line in exempt.get(card_id, ()):
                        continue
                    with self.subTest(case=name, card=card_id, line=line):
                        self.assertIn(norm(line), text)

    def test_html_empty_card_text_is_on_the_empty_slide(self):
        for scope in (None, "Salesforce"):
            stats = empty_stats()
            stats["scope"] = scope
            text = norm(slide_text(deck_for(stats).slides[0]))
            for line in html_lines(wrapped.card_empty(stats)):
                with self.subTest(scope=scope, line=line):
                    self.assertIn(norm(line), text)


class TextSafetyTests(unittest.TestCase):
    NASTY = 'Ada\x00 \x07"Quote" <b>&amp; \U0001F600\nBo\x0b\x1f\ud83d'

    def nasty_stats(self):
        stats = full_stats()
        nasty = self.NASTY
        person = lambda n: [{"id": "n1", "name": n, "count": 4, "share": 40}]    # noqa: E731
        stats["escalation_targets"]["people"] = person(nasty)
        stats["top_reporters"]["people"] = person(nasty) + [
            {"id": "n2", "name": nasty + "2", "count": 2, "share": 20}]
        stats["squads"][0]["name"] = nasty
        stats["tags"][0]["name"] = nasty
        stats["day_of_chaos"]["top_squad"] = {"name": nasty, "count": 2}
        stats["words"]["top"][0]["word"] = "<script>&co"
        stats["scope"] = nasty
        return stats

    def test_control_characters_emoji_and_markup_characters(self):
        data = wrapped_pptx.build_wrapped_pptx(self.nasty_stats())       # must not raise
        prs = open_deck(data)
        blob = "\n".join(slide_text(s) for s in prs.slides)
        notes = "\n".join(s.notes_slide.notes_text_frame.text for s in prs.slides)
        for where, text in (("slides", blob), ("notes", notes)):
            self.assertIsNone(ILLEGAL.search(text), where)
            self.assertNotIn("_x00", text, where)
        self.assertIn('Ada "Quote" <b>&amp; \U0001F600 Bo', blob)       # as typed, one line, no markup handling
        self.assertEqual(layout_problems(prs), [])
        # the raw XML is well formed and holds no control character either
        for slide in prs.slides:
            self.assertIsNone(ILLEGAL.search(slide._element.xml))

    def test_name_made_only_of_control_characters_does_not_leave_an_empty_box(self):
        stats = full_stats()
        stats["top_reporters"]["people"][0]["name"] = "\x00\x01\x02"
        prs = deck_for(stats)
        self.assertEqual(layout_problems(prs), [])
        self.assertIn("—", slide_text(prs.slides[wrapped.card_sequence(stats).index("reporter")]))

    def test_clean_collapses_whitespace_and_drops_illegal_characters(self):
        self.assertEqual(wrapped_pptx._clean("a\n\n b\t\x00c d"), "a b c d")
        self.assertEqual(wrapped_pptx._clean(None), "None")


class FileNameTests(unittest.TestCase):
    def test_pptx_file_name(self):
        self.assertEqual(wrapped.pptx_file_name({"year": 2025, "scope": None}), "N2_Wrapped_2025.pptx")
        self.assertEqual(wrapped.pptx_file_name({"year": 2025, "scope": "Salesforce"}),
                         "N2_Wrapped_2025_salesforce.pptx")
        self.assertEqual(wrapped.pptx_file_name({"year": 2024, "scope": "Sales & Ops / EMEA é!"}),
                         "N2_Wrapped_2024_sales_ops_emea.pptx")


if __name__ == "__main__":
    unittest.main()
