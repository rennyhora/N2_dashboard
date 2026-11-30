"""Unit tests for wrapped.py (stats computation + HTML card builders)."""

import re
import unittest
from datetime import date
from unittest import mock

import wrapped_fixtures as fx
import wrapped


def compute(issues, year=fx.YEAR, today=fx.TODAY):
    return wrapped.compute_wrapped(issues, year, fx.ACC, today=today)


class ComputeStatsTests(unittest.TestCase):
    def setUp(self):
        self.s = compute(fx.sample_issues())

    def test_total_and_year_filtering(self):
        self.assertEqual(self.s["total"], 5)  # F (2024), G (2026) and created-less H excluded
        self.assertEqual(self.s["done"], 3)
        self.assertFalse(self.s["partial"])
        self.assertEqual(self.s["months_elapsed"], 12)
        self.assertAlmostEqual(self.s["avg_per_month"], 5 / 12)

    def test_other_years_never_leak_into_rankings(self):
        names = {x["name"] for x in self.s["squads"]} | {x["name"] for x in self.s["tags"]}
        for leaked in ("Old-Squad", "New-Squad", "No-Date-Squad", "Old Tag"):
            self.assertNotIn(leaked, names)

    def test_monthly_and_busiest_month(self):
        self.assertEqual(self.s["monthly"], [0, 0, 3, 0, 0, 0, 1, 0, 0, 0, 0, 1])
        self.assertEqual(self.s["busiest_month"], {"index": 3, "name": "March", "count": 3})

    def test_busiest_weekday(self):
        self.assertEqual(self.s["weekdays"], [3, 0, 2, 0, 0, 0, 0])
        self.assertEqual(self.s["busiest_weekday"], {"index": 0, "name": "Monday", "count": 3})

    def test_retention(self):
        self.assertEqual(self.s["retention"], {"retained": 3, "escalated": 2, "rate": 60})

    def test_resolution(self):
        r = self.s["resolution"]
        self.assertEqual(r["resolved_n"], 3)
        self.assertAlmostEqual(r["median_hours"], 24)
        self.assertAlmostEqual(r["fastest_hours"], 2)
        self.assertEqual(r["median_label"], "1.0d")
        self.assertEqual(r["fastest_label"], "2h")

    def test_sla(self):
        self.assertEqual(self.s["sla"], {"available_n": 3, "breached": 1, "met": 2, "compliance": 67})

    def test_tags_and_squads_tie_break_by_name(self):
        self.assertEqual([t["name"] for t in self.s["tags"]],
                         ["Access Problem", "Billing Issue", "Unknown"])
        self.assertEqual(self.s["tags"][0]["count"], 2)
        self.assertEqual(self.s["tags"][0]["share"], 40)
        self.assertEqual([q["name"] for q in self.s["squads"]],
                         ["DOTS-Alpha", "Growth-Beta", "Unknown"])
        self.assertEqual([q["unknown"] for q in self.s["squads"]], [False, False, True])

    def test_squads_limited_to_top_five(self):
        issues = [fx.issue(f"K{n}", "2025-02-02T10:00:00.000+0000", squad=f"Squad-{n}")
                  for n in range(8)]
        self.assertEqual(len(compute(issues)["squads"]), wrapped.TOP_SQUADS)

    def test_unknown_can_rank_first_and_is_flagged(self):
        issues = [fx.issue(f"U{n}", "2025-02-02T10:00:00.000+0000") for n in range(3)]
        issues.append(fx.issue("N", "2025-02-02T10:00:00.000+0000", squad="Real-Squad"))
        top = compute(issues)["squads"][0]
        self.assertEqual((top["name"], top["unknown"], top["count"]), ("Unknown", True, 3))

    def test_ties_are_deterministic_regardless_of_input_order(self):
        # Feb and May tie (1 each); Tuesday 2025-02-04 and Friday 2025-05-09 tie.
        a = fx.issue("a", "2025-05-09T10:00:00.000+0000", squad="Zeta", tag="T_Z")
        b = fx.issue("b", "2025-02-04T10:00:00.000+0000", squad="Alpha", tag="T_A")
        s1, s2 = compute([a, b]), compute([b, a])
        self.assertEqual(s1, s2)
        self.assertEqual(s1["busiest_month"]["name"], "February")
        self.assertEqual(s1["busiest_weekday"]["name"], "Tuesday")
        self.assertEqual(s1["squads"][0]["name"], "Alpha")
        self.assertEqual(s1["tags"][0]["name"], "T A")


class DegenerateInputTests(unittest.TestCase):
    def test_empty_year(self):
        for issues in ([], None, [fx.issue("X", "2020-01-01T00:00:00.000+0000")]):
            s = compute(issues)
            self.assertEqual(s["total"], 0)
            self.assertIsNone(s["busiest_month"])
            self.assertIsNone(s["busiest_weekday"])
            self.assertEqual(s["retention"], {"retained": 0, "escalated": 0, "rate": 0})
            self.assertEqual(s["squads"], [])
            self.assertEqual(s["tags"], [])
            self.assertEqual(s["monthly"], [0] * 12)

    def test_no_sla_data(self):
        issues = [fx.issue("N", "2025-04-01T10:00:00.000+0000", squad="S")]
        sla = compute(issues)["sla"]
        self.assertIsNone(sla["compliance"])
        self.assertEqual(sla["available_n"], 0)

    def test_no_resolved_tickets(self):
        issues = [fx.issue("N", "2025-04-01T10:00:00.000+0000", squad="S")]
        r = compute(issues)["resolution"]
        self.assertEqual(r["resolved_n"], 0)
        self.assertIsNone(r["median_hours"])
        self.assertIsNone(r["fastest_hours"])
        self.assertEqual(r["median_label"], "—")

    def test_negative_resolution_times_are_ignored(self):
        bad = fx.issue("N", "2025-04-02T10:00:00.000+0000", "2025-04-01T10:00:00.000+0000", done=True)
        self.assertEqual(compute([bad])["resolution"]["resolved_n"], 0)

    def test_current_year_is_partial(self):
        issues = [fx.issue("N", "2026-02-01T10:00:00.000+0000")]
        s = compute(issues, year=2026, today=date(2026, 6, 15))
        self.assertTrue(s["partial"])
        self.assertEqual(s["months_elapsed"], 6)
        self.assertAlmostEqual(s["avg_per_month"], 1 / 6)

    def test_month_and_weekday_use_the_offset_jira_returns(self):
        # 22:00 at -03:00 on Mon 2025-03-31 is already April 1st in UTC; like
        # app.get_ym we keep the ticket's own offset, so it stays in March/Monday.
        s = compute([fx.issue("N", "2025-03-31T22:00:00.000-0300")])
        self.assertEqual(s["monthly"][2], 1)
        self.assertEqual(s["monthly"][3], 0)
        self.assertEqual(s["weekdays"][0], 1)   # Monday
        self.assertEqual(s["weekdays"][1], 0)

    def test_months_elapsed_counts_current_month_in_progress(self):
        # Known approximation: the in-progress month counts as a full month.
        for today, months in ((date(2026, 1, 5), 1), (date(2026, 6, 15), 6), (date(2026, 11, 30), 11)):
            s = compute([], year=2026, today=today)
            self.assertTrue(s["partial"])
            self.assertEqual(s["months_elapsed"], months)

    def test_today_is_dec_31_counts_as_complete_year(self):
        s = compute([fx.issue("N", "2025-12-31T10:00:00.000+0000")], year=2025, today=date(2025, 12, 31))
        self.assertFalse(s["partial"])
        self.assertEqual(s["months_elapsed"], 12)
        self.assertAlmostEqual(s["avg_per_month"], 1 / 12)
        s = compute([], year=2025, today=date(2025, 12, 30))
        self.assertTrue(s["partial"])
        self.assertEqual(s["months_elapsed"], 12)

    def test_malformed_created_raises_so_the_caller_can_report_it(self):
        with self.assertRaises(ValueError):
            compute([fx.issue("N", "not-a-date")])

    def test_accessors_may_be_an_object(self):
        class Acc:
            pass
        acc = Acc()
        for name, fn in fx.ACC.items():
            setattr(acc, name, fn)
        s = wrapped.compute_wrapped(fx.sample_issues(), fx.YEAR, acc, today=fx.TODAY)
        self.assertEqual(s["total"], 5)


