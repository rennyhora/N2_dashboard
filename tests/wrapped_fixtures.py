"""Synthetic Jira-shaped issues + accessors shared by the wrapped tests.

Most accessors below MIRROR app.py's helpers (app.py cannot be imported: it
runs the whole Streamlit script on import), so keep them in sync. The people
accessors are the exception: they call the real jira_users.person_from_user.
"""

import os
import sys
from datetime import date, datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from jira_users import person_from_user   # the REAL implementation app.py uses

RETAINED_SQUAD = "CX Tech-L2"


def parse_dt(d):
    if not d:
        return None
    d = d.replace("Z", "+00:00")
    if len(d) >= 5 and d[-5] in "+-" and d[-3] != ":":
        d = d[:-2] + ":" + d[-2:]
    return datetime.fromisoformat(d)


def hours_between(created, resolved):
    c, r = parse_dt(created), parse_dt(resolved)
    if not c or not r:
        return None
    return (r - c).total_seconds() / 3600


def fmt_hours(h):
    if h is None:
        return "—"
    if h < 1:
        return "<1h"
    if h < 24:
        return f"{round(h)}h"
    return f"{h / 24:.1f}d"


def _is_retained(i):
    return (i["fields"].get("customfield_10950") or {}).get("value", "") == RETAINED_SQUAD


def _get_squad(i):
    return (i["fields"].get("customfield_15420") or {}).get("value", "Unknown")


def _is_done(i):
    return (i["fields"].get("status") or {}).get("statusCategory", {}).get("key") == "done"


def _get_issue_tag(i):
    tags = i["fields"].get("customfield_17153") or []
    return tags[0].replace("_", " ") if tags else "Unknown"


def _get_sla(i):
    sla = i["fields"].get("customfield_10033")
    if not sla:
        return {"available": False}
    cycles = sla.get("completedCycles", [])
    if cycles:
        return {"available": True, "breached": cycles[-1].get("breached", False)}
    ongoing = sla.get("ongoingCycle")
    if ongoing:
        return {"available": True, "breached": ongoing.get("breached", False)}
    return {"available": False}


def _get_assignee(i):
    return person_from_user(i["fields"].get("assignee"))


def _get_reporter(i):
    return person_from_user(i["fields"].get("reporter"))


ACC = {
    "is_retained": _is_retained, "is_done": _is_done, "get_squad": _get_squad,
    "get_issue_tag": _get_issue_tag, "get_sla": _get_sla, "parse_dt": parse_dt,
    "hours_between": hours_between, "fmt_hours": fmt_hours,
    "get_assignee": _get_assignee, "get_reporter": _get_reporter,
}


def user(account_id, name, app=False):
    """A Jira user object as returned for assignee/reporter (obviously fake data)."""
    return {"accountId": account_id, "displayName": name,
            "accountType": "app" if app else "atlassian"}


ADA = user("acc-ada", "Ada Testperson")
BO = user("acc-bo", "Bo Placeholder")
ROBIN = user("acc-robin", "Robin Fakename")
BOT = user("acc-bot", "Fake Automation", app=True)


def issue(key, created, resolved=None, done=False, retained=False, squad=None,
          tag=None, sla=None, assignee=None, reporter=None, summary=None):
    """Build a Jira-shaped issue dict with only the fields app.py reads."""
    fields = {
        "created": created,
        "resolutiondate": resolved,
        "status": {"statusCategory": {"key": "done" if done else "new"}},
        "customfield_10950": {"value": RETAINED_SQUAD if retained else "Other"},
    }
    if squad is not None:
        fields["customfield_15420"] = {"value": squad}
    if tag is not None:
        fields["customfield_17153"] = [tag]
    if sla is not None:
        fields["customfield_10033"] = sla
    if assignee is not None:
        fields["assignee"] = assignee
    if reporter is not None:
        fields["reporter"] = reporter
    if summary is not None:
        fields["summary"] = summary
    return {"key": key, "fields": fields}


def completed_sla(breached):
    return {"completedCycles": [{"breached": breached}]}


# Hand-computed fixture for year 2025 (evaluated with today = date(2026, 1, 15)):
#   total 5 (F, G and the created-less ticket are excluded)
#   monthly: Mar=3, Jul=1, Dec=1  -> busiest month March (3)
#   weekdays: Mon=3 (A, B, D), Wed=2 (C, E) -> busiest Monday (3)
#   retained A, C, E = 3 -> 60%; escalated 2
#   resolved hours A=2, B=24, C=72 -> median 24h ("1.0d"), fastest 2h
#   SLA available A, B, D; breached B -> met 2 -> 67%
#   tags: Access Problem 2 (C, E), Billing Issue 2 (A, B), Unknown 1 (D) -> tie => name order
#   squads: DOTS-Alpha 2 (A, B), Growth-Beta 2 (C, E), Unknown 1 (D) -> tie => name order
#   escalated (not retained) = B, D -> total 2; assignees B=Robin, D=unassigned
#     => escalation target Robin 1 (50%), unassigned 1
#   reporters: A=Ada, B=Ada, C=Bo, D=Fake Automation (app), E=none
#     => Ada 2 (40% of 5), Bo 1 (20%); app_reporters 1, no_reporter 1
YEAR = 2025
TODAY = date(2026, 1, 15)


