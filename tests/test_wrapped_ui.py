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
    def _app(self, stats):
        import os
        at = AppTest.from_function(_story_app, default_timeout=30)
        at.session_state["_root"] = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        at.session_state["_stats"] = stats
        return at.run()

    def test_renders_with_nav_buttons_and_no_exception(self):
        at = self._app(wrapped.compute_wrapped(fx.sample_issues(), fx.YEAR, fx.ACC, today=fx.TODAY))
        self.assertFalse(at.exception, at.exception)
        self.assertEqual(_button_labels(at), ["← Back", "✕ Close", "Next →"])
        self.assertTrue(at.button(key="wrapped_back").disabled)   # first card
        self.assertFalse(at.button(key="wrapped_next").disabled)
        self.assertIn("1 / 10", at.markdown[1].value)

    def test_next_back_walk_through_all_cards(self):
        at = self._app(wrapped.compute_wrapped(fx.sample_issues(), fx.YEAR, fx.ACC, today=fx.TODAY))
        for step in range(1, wrapped.CARD_COUNT):
            at.button(key="wrapped_next").click().run()
            self.assertFalse(at.exception, at.exception)
            self.assertEqual(at.session_state["wrapped_idx"], step)
            self.assertIn(f"{step + 1} / 10", at.markdown[1].value)
        self.assertTrue(at.button(key="wrapped_next").disabled)   # last card
        at.button(key="wrapped_back").click().run()
        self.assertEqual(at.session_state["wrapped_idx"], wrapped.CARD_COUNT - 2)

    def test_close_invokes_callback(self):
        at = self._app(wrapped.compute_wrapped(fx.sample_issues(), fx.YEAR, fx.ACC, today=fx.TODAY))
        at.button(key="wrapped_close").click().run()
        self.assertTrue(at.session_state["closed"])

    def test_empty_year_shows_friendly_card_and_only_close(self):
        at = self._app(wrapped.compute_wrapped([], fx.YEAR, fx.ACC, today=fx.TODAY))
        self.assertFalse(at.exception, at.exception)
        self.assertEqual(_button_labels(at), ["✕ Close"])
        self.assertIn("Nothing to wrap for 2025", at.markdown[1].value)


if __name__ == "__main__":
    unittest.main()
