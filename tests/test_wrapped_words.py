"""Tests for the "Your year in words" card: tokenizer, filters, privacy guard, card HTML."""

import unittest
from unittest import mock

import wrapped_fixtures as fx
import wrapped
import wrapped_words as ww

try:
    from markdown_it import MarkdownIt
except Exception:
    MarkdownIt = None


def wrapped_words_min():
    return ww.MIN_WORDS_TO_SHOW


def compute(issues, **kw):
    return wrapped.compute_wrapped(issues, fx.YEAR, fx.ACC, today=fx.TODAY, **kw)


def docs(*summaries):
    """Document frequency of a list of summaries."""
    df = {}
    for text in summaries:
        for w in ww.tokenize(text):
            df[w] = df.get(w, 0) + 1
    return df


def tickets(word, n, others=0):
    return [f"{word} ticket" for _ in range(n)] + ["other" for _ in range(others)]


class TokenizerTests(unittest.TestCase):
    def test_lowercases_and_returns_distinct_words(self):
        self.assertEqual(ww.tokenize("Refund REFUND refund Invoice"), {"refund", "invoice"})

    def test_stop_words_in_three_languages_are_dropped(self):
        en = ww.tokenize("the customer and the partner are with this problem")
        pt = ww.tokenize("o cliente não consegue acessar para fazer como antes")
        es = ww.tokenize("el cliente pero donde sobre para hacer según también")
        self.assertEqual(en, {"customer", "partner", "problem"})
        self.assertIn("cliente", pt)
        self.assertIn("consegue", pt)
        self.assertIn("acessar", pt)
        for stop in ("não", "para", "como", "antes"):
            self.assertNotIn(stop, pt) if stop != "antes" else None
        self.assertEqual(pt & {"não", "para", "como"}, set())
        self.assertEqual(es & {"pero", "donde", "sobre", "para", "según", "también"}, set())
        self.assertIn("cliente", es)

    def test_urls_emails_jira_keys_and_digits_are_removed(self):
        text = ("see https://acme.example/path?x=1 and www.acme.example/x mail jo.fake@corp.example "
                "ABC-123 PROJ2-9 error500 v2 12345 3rd checkout")
        self.assertEqual(ww.tokenize(text), {"see", "mail", "checkout"})

    def test_underscores_and_length_limits(self):
        self.assertEqual(ww.tokenize("go ab abc snake_case " + "x" * 24 + " " + "y" * 25), {"abc", "x" * 24})

    def test_accents_are_kept_and_casefolded(self):
        self.assertEqual(ww.tokenize("Cancelação ÁREA"), {"cancelação", "área"})

    def test_empty_inputs(self):
        for v in (None, "", "   ", 5):
            self.assertIsInstance(ww.tokenize(v), set)
        self.assertEqual(ww.tokenize(None), set())

    def test_possessives_leave_the_bare_word_and_a_dropped_one_letter_s(self):
        # Tokens split at the apostrophe; the stray "s" is dropped by the minimum word length.
        self.assertEqual(ww.tokenize("customer's refund, Partner\u2019s invoice, users' login"),
                         {"customer", "refund", "partner", "invoice", "users", "login"})
        self.assertNotIn("s", ww.tokenize("customer's"))
        self.assertEqual(ww.tokenize("the dog\u2019S bone"), {"dog", "bone"})          # upper-case S too
        # the same split is what lets name parts with an apostrophe match summary words
        self.assertEqual(ww.name_words(["Ada O'Neil"]), {"ada", "neil"})
        self.assertTrue(ww.name_words(["Ada O'Neil"]) & ww.tokenize("escalated to Neil's team"))

    def test_new_portuguese_stop_words(self):
        self.assertEqual(ww.tokenize("pra pro sobre ate cliente"), {"cliente"})

    def test_name_words_split_on_whitespace_dots_hyphens_and_apostrophes(self):
        self.assertEqual(ww.name_words(["Ada  Test-Person", "O'Neil J. Fake", "Al Bo"]),
                         {"ada", "test", "person", "neil", "fake"})                 # parts under 3 chars ignored
        self.assertEqual(ww.name_words(["Jo\u00e3o Fake"]), {"jo\u00e3o", "joao", "fake"})
        self.assertEqual(ww.name_words([]), set())
        self.assertEqual(ww.name_words([None, 5, "Ada Fake"]), {"ada", "fake"})        # None is not "none"

    def test_punctuation_splits_words(self):
        self.assertEqual(ww.tokenize("check-in, (refund)/invoice."), {"check", "refund", "invoice"})