def sample_issues():
    return [
        issue("A", "2025-03-03T09:00:00.000-0300", "2025-03-03T11:00:00.000-0300",
              done=True, retained=True, squad="DOTS-Alpha", tag="Billing_Issue",
              sla=completed_sla(False), assignee=BO, reporter=ADA),
        issue("B", "2025-03-10T10:00:00.000-0300", "2025-03-11T10:00:00.000-0300",
              done=True, retained=False, squad="DOTS-Alpha", tag="Billing_Issue",
              sla=completed_sla(True), assignee=ROBIN, reporter=ADA),
        issue("C", "2025-03-12T08:00:00.000+0000", "2025-03-15T08:00:00.000+0000",
              done=True, retained=True, squad="Growth-Beta", tag="Access_Problem",
              assignee=ADA, reporter=BO),
        issue("D", "2025-07-07T08:00:00.000+0000", None,
              done=False, retained=False, sla={"ongoingCycle": {"breached": False}},
              reporter=BOT),
        issue("E", "2025-12-31T23:30:00.000+0000", None,
              done=False, retained=True, squad="Growth-Beta", tag="Access_Problem"),
        # excluded: other years / no created date
        issue("F", "2024-12-31T23:59:00.000+0000", "2025-01-02T00:00:00.000+0000",
              done=True, retained=True, squad="Old-Squad", tag="Old_Tag",
              sla=completed_sla(True)),
        issue("G", "2026-01-01T00:00:00.000+0000", None, squad="New-Squad"),
        issue("H", None, None, squad="No-Date-Squad"),
    ]


# Prior-year fixture for the year-over-year card, evaluated for year 2024 with
# today = date(2024, 12, 31) (the same dates as a completed 2025):
#   total 4; retained P1, P2, P4 = 3 -> 75%; top tag Old Favourite (3)
#   resolved hours P1=48, P2=72, P4=24 -> median 48h ("2.0d")
# Against sample_issues() (total 5, 60%, median 24h, top tag tied Access Problem / Billing Issue)
# that is: volume +25% (+1), retention -15 pp, median -50% (faster), new #1 tag (Old Favourite
# led last year and does not appear this year).
PRIOR_YEAR = 2024
PRIOR_TODAY = date(2024, 12, 31)


def prior_issues():
    return [
        issue("P1", "2024-02-05T10:00:00.000+0000", "2024-02-07T10:00:00.000+0000",
              done=True, retained=True, squad="DOTS-Alpha", tag="Old_Favourite"),
        issue("P2", "2024-02-06T10:00:00.000+0000", "2024-02-09T10:00:00.000+0000",
              done=True, retained=True, squad="DOTS-Alpha", tag="Old_Favourite"),
        issue("P3", "2024-08-01T10:00:00.000+0000", None,
              done=False, retained=False, squad="Growth-Beta", tag="Old_Favourite"),
        issue("P4", "2024-09-09T10:00:00.000+0000", "2024-09-10T10:00:00.000+0000",
              done=True, retained=True, squad="Growth-Beta", tag="Access_Problem"),
    ]


def stats_with_yoy():
    """sample_issues() stats for 2025 with the YoY block attached (13 cards)."""
    import wrapped
    cur = wrapped.compute_wrapped(sample_issues(), YEAR, ACC, today=TODAY)
    prev = wrapped.compute_wrapped(prior_issues(), PRIOR_YEAR, ACC, today=PRIOR_TODAY)
    cur["yoy"] = wrapped.compute_yoy(cur, prev)
    return cur


# Word-cloud fixture: 100 tickets created in 2025. Ten "topic" words appear in 10 tickets
# each and seven "area" words in 14-15 each; "issue" and "customer" are in EVERY ticket
# (boilerplate, dropped); "Zorblax" (a made-up name) is in one ticket and "Quentin" in four
# (both below the 5-ticket privacy floor, so they must never surface).
TOPICS = ["refund", "invoice", "login", "timeout", "checkout", "password", "subscription",
          "coupon", "booking", "membership"]
AREAS = ["mobile", "desktop", "partner", "billing", "calendar", "onboarding", "notification"]


def word_issues(n=100):
    out = []
    for i in range(n):
        summary = f"{TOPICS[i % 10]} {AREAS[i % 7]} issue for the customer"
        if i == 0:
            summary += " Zorblax"
        if i in (1, 2, 3, 4):
            summary += " Quentin"
        out.append(issue(f"W{i}", f"2025-{(i % 12) + 1:02d}-{(i % 27) + 1:02d}T10:00:00.000+0000",
                         retained=True, squad="Sq", tag="Some_Tag", summary=summary))
    return out