class CardHtmlTests(unittest.TestCase):
    def fixtures(self):
        yield "sample", compute(fx.sample_issues())
        yield "sample-yoy", fx.stats_with_yoy()
        yield "empty", compute([])
        yield "partial", compute([fx.issue("N", "2026-02-01T10:00:00.000+0000")],
                                 year=2026, today=date(2026, 6, 15))
        yield "no-sla-no-resolved", compute([fx.issue("N", "2025-04-01T10:00:00.000+0000")])

    def test_esc_escapes_and_collapses_whitespace(self):
        self.assertEqual(wrapped._esc("a\n\n  b\r\nc"), "a b c")
        self.assertEqual(wrapped._esc("<b>&\"'"), "&lt;b&gt;&amp;&quot;&#x27;")

    def test_card_sequence_without_yoy(self):
        s = compute(fx.sample_issues())
        self.assertEqual(wrapped.card_sequence(s), [
            "intro", "total", "month", "retention", "resolution", "sla", "tag",
            "squads", "escalation", "reporter", "chaos", "awards", "recap"])
        self.assertEqual(wrapped.card_count(s), 13)

    def test_card_sequence_with_yoy_puts_it_right_after_total(self):
        s = fx.stats_with_yoy()
        self.assertEqual(wrapped.card_sequence(s), [
            "intro", "total", "yoy", "month", "retention", "resolution", "sla", "tag",
            "squads", "escalation", "reporter", "chaos", "awards", "recap"])
        self.assertEqual(wrapped.card_count(s), 14)
        self.assertEqual(len(wrapped.CARD_BUILDERS), len(wrapped.CARD_ORDER))
        self.assertEqual(wrapped.CARD_ORDER[-1], "recap")

    def test_unusable_yoy_is_skipped(self):
        s = compute(fx.sample_issues())
        for yoy in (None, {}, {"usable": False}):
            s["yoy"] = yoy
            self.assertNotIn("yoy", wrapped.card_sequence(s))
            self.assertEqual(wrapped.card_count(s), 13)

    def test_a_builder_called_for_a_skipped_card_still_renders(self):
        s = compute(fx.sample_issues())                 # no YoY, no word cloud
        self.assertNotIn("yoy", wrapped.card_sequence(s))
        out = wrapped.card_yoy(s)                       # direct call, e.g. from a test or a preview
        self.assertIn('data-card-id="yoy"', out)
        self.assertIn("3 / 14", out)
        self.assertIn("2 / 13", wrapped.card_total(s))  # the real story is unaffected

    def test_counter_and_dots_follow_the_real_sequence(self):
        for s, n in ((compute(fx.sample_issues()), 13), (fx.stats_with_yoy(), 14)):
            for idx in range(n):
                out = wrapped.render_card(idx, s)
                self.assertIn(f'data-card="{idx + 1}"', out)
                self.assertIn(f"{idx + 1} / {n}", out)
                self.assertEqual(out.count('<i class="wr-dot'), n)
                self.assertEqual(out.count("wr-dot-on"), idx + 1)

    def test_every_builder_returns_html_for_every_fixture(self):
        for label, stats in self.fixtures():
            for idx in range(wrapped.card_count(stats)):
                out = wrapped.render_card(idx, stats)
                self.assertIsInstance(out, str, (label, idx))
                self.assertTrue(out.strip(), (label, idx))
                self.assertIn(f'data-card="{idx + 1}"', out)
                self.assertIn(f"{idx + 1} / {wrapped.card_count(stats)}", out)
            self.assertTrue(wrapped.card_empty(stats).strip())

    def test_html_has_no_blank_lines_or_newlines(self):
        # Streamlit's markdown parser would break the block on a blank line.
        for _, stats in self.fixtures():
            for idx in range(wrapped.card_count(stats)):
                self.assertNotIn("\n", wrapped.render_card(idx, stats))

    def test_render_card_clamps_index(self):
        stats = compute(fx.sample_issues())
        self.assertEqual(wrapped.render_card(-5, stats), wrapped.render_card(0, stats))
        self.assertEqual(wrapped.render_card(99, stats),
                         wrapped.render_card(wrapped.card_count(stats) - 1, stats))

    def test_sample_content(self):
        s = compute(fx.sample_issues())
        self.assertIn("Your 2025", wrapped.render_card(0, s))
        self.assertIn(">5<", wrapped.render_card(1, s))
        self.assertIn("March", wrapped.render_card(2, s))
        self.assertIn("60%", wrapped.render_card(3, s))
        self.assertIn("1.0d", wrapped.render_card(4, s))
        self.assertIn("2h", wrapped.render_card(4, s))
        self.assertIn("67%", wrapped.render_card(5, s))
        self.assertIn("Access Problem", wrapped.render_card(6, s))
        self.assertIn("DOTS-Alpha", wrapped.render_card(7, s))
        self.assertIn("Robin Fakename", wrapped.render_card(8, s))       # escalation target
        self.assertIn("Ada Testperson", wrapped.render_card(9, s))       # top reporter
        self.assertIn("Monday, 3 March", wrapped.render_card(10, s))     # day of chaos
        self.assertIn("Mondays are your busiest weekday (3 tickets)", wrapped.render_card(10, s))
        self.assertIn("here's to 2026", wrapped.render_card(12, s))

    def test_unknown_squad_is_labelled(self):
        issues = [fx.issue(f"U{n}", "2025-02-02T10:00:00.000+0000") for n in range(3)]
        out = wrapped.card_squads(compute(issues))
        self.assertIn("Unknown", out)
        self.assertIn("no squad set on ticket", out)

    def test_unknown_tag_is_labelled(self):
        issues = [fx.issue("U", "2025-02-02T10:00:00.000+0000", squad="S")]
        self.assertIn("no tag set", wrapped.card_tag(compute(issues)))

    def test_fallback_text(self):
        s = compute([fx.issue("N", "2025-04-01T10:00:00.000+0000")])
        self.assertIn("No SLA data", wrapped.card_sla(s))
        self.assertIn("No resolved tickets", wrapped.card_resolution(s))
        empty = compute([])
        self.assertIn("No tickets yet", wrapped.card_busiest_month(empty))
        self.assertIn("No tickets yet", wrapped.card_chaos(empty))
        self.assertNotIn("one ticket every", wrapped.card_total(empty))
        self.assertIn("Nothing to wrap for 2025", wrapped.card_empty(empty))

    def test_partial_year_wording(self):
        s = compute([fx.issue("N", "2026-02-01T10:00:00.000+0000")], year=2026, today=date(2026, 6, 15))
        self.assertIn("so far in 2026", wrapped.card_total(s))
        self.assertIn("rest of 2026", wrapped.card_recap(s))

    def test_malicious_names_are_escaped(self):
        evil = "<script>alert(1)</script>"
        issues = [fx.issue("X", "2025-02-02T10:00:00.000+0000", squad=evil, tag="<img src=x onerror=1>")]
        s = compute(issues)
        for idx in range(wrapped.card_count(s)):
            out = wrapped.render_card(idx, s)
            self.assertNotIn("<script>", out)
            self.assertNotIn("<img", out)
        self.assertIn("&lt;script&gt;", wrapped.card_squads(s))
        self.assertIn("&lt;script&gt;", wrapped.card_recap(s))  # top squad on the recap
        self.assertIn("&lt;img", wrapped.card_tag(s))

    def test_custom_palette_is_used(self):
        out = wrapped.render_card(1, compute(fx.sample_issues()), palette={"magenta": "#123456"})
        self.assertIn("#123456", out)

    def test_story_css_has_keyframes_and_width(self):
        css = wrapped.story_css()
        self.assertIn("@keyframes", css)
        self.assertIn("760px", css)
        self.assertIn("min-height: 70vh", css)
        self.assertEqual(css.count("<style>"), css.count("</style>"))


class PriorYearWindowTests(unittest.TestCase):
    def test_completed_year_compares_full_years(self):
        self.assertEqual(wrapped.prior_year_window(2025, date(2026, 1, 15)),
                         (date(2024, 1, 1), date(2024, 12, 31), date(2024, 12, 31)))

    def test_partial_year_uses_todays_month_and_day(self):
        self.assertEqual(wrapped.prior_year_window(2026, date(2026, 11, 30)),
                         (date(2025, 1, 1), date(2025, 11, 30), date(2025, 11, 30)))

    def test_feb_29_falls_back_to_feb_28_in_a_non_leap_prior_year(self):
        self.assertEqual(wrapped.prior_year_window(2028, date(2028, 2, 29))[1], date(2027, 2, 28))

    def test_feb_29_in_a_leap_prior_year_is_kept(self):
        # prior year 2024 is a leap year: today 2025-02-28 maps to Feb 28 (no shift)
        self.assertEqual(wrapped.prior_year_window(2025, date(2025, 2, 28))[1], date(2024, 2, 28))

    def test_dec_31_today_is_a_completed_year(self):
        self.assertEqual(wrapped.prior_year_window(2026, date(2026, 12, 31))[1], date(2025, 12, 31))

    def test_prior_stats_cover_exactly_the_same_number_of_days(self):
        _, _, prev_today = wrapped.prior_year_window(2026, date(2026, 11, 30))
        cur = compute([], year=2026, today=date(2026, 11, 30))
        prev = compute([], year=2025, today=prev_today)
        self.assertEqual(cur["period_days"], prev["period_days"])
        self.assertEqual((cur["partial"], prev["partial"]), (True, True))
        self.assertEqual(cur["period_end"], "2026-11-30")
        self.assertEqual(prev["period_end"], "2025-11-30")


def yoy_pair(cur_issues=None, prev_issues=None, today=fx.TODAY):
    cur = compute(fx.sample_issues() if cur_issues is None else cur_issues, today=today)
    prev = compute(fx.prior_issues() if prev_issues is None else prev_issues,
                   year=fx.PRIOR_YEAR, today=fx.PRIOR_TODAY)
    return cur, prev