class SelectionTests(unittest.TestCase):
    def test_document_frequency_not_raw_count(self):
        df = docs(*(["refund refund refund refund refund refund"] + ["invoice"] * 5))
        self.assertEqual(df["refund"], 1)            # six mentions, one ticket
        self.assertEqual(df["invoice"], 5)
        self.assertEqual(ww.select_words(df, 100), [("invoice", 5)])

    def test_floor_of_five_tickets(self):
        n = 100
        self.assertEqual(ww.doc_frequency_bounds(n)[0], 5)
        self.assertEqual(ww.select_words({"four": 4, "five": 5}, n), [("five", 5)])

    def test_share_of_a_big_year_beats_the_floor(self):
        self.assertEqual(ww.doc_frequency_bounds(10000)[0], 10)        # 0.1% of 10k
        self.assertEqual(ww.doc_frequency_bounds(12345)[0], 13)        # rounded up
        self.assertEqual(ww.select_words({"nine": 9, "ten": 10}, 10000), [("ten", 10)])

    def test_boilerplate_over_forty_percent_is_dropped(self):
        df = {"template": 41, "limit": 40, "normal": 10}
        self.assertEqual(ww.select_words(df, 100), [("limit", 40), ("normal", 10)])

    def test_blocklist_is_case_insensitive(self):
        df = {"refund": 20, "invoice": 10}
        self.assertEqual(ww.select_words(df, 100, blocklist=("REFUND",)), [("invoice", 10)])

    def test_top_cap_and_deterministic_order(self):
        df = {f"w{i:02d}x": 10 for i in range(45)}
        top = ww.select_words(df, 100)
        self.assertEqual(len(top), ww.TOP_WORDS)
        self.assertEqual([w for w, _ in top], sorted(w for w in df)[:ww.TOP_WORDS])   # ties: by word
        self.assertEqual(top, ww.select_words(dict(reversed(list(df.items()))), 100))

    def test_most_frequent_first(self):
        top = ww.select_words({"aaa": 6, "zzz": 9, "mmm": 7}, 100)
        self.assertEqual([w for w, _ in top], ["zzz", "mmm", "aaa"])


