"""AppTest of app.py's Year Wrapped wiring with Jira stubbed out (no network).

requests.post is patched (no network, no Jira), credentials are dummy env vars
set inside the test, and dotenv.load_dotenv is patched to a no-op so app.py
never reads a repo .env. Skipped when streamlit's AppTest is unavailable.
"""

import os
import unittest
from datetime import date, datetime
from io import BytesIO
from unittest import mock

import wrapped_fixtures as fx
import wrapped
import wrapped_pptx

try:
    import requests
    import streamlit as st
    from pptx import Presentation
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
        self.assertEqual(n, 13)       # the fake answers the prior year too, so the YoY card is in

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

    SF_SQUADS = ("DOTS-Salesforce SMB", "DOTS-Salesforce Corporate",
                 "DOTS-Salesforce Platform", "DOTS-Salesforce Resellers")

    def _scoped_story(self, scope, issues, prior=None):
        """Open this year's story with the given scope (the stub answers last year's query with `prior`)."""
        self._post(issues=issues, prior=prior)
        at = self._app().run()
        at.radio(key="wrapped_scope_sel").set_value(scope)
        at.button(key="wrapped_open_btn").click().run()
        self.assertFalse(at.exception, at.exception)
        return at

    def _issues(self, year, squads, prefix="T"):
        """One ticket per squad name, created in `year`."""
        return [fx.issue(f"{prefix}{n}", f"{year}-03-{n + 1:02d}T09:00:00.000+0000", squad=s)
                for n, s in enumerate(squads)]

    def _sf_and_other_issues(self):
        return self._issues(datetime.today().year, self.SF_SQUADS + ("DOTS-Alpha", "Growth-Beta"))

    def test_scope_selector_defaults_to_all_teams(self):
        self._post()
        at = self._app().run()
        self.assertEqual(at.radio(key="wrapped_scope_sel").value, "All teams")
        self.assertEqual(list(at.radio(key="wrapped_scope_sel").options), ["All teams", "Salesforce"])

    def test_all_teams_scope_counts_every_squad(self):
        at = self._scoped_story("All teams", self._sf_and_other_issues())
        stats = at.session_state["wrapped_stats"]
        self.assertEqual(stats["total"], 6)
        self.assertIsNone(stats["scope"])

    def test_salesforce_scope_counts_only_the_four_squads(self):
        at = self._scoped_story("Salesforce", self._sf_and_other_issues())
        stats = at.session_state["wrapped_stats"]
        self.assertEqual(stats["total"], 4)
        self.assertEqual(stats["scope"], "Salesforce")
        self.assertEqual(sorted(s["name"] for s in stats["squads"]), sorted(self.SF_SQUADS))
        self.assertEqual(len(at.toast), 0)          # all four squads found, nothing to warn about

    def test_prior_year_comparison_uses_the_same_scope(self):
        year = datetime.today().year
        prior = (self._issues(year - 1, self.SF_SQUADS[:2], prefix="P")      # 2 Salesforce tickets last year
                 + self._issues(year - 1, ("DOTS-Alpha",) * 6, prefix="Q"))  # 6 from elsewhere
        at = self._scoped_story("Salesforce", self._sf_and_other_issues(), prior=prior)
        yoy = at.session_state["wrapped_stats"]["yoy"]
        self.assertEqual((yoy["volume"]["cur"], yoy["volume"]["prev"]), (4, 2))   # not 4 vs 8
        at.button(key="wrapped_close").click().run()
        at.radio(key="wrapped_scope_sel").set_value("All teams")
        at.button(key="wrapped_open_btn").click().run()
        yoy = at.session_state["wrapped_stats"]["yoy"]
        self.assertEqual((yoy["volume"]["cur"], yoy["volume"]["prev"]), (6, 8))

    def test_scope_choice_applies_on_next_open_not_mid_story(self):
        at = self._scoped_story("Salesforce", self._sf_and_other_issues())
        at.radio(key="wrapped_scope_sel").set_value("All teams")
        at.run()
        self.assertEqual(at.session_state["wrapped_stats"]["total"], 4)     # story unchanged
        at.button(key="wrapped_close").click().run()
        at.button(key="wrapped_open_btn").click().run()
        self.assertEqual(at.session_state["wrapped_stats"]["total"], 6)

    def test_missing_salesforce_squad_and_renamed_squad_are_flagged(self):
        issues = self._issues(datetime.today().year, ("DOTS-Salesforce SMB", "DOTS-Salesforce Reseller"))
        at = self._scoped_story("Salesforce", issues)
        self.assertEqual(at.session_state["wrapped_stats"]["total"], 1)
        toasts = " ".join(t.value for t in at.toast)
        self.assertIn("DOTS-Salesforce Corporate", toasts)       # no tickets for it
        self.assertIn("DOTS-Salesforce Reseller", toasts)        # left out, looks renamed

    def test_salesforce_scope_with_no_matching_tickets_shows_the_empty_card(self):
        at = self._scoped_story("Salesforce", self._issues(datetime.today().year, ("DOTS-Alpha",)))
        self.assertEqual(at.session_state["wrapped_stats"]["total"], 0)
        self.assertTrue(any("No Salesforce tickets were created" in m.value for m in at.markdown))

    # ── PowerPoint export ────────────────────────────────────────────────────
    EXPORT_LABEL = "📥 Export PowerPoint"

    def _spy_export(self, builder=None):
        """Record the deck builds and the download_button calls (the real widget still renders).
        `builder`, when given, replaces the real deck builder (e.g. to make it fail)."""
        builds, downloads = [], []
        real_build, real_download = wrapped_pptx.build_wrapped_pptx, st.download_button

        def spy_build(stats, palette=None):
            builds.append(stats["year"])
            return (builder or real_build)(stats, palette)

        def spy_download(*args, **kwargs):
            if kwargs.get("key") == "wrapped_export":
                downloads.append((args, kwargs))
            return real_download(*args, **kwargs)

        for target, name, fake in ((wrapped_pptx, "build_wrapped_pptx", spy_build),
                                   (st, "download_button", spy_download)):
            p = mock.patch.object(target, name, fake)
            p.start()
            self.addCleanup(p.stop)
        return builds, downloads

    def _export_buttons(self, at):
        return [e for e in at.get("download_button")]

    def test_export_button_is_offered_in_the_story_and_serves_a_real_deck(self):
        self._post()
        builds, downloads = self._spy_export()
        at = self._open_story()
        buttons = self._export_buttons(at)
        self.assertEqual([b.proto.label for b in buttons], [self.EXPORT_LABEL])
        _, kw = downloads[-1]
        year = datetime.today().year
        self.assertEqual(kw["file_name"], f"N2_Wrapped_{year}.pptx")
        self.assertEqual(kw["mime"], "application/vnd.openxmlformats-officedocument.presentationml.presentation")
        deck = Presentation(BytesIO(kw["data"]))                       # the served bytes open as a .pptx
        stats = at.session_state["wrapped_stats"]
        self.assertEqual(len(deck.slides), wrapped.card_count(stats))
        self.assertIn(f"{year}", deck.core_properties.title)
        self.assertTrue(any("Open it in Google Slides: upload to Drive, then Open with Google Slides"
                            in c.value for c in at.caption), [c.value for c in at.caption])
        # the navigation row is unchanged: the download button is not one of its st.button()s
        self.assertEqual([b.key for b in at.button if b.key.startswith("wrapped_")],
                         ["wrapped_back", "wrapped_present_btn", "wrapped_close", "wrapped_next",
                          "wrapped_open_btn"])
        self.assertEqual(len(builds), 1)

    def test_export_file_name_and_cover_carry_the_scope(self):
        issues = self._issues(datetime.today().year, self.SF_SQUADS)
        at = self._scoped_story("Salesforce", issues)       # (no spy: the real builder runs)
        self.assertEqual(len(self._export_buttons(at)), 1)
        stats = at.session_state["wrapped_stats"]
        self.assertEqual(wrapped.pptx_file_name(stats), f"N2_Wrapped_{datetime.today().year}_salesforce.pptx")

    def test_export_button_is_hidden_in_present_mode_and_comes_back(self):
        self._post()
        builds, _ = self._spy_export()
        at = self._open_story()
        self.assertEqual(len(self._export_buttons(at)), 1)
        at.button(key="wrapped_present_btn").click().run()
        self.assertFalse(at.exception, at.exception)
        self.assertEqual(self._export_buttons(at), [])
        self.assertFalse(any("Open it in Google Slides" in c.value for c in at.caption))
        at.button(key="wrapped_exit_present").click().run()
        self.assertEqual(len(self._export_buttons(at)), 1)
        self.assertEqual(len(builds), 1)                      # present mode never rebuilt the deck

    def test_export_button_is_not_on_the_empty_card(self):
        builds, _ = self._spy_export()
        at = self._scoped_story("Salesforce", self._issues(datetime.today().year, ("DOTS-Alpha",)))
        self.assertEqual(at.session_state["wrapped_stats"]["total"], 0)
        self.assertEqual(self._export_buttons(at), [])
        self.assertEqual(builds, [])                          # not even built

    def test_failing_builder_leaves_the_story_working_with_a_note_and_no_button(self):
        self._post()

        def boom(stats, palette=None):
            raise RuntimeError("secret ticket text: Ada Testperson")

        builds, _ = self._spy_export(builder=boom)
        at = self._open_story()
        self.assertFalse(at.exception, at.exception)
        self.assertEqual(self._export_buttons(at), [])
        self.assertTrue(any(c.value == "PowerPoint export is unavailable right now." for c in at.caption))
        shown = " ".join(e.value for e in list(at.caption) + list(at.markdown) + list(at.error)
                         + list(at.warning))
        self.assertNotIn("secret ticket text", shown)
        self.assertNotIn("Traceback", shown)
        n = wrapped.card_count(at.session_state["wrapped_stats"])
        for step in range(1, n):                               # the story still walks all the way
            at.button(key="wrapped_next").click().run()
            self.assertFalse(at.exception, at.exception)
            self.assertEqual(at.session_state["wrapped_idx"], step)
        self.assertEqual(len(builds), 1)                       # the failure is cached, not retried on every click
        self.assertEqual(self._export_buttons(at), [])

    def test_deck_is_built_once_across_next_clicks_and_rebuilt_on_reopen(self):
        self._post()
        builds, downloads = self._spy_export()
        at = self._open_story()
        n = wrapped.card_count(at.session_state["wrapped_stats"])
        for _ in range(n - 1):
            at.button(key="wrapped_next").click().run()
            self.assertFalse(at.exception, at.exception)
            self.assertEqual(len(self._export_buttons(at)), 1)
        at.button(key="wrapped_back").click().run()
        self.assertEqual(len(builds), 1)                       # Next/Back reruns reuse the cached bytes
        first = downloads[-1][1]["data"]
        self.assertIs(downloads[0][1]["data"], first)
        year = datetime.today().year
        self.assertEqual(at.session_state["wrapped_pptx"]["key"], (year, None, n))

        at.button(key="wrapped_close").click().run()
        at.button(key="wrapped_open_btn").click().run()        # opened again: built again
        self.assertEqual(len(builds), 2)
        self.assertEqual(len(self._export_buttons(at)), 1)

    def test_opening_the_story_drops_a_stale_cached_deck(self):
        self._post()
        at = self._app().run()
        year = datetime.today().year
        # an entry that would be accepted as current if open_wrapped did not pop it
        at.session_state["wrapped_pptx"] = {"key": (year, None, 12), "data": b"stale"}
        at.button(key="wrapped_open_btn").click().run()
        self.assertFalse(at.exception, at.exception)
        data = at.session_state["wrapped_pptx"]["data"]
        self.assertNotEqual(data, b"stale")
        self.assertEqual(len(Presentation(BytesIO(data)).slides),
                         wrapped.card_count(at.session_state["wrapped_stats"]))

    def test_cache_is_keyed_by_year_scope_and_card_count(self):
        self._post()
        builds, _ = self._spy_export()
        at = self._open_story()
        key = at.session_state["wrapped_pptx"]["key"]
        stats = at.session_state["wrapped_stats"]
        self.assertEqual(key, (stats["year"], stats["scope"], wrapped.card_count(stats)))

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