class YearOverYearTests(unittest.TestCase):
    def test_hand_computed_fixture(self):
        y = wrapped.compute_yoy(*yoy_pair())
        self.assertTrue(y["usable"])
        self.assertEqual((y["year"], y["prev_year"], y["partial"]), (2025, 2024, False))
        self.assertEqual(y["volume"], {"cur": 5, "prev": 4, "delta": 1, "pct": 25, "direction": "up"})
        self.assertEqual(y["retention"], {"cur": 60, "prev": 75, "delta_pp": -15})
        r = y["resolution"]
        self.assertEqual((r["cur_hours"], r["prev_hours"], r["pct"]), (24, 48, -50))
        self.assertEqual(y["top_tag"], {"cur": "Access Problem", "prev": "Old Favourite", "new_top_tag": True,
                                         "cur_unknown": False})
        self.assertEqual(y["window"], "Jan 1 - Dec 31")

    def test_same_top_tag_is_not_new(self):
        cur = [fx.issue("a", "2025-03-03T10:00:00.000+0000", tag="Old_Favourite")]
        y = wrapped.compute_yoy(*yoy_pair(cur_issues=cur))
        self.assertEqual(y["top_tag"], {"cur": "Old Favourite", "prev": "Old Favourite", "new_top_tag": False,
                                         "cur_unknown": False})

    def test_volume_down_and_flat(self):
        many = [fx.issue(f"M{n}", "2024-05-05T10:00:00.000+0000") for n in range(10)]
        y = wrapped.compute_yoy(*yoy_pair(prev_issues=many))
        self.assertEqual((y["volume"]["pct"], y["volume"]["direction"], y["volume"]["delta"]), (-50, "down", -5))
        five = [fx.issue(f"F{n}", "2024-05-05T10:00:00.000+0000") for n in range(5)]
        y = wrapped.compute_yoy(*yoy_pair(prev_issues=five))
        self.assertEqual((y["volume"]["pct"], y["volume"]["direction"]), (0, "flat"))

    def test_prior_zero_tickets_means_no_percentage_and_not_usable(self):
        y = wrapped.compute_yoy(*yoy_pair(prev_issues=[]))
        self.assertFalse(y["usable"])
        self.assertIsNone(y["volume"]["pct"])
        self.assertIsNone(y["resolution"]["pct"])
        self.assertIsNone(y["top_tag"]["prev"])
        self.assertFalse(y["top_tag"]["new_top_tag"])

    def test_no_prior_data_at_all(self):
        cur = compute(fx.sample_issues())
        self.assertIsNone(wrapped.compute_yoy(cur, None))
        self.assertIsNone(wrapped.compute_yoy(None, cur))

    def test_current_year_without_tickets_is_not_usable(self):
        y = wrapped.compute_yoy(*yoy_pair(cur_issues=[]))
        self.assertFalse(y["usable"])
        self.assertEqual(y["volume"]["pct"], -100)

    def test_zero_prior_median_does_not_divide_by_zero(self):
        instant = [fx.issue("Z", "2024-05-05T10:00:00.000+0000", "2024-05-05T10:00:00.000+0000", done=True)]
        y = wrapped.compute_yoy(*yoy_pair(prev_issues=instant))
        self.assertEqual(y["resolution"]["prev_hours"], 0)
        self.assertIsNone(y["resolution"]["pct"])

    def test_missing_resolution_data_gives_no_resolution_pct(self):
        cur = [fx.issue("a", "2025-03-03T10:00:00.000+0000")]          # nothing resolved
        y = wrapped.compute_yoy(*yoy_pair(cur_issues=cur))
        self.assertIsNone(y["resolution"]["pct"])

    def test_partial_year_window_names_the_same_dates(self):
        today = date(2026, 11, 30)
        cur = compute([fx.issue("a", "2026-03-03T10:00:00.000+0000")], year=2026, today=today)
        _, _, prev_today = wrapped.prior_year_window(2026, today)
        prev = compute([fx.issue("b", "2025-03-03T10:00:00.000+0000")], year=2025, today=prev_today)
        y = wrapped.compute_yoy(cur, prev)
        self.assertEqual((y["window"], y["partial"]), ("Jan 1 - Nov 30", True))
        out = wrapped.card_yoy(dict(cur, yoy=y))
        self.assertIn("Jan 1 - Nov 30, vs the same days in 2025", out)

    def test_rounding_is_to_whole_percent(self):
        cur = [fx.issue(f"c{n}", "2025-03-03T10:00:00.000+0000") for n in range(4)]
        prev = [fx.issue(f"p{n}", "2024-03-03T10:00:00.000+0000") for n in range(3)]
        y = wrapped.compute_yoy(*yoy_pair(cur_issues=cur, prev_issues=prev))
        self.assertEqual(y["volume"]["pct"], 33)                           # 33.33...

    def test_compute_yoy_does_not_mutate_its_inputs(self):
        cur, prev = yoy_pair()
        import copy
        before = (copy.deepcopy(cur), copy.deepcopy(prev))
        wrapped.compute_yoy(cur, prev)
        self.assertEqual((cur, prev), before)


class YoyCardTests(unittest.TestCase):
    def card(self, **kw):
        return wrapped.card_yoy(fx.stats_with_yoy(), **kw)

    def test_content(self):
        out = self.card()
        self.assertIn("Compared to last year", out)
        self.assertIn("+25%", out)
        self.assertIn("\u2191", out)                                    # up arrow
        self.assertIn("<b>5</b> vs <b>4</b> tickets (+1)", out)
        self.assertIn("\u221215 pp", out)                               # real minus sign
        self.assertIn("75% \u2192 60%", out)
        self.assertIn("50% faster", out)
        self.assertIn("Access Problem", out)
        self.assertIn("New #1 issue tag", out)
        self.assertIn("The full year 2025, vs the full year 2024", out)

    def test_down_and_slower_and_same_tag_wording(self):
        many = [fx.issue(f"M{n}", "2024-05-05T10:00:00.000+0000", "2024-05-05T20:00:00.000+0000",
                         tag="Access_Problem") for n in range(10)]
        cur, prev = yoy_pair(prev_issues=many)
        cur["yoy"] = wrapped.compute_yoy(cur, prev)
        out = wrapped.card_yoy(cur)
        self.assertIn("\u221250%", out)
        self.assertIn("\u2193", out)
        self.assertIn("140% slower", out)                                # 24h vs a 10h median
        self.assertIn("Top issue tag, same as last year", out)
        self.assertNotIn("New #1", out)

    def test_neutral_colours_no_judgement(self):
        out = self.card()
        for judged in ("#0C8046", "#034036", "#F2496B"):                  # green and magenta/red
            self.assertNotIn(judged, out)

    def test_unit_is_registered_right_after_total(self):
        self.assertEqual(wrapped.CARD_ORDER[:3], ["intro", "total", "yoy"])

    def test_names_are_escaped(self):
        evil = "<script>alert(1)</script>"
        cur = [fx.issue("a", "2025-03-03T10:00:00.000+0000", tag=evil)]
        cur_s, prev = yoy_pair(cur_issues=cur)
        cur_s["yoy"] = wrapped.compute_yoy(cur_s, prev)
        out = wrapped.card_yoy(cur_s)
        self.assertNotIn("<script>", out)
        self.assertIn("&lt;script&gt;", out)


class ResolutionLikeForLikeTests(unittest.TestCase):
    """The prior year's median only counts resolutions up to the same point of ITS year."""

    CUTOFF = date(2024, 11, 30)

    def prior(self, **kw):
        issues = [
            fx.issue("a", "2024-02-01T10:00:00.000+0000", "2024-02-02T10:00:00.000+0000", retained=True,
                     squad="S", tag="T_One"),                                 # 24 h, before the cutoff
            fx.issue("b", "2024-03-01T10:00:00.000+0000", "2024-03-04T10:00:00.000+0000", retained=False,
                     squad="S", tag="T_One"),                                 # 72 h, before the cutoff
            fx.issue("c", "2024-04-01T10:00:00.000+0000", "2024-12-20T10:00:00.000+0000", retained=True,
                     squad="S", tag="T_Two"),                                 # resolved AFTER the cutoff
        ]
        return wrapped.compute_wrapped(issues, 2024, fx.ACC, today=self.CUTOFF, **kw)

    def test_none_keeps_the_old_behaviour(self):
        s = self.prior()
        self.assertEqual(s["resolution"]["resolved_n"], 3)
        self.assertEqual(s, self.prior(resolved_until=None))
        self.assertAlmostEqual(s["resolution"]["median_hours"], 72)          # 24, 72 and ~6.5 months

    def test_a_resolution_after_the_cutoff_leaves_the_resolution_stats(self):
        s = self.prior(resolved_until=self.CUTOFF)
        r = s["resolution"]
        self.assertEqual(r["resolved_n"], 2)
        self.assertAlmostEqual(r["median_hours"], 48)                        # median of 24 and 72
        self.assertAlmostEqual(r["fastest_hours"], 24)

    def test_nothing_but_the_resolution_stats_changes(self):
        base, cut = self.prior(), self.prior(resolved_until=self.CUTOFF)
        for stats in (base, cut):
            stats.pop("resolution")
        self.assertEqual(base, cut)                                          # totals, retention, tags, awards...

    def test_the_cutoff_day_is_inclusive_to_the_end_of_that_day(self):
        issues = [fx.issue("a", "2024-11-01T10:00:00.000+0000", "2024-11-30T23:59:00.000+0000"),
                  fx.issue("b", "2024-11-01T10:00:00.000+0000", "2024-12-01T00:01:00.000+0000")]
        s = wrapped.compute_wrapped(issues, 2024, fx.ACC, today=self.CUTOFF, resolved_until=self.CUTOFF)
        self.assertEqual(s["resolution"]["resolved_n"], 1)

    def test_cutoff_uses_the_offset_jira_returns(self):
        # 22:00 on Nov 30 at -03:00 is already Dec 1st in UTC; it is still Nov 30 for the ticket.
        issues = [fx.issue("a", "2024-11-01T10:00:00.000-0300", "2024-11-30T22:00:00.000-0300")]
        s = wrapped.compute_wrapped(issues, 2024, fx.ACC, today=self.CUTOFF, resolved_until=self.CUTOFF)
        self.assertEqual(s["resolution"]["resolved_n"], 1)

    def simulated_pair(self, cut):
        """The IDENTICAL process in both years, loaded on 2026-11-30.

        A ticket is created every day, Jan 1..Nov 30, and takes 5 to 200 days to
        resolve. In 2026 a ticket only has a resolutiondate if it was resolved by now; the 2025
        tickets have had a year, so they are all resolved.
        """
        today = date(2026, 11, 30)
        durations = [5, 20, 40, 60, 80, 120, 200]

        def year_issues(year, as_of):
            out = []
            day = date(year, 1, 1)
            n = 0
            while day <= date(year, 11, 30):
                due = date.fromordinal(day.toordinal() + durations[n % 7])
                resolved = f"{due.isoformat()}T10:00:00.000+0000" if (as_of is None or due <= as_of) else None
                out.append(fx.issue(f"{year}-{n}", f"{day.isoformat()}T10:00:00.000+0000", resolved,
                                    done=bool(resolved), retained=True, squad="S", tag="T_One"))
                day = date.fromordinal(day.toordinal() + 1)
                n += 1
            return out

        cur = wrapped.compute_wrapped(year_issues(2026, today), 2026, fx.ACC, today=today)
        _, _, prev_today = wrapped.prior_year_window(2026, today)
        kw = {"resolved_until": wrapped.prior_resolution_cutoff(2026, today)} if cut else {}
        prev = wrapped.compute_wrapped(year_issues(2025, None), 2025, fx.ACC, today=prev_today, **kw)
        return wrapped.compute_yoy(cur, prev)

    def test_identical_process_reads_about_zero_change_with_the_cutoff(self):
        y = self.simulated_pair(cut=True)
        self.assertEqual(y["resolution"]["pct"], 0)
        self.assertIn("about the same", wrapped.card_yoy(dict(compute([]), yoy=y)))

    def test_without_the_cutoff_the_tile_is_biased_towards_faster(self):
        # Documents the bug this fixes: same process, yet the tile claims a change.
        y = self.simulated_pair(cut=False)
        self.assertLess(y["resolution"]["pct"], 0)
        self.assertIn("faster", wrapped.card_yoy(dict(compute([]), yoy=y)))

    def test_cutoff_only_for_a_year_in_progress(self):
        self.assertEqual(wrapped.prior_resolution_cutoff(2026, date(2026, 11, 30)), date(2025, 11, 30))
        self.assertEqual(wrapped.prior_resolution_cutoff(2028, date(2028, 2, 29)), date(2027, 2, 28))
        self.assertIsNone(wrapped.prior_resolution_cutoff(2025, date(2026, 1, 15)))     # completed year
        self.assertIsNone(wrapped.prior_resolution_cutoff(2026, date(2026, 12, 31)))

    def test_completed_year_comparison_is_unchanged(self):
        cur, prev = yoy_pair()
        cut = wrapped.prior_resolution_cutoff(2025, fx.TODAY)
        again = wrapped.compute_wrapped(fx.prior_issues(), fx.PRIOR_YEAR, fx.ACC, today=fx.PRIOR_TODAY,
                                        resolved_until=cut)
        self.assertEqual(wrapped.compute_yoy(cur, prev), wrapped.compute_yoy(cur, again))