class ComputeWordsTests(unittest.TestCase):
    def test_fixture_end_to_end(self):
        w = compute(fx.word_issues())["words"]
        self.assertTrue(w["available"])
        self.assertEqual(w["tickets"], 100)
        words = {x["word"]: x["count"] for x in w["top"]}
        self.assertEqual(len(words), 17)                                  # 10 topics + 7 areas
        self.assertEqual(words["refund"], 10)
        self.assertEqual(words["mobile"], 15)                             # i % 7 == 0 -> 15 of 100
        for boiler in ("issue", "customer"):
            self.assertNotIn(boiler, words)                               # in 100% of tickets
        self.assertEqual(w["top"][0], {"word": "desktop", "count": 15})   # ties with "mobile": by word

    def test_pii_guard_a_name_in_one_ticket_never_surfaces(self):
        s = compute(fx.word_issues())
        shown = {x["word"] for x in s["words"]["top"]}
        for name in ("zorblax", "quentin"):                               # 1 and 4 tickets: below 5
            self.assertNotIn(name, shown)
        html_ = wrapped.card_words(s)
        for name in ("Zorblax", "zorblax", "Quentin", "quentin"):
            self.assertNotIn(name, html_)
        # ... and it surfaces once five tickets mention it (the documented floor)
        more = fx.word_issues() + [fx.issue(f"Q{n}", "2025-05-05T10:00:00.000+0000", summary="Quentin again")
                                   for n in range(5)]
        self.assertIn("quentin", {x["word"] for x in compute(more)["words"]["top"]})

    def test_a_colleagues_name_never_appears_even_when_it_is_in_many_summaries(self):
        ada = fx.user("acc-ada", "Ada Testperson")
        bo = fx.user("acc-bo", "Bo Placeholder-Fakename")
        named = [fx.issue(f"N{n}", "2025-05-05T10:00:00.000+0000", reporter=ada, assignee=bo,
                          summary="Escalated to Ada Testperson per Placeholder fakename's request")
                 for n in range(10)]
        base = [fx.issue(f"B{n}", "2025-05-06T10:00:00.000+0000", summary=["refund", "invoice", "login"][n % 3])
                for n in range(30)]
        s = compute(named + base)
        shown = {x["word"] for x in s["words"]["top"]}
        self.assertIn("refund", shown)
        for part in ("ada", "testperson", "placeholder", "fakename"):
            self.assertNotIn(part, shown)
        # without the person data the same words would have surfaced (so the guard is what hides them)
        anonymous = [fx.issue(f"A{n}", "2025-05-05T10:00:00.000+0000", summary=i["fields"]["summary"])
                     for n, i in enumerate(named)]
        self.assertIn("testperson", {x["word"] for x in compute(anonymous + base)["words"]["top"]})
        for part in ("Ada", "Testperson", "Placeholder", "Fakename"):
            self.assertNotIn(part, wrapped.card_words(s))

    def test_escalation_and_retained_ticket_assignees_are_protected_too(self):
        robin = fx.user("acc-robin", "Robin Fakename")
        esc = [fx.issue(f"E{n}", "2025-05-05T10:00:00.000+0000", retained=False, assignee=robin,
                        summary="sent to Robin") for n in range(8)]
        won = [fx.issue(f"W{n}", "2025-05-05T10:00:00.000+0000", "2025-05-06T10:00:00.000+0000", retained=True,
                        assignee=fx.user("acc-casey", "Casey Notreal"), summary="resolved by Casey")
               for n in range(8)]
        base = [fx.issue(f"B{n}", "2025-05-06T10:00:00.000+0000", summary=["refund", "invoice", "login"][n % 3])
                for n in range(30)]
        shown = {x["word"] for x in compute(esc + won + base)["words"]["top"]}
        self.assertTrue({"robin", "casey"}.isdisjoint(shown))
        self.assertIn("refund", shown)

    def test_automation_account_names_do_not_hide_real_words(self):
        # "Salesforce" is in an ignored automation account's name; it is not a person, so the word stays
        dispatcher = fx.user("acc-d", "Infra SVC Salesforce Dispatcher")
        issues = [fx.issue(f"S{n}", "2025-05-05T10:00:00.000+0000", reporter=dispatcher, summary="salesforce sync")
                  for n in range(10)] + [fx.issue(f"X{n}", "2025-05-06T10:00:00.000+0000", summary="other")
                                         for n in range(30)]
        self.assertIn("salesforce", {x["word"] for x in compute(issues)["words"]["top"]})

    def test_floor_applies_per_year_only_to_tickets_of_the_year(self):
        old = [fx.issue(f"O{n}", "2024-05-05T10:00:00.000+0000", summary="legacy legacy") for n in range(9)]
        shown = {x["word"] for x in compute(fx.word_issues() + old)["words"]["top"]}
        self.assertNotIn("legacy", shown)

    def test_blocklist_constant_is_documented_and_used(self):
        self.assertEqual(wrapped.WORD_BLOCKLIST, ())
        with mock.patch.object(wrapped, "WORD_BLOCKLIST", ("Refund",)):
            shown = {x["word"] for x in compute(fx.word_issues())["words"]["top"]}
        self.assertNotIn("refund", shown)
        self.assertIn("invoice", shown)
        self.assertEqual(wrapped.WORD_BLOCKLIST, ())

    def test_output_is_deterministic(self):
        issues = fx.word_issues()
        self.assertEqual(compute(issues)["words"], compute(list(reversed(issues)))["words"])

    def test_every_ticket_counts_automation_included(self):
        bot = [fx.issue(f"B{n}", "2025-05-05T10:00:00.000+0000", reporter=fx.BOT, summary="synthetic alert")
               for n in range(5)]
        rest = [fx.issue(f"R{n}", "2025-05-05T10:00:00.000+0000") for n in range(15)]
        self.assertEqual(compute(bot + rest)["words"]["top"][0], {"word": "alert", "count": 5})

    def test_missing_summary_field_is_fine(self):
        s = compute(fx.sample_issues())
        self.assertEqual(s["words"]["top"], [])
        self.assertFalse(s["words"]["available"])

    def spread(self, words):
        """20 tickets; every word is in 6 of them (above the floor, below the 40% ceiling)."""
        out = []
        for i in range(20):
            mine = [w for k, w in enumerate(words) if (i - 2 * k) % 20 < 6]
            out.append(fx.issue(f"S{i}", "2025-05-05T10:00:00.000+0000", summary=" ".join(mine) or "nothing"))
        return out

    def test_fewer_than_eight_words_skips_the_card(self):
        names = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel"]
        s = compute(self.spread(names[:7]))
        self.assertEqual(len(s["words"]["top"]), 7)
        self.assertFalse(s["words"]["available"])
        self.assertNotIn("words", wrapped.card_sequence(s))
        s = compute(self.spread(names))
        self.assertEqual(len(s["words"]["top"]), 8)
        self.assertTrue(s["words"]["available"])
        self.assertIn("words", wrapped.card_sequence(s))


