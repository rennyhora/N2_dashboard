"""Jira user objects -> small person dicts, shared by app.py and the tests.

Kept in its own tiny, dependency-free module so the production accessors
(app.get_assignee / app.get_reporter) and the unit tests exercise ONE
implementation instead of a copy that can drift.
"""


def person_from_user(user):
    """Jira user object -> {"id", "name", "is_app"}, or None when not a named person.

    * id is the accountId (falls back to the display name), so two people with
      the same display name stay distinct.
    * name is the display name with whitespace (incl. newlines) collapsed to
      single spaces, so it is safe to put on a single-line HTML slide.
    * An empty or whitespace-only display name is UNNAMED: None is returned and
      the raw accountId is never shown (callers count it as unassigned / no
      reporter).
    * is_app is True for Jira integrations (accountType == "app").
    """
    if not isinstance(user, dict):
        return None
    name = " ".join(str(user.get("displayName") or "").split())
    if not name:
        return None
    return {"id": str(user.get("accountId") or name), "name": name,
            "is_app": user.get("accountType") == "app"}