class YoyTopTagTests(unittest.TestCase):
    def pair(self, cur_tags, prev_tags):
        mk = lambda y, tags: [fx.issue(f"{y}{n}", f"{y}-05-05T10:00:00.000+0000", tag=t, squad="S")
                              for n, t in enumerate(tags)]
        cur = compute(mk(2025, cur_tags))
        prev = compute(mk(2024, prev_tags), year=2024, today=fx.PRIOR_TODAY)
        return cur, prev

    def tag(self, cur_tags, prev_tags):
        cur, prev = self.pair(cur_tags, prev_tags)
        return wrapped.compute_yoy(cur, prev)["top_tag"]

    def test_genuine_change_is_new(self):
        t = self.tag(["B_Tag"] * 3 + ["A_Tag"], ["A_Tag"] * 3 + ["B_Tag"])
        self.assertEqual((t["cur"], t["prev"], t["new_top_tag"]), ("B Tag", "A Tag", True))

    def test_same_leader_is_not_new(self):
        self.assertFalse(self.tag(["A_Tag"] * 3, ["A_Tag"] * 2 + ["B_Tag"])["new_top_tag"])

    def test_pure_tie_flip_is_not_new(self):
        # last year A led alone; this year A and B tie and B sorts after A, so A stays a leader
        self.assertFalse(self.tag(["A_Tag"] * 2 + ["B_Tag"] * 2, ["A_Tag"] * 3)["new_top_tag"])
        # last year B and A tied (A listed first); this year B leads alone: B led last year too
        self.assertFalse(self.tag(["B_Tag"] * 3, ["A_Tag"] * 2 + ["B_Tag"] * 2)["new_top_tag"])
        # a four-way lead last year (more than the three tags the stats list)
        self.assertFalse(self.tag(["D_Tag"] * 3, ["A_Tag", "B_Tag", "C_Tag", "D_Tag"])["new_top_tag"])

    def test_tag_leaders_lists_every_tied_tag(self):
        cur, _ = self.pair(["A_Tag", "B_Tag", "C_Tag", "D_Tag"], ["A_Tag"])
        self.assertEqual(cur["tag_leaders"], ["A Tag", "B Tag", "C Tag", "D Tag"])
        self.assertEqual(compute([])["tag_leaders"], [])

    def test_unknown_is_never_new(self):
        t = self.tag([None] * 3, ["A_Tag"] * 3)                  # this year's leader is "Unknown"
        self.assertEqual((t["cur"], t["cur_unknown"], t["new_top_tag"]), ("Unknown", True, False))
        self.assertFalse(self.tag(["A_Tag"] * 3, [None] * 3)["new_top_tag"])   # last year's was "Unknown"

    def test_unknown_gets_the_no_tag_set_treatment_on_the_tile(self):
        cur, prev = self.pair([None] * 3, ["A_Tag"] * 3)
        cur["yoy"] = wrapped.compute_yoy(cur, prev)
        out = wrapped.card_yoy(cur)
        self.assertIn("Unknown", out)
        self.assertIn("no tag set", out)
        self.assertNotIn("New #1", out)

    def test_tile_labels(self):
        def label(cur_tags, prev_tags):
            cur, prev = self.pair(cur_tags, prev_tags)
            cur["yoy"] = wrapped.compute_yoy(cur, prev)
            return wrapped.card_yoy(cur)
        self.assertIn("New #1 issue tag", label(["B_Tag"] * 2, ["A_Tag"] * 2))
        self.assertIn("Top issue tag, same as last year", label(["A_Tag"] * 2, ["A_Tag"] * 2))
        out = label(["A_Tag"] * 2 + ["B_Tag"] * 2, ["B_Tag"] * 3)                # tie flip: neutral label
        self.assertNotIn("New #1", out)
        self.assertNotIn("same as last year", out)
        self.assertIn("Top issue tag<", out)


class IntervalTests(unittest.TestCase):
    """Card 2: 'one ticket every X' from 24/7 elapsed time."""

    def test_format_boundaries(self):
        f = wrapped.fmt_interval
        self.assertIsNone(f(None))
        self.assertIsNone(f(0))
        self.assertEqual(f(0.001), "minute")            # min 1 minute
        self.assertEqual(f(1 / 60), "minute")
        self.assertEqual(f(0.2), "12 minutes")
        self.assertEqual(f(0.9), "54 minutes")
        self.assertEqual(f(0.9999), "hour")             # rounds up to an hour, never "60 minutes"
        self.assertEqual(f(1), "hour")
        self.assertEqual(f(2), "2 hours")               # ".0" dropped
        self.assertEqual(f(3.5), "3.5 hours")
        self.assertEqual(f(23.96), "day")               # 24.0 hours -> days
        self.assertEqual(f(24), "day")
        self.assertEqual(f(36), "1.5 days")
        self.assertEqual(f(48), "2 days")
        self.assertEqual(f(73 * 24), "73 days")

    def test_completed_year_uses_the_whole_year(self):
        issues = [fx.issue(f"T{n}", "2025-03-03T10:00:00.000+0000") for n in range(730)]
        s = compute(issues)                              # 2025: 365 days = 8760 h
        self.assertEqual(s["period_days"], 365)
        self.assertAlmostEqual(s["ticket_interval"]["hours"], 12.0)
        self.assertEqual(s["ticket_interval"]["label"], "12 hours")
        self.assertIn("one ticket every <b>12 hours</b>", wrapped.card_total(s))

    def test_leap_year_has_366_days(self):
        s = compute([fx.issue("a", "2024-03-03T10:00:00.000+0000")], year=2024, today=date(2025, 1, 5))
        self.assertEqual(s["period_days"], 366)

    def test_partial_year_stops_at_today_inclusive(self):
        issues = [fx.issue(f"T{n}", "2026-01-02T10:00:00.000+0000") for n in range(10)]
        s = compute(issues, year=2026, today=date(2026, 1, 10))   # Jan 1..10 = 10 days
        self.assertEqual(s["period_days"], 10)
        self.assertAlmostEqual(s["ticket_interval"]["hours"], 24.0)
        self.assertIn("one ticket every <b>day</b>", wrapped.card_total(s))

    def test_minutes_and_fractional_hours_on_the_card(self):
        busy = [fx.issue(f"T{n}", "2026-01-01T10:00:00.000+0000") for n in range(240)]
        s = compute(busy, year=2026, today=date(2026, 1, 1))      # 24 h / 240 = 6 min
        self.assertEqual(s["ticket_interval"]["label"], "6 minutes")
        s = compute(busy[:7], year=2026, today=date(2026, 1, 1))  # 24 h / 7 = 3.43 h
        self.assertEqual(s["ticket_interval"]["label"], "3.4 hours")

    def test_no_tickets_has_no_interval_and_the_card_survives(self):
        s = compute([])
        self.assertIsNone(s["ticket_interval"]["hours"])
        self.assertIsNone(s["ticket_interval"]["label"])
        self.assertNotIn("a month", wrapped.card_total(s))
        self.assertIn("tickets handled in 2025", wrapped.card_total(s))

    def test_the_old_monthly_wording_is_gone_but_the_stat_is_kept(self):
        s = compute(fx.sample_issues())
        self.assertNotIn("a month", wrapped.card_total(s))
        self.assertAlmostEqual(s["avg_per_month"], 5 / 12)
        self.assertIn("one ticket every <b>73 days</b>", wrapped.card_total(s))   # 8760 h / 5