class SequenceTests(unittest.TestCase):
    def test_words_sits_between_day_of_chaos_and_recap(self):
        order = wrapped.CARD_ORDER
        self.assertEqual(order[-3:], ["chaos", "words", "recap"])

    def test_full_sequence_when_everything_is_available(self):
        s = fx.stats_with_yoy()
        s["words"] = compute(fx.word_issues())["words"]
        self.assertEqual(wrapped.card_sequence(s), [
            "intro", "total", "yoy", "month", "retention", "resolution", "sla", "tag", "squads",
            "escalation", "reporter", "chaos", "words", "recap"])
        self.assertEqual(wrapped.card_count(s), 14)
        for idx in range(14):
            out = wrapped.render_card(idx, s)
            self.assertIn(f"{idx + 1} / 14", out)
            self.assertNotIn("\n", out)

    def test_without_words_the_count_drops_by_one(self):
        s = fx.stats_with_yoy()
        self.assertEqual(wrapped.card_count(s), 13)
        s["words"] = compute(fx.word_issues())["words"]
        self.assertEqual(wrapped.card_count(s), 14)


class WordCardTests(unittest.TestCase):
    def stats(self):
        return compute(fx.word_issues())

    def test_content(self):
        out = wrapped.card_words(self.stats())
        self.assertIn("Your year in words", out)                              # eyebrow (CSS uppercases it)
        self.assertIn("The word of the year: <b>desktop</b>, in 15 tickets", out)
        self.assertEqual(out.count('class="wr-w '), 17)
        self.assertIn("wr-cloud", out)

    def test_deterministic_markup(self):
        s = self.stats()
        self.assertEqual(wrapped.card_words(s), wrapped.card_words(s))
        self.assertEqual(wrapped.card_words(s), wrapped.card_words(compute(list(reversed(fx.word_issues())))))

    def test_buckets_and_palette_colours(self):
        import re
        out = wrapped.card_words(self.stats())
        buckets = set(re.findall(r'wr-w(\d)', out))
        self.assertTrue(buckets <= set("012345"))
        self.assertIn("5", buckets)                                           # the #1 word is in the biggest bucket
        palette = wrapped._pal(None)
        allowed = {palette[k] for k in wrapped._WORD_COLORS}
        for color in re.findall(r'style="color:(#[0-9A-Fa-f]{6})"', out):
            self.assertIn(color, allowed)

    def test_bucket_function(self):
        b = wrapped._word_bucket
        self.assertEqual(b(5, 5, 50), 0)
        self.assertEqual(b(50, 5, 50), wrapped.WORD_BUCKETS - 1)
        self.assertEqual(b(7, 7, 7), wrapped.WORD_BUCKETS // 2)               # all equal -> middle size
        self.assertTrue(all(0 <= b(c, 5, 50) < wrapped.WORD_BUCKETS for c in range(5, 51)))

    def test_long_words_get_smaller_size_buckets(self):
        b = wrapped._word_bucket
        self.assertEqual(b(50, 5, 50, length=8), wrapped.WORD_BUCKETS - 1)
        self.assertEqual(b(50, 5, 50, length=10), 3)
        self.assertEqual(b(50, 5, 50, length=13), 2)
        self.assertEqual(b(50, 5, 50, length=24), 1)
        self.assertEqual(b(5, 5, 50, length=24), 0)

    def test_word_budget_bounds_what_is_drawn(self):
        # 46 injected words of 24 characters: the card draws a bounded, best-ranked subset
        top = [{"word": f"{k:02d}".ljust(24, "x"), "count": 100 - k} for k in range(46)]
        drawn = wrapped._words_to_draw(top)
        self.assertEqual(drawn, top[:len(drawn)])                         # a prefix: best words first
        self.assertLessEqual(sum(len(x["word"]) for x in drawn), wrapped.WORD_CLOUD_CHAR_BUDGET + 24)
        self.assertGreaterEqual(len(drawn), wrapped_words_min())
        out = wrapped.card_words({"year": 2025, "total": 400, "words": {"available": True, "top": top}})
        self.assertEqual(out.count('class="wr-w '), len(drawn))
        # ordinary words (up to ~8 characters, 30 of them) are all drawn
        normal = [{"word": f"word{k:02d}x", "count": 50 - k} for k in range(30)]
        self.assertEqual(len(wrapped._words_to_draw(normal)), 30)
        # never more than TOP_WORDS, whatever is injected
        many = [{"word": f"w{k:02d}", "count": 99 - k} for k in range(80)]
        self.assertLessEqual(len(wrapped._words_to_draw(many)), ww.TOP_WORDS)

    def test_words_are_escaped_even_when_stats_are_injected(self):
        evil = {"available": True, "tickets": 100, "min_docs": 5,
                "top": [{"word": "<script>alert(1)</script>", "count": 9},
                        {"word": '"><img src=x onerror=1>', "count": 8},
                        {"word": "line\n\nbreak", "count": 7}]}
        out = wrapped.card_words({"year": 2025, "words": evil, "total": 100})
        self.assertNotIn("<script>", out)
        self.assertNotIn("<img", out)
        self.assertNotIn("\n", out)
        self.assertIn("&lt;script&gt;", out)

    def test_custom_palette_is_used(self):
        out = wrapped.card_words(self.stats(), palette={"lime": "#123456", "light": "#123456", "bg": "#123456",
                                                         "main": "#123456", "magenta_lt": "#123456"})
        self.assertIn("color:#123456", out)

    @unittest.skipIf(MarkdownIt is None, "markdown-it-py not installed")
    def test_card_parses_as_raw_html(self):
        md = MarkdownIt("commonmark", {"html": True})
        evil = {"available": True, "tickets": 100, "min_docs": 5,
                "top": [{"word": w, "count": 9 - i} for i, w in enumerate(
                    ["<b>", "*em*", "_u_", "# head", "- list", "[l](u)", "a&amp;b", "x" * 60])]}
        stats = compute(fx.word_issues())
        variants = [stats, dict(stats, words=evil)]
        for st in variants:
            out = wrapped.card_words(st)
            rendered = md.render(out)
            self.assertNotIn("<p>", rendered)
            self.assertNotIn("<em>", rendered)
            self.assertEqual(rendered.strip(), out.strip())


if __name__ == "__main__":
    unittest.main()
