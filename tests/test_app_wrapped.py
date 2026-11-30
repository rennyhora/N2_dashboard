"""AppTest of app.py's Year Wrapped wiring with Jira stubbed out (no network).

requests.post is patched, credentials are dummy env vars set inside the test,
and nothing reads a real .env or calls Jira. Skipped when streamlit's AppTest
is unavailable.
"""

import os
import unittest
from datetime import date, datetime
from unittest import mock

import wrapped_fixtures as fx

try:
    import requests
    import streamlit as st
    from streamlit.testing.v1 import AppTest
except Exception:  # streamlit / requests missing or too old
    AppTest = None

APP = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "app.py"))


class _Resp:
    def __init__(self, issues):
        self._issues = issues

    def raise_for_status(self):
        pass

    def json(self):
        return {"issues": self._issues}


@unittest.skipIf(AppTest is None, "streamlit.testing.v1.AppTest unavailable")
class AppWrappedTests(unittest.TestCase):
    def setUp(self):
        st.cache_data.clear()   # fetch_all_issues is cached; keep tests independent
        self.jql = []
        env = mock.patch.dict(os.environ, {"JIRA_EMAIL": "x@example.com", "JIRA_TOKEN": "dummy"})
        env.start()
        self.addCleanup(env.stop)

    def _post(self, issues=None, error=None):
        issues = fx.sample_issues() if issues is None else issues

        def fake_post(url, **kw):
            self.jql.append(kw["json"]["jql"])
            if error:
                raise error
            return _Resp(issues)

        p = mock.patch("requests.post", fake_post)
        p.start()
        self.addCleanup(p.stop)

    def _app(self):
        return AppTest.from_file(APP, default_timeout=60)

    def test_filters_and_date_range_survive_open_close_round_trip(self):
        self._post()
        at = self._app().run()
        self.assertFalse(at.exception, at.exception)
        wanted = (date(2025, 1, 1), date(2025, 6, 30))
        at.date_input(key="date_range").set_value(wanted)
        at.multiselect(key="sq_0").set_value(["DOTS-Alpha"])
        at.run()
        self.assertEqual(tuple(at.date_input(key="date_range").value), wanted)

        at.button(key="wrapped_open_btn").click().run()
        self.assertTrue(at.session_state["wrapped_open"])
        self.assertEqual(len(at.get("date_input")), 0)   # dashboard not drawn in story mode

        at.button(key="wrapped_close").click().run()
        self.assertFalse(at.exception, at.exception)
        self.assertFalse(at.session_state["wrapped_open"])
        self.assertEqual(at.multiselect(key="sq_0").value, ["DOTS-Alpha"])
        self.assertEqual(tuple(at.date_input(key="date_range").value), wanted)

    def test_present_mode_round_trip_keeps_sidebar_state_and_resets_present(self):
        self._post()
        at = self._app().run()
        wanted = (date(2025, 1, 1), date(2025, 6, 30))
        at.date_input(key="date_range").set_value(wanted)
        at.multiselect(key="sq_0").set_value(["DOTS-Alpha"])
        at.run()

        at.button(key="wrapped_open_btn").click().run()
        self.assertFalse(at.session_state["wrapped_present"])   # new story starts non-present
        at.button(key="wrapped_present_btn").click().run()
        self.assertTrue(at.session_state["wrapped_present"])
        self.assertTrue(any("Present mode: hide sidebar" in m.value for m in at.markdown))
        # wrapped_* keys must not be touched by the dashboard keep-alive
        at.button(key="wrapped_next").click().run()
        self.assertTrue(at.session_state["wrapped_present"])
        self.assertEqual(at.session_state["wrapped_idx"], 1)

        at.button(key="wrapped_close").click().run()
        self.assertFalse(at.exception, at.exception)
        self.assertFalse(at.session_state["wrapped_open"])
        self.assertFalse(at.session_state["wrapped_present"])
        self.assertEqual(at.multiselect(key="sq_0").value, ["DOTS-Alpha"])
        self.assertEqual(tuple(at.date_input(key="date_range").value), wanted)
        self.assertEqual(len(at.sidebar.get("date_input")), 1)   # sidebar is back

        at.button(key="wrapped_open_btn").click().run()          # reopen: non-present again
        self.assertFalse(at.session_state["wrapped_present"])

    def test_requests_include_reporter_and_story_walks_all_cards(self):
        import wrapped
        bodies = []

        def fake_post(url, **kw):
            bodies.append(kw["json"])
            return _Resp(fx.sample_issues())

        patcher = mock.patch("requests.post", fake_post)
        patcher.start()
        self.addCleanup(patcher.stop)
        at = self._app().run()
        self.assertTrue(bodies)
        self.assertIn("reporter", bodies[-1]["fields"])           # dashboard fetch
        at.button(key="wrapped_open_btn").click().run()
        self.assertIn("reporter", bodies[-1]["fields"])           # story fetch
        self.assertIn("assignee", bodies[-1]["fields"])
        for step in range(1, wrapped.CARD_COUNT):
            at.button(key="wrapped_next").click().run()
            self.assertFalse(at.exception, at.exception)
            self.assertEqual(at.session_state["wrapped_idx"], step)
        self.assertTrue(at.button(key="wrapped_next").disabled)
        self.assertEqual(wrapped.CARD_COUNT, 12)

    def test_default_date_range_is_last_90_days_on_first_load(self):
        self._post()
        at = self._app().run()
        start, end = at.date_input(key="date_range").value
        self.assertEqual(end, datetime.today().date())
        self.assertEqual((end - start).days, 90)

    def test_year_change_applies_on_next_open(self):
        self._post()
        at = self._app().run()
        this_year = datetime.today().year
        at.button(key="wrapped_open_btn").click().run()
        self.assertEqual(at.session_state["wrapped_year"], this_year)
        self.assertIn(f'created >= "{this_year}-01-01"', self.jql[-1])
        at.button(key="wrapped_close").click().run()

        at.selectbox(key="wrapped_year_sel").set_value(this_year - 1)
        at.button(key="wrapped_open_btn").click().run()
        self.assertFalse(at.exception, at.exception)
        self.assertEqual(at.session_state["wrapped_year"], this_year - 1)
        self.assertEqual(at.session_state["wrapped_idx"], 0)
        self.assertIn(f'created >= "{this_year - 1}-01-01"', self.jql[-1])
        self.assertIn(f'created <= "{this_year - 1}-12-31 23:59"', self.jql[-1])

    def test_fetch_error_shows_error_and_close_button(self):
        self._post(error=requests.HTTPError("boom"))
        at = self._app()
        at.session_state["wrapped_open"] = True
        at.session_state["wrapped_year_sel"] = datetime.today().year
        at.run()
        self.assertFalse(at.exception, at.exception)
        self.assertTrue(any("Jira API error" in e.value for e in at.error))
        self.assertEqual([b.key for b in at.button if b.key and b.key.startswith("wrapped_")
                          and b.key != "wrapped_open_btn"], ["wrapped_err_close"])
        at.button(key="wrapped_err_close").click().run()
        self.assertFalse(at.session_state["wrapped_open"])

    def test_malformed_created_shows_error_and_close_button(self):
        bad = fx.issue("BAD", "not-a-date", squad="S")
        self._post(issues=[bad])
        at = self._app()
        at.session_state["wrapped_open"] = True
        at.session_state["wrapped_year_sel"] = datetime.today().year
        at.run()
        self.assertFalse(at.exception, at.exception)
        self.assertTrue(len(at.error) >= 1)
        self.assertIn("wrapped_err_close", [b.key for b in at.button])
        at.button(key="wrapped_err_close").click().run()
        self.assertFalse(at.session_state["wrapped_open"])


if __name__ == "__main__":
    unittest.main()