class DayOfChaosTests(unittest.TestCase):
    def day(self, issues, **kw):
        return compute(issues, **kw)["day_of_chaos"]

    def many(self, date_str, n, prefix="D", **kw):
        return [fx.issue(f"{prefix}{date_str}-{i}", f"{date_str}T10:00:00.000+0000", **kw) for i in range(n)]

    def test_picks_the_single_busiest_calendar_day(self):
        issues = (self.many("2025-03-14", 4, squad="DOTS-Alpha", tag="Billing_Issue")
                  + self.many("2025-03-14", 1, squad="DOTS-Alpha", tag="Access_Problem")
                  + self.many("2025-03-14", 1, squad="Growth-Beta", tag="Billing_Issue", prefix="G")
                  + self.many("2025-05-01", 3) + self.many("2025-06-01", 2))
        c = self.day(issues)
        self.assertEqual(c["date"], "2025-03-14")
        self.assertEqual(c["label"], "Friday, 14 March")
        self.assertEqual((c["count"], c["weekday"]), (6, "Friday"))
        self.assertEqual(c["top_tag"], {"name": "Billing Issue", "count": 5})
        self.assertEqual(c["top_squad"], {"name": "DOTS-Alpha", "count": 5})
        self.assertAlmostEqual(c["per_day"], 11 / 365)
        self.assertAlmostEqual(c["ratio"], 6 / (11 / 365))

    def test_ties_go_to_the_earliest_date_regardless_of_input_order(self):
        a, b = self.many("2025-09-02", 2), self.many("2025-02-11", 2, prefix="E")
        self.assertEqual(self.day(a + b)["date"], "2025-02-11")
        self.assertEqual(self.day(b + a)["date"], "2025-02-11")

    def test_day_uses_the_offset_jira_returns(self):
        # 23:30 at -03:00 on 2025-03-31 is April 1st in UTC; same convention as the month bucketing.
        issues = [fx.issue(f"N{n}", "2025-03-31T23:30:00.000-0300") for n in range(2)]
        self.assertEqual(self.day(issues)["date"], "2025-03-31")

    def test_unknown_tag_and_squad_are_omitted_not_shown(self):
        c = self.day(self.many("2025-04-04", 3))               # no squad, no tag -> Unknown
        self.assertIsNone(c["top_tag"])
        self.assertIsNone(c["top_squad"])
        out = wrapped.card_chaos(compute(self.many("2025-04-04", 3)))
        self.assertNotIn("Unknown", out)
        self.assertNotIn("Top tag", out)
        self.assertIn("Friday, 4 April", out)

    def test_unknown_never_wins_over_a_known_name(self):
        issues = self.many("2025-04-04", 3) + self.many("2025-04-04", 1, prefix="K", tag="Real_Tag", squad="Real-Squad")
        c = self.day(issues)
        self.assertEqual(c["top_tag"], {"name": "Real Tag", "count": 1})
        self.assertEqual(c["top_squad"], {"name": "Real-Squad", "count": 1})

    def test_driver_ties_are_alphabetical(self):
        issues = [fx.issue("a", "2025-04-04T10:00:00.000+0000", squad="Zeta", tag="B_Tag"),
                  fx.issue("b", "2025-04-04T11:00:00.000+0000", squad="Alpha", tag="A_Tag")]
        c = self.day(issues)
        self.assertEqual((c["top_squad"]["name"], c["top_tag"]["name"]), ("Alpha", "A Tag"))

    def test_automation_created_tickets_still_count(self):
        issues = [fx.issue(f"B{n}", "2025-04-04T10:00:00.000+0000", reporter=wrapped_bot) for n in range(3)]
        issues += self.many("2025-05-05", 2)
        self.assertEqual(self.day(issues)["count"], 3)

    def test_ratio_wording(self):
        self.assertEqual(wrapped._ratio_text(7.84), "7.8 times a normal day")
        self.assertEqual(wrapped._ratio_text(2.0), "2 times a normal day")
        self.assertEqual(wrapped._ratio_text(1.0), "a day just like any other")
        self.assertEqual(wrapped._ratio_text(None), "")

    def test_card_content_and_weekday_insight(self):
        issues = self.many("2025-03-14", 5, squad="DOTS-Alpha", tag="Billing_Issue") + self.many("2025-03-17", 2)
        out = wrapped.card_chaos(compute(issues))
        self.assertIn("Friday, 14 March", out)
        self.assertIn(">5<", out)                               # hero count
        self.assertIn("times a normal day", out)
        self.assertIn("DOTS-Alpha", out)
        self.assertIn("Billing Issue", out)
        self.assertIn("Fridays are your busiest weekday (5 tickets)", out)

    def test_empty_year_fallback(self):
        s = compute([])
        self.assertIsNone(s["day_of_chaos"])
        self.assertIn("No tickets yet", wrapped.card_chaos(s))

    def test_driver_names_are_escaped(self):
        evil = "<script>alert(1)</script>"
        out = wrapped.card_chaos(compute(self.many("2025-04-04", 2, squad=evil, tag="<img src=x>")))
        self.assertNotIn("<script>", out)
        self.assertNotIn("<img", out)
        self.assertIn("&lt;script&gt;", out)

    def test_fixture_sample(self):
        c = self.day(fx.sample_issues())
        self.assertEqual((c["date"], c["count"]), ("2025-03-03", 1))   # all days tie at 1 -> earliest
        self.assertEqual(c["top_tag"], {"name": "Billing Issue", "count": 1})


wrapped_bot = fx.BOT

DEFAULT_IGNORED = ("Infra SVC Salesforce Dispatcher",)   # service account, not a person
DISPATCHER = fx.user("acc-dispatch", "Infra SVC Salesforce Dispatcher")


def person_issue(key, assignee=None, reporter=None, retained=False, created="2025-05-05T10:00:00.000+0000"):
    return fx.issue(key, created, retained=retained, squad="Sq", assignee=assignee, reporter=reporter)


