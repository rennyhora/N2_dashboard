"""Synthetic Jira-shaped issues + accessors shared by the wrapped tests.

The accessors mirror app.py's helpers (app.py cannot be imported: it runs the
whole Streamlit script on import), so keep them in sync if those change.
"""

import os
import sys
from datetime import date, datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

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


ACC = {
    "is_retained": _is_retained, "is_done": _is_done, "get_squad": _get_squad,
    "get_issue_tag": _get_issue_tag, "get_sla": _get_sla, "parse_dt": parse_dt,
    "hours_between": hours_between, "fmt_hours": fmt_hours,
}


def issue(key, created, resolved=None, done=False, retained=False, squad=None,
          tag=None, sla=None):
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
YEAR = 2025
TODAY = date(2026, 1, 15)


def sample_issues():
    return [
        issue("A", "2025-03-03T09:00:00.000-0300", "2025-03-03T11:00:00.000-0300",
              done=True, retained=True, squad="DOTS-Alpha", tag="Billing_Issue",
              sla=completed_sla(False)),
        issue("B", "2025-03-10T10:00:00.000-0300", "2025-03-11T10:00:00.000-0300",
              done=True, retained=False, squad="DOTS-Alpha", tag="Billing_Issue",
              sla=completed_sla(True)),
        issue("C", "2025-03-12T08:00:00.000+0000", "2025-03-15T08:00:00.000+0000",
              done=True, retained=True, squad="Growth-Beta", tag="Access_Problem"),
        issue("D", "2025-07-07T08:00:00.000+0000", None,
              done=False, retained=False, sla={"ongoingCycle": {"breached": False}}),
        issue("E", "2025-12-31T23:30:00.000+0000", None,
              done=False, retained=True, squad="Growth-Beta", tag="Access_Problem"),
        # excluded: other years / no created date
        issue("F", "2024-12-31T23:59:00.000+0000", "2025-01-02T00:00:00.000+0000",
              done=True, retained=True, squad="Old-Squad", tag="Old_Tag",
              sla=completed_sla(True)),
        issue("G", "2026-01-01T00:00:00.000+0000", None, squad="New-Squad"),
        issue("H", None, None, squad="No-Date-Squad"),
    ]
