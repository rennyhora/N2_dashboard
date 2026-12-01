"""Smoke tests for wrapped.render_story using streamlit's AppTest (no network).

Skipped when streamlit (or its testing module) is not installed.
"""

import unittest

import wrapped_fixtures as fx
import wrapped

try:
    from streamlit.testing.v1 import AppTest
except Exception:  # streamlit missing or too old
    AppTest = None


def _story_app():
    """Script body run by AppTest. Self-contained: AppTest extracts its source."""
    import sys
    import streamlit as st
    sys.path.insert(0, st.session_state["_root"])
    import wrapped
    st.session_state.setdefault("wrapped_idx", 0)
    st.session_state.setdefault("closed", False)

    def _close():
        st.session_state["closed"] = True

    wrapped.render_story(st.session_state["_stats"], on_close=_close, keyboard=False)


def _button_labels(at):
    return [b.label for b in at.button]


@unittest.skipIf(AppTest is None, "streamlit.testing.v1.AppTest unavailable")
class RenderStorySmokeTests(unittest.TestCase):
    def _app(self, stats, **state):
        import os
        at = AppTest.from_function(_story_app, default_timeout=30)
        at.session_state["_root"] = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        at.session_state["_stats"] = stats
        for k, v in state.items():
            at.session_state[k] = v
        return at.run()

    def test_renders_with_nav_buttons_and_no_exception(self):
        at = self._app(wrapped.compute_wrapped(fx.sample_issues(), fx.YEAR, fx.ACC, today=fx.TODAY))
        self.assertFalse(at.exception, at.exception)
        self.assertEqual(_button_labels(at), ["← Back", "🖥️ Present", "✕ Close", "Next →"])
        self.assertTrue(at.button(key="wrapped_back").disabled)   # first card
        self.assertFalse(at.button(key="wrapped_next").disabled)
        self.assertIn("1 / 12", at.markdown[1].value)

    def _walk(self, stats, n):
        at = self._app(stats)
        for step in range(1, n):
            at.button(key="wrapped_next").click().run()
            self.assertFalse(at.exception, at.exception)
            self.assertEqual(at.session_state["wrapped_idx"], step)
            self.assertIn(f"{step + 1} / {n}", at.markdown[1].value)
        self.assertTrue(at.button(key="wrapped_next").disabled)   # last card, whatever the count
        self.assertIn("here's to 2026", at.markdown[1].value)     # the recap is always last
        at.button(key="wrapped_back").click().run()
        self.assertEqual(at.session_state["wrapped_idx"], n - 2)

    def test_next_back_walk_through_all_cards_without_yoy(self):
        self._walk(wrapped.compute_wrapped(fx.sample_issues(), fx.YEAR, fx.ACC, today=fx.TODAY), 12)

    def test_next_back_walk_through_all_cards_with_yoy(self):
        self._walk(fx.stats_with_yoy(), 13)

    def test_next_back_walk_through_all_fourteen_cards(self):
        stats = fx.stats_with_yoy()
        stats["words"] = wrapped.compute_wrapped(fx.word_issues(), fx.YEAR, fx.ACC, today=fx.TODAY)["words"]
        self._walk(stats, 14)

    def test_stale_index_is_clamped_when_the_story_is_shorter(self):
        at = self._app(wrapped.compute_wrapped(fx.sample_issues(), fx.YEAR, fx.ACC, today=fx.TODAY),
                       wrapped_idx=12)       # an index that only exists in a 13-card story
        self.assertFalse(at.exception, at.exception)
        self.assertEqual(at.session_state["wrapped_idx"], 11)
        self.assertIn("12 / 12", at.markdown[1].value)

    def test_close_invokes_callback(self):
        at = self._app(wrapped.compute_wrapped(fx.sample_issues(), fx.YEAR, fx.ACC, today=fx.TODAY))
        at.button(key="wrapped_close").click().run()
        self.assertTrue(at.session_state["closed"])

    def _css(self, at):
        return "\n".join(m.value for m in at.markdown if m.value.startswith("<style>"))

    def _card(self, at):
        return next(m.value for m in at.markdown if 'class="wr-card"' in m.value)

    def test_present_button_enters_present_mode_and_injects_css(self):
        at = self._app(wrapped.compute_wrapped(fx.sample_issues(), fx.YEAR, fx.ACC, today=fx.TODAY))
        self.assertNotIn('[data-testid="stSidebar"]', self._css(at))   # normal mode
        at.button(key="wrapped_present_btn").click().run()
        self.assertFalse(at.exception, at.exception)
        self.assertTrue(at.session_state["wrapped_present"])
        css = self._css(at)
        for sel in ('[data-testid="stSidebar"]', '[data-testid="stSidebarCollapsedControl"]',
                    '[data-testid="collapsedControl"]', '[data-testid="stToolbar"]'):
            self.assertIn(sel, css)
        self.assertIn("Esc to exit", "".join(m.value for m in at.markdown))             # key hint
        self.assertEqual(_button_labels(at), ["← Back", "Exit present", "✕ Close", "Next →"])

    def test_exit_present_button_resets_mode(self):
        at = self._app(wrapped.compute_wrapped(fx.sample_issues(), fx.YEAR, fx.ACC, today=fx.TODAY))
        at.button(key="wrapped_present_btn").click().run()
        at.button(key="wrapped_exit_present").click().run()
        self.assertFalse(at.session_state["wrapped_present"])
        self.assertNotIn('[data-testid="stSidebar"]', self._css(at))
        self.assertEqual(at.button(key="wrapped_present_btn").label, "🖥️ Present")

    def test_close_resets_present_mode(self):
        at = self._app(wrapped.compute_wrapped(fx.sample_issues(), fx.YEAR, fx.ACC, today=fx.TODAY))
        at.button(key="wrapped_present_btn").click().run()
        at.button(key="wrapped_close").click().run()
        self.assertFalse(at.session_state["wrapped_present"])
        self.assertTrue(at.session_state["closed"])

    def test_all_cards_render_in_present_mode(self):
        at = self._app(fx.stats_with_yoy())
        at.button(key="wrapped_present_btn").click().run()
        for step in range(1, 13):
            at.button(key="wrapped_next").click().run()
            self.assertFalse(at.exception, at.exception)
            self.assertIn(f"{step + 1} / 13", self._card(at))
            self.assertTrue(at.session_state["wrapped_present"])
        self.assertIn("100vh", self._css(at))

    def test_empty_year_ignores_present_mode(self):
        # wrapped_present is already True (e.g. left over from a previous story):
        # an empty year must still render its friendly card, without present CSS.
        at = self._app(wrapped.compute_wrapped([], fx.YEAR, fx.ACC, today=fx.TODAY),
                       wrapped_present=True)
        self.assertFalse(at.exception, at.exception)
        self.assertNotIn("Present mode: hide sidebar", self._css(at))
        self.assertNotIn("wr-hint", "".join(m.value for m in at.markdown))
        self.assertIn("Nothing to wrap for 2025", self._card(at))
        self.assertEqual([b.key for b in at.button], ["wrapped_close"])

    def test_empty_year_shows_friendly_card_and_only_close(self):
        at = self._app(wrapped.compute_wrapped([], fx.YEAR, fx.ACC, today=fx.TODAY))
        self.assertFalse(at.exception, at.exception)
        self.assertEqual(_button_labels(at), ["✕ Close"])
        self.assertIn("Nothing to wrap for 2025", at.markdown[1].value)


if __name__ == "__main__":
    unittest.main()