class PeopleStatsTests(unittest.TestCase):
    def esc(self, issues, **kw):
        return compute(issues, **kw)["escalation_targets"]

    def rep(self, issues, **kw):
        return compute(issues, **kw)["top_reporters"]

    def test_sample_fixture(self):
        s = compute(fx.sample_issues())
        et, tr = s["escalation_targets"], s["top_reporters"]
        self.assertEqual((et["escalated_total"], et["unassigned"], et["ignored"]), (2, 1, 0))
        self.assertEqual([(p["name"], p["count"], p["share"]) for p in et["people"]],
                         [("Robin Fakename", 1, 50)])
        self.assertEqual((tr["tickets"], tr["no_reporter"], tr["app_reporters"]), (5, 1, 1))
        self.assertEqual([(p["name"], p["count"], p["share"]) for p in tr["people"]],
                         [("Ada Testperson", 2, 40), ("Bo Placeholder", 1, 20)])

    def test_escalation_only_counts_escalated_tickets(self):
        issues = [person_issue("a", assignee=fx.ADA, retained=True),
                  person_issue("b", assignee=fx.BO, retained=False),
                  person_issue("c", assignee=fx.BO, retained=False)]
        et = self.esc(issues)
        self.assertEqual(et["escalated_total"], 2)
        self.assertEqual([(p["name"], p["count"], p["share"]) for p in et["people"]], [("Bo Placeholder", 2, 100)])

    def test_unassigned_escalations_are_excluded_but_counted(self):
        issues = [person_issue("a", assignee=fx.ADA), person_issue("b"), person_issue("c")]
        et = self.esc(issues)
        self.assertEqual(et["unassigned"], 2)
        self.assertEqual(et["escalated_total"], 3)
        self.assertEqual(et["people"][0]["share"], 33)          # of ALL escalated tickets

    def test_app_reporters_are_excluded_but_counted(self):
        issues = [person_issue("a", reporter=fx.BOT), person_issue("b", reporter=fx.BOT),
                  person_issue("c", reporter=fx.ADA)]
        tr = self.rep(issues)
        self.assertEqual(tr["app_reporters"], 2)
        self.assertEqual([p["name"] for p in tr["people"]], ["Ada Testperson"])
        self.assertEqual(tr["people"][0]["share"], 33)          # of ALL tickets

    def test_reporters_cover_all_tickets_retained_or_not(self):
        issues = [person_issue("a", reporter=fx.ADA, retained=True),
                  person_issue("b", reporter=fx.ADA, retained=False)]
        self.assertEqual(self.rep(issues)["people"][0]["count"], 2)

    def test_same_display_name_different_accounts_are_not_merged(self):
        twin1 = fx.user("acc-t1", "Sam Duplicate")
        twin2 = fx.user("acc-t2", "Sam Duplicate")
        issues = [person_issue("a", reporter=twin1), person_issue("b", reporter=twin1),
                  person_issue("c", reporter=twin2)]
        people = self.rep(issues)["people"]
        self.assertEqual([(p["id"], p["name"], p["count"]) for p in people],
                         [("acc-t1", "Sam Duplicate", 2), ("acc-t2", "Sam Duplicate", 1)])

    def test_same_account_with_two_display_names_is_one_person(self):
        renamed = fx.user("acc-ada", "Ada Renamed")
        issues = [person_issue("a", reporter=fx.ADA), person_issue("b", reporter=renamed)]
        people = self.rep(issues)["people"]
        self.assertEqual(len(people), 1)
        self.assertEqual(people[0]["count"], 2)

    def test_ties_are_deterministic_count_desc_then_name_asc(self):
        zed, amy, mid = fx.user("z", "Zed Fake"), fx.user("a", "Amy Fake"), fx.user("m", "Mid Fake")
        issues = [person_issue("1", reporter=zed), person_issue("2", reporter=amy),
                  person_issue("3", reporter=mid), person_issue("4", reporter=mid)]
        a = [p["name"] for p in self.rep(issues)["people"]]
        b = [p["name"] for p in self.rep(list(reversed(issues)))["people"]]
        self.assertEqual(a, ["Mid Fake", "Amy Fake", "Zed Fake"])
        self.assertEqual(a, b)

    def test_top_five_only(self):
        issues = [person_issue(str(n), reporter=fx.user(f"id{n}", f"Person {n:02d}")) for n in range(8)]
        self.assertEqual(len(self.rep(issues)["people"]), wrapped.TOP_PEOPLE)

    def test_ignored_people_are_excluded_case_insensitively_from_both_rankings(self):
        issues = [person_issue("a", assignee=fx.ROBIN, reporter=fx.ADA),
                  person_issue("b", assignee=fx.BO, reporter=fx.BO)]
        with mock.patch.object(wrapped, "IGNORED_PEOPLE", ("robin FAKENAME", "ada testperson")):
            s = compute(issues)
        self.assertEqual([p["name"] for p in s["escalation_targets"]["people"]], ["Bo Placeholder"])
        self.assertEqual(s["escalation_targets"]["ignored"], 1)
        self.assertEqual([p["name"] for p in s["top_reporters"]["people"]], ["Bo Placeholder"])
        self.assertEqual(s["top_reporters"]["ignored"], 1)
        self.assertEqual(wrapped.IGNORED_PEOPLE, DEFAULT_IGNORED)  # patching is undone

    def test_default_ignored_people_is_the_salesforce_dispatcher(self):
        self.assertEqual(wrapped.IGNORED_PEOPLE, DEFAULT_IGNORED)

    def test_dispatcher_is_excluded_from_both_rankings_in_any_case_or_spacing(self):
        variants = [fx.user("d1", "infra svc salesforce dispatcher"),
                    fx.user("d2", "  INFRA   SVC Salesforce   Dispatcher "),
                    DISPATCHER]
        issues = [person_issue(f"d{n}", assignee=v, reporter=v) for n, v in enumerate(variants)]
        issues += [person_issue("a", assignee=fx.ADA, reporter=fx.ADA)]
        s = compute(issues)
        for ranking in (s["escalation_targets"]["people"], s["top_reporters"]["people"]):
            self.assertEqual([p["name"] for p in ranking], ["Ada Testperson"])
        self.assertEqual(s["escalation_targets"]["ignored"], 3)
        self.assertEqual(s["top_reporters"]["ignored"], 3)
        # not double counted as unassigned / no reporter / app account
        self.assertEqual(s["escalation_targets"]["unassigned"], 0)
        self.assertEqual(s["top_reporters"]["no_reporter"], 0)
        self.assertEqual(s["top_reporters"]["app_reporters"], 0)
        # still part of the denominators: Ada is 1 of 4 tickets
        self.assertEqual(s["top_reporters"]["people"][0]["share"], 25)

    def test_true_number_one_shows_when_the_dispatcher_would_have_won(self):
        issues = [person_issue(f"d{n}", reporter=DISPATCHER) for n in range(5)]
        issues += [person_issue("a", reporter=fx.ADA), person_issue("a2", reporter=fx.ADA),
                   person_issue("b", reporter=fx.BO)]
        top = self.rep(issues)["people"]
        self.assertEqual([(p["name"], p["count"]) for p in top], [("Ada Testperson", 2), ("Bo Placeholder", 1)])
        with mock.patch.object(wrapped, "IGNORED_PEOPLE", ()):          # without the ignore list
            self.assertEqual(self.rep(issues)["people"][0]["name"], DISPATCHER["displayName"])

    def test_app_and_ignored_exclusions_are_not_double_counted(self):
        app_dispatcher = fx.user("acc-d-app", "Infra SVC Salesforce Dispatcher", app=True)
        issues = [person_issue("1", reporter=app_dispatcher),     # both app AND ignored -> app only
                  person_issue("2", reporter=DISPATCHER),         # ignored only
                  person_issue("3", reporter=fx.BOT),             # app only
                  person_issue("4", reporter=fx.ADA)]
        tr = self.rep(issues)
        self.assertEqual((tr["app_reporters"], tr["ignored"], tr["no_reporter"]), (2, 1, 0))
        self.assertEqual(tr["app_reporters"] + tr["ignored"] + sum(p["count"] for p in tr["people"]), 4)

    def test_reporter_footnote_counts_automation_tickets_without_naming_the_account(self):
        issues = [person_issue("1", reporter=DISPATCHER), person_issue("2", reporter=DISPATCHER),
                  person_issue("3", reporter=fx.BOT), person_issue("4", reporter=fx.ADA)]
        out = wrapped.card_top_reporter(compute(issues))
        self.assertIn("3 automation tickets not ranked", out)
        self.assertNotIn("Dispatcher", out)
        self.assertNotIn("Fake Automation", out)

    def test_escalation_footnote_counts_ignored_assignees(self):
        issues = [person_issue("1", assignee=DISPATCHER), person_issue("2", assignee=fx.ADA),
                  person_issue("3")]
        out = wrapped.card_escalation_target(compute(issues))
        self.assertIn("1 automation ticket not ranked", out)
        self.assertIn("1 escalated ticket with no assignee not ranked", out)
        self.assertNotIn("Dispatcher", out)

    def test_app_assignees_are_not_escalation_partners(self):
        bot = fx.user("acc-bot2", "Fake Dispatch Bot", app=True)
        issues = [person_issue("1", assignee=bot), person_issue("2", assignee=bot),
                  person_issue("3", assignee=fx.ADA)]
        et = self.esc(issues)
        self.assertEqual([p["name"] for p in et["people"]], ["Ada Testperson"])
        self.assertEqual((et["app_assignees"], et["unassigned"], et["ignored"]), (2, 0, 0))
        self.assertEqual(et["people"][0]["share"], 33)            # of ALL escalated tickets
        out = wrapped.card_escalation_target(compute(issues))
        self.assertIn("2 automation tickets not ranked", out)
        self.assertNotIn("Fake Dispatch Bot", out)

    def test_all_escalations_ignored_or_app_fallback_has_no_zero_counts(self):
        bot = fx.user("acc-bot3", "Fake Dispatch Bot", app=True)
        issues = [person_issue("1", assignee=bot), person_issue("2", assignee=DISPATCHER)]
        s = compute(issues)
        out = wrapped.card_escalation_target(s)
        self.assertEqual(s["escalation_targets"]["people"], [])
        self.assertIn("No named assignee on escalations", out)
        self.assertIn("None of the 2 escalated tickets went to a named person", out)
        self.assertNotIn("0 escalated", out)
        self.assertNotIn("had no assignee yet", out)

    def test_blank_or_whitespace_names_are_unnamed_not_ranked_by_id(self):
        blank = {"accountId": "acc-secret-id-123", "displayName": "   \n  ", "accountType": "atlassian"}
        issues = [person_issue("1", assignee=blank, reporter=blank),
                  person_issue("2", assignee=fx.ADA, reporter=fx.ADA)]
        s = compute(issues)
        self.assertEqual(s["escalation_targets"]["unassigned"], 1)
        self.assertEqual(s["top_reporters"]["no_reporter"], 1)
        for card in (wrapped.card_escalation_target(s), wrapped.card_top_reporter(s)):
            self.assertNotIn("acc-secret-id-123", card)

    def test_names_with_newlines_are_collapsed_to_one_line(self):
        messy = fx.user("acc-messy", "Casey\n\n  Madeup\r\nPerson ")
        s = compute([person_issue("1", assignee=messy, reporter=messy)])
        self.assertEqual(s["top_reporters"]["people"][0]["name"], "Casey Madeup Person")
        for card in (wrapped.card_escalation_target(s), wrapped.card_top_reporter(s)):
            self.assertNotIn("\n", card)
            self.assertIn("Casey Madeup Person", card)

    def test_wrapped_person_requires_a_name(self):
        acc = dict(fx.ACC, get_reporter=lambda i: {"id": "only-an-id", "name": "  ", "is_app": False})
        s = wrapped.compute_wrapped([person_issue("1")], fx.YEAR, acc, today=fx.TODAY)
        self.assertEqual(s["top_reporters"]["no_reporter"], 1)
        self.assertEqual(s["top_reporters"]["people"], [])

    def test_no_escalations_and_no_reporter_data_fall_back_gracefully(self):
        issues = [person_issue("a", retained=True)]             # nobody assigned, no reporter
        s = compute(issues)
        self.assertEqual(s["escalation_targets"]["escalated_total"], 0)
        self.assertEqual(s["escalation_targets"]["people"], [])
        self.assertEqual(s["top_reporters"]["no_reporter"], 1)
        self.assertEqual(s["top_reporters"]["people"], [])
        self.assertIn("No escalations", wrapped.card_escalation_target(s))
        self.assertIn("No named reporters", wrapped.card_top_reporter(s))

    def test_all_escalations_unassigned_fallback(self):
        s = compute([person_issue("a"), person_issue("b")])
        out = wrapped.card_escalation_target(s)
        self.assertIn("No named assignee", out)
        self.assertIn("None of the 2 escalated tickets went to a named person", out)
        self.assertNotIn("0 escalated", out)

    def test_missing_accessors_do_not_raise(self):
        acc = {k: v for k, v in fx.ACC.items() if k not in ("get_assignee", "get_reporter")}
        s = wrapped.compute_wrapped(fx.sample_issues(), fx.YEAR, acc, today=fx.TODAY)
        self.assertFalse(s["escalation_targets"]["available"])
        self.assertFalse(s["top_reporters"]["available"])
        self.assertEqual(s["escalation_targets"]["people"], [])
        self.assertIn("No assignee data", wrapped.card_escalation_target(s))
        self.assertIn("No reporter data", wrapped.card_top_reporter(s))
        self.assertEqual(s["total"], 5)                          # rest of the stats unaffected

    def test_card_content_and_footnotes(self):
        s = compute(fx.sample_issues())
        a, b = wrapped.card_escalation_target(s), wrapped.card_top_reporter(s)
        self.assertIn("Robin Fakename", a)
        self.assertIn("most-called escalation partner", a)
        self.assertIn("1 escalated ticket with no assignee not ranked", a)
        self.assertIn("Ada Testperson", b)
        self.assertIn("keeps the queue interesting", b)
        self.assertIn("1 automation ticket not ranked", b)
        self.assertIn("1 ticket with no reporter not ranked", b)
        self.assertIn("Bo Placeholder", b)                       # rank 2 row

    def test_long_names_are_clamped_not_truncated_in_html(self):
        long = fx.user("acc-long", "Extraordinarily Long Fake Display Name " * 3)
        out = wrapped.card_top_reporter(compute([person_issue("a", reporter=long)]))
        self.assertIn(long["displayName"].strip(), out)          # full name in the HTML
        self.assertIn("wr-clamp2", out)                          # CSS clamps it to two lines

    def test_malicious_display_names_are_escaped(self):
        evil = fx.user("acc-x", "<script>alert(1)</script>")
        evil2 = fx.user("acc-y", '"><img src=x onerror=alert(1)>')
        s = compute([person_issue("a", assignee=evil, reporter=evil),
                     person_issue("b", assignee=evil2, reporter=evil2)])
        for out in (wrapped.card_escalation_target(s), wrapped.card_top_reporter(s)):
            self.assertNotIn("<script>", out)
            self.assertNotIn("<img", out)
        self.assertIn("&lt;script&gt;", wrapped.card_top_reporter(s))
        self.assertIn("&lt;img", wrapped.card_top_reporter(s))


