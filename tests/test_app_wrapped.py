"""AppTest of app.py's Year Wrapped wiring with Jira stubbed out (no network).

requests.post is patched (no network, no Jira), credentials are dummy env vars
set inside the test, and dotenv.load_dotenv is patched to a no-op so app.py
never reads a repo .env. Skipped when streamlit's AppTest is unavailable.
"""

import os
import unittest
from datetime import date, datetime
from unittest import mock

import wrapped_fixtures as fx
import wrapped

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
        # app.py calls load_dotenv() at import; keep the tests independent of any
        # local .env (the dummy credentials above stay in effect).
        dotenv = mock.patch("dotenv.load_dotenv", lambda *a, **k: False)
        dotenv.start()
        self.addCleanup(dotenv.stop)

    def _post(self, issues=None, error=None, prior=None, prior_error=None):
        """Fake Jira. `prior` answers queries for the prior year (created >= "<year-1>-01-01"):
        by default the same issues as the current year; `prior_error` makes only those fail."""
        issues = fx.sample_issues() if issues is None else issues
        year = str(datetime.today().year)

        def fake_post(url, **kw):
            jql = kw["json"]["jql"]
            self.jql.append(jql)
            if error:
                raise error
            if f'created >= "{int(year) - 1}-01-01"' in jql and (prior is not None or prior_error):
                if prior_error:
                    raise prior_error
                return _Resp(prior)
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
        n = wrapped.card_count(at.session_state["wrapped_stats"])
        for step in range(1, n):
            at.button(key="wrapped_next").click().run()
            self.assertFalse(at.exception, at.exception)
            self.assertEqual(at.session_state["wrapped_idx"], step)
        self.assertTrue(at.button(key="wrapped_next").disabled)
        self.assertEqual(n, 13)       # the fake answers the prior year too, so the YoY card is in; no awards (nobody assigned)

    def test_real_jira_accessors_drive_the_people_cards(self):
        """Fake Jira response -> app.get_assignee/get_reporter (the REAL code) -> cards 9/10."""
        year = datetime.today().year
        created = f"{year}-01-05T10:00:00.000+0000"
        u = fx.user
        robin, ada, bo = u("acc-robin", "Robin Fakename"), u("acc-ada", "Ada Testperson"), u("acc-bo", "Bo Placeholder")
        casey = {"accountId": "acc-casey", "displayName": "Casey Notype"}      # no accountType at all
        bot = u("acc-dispatch-bot", "Fake Dispatch Bot", app=True)
        blank = {"accountId": "acc-raw-id-999", "displayName": "  ", "accountType": "atlassian"}
        rows = [  # (assignee, reporter), every ticket is escalated (not retained)
            (robin, ada), (robin, ada), (bot, bo), (None, bot), (casey, casey), (None, blank), (None, None),
        ]
        issues = [fx.issue(f"T{n}", created, squad="Fake-Squad", assignee=a, reporter=r)
                  for n, (a, r) in enumerate(rows)]
        self._post(issues=issues)
        at = self._app().run()
        at.button(key="wrapped_open_btn").click().run()
        self.assertFalse(at.exception, at.exception)

        def card(n):
            while at.session_state["wrapped_idx"] < n - 1:
                at.button(key="wrapped_next").click().run()
            self.assertFalse(at.exception, at.exception)
            return next(m.value for m in at.markdown if 'class="wr-card"' in m.value)

        esc, rep = card(9), card(10)
        self.assertIn("Robin Fakename", esc)                      # 2 of 7 escalations
        self.assertIn("Casey Notype", esc)                        # no accountType -> a normal person
        self.assertNotIn("Fake Dispatch Bot", esc)                # app assignee not an escalation partner
        self.assertIn("3 escalated tickets with no assignee not ranked", esc)
        self.assertIn("1 automation ticket not ranked", esc)
        self.assertIn("29%", esc)                                 # 2 / 7
        self.assertIn("Ada Testperson", rep)
        self.assertIn("Bo Placeholder", rep)
        self.assertIn("Casey Notype", rep)
        self.assertNotIn("Fake Dispatch Bot", rep)
        self.assertIn("1 automation ticket not ranked", rep)      # the app reporter
        self.assertIn("2 tickets with no reporter not ranked", rep)   # None + blank display name
        for html_ in (esc, rep):
            self.assertNotIn("acc-raw-id-999", html_)             # raw accountId never shown
        self.assertLess(rep.index("Ada Testperson"), rep.index("Bo Placeholder"))   # hero + ranking

    def _open_story(self):
        at = self._app().run()
        at.button(key="wrapped_open_btn").click().run()
        self.assertFalse(at.exception, at.exception)
        return at

    def test_yoy_fetches_the_same_dates_one_year_earlier_with_the_same_fields(self):
        bodies = []

        def fake_post(url, **kw):
            bodies.append(kw["json"])
            return _Resp(fx.sample_issues())

        p = mock.patch("requests.post", fake_post)
        p.start()
        self.addCleanup(p.stop)
        at = self._app().run()
        bodies.clear()
        at.button(key="wrapped_open_btn").click().run()
        today = datetime.today().date()
        jqls = [b["jql"] for b in bodies]
        self.assertEqual(len(jqls), 2)                               # current year + prior year
        self.assertIn(f'created >= "{today.year}-01-01"', jqls[0])
        self.assertIn(f'created <= "{today} 23:59"', jqls[0])
        self.assertIn(f'created >= "{today.year - 1}-01-01"', jqls[1])
        self.assertIn(f'created <= "{today.year - 1}-{today.month:02d}-{today.day:02d} 23:59"', jqls[1])
        self.assertEqual(bodies[0]["fields"], bodies[1]["fields"])   # same JIRA_FIELDS
        self.assertIn("customfield_17153", bodies[1]["fields"])

    def test_story_has_a_yoy_card_when_last_year_has_data(self):
        self._post(prior=[fx.issue("L1", f"{datetime.today().year - 1}-02-02T10:00:00.000+0000", squad="S")])
        at = self._open_story()
        stats = at.session_state["wrapped_stats"]
        self.assertTrue(stats["yoy"]["usable"])
        self.assertIn("yoy", wrapped.card_sequence(stats))
        at.button(key="wrapped_next").click().run()      # total
        at.button(key="wrapped_next").click().run()      # the YoY card, right after total
        card = next(m.value for m in at.markdown if 'class="wr-card"' in m.value)
        self.assertIn("Compared to last year", card)
        self.assertIn("vs the same days in", card)

    def test_failing_prior_year_fetch_skips_the_card_but_keeps_the_story(self):
        self._post(prior_error=requests.HTTPError("prior boom"))
        at = self._open_story()
        self.assertEqual(len(at.error), 0)                           # no error page
        self.assertTrue(any("skipped" in t.value and str(datetime.today().year - 1) in t.value
                            for t in at.toast), [t.value for t in at.toast])   # the user is told
        stats = at.session_state["wrapped_stats"]
        self.assertIsNone(stats["yoy"])
        self.assertEqual(wrapped.card_count(stats), 12)
        for _ in range(11):
            at.button(key="wrapped_next").click().run()
            self.assertFalse(at.exception, at.exception)
        self.assertTrue(at.button(key="wrapped_next").disabled)

    def test_empty_prior_year_skips_the_card(self):
        self._post(prior=[])
        at = self._open_story()
        self.assertFalse(at.session_state["wrapped_stats"]["yoy"]["usable"])
        self.assertEqual(wrapped.card_count(at.session_state["wrapped_stats"]), 12)

    def test_malformed_prior_year_data_skips_the_card_not_the_story(self):
        self._post(prior=[fx.issue("BAD", "not-a-date", squad="S")])
        at = self._open_story()
        self.assertEqual(len(at.error), 0)
        self.assertIsNone(at.session_state["wrapped_stats"]["yoy"])

    def test_real_jira_accessors_drive_the_awards_card(self):
        """Fake Jira response -> app.get_assignee and app.is_retained (the REAL code) -> awards card."""
        year = datetime.today().year
        u = fx.user
        ada, bo = u("acc-ada", "Ada Testperson"), u("acc-bo", "Bo Placeholder")
        bot = u("acc-bot", "Fake Automation Bot", app=True)
        rows = [(ada, True), (ada, True), (bo, True), (bot, True), (bo, False)]   # (assignee, retained)
        issues = [fx.issue(f"A{n}", f"{year}-01-0{n + 2}T10:00:00.000+0000",
                           f"{year}-01-0{n + 2}T12:00:00.000+0000", done=True, retained=r,
                           squad="Fake-Squad", assignee=a) for n, (a, r) in enumerate(rows)]
        self._post(issues=issues, prior=[])
        at = self._open_story()
        stats = at.session_state["wrapped_stats"]
        self.assertIn("awards", wrapped.card_sequence(stats))
        idx = wrapped.card_sequence(stats).index("awards")
        while at.session_state["wrapped_idx"] < idx:
            at.button(key="wrapped_next").click().run()
        card = next(m.value for m in at.markdown if 'class="wr-card"' in m.value)
        self.assertIn("The N2 awards", card)
        self.assertIn("Ada Testperson", card)                      # 2 retained resolved
        self.assertIn("Runner-up: Bo Placeholder (1 ticket)", card)   # escalated + app ones not counted
        self.assertNotIn("Fake Automation Bot", card)

    @unittest.skipIf(datetime.today().date() >= date(datetime.today().year, 12, 31), "year is complete")
    def test_prior_year_resolutions_after_the_same_day_are_ignored_in_a_year_in_progress(self):
        y = datetime.today().year
        prior = [fx.issue("L1", f"{y - 1}-01-05T10:00:00.000+0000", f"{y - 1}-01-06T10:00:00.000+0000", squad="S"),
                 fx.issue("L2", f"{y - 1}-01-06T10:00:00.000+0000", f"{y - 1}-12-31T10:00:00.000+0000", squad="S")]
        self._post(prior=prior)
        at = self._open_story()
        r = at.session_state["wrapped_stats"]["yoy"]["resolution"]
        self.assertEqual(r["prev_hours"], 24)                        # L2 was resolved after today's date last year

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
        self.assertTrue(any(f'created >= "{this_year}-01-01"' in q for q in self.jql))
        at.button(key="wrapped_close").click().run()

        at.selectbox(key="wrapped_year_sel").set_value(this_year - 1)
        at.button(key="wrapped_open_btn").click().run()
        self.assertFalse(at.exception, at.exception)
        self.assertEqual(at.session_state["wrapped_year"], this_year - 1)
        self.assertEqual(at.session_state["wrapped_idx"], 0)
        self.assertTrue(any(f'created >= "{this_year - 1}-01-01"' in q
                            and f'created <= "{this_year - 1}-12-31 23:59"' in q for q in self.jql))
        # the comparison year (this_year - 2) is the same dates, a year earlier
        self.assertTrue(any(f'created >= "{this_year - 2}-01-01"' in q
                            and f'created <= "{this_year - 2}-12-31 23:59"' in q for q in self.jql))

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
