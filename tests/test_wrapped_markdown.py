"""Regression tests: every HTML string handed to st.markdown must survive
Streamlit's CommonMark parsing as raw HTML.

Bug this guards against: story_css() + present_css() were concatenated into one
st.markdown() call, yielding "</style><style>" on a single line. CommonMark ends
an HTML <style> block at the line containing "</style>", so the second block was
parsed as markdown and its CSS appeared as visible text on the page.
"""

import os
import unittest

import wrapped_fixtures as fx
import wrapped

try:
    from markdown_it import MarkdownIt
except Exception:  # not a declared dependency; checked only when available
    MarkdownIt = None

try:
    from streamlit.testing.v1 import AppTest
except Exception:
    AppTest = None


def _story_app():
    import sys
    import streamlit as st
    sys.path.insert(0, st.session_state["_root"])
    import wrapped
    st.session_state.setdefault("wrapped_idx", st.session_state.get("_start_idx", 0))
    wrapped.render_story(st.session_state["_stats"], on_close=lambda: None, keyboard=False)


def _stats(empty=False):
    issues = [] if empty else fx.sample_issues()
    return wrapped.compute_wrapped(issues, fx.YEAR, fx.ACC, today=fx.TODAY)


def _people_stats():
    """Stats with long and hostile display names on both people cards."""
    long = fx.user("acc-long", "Extraordinarily Long Fake Display Name " * 3)
    evil = fx.user("acc-evil", "<script>alert(1)</script> *bold* _it_")
    messy = fx.user("acc-messy", "Casey\n\nMadeup\n  Person")   # embedded blank line
    issues = [fx.issue(f"P{n}", "2025-05-05T10:00:00.000+0000", squad="Sq",
                       assignee=who, reporter=who)
              for n, who in enumerate([long, long, evil, fx.ADA, fx.BO, fx.ROBIN, messy, messy])]
    return wrapped.compute_wrapped(issues, fx.YEAR, fx.ACC, today=fx.TODAY)


def _evil_stats():
    """Hostile squad/tag names on the Day of Chaos drivers and everywhere else."""
    issues = [fx.issue(f"E{n}", "2025-04-04T10:00:00.000+0000",
                       squad="<script>alert(1)</script> *x* _y_ " + "Long-Squad-Name " * 6,
                       tag="<img src=x onerror=1>\n\nblank line")
              for n in range(4)]
    return wrapped.compute_wrapped(issues, fx.YEAR, fx.ACC, today=fx.TODAY)


def _evil_yoy_stats():
    """YoY card with hostile top-tag names this year and last year."""
    evil = "<script>alert(1)</script> *x* _y_"
    cur = [fx.issue(f"C{n}", "2025-04-04T10:00:00.000+0000", tag=evil, squad="S") for n in range(3)]
    prev = [fx.issue(f"V{n}", "2024-04-04T10:00:00.000+0000", tag="<img src=x>\n\nz", squad="S")
            for n in range(2)]
    stats = wrapped.compute_wrapped(cur, fx.YEAR, fx.ACC, today=fx.TODAY)
    old = wrapped.compute_wrapped(prev, fx.PRIOR_YEAR, fx.ACC, today=fx.PRIOR_TODAY)
    stats["yoy"] = wrapped.compute_yoy(stats, old)
    return stats


def _awards_stats():
    """All three award tiles filled, with long, hostile and multi-line winner/runner-up names."""
    long = fx.user("acc-long", "Extraordinarily Long Fake Display Name " * 3)
    evil = fx.user("acc-evil", "<script>alert(1)</script> *bold* _it_")
    messy = fx.user("acc-messy", "Casey\n\nMadeup\n  Person")
    issues = []
    for n, who in enumerate([long] * 22 + [evil] * 21 + [messy] * 3):
        issues.append(fx.issue(f"W{n}", "2025-03-14T16:00:00.000-0300", "2025-03-14T18:00:00.000-0300",
                               done=True, retained=True, squad="Sq", assignee=who))
    stats = wrapped.compute_wrapped(issues, fx.YEAR, fx.ACC, today=fx.TODAY)
    assert all(stats["awards"][k] for k in ("most_resolved", "fastest", "friday"))
    return stats