def award_issue(key, assignee, created="2025-05-05T10:00:00.000+0000",
                resolved="2025-05-05T12:00:00.000+0000", retained=True):
    return fx.issue(key, created, resolved, done=bool(resolved), retained=retained,
                    squad="Sq", assignee=assignee)


def many_awards(prefix, assignee, n, **kw):
    return [award_issue(f"{prefix}{i}", assignee, **kw) for i in range(n)]


class AwardsTests(unittest.TestCase):
    def aw(self, issues, **kw):
        return compute(issues, **kw)["awards"]

    def test_sample_fixture(self):
        a = self.aw(fx.sample_issues())
        self.assertTrue(a["has_winner"])
        w = a["most_resolved"]                       # Ada (C) and Bo (A) tie at 1 -> name order
        self.assertEqual((w["name"], w["value"], w["label"]), ("Ada Testperson", 1, "1 ticket"))
        self.assertEqual(w["runner_up"], {"name": "Bo Placeholder", "label": "1 ticket"})
        self.assertIsNone(a["fastest"])              # nobody has 20 resolved tickets
        self.assertIsNone(a["friday"])

    def test_most_resolved_counts_only_retained_resolved_in_the_year_by_assignee(self):
        issues = (many_awards("a", fx.ADA, 3)
                  + many_awards("b", fx.BO, 2)
                  + many_awards("esc", fx.BO, 5, retained=False)                 # escalated: not N2's
                  + many_awards("open", fx.BO, 5, resolved=None)                  # not resolved
                  + many_awards("late", fx.BO, 5, resolved="2026-01-03T10:00:00.000+0000"))  # resolved next year
        a = self.aw(issues)
        self.assertEqual((a["most_resolved"]["name"], a["most_resolved"]["value"]), ("Ada Testperson", 3))
        self.assertEqual(a["most_resolved"]["runner_up"], {"name": "Bo Placeholder", "label": "2 tickets"})

    def test_unassigned_app_and_ignored_assignees_are_not_candidates(self):
        issues = (many_awards("u", None, 9) + many_awards("bot", fx.BOT, 8)
                  + many_awards("d", DISPATCHER, 7) + many_awards("a", fx.ADA, 1))
        a = self.aw(issues)
        self.assertEqual(a["most_resolved"]["name"], "Ada Testperson")
        self.assertIsNone(a["most_resolved"]["runner_up"])
        blob = wrapped.card_awards(compute(issues))
        for hidden in ("Fake Automation", "Dispatcher"):
            self.assertNotIn(hidden, blob)

    def test_same_display_name_different_accounts_stay_separate(self):
        t1, t2 = fx.user("t1", "Sam Duplicate"), fx.user("t2", "Sam Duplicate")
        a = self.aw(many_awards("x", t1, 2) + many_awards("y", t2, 1))
        self.assertEqual((a["most_resolved"]["id"], a["most_resolved"]["value"]), ("t1", 2))
        self.assertEqual(a["most_resolved"]["runner_up"]["label"], "1 ticket")

    def test_ties_are_deterministic_regardless_of_input_order(self):
        zed, amy = fx.user("z", "Zed Fake"), fx.user("a", "amy Fake")
        issues = many_awards("z", zed, 2) + many_awards("a", amy, 2)
        a1, a2 = self.aw(issues), self.aw(list(reversed(issues)))
        self.assertEqual(a1, a2)
        self.assertEqual(a1["most_resolved"]["name"], "amy Fake")             # casefolded name order
        same = [fx.user("id-b", "Sam Same"), fx.user("id-a", "Sam Same")]
        w = self.aw(many_awards("p", same[0], 1) + many_awards("q", same[1], 1))["most_resolved"]
        self.assertEqual(w["id"], "id-a")                                    # then the account id

    def test_fastest_needs_the_minimum_number_of_resolved_tickets(self):
        self.assertEqual(wrapped.MIN_AWARD_TICKETS, 20)
        quick = many_awards("q", fx.ADA, 19, resolved="2025-05-05T10:30:00.000+0000")       # 19: not enough
        slow = many_awards("s", fx.BO, 20, resolved="2025-05-06T10:00:00.000+0000")         # 24 h, 20 tickets
        a = self.aw(quick + slow)
        self.assertEqual(a["fastest"]["name"], "Bo Placeholder")
        self.assertEqual((a["fastest"]["value"], a["fastest"]["n"]), (24, 20))
        self.assertEqual(a["fastest"]["label"], "1.0d median")
        self.assertIsNone(a["fastest"]["runner_up"])
        self.assertEqual(a["most_resolved"]["name"], "Bo Placeholder")     # 20 vs 19
        one_more = many_awards("q2", fx.ADA, 1, resolved="2025-05-05T10:30:00.000+0000")
        self.assertEqual(self.aw(quick + slow + one_more)["fastest"]["name"], "Ada Testperson")

    def test_fastest_uses_the_median_and_ignores_negative_times(self):
        # 10 instant fixes + 10 slow ones: median is between them; one negative ticket is ignored
        mixed = (many_awards("f", fx.ADA, 10, resolved="2025-05-05T11:00:00.000+0000")
                 + many_awards("s", fx.ADA, 10, resolved="2025-05-05T21:00:00.000+0000")
                 + many_awards("n", fx.ADA, 1, resolved="2025-05-04T10:00:00.000+0000"))      # resolved BEFORE created
        w = self.aw(mixed)["fastest"]
        self.assertEqual((w["value"], w["n"]), (6.0, 20))                   # median of 1h x10 and 11h x10

    def test_fastest_runner_up_and_min_is_patchable(self):
        issues = (many_awards("a", fx.ADA, 3, resolved="2025-05-05T11:00:00.000+0000")
                  + many_awards("b", fx.BO, 3, resolved="2025-05-05T15:00:00.000+0000"))
        with mock.patch.object(wrapped, "MIN_AWARD_TICKETS", 3):
            w = self.aw(issues)["fastest"]
        self.assertEqual(w["name"], "Ada Testperson")
        self.assertEqual(w["runner_up"], {"name": "Bo Placeholder", "label": "5h median"})
        self.assertEqual(wrapped.MIN_AWARD_TICKETS, 20)

    def test_friday_afternoon_survivor_definition(self):
        fri_3pm = "2025-03-14T15:00:00.000-0300"      # a Friday, exactly 15:00 in the ticket's own offset
        issues = (many_awards("a", fx.ADA, 2, created=fri_3pm, resolved="2025-03-17T10:00:00.000-0300")
                  + many_awards("b", fx.BO, 3, created="2025-03-14T14:59:00.000-0300",          # a minute early
                                resolved="2025-03-17T10:00:00.000-0300")
                  + many_awards("c", fx.BO, 3, created="2025-03-15T18:00:00.000-0300",          # Saturday
                                resolved="2025-03-17T10:00:00.000-0300")
                  + many_awards("d", fx.BO, 3, created="2025-03-14T18:00:00.000-0300", resolved=None)   # not resolved
                  + many_awards("e", fx.BO, 3, created="2025-03-14T18:00:00.000-0300", retained=False,
                                resolved="2025-03-17T10:00:00.000-0300"))                        # escalated
        a = self.aw(issues)
        self.assertEqual((a["friday"]["name"], a["friday"]["value"]), ("Ada Testperson", 2))
        self.assertIsNone(a["friday"]["runner_up"])

    def test_friday_uses_the_offset_jira_returns(self):
        # 22:00 on Friday at -03:00 is already Saturday 01:00 in UTC: it still counts as Friday afternoon.
        t = many_awards("a", fx.ADA, 1, created="2025-03-14T22:00:00.000-0300", resolved="2025-03-17T10:00:00.000-0300")
        self.assertEqual(self.aw(t)["friday"]["value"], 1)
        # 16:00 on Friday at +0000 is fine; 01:00 Friday does not count
        early = many_awards("b", fx.BO, 1, created="2025-03-14T01:00:00.000+0000", resolved="2025-03-17T10:00:00.000+0000")
        self.assertIsNone(self.aw(early)["friday"])

    def test_no_winner_at_all(self):
        a = self.aw([fx.issue("x", "2025-05-05T10:00:00.000+0000", retained=True, squad="S")])   # nobody assigned
        self.assertFalse(a["has_winner"])
        self.assertTrue(a["available"])
        s = compute([award_issue("x", None)])
        self.assertNotIn("awards", wrapped.card_sequence(s))

    def test_missing_assignee_accessor_skips_the_card(self):
        acc = {k: v for k, v in fx.ACC.items() if k != "get_assignee"}
        s = wrapped.compute_wrapped(fx.sample_issues(), fx.YEAR, acc, today=fx.TODAY)
        self.assertFalse(s["awards"]["available"])
        self.assertNotIn("awards", wrapped.card_sequence(s))

    def test_card_with_all_three_winners(self):
        issues = (many_awards("a", fx.ADA, 20, created="2025-03-14T16:00:00.000-0300",
                              resolved="2025-03-14T17:00:00.000-0300")
                  + many_awards("b", fx.BO, 5))
        out = wrapped.card_awards(compute(issues))
        self.assertEqual(out.count("\U0001F3C6"), 3)                           # a trophy per tile
        for title in ("Most tickets resolved", "Fastest resolver", "Friday-afternoon survivor"):
            self.assertIn(title, out)
        self.assertIn("Ada Testperson", out)
        self.assertIn("20 tickets", out)
        self.assertIn("1h median", out)
        self.assertIn("Runner-up: Bo Placeholder (5 tickets)", out)
        self.assertIn("The N2 awards", out)

    def test_footnote_documents_the_definitions(self):
        out = wrapped.card_awards(compute(many_awards("a", fx.ADA, 1)))
        self.assertIn("assignee of tickets N2 retained that were created and resolved in 2025", out)
        self.assertIn("20+ tickets", out)
        self.assertIn("created on a Friday at or after 15:00", out)

    def test_tile_without_a_winner_has_a_graceful_state(self):
        out = wrapped.card_awards(compute(many_awards("a", fx.ADA, 2)))
        self.assertIn("Not enough data", out)                               # fastest needs 20
        self.assertIn("Needs 20+ resolved tickets", out)
        self.assertIn("No winner yet", out)                                 # friday
        self.assertIn("wr-award-empty", out)
        self.assertNotIn("None", out)

    def test_names_are_escaped_and_single_line(self):
        evil = fx.user("e", "<script>alert(1)</script>\n\nBo *x*")
        out = wrapped.card_awards(compute(many_awards("a", evil, 2) + many_awards("b", fx.ADA, 1)))
        self.assertNotIn("<script>", out)
        self.assertIn("&lt;script&gt;", out)
        self.assertNotIn("\n", out)

    def test_card_is_after_day_of_chaos_in_the_order(self):
        order = wrapped.CARD_ORDER
        self.assertEqual(order.index("awards"), order.index("chaos") + 1)


