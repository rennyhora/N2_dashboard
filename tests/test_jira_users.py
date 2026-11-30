"""Tests of the REAL Jira user -> person logic used by app.get_assignee/get_reporter."""

import unittest

import wrapped_fixtures as fx   # puts the repo root on sys.path
from jira_users import person_from_user


class PersonFromUserTests(unittest.TestCase):
    def test_normal_user(self):
        self.assertEqual(person_from_user(fx.ADA),
                         {"id": "acc-ada", "name": "Ada Testperson", "is_app": False})

    def test_app_account_is_flagged(self):
        self.assertTrue(person_from_user(fx.BOT)["is_app"])

    def test_missing_account_type_is_a_normal_person(self):
        user = {"accountId": "acc-x", "displayName": "Noah Notype"}
        self.assertFalse(person_from_user(user)["is_app"])

    def test_account_id_falls_back_to_the_name(self):
        self.assertEqual(person_from_user({"displayName": "Pat Noid"})["id"], "Pat Noid")

    def test_account_id_keeps_same_named_people_apart(self):
        a = person_from_user(fx.user("id-1", "Sam Same"))
        b = person_from_user(fx.user("id-2", "Sam Same"))
        self.assertNotEqual(a["id"], b["id"])

    def test_unset_or_garbage_is_none(self):
        for bad in (None, {}, "someone", 42, []):
            self.assertIsNone(person_from_user(bad))

    def test_empty_or_blank_display_name_is_unnamed_and_id_is_not_exposed(self):
        for name in ("", "   ", "\n\n", None):
            self.assertIsNone(person_from_user({"accountId": "acc-raw", "displayName": name}))

    def test_whitespace_is_collapsed(self):
        user = fx.user("acc-w", "  Wren \n\n Fakeling\t")
        self.assertEqual(person_from_user(user)["name"], "Wren Fakeling")


if __name__ == "__main__":
    unittest.main()