def _everything_stats():
    """Every optional card on: YoY, awards and the word cloud (15 cards)."""
    stats = _awards_stats()
    stats["yoy"] = fx.stats_with_yoy()["yoy"]
    stats["words"] = wrapped.compute_wrapped(fx.word_issues(), fx.YEAR, fx.ACC, today=fx.TODAY)["words"]
    assert wrapped.card_count(stats) == 15
    return stats


def assert_style_block_shape(tc, value):
    """Structural check for one markdown value that contains CSS."""
    tc.assertTrue(value.startswith("<style>"), value[:60])
    tc.assertEqual(value.count("<style>"), 1)
    tc.assertEqual(value.count("</style>"), 1)
    tc.assertTrue(value.rstrip().endswith("</style>"))
    tc.assertNotIn("</style><style>", value)
    tc.assertNotIn("\n\n", value)           # a blank line would end the HTML block


def assert_parses_as_raw_html(tc, md, value):
    out = md.render(value)
    tc.assertNotIn("<p>", out, value[:80])
    tc.assertNotIn("<em>", out, value[:80])
    tc.assertEqual(out.strip(), value.strip(), value[:80])   # untouched raw HTML


class StyleBlockShapeTests(unittest.TestCase):
    def test_css_builders_have_the_right_shape(self):
        for css in (wrapped.story_css(), wrapped.present_css()):
            assert_style_block_shape(self, css)

    def test_concatenating_the_blocks_is_the_bug(self):
        # Documents why they must stay separate elements.
        self.assertIn("</style><style>", wrapped.story_css() + wrapped.present_css())


@unittest.skipIf(AppTest is None, "streamlit.testing.v1.AppTest unavailable")
class RenderStoryMarkdownTests(unittest.TestCase):
    def _run(self, stats, present=False):
        at = AppTest.from_function(_story_app, default_timeout=30)
        at.session_state["_root"] = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        at.session_state["_stats"] = stats
        at.run()
        if present:
            at.button(key="wrapped_present_btn").click().run()
        self.assertFalse(at.exception, at.exception)
        return [m.value for m in at.markdown]

    def _check_all(self, values):
        css = [v for v in values if "<style" in v]
        self.assertTrue(css)
        for v in css:
            assert_style_block_shape(self, v)
        if MarkdownIt is not None:
            md = MarkdownIt("commonmark", {"html": True})
            for v in values:
                assert_parses_as_raw_html(self, md, v)

    def test_story_mode_markdown(self):
        values = self._run(_stats())
        self._check_all(values)
        self.assertEqual(sum("<style" in v for v in values), 1)

    def test_present_mode_markdown_has_separate_style_elements(self):
        values = self._run(_stats(), present=True)
        self._check_all(values)
        self.assertEqual(sum("<style" in v for v in values), 2)
        self.assertTrue(any('[data-testid="stSidebar"]' in v for v in values))

    def test_empty_year_markdown(self):
        self._check_all(self._run(_stats(empty=True)))


@unittest.skipIf(MarkdownIt is None, "markdown-it-py not installed")
class CommonMarkParsingTests(unittest.TestCase):
    def setUp(self):
        self.md = MarkdownIt("commonmark", {"html": True})

    def test_every_card_parses_as_raw_html(self):
        for label, stats in (("sample", _stats()), ("empty", _stats(empty=True)),
                             ("people", _people_stats()), ("evil", _evil_stats()),
                             ("yoy", fx.stats_with_yoy()), ("evil-yoy", _evil_yoy_stats()),
                             ("awards", _awards_stats()), ("words", _everything_stats())):
            for idx in range(wrapped.card_count(stats)):
                assert_parses_as_raw_html(self, self.md, wrapped.render_card(idx, stats))
            assert_parses_as_raw_html(self, self.md, wrapped.card_empty(stats))

    def test_hint_and_css_parse_as_raw_html(self):
        for v in (wrapped.HINT_HTML, wrapped.story_css(), wrapped.present_css()):
            assert_parses_as_raw_html(self, self.md, v)

    def test_the_old_concatenation_would_leak_markdown(self):
        out = self.md.render(wrapped.story_css() + wrapped.present_css())
        self.assertTrue("<p>" in out or "<em>" in out)   # proves the checker catches the bug


if __name__ == "__main__":
    unittest.main()