class PresentationAssetsTests(unittest.TestCase):
    """JS cannot run here, so assert on the script's content and the CSS strings."""

    def test_keys_js_maps_expected_keys(self):
        js = wrapped.KEYS_JS
        for key in ("ArrowRight", "ArrowDown", "PageDown", "Enter", '" "',
                    "ArrowLeft", "ArrowUp", "PageUp", "Escape"):
            self.assertIn(key, js)

    def test_keys_js_targets_the_story_buttons(self):
        js = wrapped.KEYS_JS
        for key in ("wrapped_next", "wrapped_back", "wrapped_exit_present"):
            self.assertIn(key, js)
        self.assertIn("st-key-", js)                 # preferred lookup
        self.assertIn("textContent", js)             # text fallback

    def test_keys_js_dedupes_and_guards(self):
        js = wrapped.KEYS_JS
        self.assertIn("parent.__wrappedKeys", js)
        self.assertEqual(js.count("removeEventListener"), 3)   # keydown + keyup + click
        self.assertEqual(js.count("addEventListener"), 3)
        self.assertIn('".wr-card"', js)              # inert once the story is gone
        for guard in ("ctrlKey", "metaKey", "altKey", "isContentEditable", "textarea", "select"):
            self.assertIn(guard, js)
        self.assertIn("preventDefault", js)
        self.assertIn("stopPropagation", js)
        self.assertIn("blur()", js)
        self.assertIn("keyup", js)
        self.assertIn("e.repeat", js)

    def test_keys_js_is_wrapped_in_try_catch(self):
        js = wrapped.KEYS_JS
        self.assertTrue(js.lstrip().startswith("<script>") and js.rstrip().endswith("</script>"))
        self.assertGreaterEqual(js.count("catch (err)"), 3)

    def test_present_css_hides_chrome_and_scales_up(self):
        css = wrapped.present_css()
        for sel in ('[data-testid="stSidebar"]', '[data-testid="stSidebarCollapsedControl"]',
                    '[data-testid="collapsedControl"]', "header", '[data-testid="stToolbar"]',
                    '[data-testid="stMainBlockContainer"]', ".block-container"):
            self.assertIn(sel, css)
        self.assertIn("display: none", css)
        self.assertIn("min(1560px, 97vw)", css)
        self.assertIn("max-width: 760px", wrapped.story_css())     # normal story width unchanged
        self.assertIn("100vh", css)
        self.assertIn("clamp(", css)
        self.assertIn("@keyframes wr-hint", css)
        self.assertEqual(css.count("<style>"), css.count("</style>"))

    def test_present_css_layout_budget(self):
        # Guards the numbers measured in headless Chrome (1920x1080, 1366x768,
        # 1280x720); it does NOT prove rendering. If you change the reserve,
        # re-measure in a browser: card + controls row must fit the viewport.
        css = wrapped.present_css()
        self.assertEqual(wrapped.PRESENT_RESERVE_PX, 128)
        self.assertIn("height: calc(100vh - 128px)", css)
        self.assertIn("box-sizing: border-box", css)
        self.assertIn("@media (max-height: 960px)", css)
        self.assertEqual(wrapped.PRESENT_SHORT_VIEWPORT_PX, 960)
        self.assertIn("grid-template-columns: repeat(3, 1fr)", css)   # compact recap grid
        self.assertIn("@media (min-height: 1200px) and (min-width: 2200px)", css)   # 2560x1440 scale-up
        self.assertIn("-webkit-line-clamp: 2", css)                   # long names can't blow up tiles
        self.assertIn('[data-testid="stVerticalBlock"] { gap: 8px', css)
        self.assertEqual(css.count("{"), css.count("}"))               # balanced braces

    def test_keys_js_leaves_enter_and_space_to_focused_buttons(self):
        js = wrapped.KEYS_JS
        # String-level only: this checks the script TEXT. The behaviour was
        # verified separately by driving real input events in headless Chrome.
        self.assertIn("function isButton", js)
        self.assertIn("function keyboardFocusedButton", js)
        self.assertIn('e.key === "Enter"', js)
        self.assertIn("keyboardFocusedButton(doc.activeElement)", js)
        # the button guard must come before the key -> action mapping
        self.assertLess(js.index("keyboardFocusedButton(doc.activeElement)"),
                        js.index('if (NEXT[e.key]) return "next"'))

    def test_keys_js_defers_only_for_keyboard_focus_and_blurs_after_mouse(self):
        # String-level only (JS is not executed here).
        js = wrapped.KEYS_JS
        self.assertIn(':focus-visible', js)                      # keyboard focus only
        self.assertIn("catch (err) {\n        return false;", js)  # unsupported -> treat as mouse focus
        self.assertIn("isButton(el) && el.matches", js)
        self.assertIn("e.detail", js)                            # real mouse click
        self.assertIn(".blur()", js)
        self.assertIn('addEventListener("click"', js)
        self.assertIn('removeEventListener("click"', js)         # click listener is deduped too
        self.assertEqual(js.count("removeEventListener"), 3)
        self.assertEqual(js.count("addEventListener"), 3)

    def test_hint_text(self):
        self.assertIn("Esc to exit", wrapped.HINT_HTML)
        self.assertIn("Space", wrapped.HINT_HTML)


if __name__ == "__main__":
    unittest.main()
