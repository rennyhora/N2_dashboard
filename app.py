# """
# LOGIN AND DOMAIN GATEKEEPING
# """

# import streamlit as st

# # Check if the user is logged in
# if not st.user.is_logged_in:
#     st.write("Please log in to access this dashboard.")
#     if st.button("Log in with Google"):
#         st.login("google")  # Triggers Google login prompt
#     st.stop()

# # Gatekeep by domain
# user_email = st.experimental_user.email
# if not user_email.endswith("@yourcompany.com"):
#     st.error("Access Denied: This dashboard is restricted to corporate domain users only.")
#     st.stop()

# # --- Your Actual Dashboard Code Starts Here ---
# st.title("My Secure Professional Dashboard")
# st.write("Welcome, teammate!")

"""
CX Tech N2 — Service Desk Dashboard
Streamlit app · Jira Cloud REST API
"""
 
import os
import calendar
import statistics
from datetime import datetime, timedelta, timezone

import urllib3
import requests
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from dotenv import load_dotenv

import wrapped
from jira_users import person_from_user

load_dotenv()
 
# ─────────────────────────────────────────────────────────────────────────────
# Constants
# ─────────────────────────────────────────────────────────────────────────────
CLOUD_ID       = "c5242d2e-3908-4a3a-8bef-054296db8c38"
FILTER_ID      = "23089"
RETAINED_SQUAD = "CX Tech-L2"
JIRA_BASE      = f"https://api.atlassian.com/ex/jira/{CLOUD_ID}/rest/api/3"
JIRA_FIELDS    = (
    "summary,status,assignee,created,resolutiondate,project,"
    "customfield_10950,customfield_10033,customfield_15420,customfield_17153,priority,reporter"
)

# TLS verification for Jira calls. Defaults to on (secure). Set
# JIRA_VERIFY_SSL=false in your local .env to bypass it when behind a corporate
# SSL-inspection proxy that Python doesn't trust ("unable to get local issuer
# certificate"). The committed default stays secure, so Streamlit Cloud is
# unaffected. Proper fix: point requests at the corporate CA bundle via
# REQUESTS_CA_BUNDLE and leave this on.
VERIFY_SSL = os.getenv("JIRA_VERIFY_SSL", "true").strip().lower() not in ("false", "0", "no", "off")
if not VERIFY_SSL:
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# Brand palette
C_GREEN       = "#0C8046"
C_GREEN_DARK  = "#034036"
C_GREEN_LIGHT = "#F2FFCC"
C_MAGENTA     = "#F2496B"
C_MAGENTA_LT  = "#FFEBF1"
C_PURPLE_MID  = "#5B4191"
C_PURPLE_MAIN = "#A880FF"
C_PURPLE_LT   = "#DDCCFF"
C_PURPLE_DARK = "#1B1340"
C_BG          = "#FBF8EC"
C_BG_S1       = "#F6EDDF"
C_BG_S2       = "#ECE0CD"
C_MUTED       = "#8a8099"
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Page config  (must be first Streamlit call)
# ─────────────────────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="CX Tech N2 — Service Desk Dashboard",
    page_icon="🎯",
    layout="wide",
    initial_sidebar_state="expanded",
)
 
# ─────────────────────────────────────────────────────────────────────────────
# Global CSS
# ─────────────────────────────────────────────────────────────────────────────
st.markdown(f"""
<style>
  /* ── Page background ── */
  .stApp {{ background: {C_BG}; }}
  .stApp > header {{ background: transparent; }}
 
  /* ── Sidebar ── */
  [data-testid="stSidebar"] {{
      background: white;
      border-right: 1px solid {C_BG_S2};
  }}
  [data-testid="stSidebar"] .stMarkdown p {{
      color: {C_PURPLE_MID};
      font-size: 12px;
  }}
 
  /* ── Give every Plotly chart a card look ── */
  [data-testid="stPlotlyChart"] > div {{
      background: white;
      border-radius: 10px;
      box-shadow: 0 1px 4px rgba(27,19,64,0.09);
      padding: 4px;
  }}
 
  /* ── DataFrames ── */
  [data-testid="stDataFrame"] > div {{
      border-radius: 10px;
      box-shadow: 0 1px 4px rgba(27,19,64,0.09);
      overflow: hidden;
  }}
 
  /* ── KPI cards ── */
  .kpi-card {{
      background: white;
      border-radius: 10px;
      padding: 18px 20px 14px;
      box-shadow: 0 1px 4px rgba(27,19,64,0.09);
      height: 100%;
  }}
  .kpi-icon  {{ font-size: 22px; margin-bottom: 6px; }}
  .kpi-val   {{ font-size: 30px; font-weight: 700; line-height: 1; }}
  .kpi-label {{
      font-size: 10px; color: {C_PURPLE_MID}; margin-top: 6px;
      text-transform: uppercase; letter-spacing: .06em; font-weight: 700;
  }}
  .kpi-sub   {{ font-size: 11px; color: {C_MUTED}; margin-top: 2px; }}
  .kpi-bar-bg {{
      height: 4px; background: {C_BG_S2};
      border-radius: 2px; margin-top: 10px; overflow: hidden;
  }}
  .kpi-bar   {{ height: 100%; border-radius: 2px; }}
 
  /* ── Section headers ── */
  .sec-header {{
      display: flex; align-items: center; gap: 10px;
      margin: 28px 0 10px;
  }}
  .sec-accent {{
      width: 4px; height: 22px;
      border-radius: 2px; flex-shrink: 0;
  }}
  .sec-title {{
      font-size: 15px; font-weight: 700; color: {C_PURPLE_DARK};
  }}
  .sec-sub {{
      font-size: 12px; color: {C_MUTED}; margin-left: 2px;
  }}
 
  /* ── Page header banner ── */
  .page-header {{
      background: linear-gradient(120deg, {C_PURPLE_DARK} 0%, {C_PURPLE_MID} 100%);
      border-radius: 12px;
      padding: 22px 28px;
      margin-bottom: 22px;
      display: flex;
      justify-content: space-between;
      align-items: center;
  }}
  .page-header h1 {{
      color: white !important;
      font-size: 20px;
      margin: 0 0 4px;
      font-weight: 700;
  }}
  .page-header p {{
      color: {C_PURPLE_LT};
      font-size: 12px;
      margin: 0;
  }}
  .page-header-right {{
      text-align: right;
  }}
  .page-header-right .date-badge {{
      background: rgba(255,255,255,0.15);
      border: 1px solid rgba(255,255,255,0.25);
      border-radius: 20px;
      padding: 4px 14px;
      color: white;
      font-size: 12px;
      font-weight: 500;
  }}
  .page-header-right .refresh-label {{
      color: {C_PURPLE_LT};
      font-size: 11px;
      margin-top: 6px;
  }}
 
  /* ── Chart sub-captions ── */
  .chart-cap {{
      font-size: 11px; font-weight: 600; color: {C_MUTED};
      text-transform: uppercase; letter-spacing: .04em;
      margin-bottom: 4px;
  }}
 
  /* ── Hide Streamlit branding ── */
  #MainMenu, footer {{ visibility: hidden; }}
</style>
""", unsafe_allow_html=True)
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Auth
# ─────────────────────────────────────────────────────────────────────────────
def get_credentials():
    try:
        return st.secrets["JIRA_EMAIL"], st.secrets["JIRA_TOKEN"]
    except Exception:
        return os.getenv("JIRA_EMAIL", ""), os.getenv("JIRA_TOKEN", "")
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Jira API  (cached 5 min)
# ─────────────────────────────────────────────────────────────────────────────
@st.cache_data(ttl=300, show_spinner=False)
def fetch_all_issues(from_date: str, to_date: str, email: str, _token: str, fields: str):
    # `fields` is deliberately an argument (not just the JIRA_FIELDS global):
    # st.cache_data keys on arguments, so changing the field list busts cached
    # results instead of serving stale issues that lack the new fields.
    jql = (
        f"filter = {FILTER_ID}"
        f' AND created >= "{from_date}"'
        f' AND created <= "{to_date} 23:59"'
        f" ORDER BY created ASC"
    )
    all_issues, next_token = [], None
    progress = st.empty()
 
    while True:
        progress.caption(f"⏳ Fetching tickets… {len(all_issues)} loaded")
        body = {"jql": jql, "fields": fields.split(","), "maxResults": 100}
        if next_token:
            body["nextPageToken"] = next_token
 
        resp = requests.post(
            f"{JIRA_BASE}/search/jql",
            auth=(email, _token),
            json=body,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            timeout=30,
            verify=VERIFY_SSL,
        )
        resp.raise_for_status()
        data  = resp.json()
        batch = data.get("issues", [])
        all_issues.extend(batch)
        next_token = data.get("nextPageToken")
        if not next_token or not batch:
            break
 
    progress.empty()
    return all_issues
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Field helpers
# ─────────────────────────────────────────────────────────────────────────────
def is_retained(i):  return (i["fields"].get("customfield_10950") or {}).get("value", "") == RETAINED_SQUAD
def get_squad(i):    return (i["fields"].get("customfield_15420") or {}).get("value", "Unknown")
def is_done(i):      return (i["fields"].get("status") or {}).get("statusCategory", {}).get("key") == "done"
def get_team(i):
    squad = get_squad(i)
    return squad.split("-")[0].strip() if squad != "Unknown" else "Unknown"
 
def get_issue_tag(i):
    tags = i["fields"].get("customfield_17153") or []
    return tags[0].replace("_", " ") if tags else "Unknown"
 
# Per-run memoization: get_sla() is called many times per ticket across KPIs,
# charts and table rows. Streamlit re-executes this module on every rerun, so
# this cache resets each render (no cross-run staleness) while avoiding repeated
# parsing of the SLA custom field within a single render.
_sla_cache = {}

def get_sla(i):
    key = i.get("key")
    if key is not None and key in _sla_cache:
        return _sla_cache[key]
    result = _compute_sla(i)
    if key is not None:
        _sla_cache[key] = result
    return result

def _compute_sla(i):
    sla = i["fields"].get("customfield_10033")
    if not sla:
        return {"available": False}
    cycles = sla.get("completedCycles", [])
    if cycles:
        last = cycles[-1]
        return {
            "available":    True,
            "breached":     last.get("breached", False),
            "goal":         (last.get("goalDuration")  or {}).get("friendly", ""),
            "elapsed":      (last.get("elapsedDuration") or {}).get("friendly", ""),
            "breach_time":  (last.get("breachTime")    or {}).get("jiraTimestamp", ""),
            "active":       False,
        }
    ongoing = sla.get("ongoingCycle")
    if ongoing:
        return {
            "available":    True,
            "breached":     ongoing.get("breached", False),
            "goal":         (ongoing.get("goalDuration")     or {}).get("friendly", ""),
            "remaining":    (ongoing.get("remainingDuration") or {}).get("friendly", ""),
            "breach_time":  (ongoing.get("breachTime")       or {}).get("jiraTimestamp", ""),
            "active":       True,
        }
    return {"available": False}
 
# People accessors: the logic lives in jira_users.py so tests exercise this very code.
def get_assignee(i): return person_from_user(i["fields"].get("assignee"))
def get_reporter(i): return person_from_user(i["fields"].get("reporter"))

def get_ym(i):
    dt = parse_dt(i["fields"].get("created", ""))
    if not dt: return ""
    return f"{dt.year}-{dt.month:02d}"
 
def label_ym(ym):
    y, m = ym.split("-")
    return datetime(int(y), int(m), 1).strftime("%b %y")

def shift_ym(ym, back):
    """Return the 'YYYY-MM' that is `back` calendar months before `ym`."""
    y, m = map(int, ym.split("-"))
    idx = y * 12 + (m - 1) - back
    return f"{idx // 12}-{idx % 12 + 1:02d}"

def pct(n, t):        return round(n * 100 / t) if t else 0
def ret_color(r):     return C_GREEN if r >= 80 else C_PURPLE_MAIN if r >= 60 else C_MAGENTA
 
def parse_dt(d):
    """Parse a Jira ISO timestamp into a timezone-aware datetime (or None).

    Jira Cloud returns offsets without a colon (e.g. '...431-0300'), which
    datetime.fromisoformat() only accepts on Python 3.11+. Normalise to
    '±HH:MM' so parsing works on 3.9/3.10 too.
    """
    if not d: return None
    d = d.replace("Z", "+00:00")
    if len(d) >= 5 and d[-5] in "+-" and d[-3] != ":":
        d = d[:-2] + ":" + d[-2:]
    return datetime.fromisoformat(d)

def fmt_date(d):
    if not d: return "—"
    return parse_dt(d).strftime("%d %b %Y")

def fmt_hours(h):
    """Render a duration in hours as a compact friendly label."""
    if h is None: return "—"
    if h < 1:  return "<1h"
    if h < 24: return f"{round(h)}h"
    return f"{h / 24:.1f}d"

def hours_between(created, resolved):
    """Elapsed hours between two Jira timestamps, or None if either is missing."""
    c, r = parse_dt(created), parse_dt(resolved)
    if not c or not r: return None
    return (r - c).total_seconds() / 3600

def fmt_resolution(created, resolved):
    return fmt_hours(hours_between(created, resolved))


# ─────────────────────────────────────────────────────────────────────────────
# Cross-filtering: turn a chart click into a sidebar filter selection
# ─────────────────────────────────────────────────────────────────────────────
def clicked_label(chart_key, axis):
    """Return the category label of the first selected point on a chart, or None.

    `axis` is "y" for horizontal bars (category on the y-axis) and "x" for
    vertical bars. Reads the persisted selection state that st.plotly_chart
    stores under its key when on_select="rerun".
    """
    sel = st.session_state.get(chart_key)
    if not sel:
        return None
    try:
        points = sel["selection"]["points"]
    except (KeyError, TypeError):
        points = getattr(getattr(sel, "selection", None), "points", None) or []
    if not points:
        return None
    p = points[0]
    return p.get(axis) if isinstance(p, dict) else getattr(p, axis, None)

def sync_click_to_filter(chart_key, filter_key, axis):
    """Push a new chart click into the matching sidebar selectbox's state.

    Must run BEFORE the selectbox widget is instantiated. Deduplicates via a
    stored signature so each click is applied once — leaving the user free to
    override via the sidebar afterwards.
    """
    label = clicked_label(chart_key, axis)
    applied_key = f"{chart_key}__applied"
    if label is not None and label != st.session_state.get(applied_key):
        st.session_state[filter_key] = label
        st.session_state[applied_key] = label


# ─────────────────────────────────────────────────────────────────────────────
# Chart defaults
# ─────────────────────────────────────────────────────────────────────────────
def chart_layout(**overrides):
    base = dict(
        plot_bgcolor="white",
        paper_bgcolor="white",
        font=dict(family="-apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif",
                  color=C_PURPLE_DARK, size=11),
        margin=dict(l=12, r=12, t=36, b=12),
        legend=dict(
            orientation="h", yanchor="bottom", y=-0.28,
            xanchor="center", x=0.5, font=dict(size=11),
            bgcolor="rgba(0,0,0,0)",
        ),
        hoverlabel=dict(bgcolor="white", bordercolor=C_BG_S2,
                        font=dict(size=12, color=C_PURPLE_DARK)),
    )
    base.update(overrides)
    return base
 
AXIS_DEFAULTS = dict(
    showgrid=True, gridcolor=C_BG_S1,
    zeroline=False, linecolor=C_BG_S2, tickfont=dict(size=11)
)
 
def section(title, subtitle="", color=C_MAGENTA):
    st.markdown(
        f'<div class="sec-header">'
        f'<div class="sec-accent" style="background:{color}"></div>'
        f'<span class="sec-title">{title}</span>'
        f'<span class="sec-sub">{subtitle}</span>'
        f'</div>',
        unsafe_allow_html=True,
    )
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Credentials check
# ─────────────────────────────────────────────────────────────────────────────
email, token = get_credentials()
if not email or not token:
    st.error(
        "**Missing Jira credentials.**  \n"
        "Add `JIRA_EMAIL` and `JIRA_TOKEN` to your `.env` file (local) "
        "or to *App settings → Secrets* on Streamlit Community Cloud."
    )
    st.stop()
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Year Wrapped  →  full-screen, Spotify-Wrapped-style story for the whole team.
# Runs BEFORE the dashboard's date-range fetch: the story loads its own full
# calendar year (Jan 1 → min(Dec 31, today)) and then st.stop()s, so none of the
# dashboard below is drawn while story mode is active. Logic lives in wrapped.py.
# ─────────────────────────────────────────────────────────────────────────────
WRAPPED_ACC = {
    "is_retained": is_retained, "is_done": is_done, "get_squad": get_squad,
    "get_issue_tag": get_issue_tag, "get_sla": get_sla, "parse_dt": parse_dt,
    "hours_between": hours_between, "fmt_hours": fmt_hours,
    "get_assignee": get_assignee, "get_reporter": get_reporter,
}
WRAPPED_PALETTE = {
    "dark": C_PURPLE_DARK, "medium": C_PURPLE_MID, "main": C_PURPLE_MAIN,
    "light": C_PURPLE_LT, "magenta": C_MAGENTA, "magenta_lt": C_MAGENTA_LT,
    "green": C_GREEN, "green_dark": C_GREEN_DARK, "bg": C_BG,
}

def open_wrapped():
    st.session_state.wrapped_open  = True
    st.session_state.wrapped_year  = st.session_state.wrapped_year_sel
    st.session_state.wrapped_scope = st.session_state.wrapped_scope_sel
    st.session_state.wrapped_idx   = 0
    st.session_state.wrapped_present = False      # every new story starts non-present
    st.session_state.pop("wrapped_stats", None)   # re-fetch / recompute on every open
    st.session_state.pop("wrapped_pptx", None)    # the PowerPoint export is rebuilt for the new story

def close_wrapped():
    st.session_state.wrapped_open = False
    st.session_state.wrapped_present = False

this_year = datetime.today().year

with st.sidebar:
    st.markdown(
        f'<div style="padding:16px 0 8px">'
        f'<span style="font-size:22px">🎯</span>'
        f'<span style="font-size:16px;font-weight:700;color:{C_PURPLE_DARK};margin-left:8px">N2 Dashboard</span>'
        f'</div>',
        unsafe_allow_html=True,
    )
    st.divider()
    st.markdown(f'<div style="font-size:11px;font-weight:700;color:{C_PURPLE_MID};text-transform:uppercase;letter-spacing:.06em;margin-bottom:6px">Year Wrapped</div>', unsafe_allow_html=True)
    st.selectbox("Year", [this_year, this_year - 1, this_year - 2],
                 key="wrapped_year_sel", label_visibility="collapsed")
    st.radio("Scope", wrapped.SCOPES, key="wrapped_scope_sel", horizontal=True,
             help="Salesforce = the DOTS-Salesforce SMB, Corporate, Platform and Resellers squads.")
    st.button("🎁  Open Wrapped", key="wrapped_open_btn", on_click=open_wrapped, use_container_width=True)
    st.divider()

# Streamlit drops the state of widgets that are not rendered in a run. Story mode
# stops before the dashboard's widgets exist, so re-assign each of their keys to
# keep their values alive across Open → Close. Keys are looked up by prefix
# (all dashboard widget keys; the ones with {fk} are suffixed by the filter epoch).
DASHBOARD_KEY_PREFIXES = (
    "date_range",                       # sidebar date range
    "proj_", "team_", "sq_", "tag_", "mo_",   # sidebar multiselect filters
    "fs_", "ft_", "fl_", "fq_",         # table filters
    "rep_",                             # Monthly Report Generator widgets
    "cf_",                              # chart click-selection state (+ its *__applied dedup keys)
)

def keep_dashboard_state():
    for k in list(st.session_state.keys()):
        if isinstance(k, str) and k.startswith(DASHBOARD_KEY_PREFIXES):
            st.session_state[k] = st.session_state[k]

if st.session_state.get("wrapped_open"):
    keep_dashboard_state()
    w_year  = st.session_state.get("wrapped_year", this_year)
    w_scope = st.session_state.get("wrapped_scope", wrapped.SCOPE_ALL)
    w_label = None if w_scope == wrapped.SCOPE_ALL else w_scope     # what the cards print
    w_stats = st.session_state.get("wrapped_stats")
    if w_stats is None or w_stats["year"] != w_year or w_stats.get("scope") != w_label:
        w_today = datetime.today().date()
        w_to    = min(datetime(w_year, 12, 31).date(), w_today)
        w_error = None
        with st.spinner(f"Loading your {w_year} and {w_year - 1} (for the comparison) from Jira…"):
            try:
                w_issues = fetch_all_issues(f"{w_year}-01-01", str(w_to), email, token, JIRA_FIELDS)
                w_report = wrapped.scope_report(w_issues, w_scope, get_squad)
                w_issues = wrapped.filter_by_scope(w_issues, w_scope, get_squad)
                w_stats  = wrapped.compute_wrapped(w_issues, w_year, WRAPPED_ACC, today=w_today, scope=w_label)
            except requests.HTTPError as e:
                w_error = f"Jira API error while loading Wrapped data: {e}"
            except Exception as e:
                w_error = f"Error while loading Wrapped data: {e}"
            if not w_error:
                # Year-over-year: the SAME dates one year earlier. A failure here must
                # never break the story: the comparison card is simply skipped.
                try:
                    p_from, p_to, p_today = wrapped.prior_year_window(w_year, w_today)
                    p_issues = fetch_all_issues(str(p_from), str(p_to), email, token, JIRA_FIELDS)
                    p_issues = wrapped.filter_by_scope(p_issues, w_scope, get_squad)
                    # Like for like: the current median only holds tickets resolved so far, so
                    # last year's resolutions count only up to the same month/day (a year in progress).
                    p_stats  = wrapped.compute_wrapped(
                        p_issues, w_year - 1, WRAPPED_ACC, today=p_today,
                        resolved_until=wrapped.prior_resolution_cutoff(w_year, w_today), scope=w_label)
                    w_stats["yoy"] = wrapped.compute_yoy(w_stats, p_stats)
                except Exception:
                    w_stats["yoy"] = None
                    st.toast(f"Couldn't load {w_year - 1} for the comparison, so that card is skipped.")
        if w_error:
            st.error(w_error)
            st.button("✕ Close", key="wrapped_err_close", on_click=close_wrapped)
            st.stop()
        st.session_state.wrapped_stats = w_stats
        # A squad that was renamed in Jira would silently shrink the numbers, so say so.
        if w_report and (w_report["missing"] or w_report["near_misses"]):
            note = []
            if w_report["missing"]:
                note.append("no tickets for " + ", ".join(w_report["missing"]))
            if w_report["near_misses"]:
                note.append("left out (not in the Salesforce list): " + ", ".join(w_report["near_misses"]))
            st.toast("Salesforce scope check: " + "; ".join(note) + ".", icon="⚠️")
    wrapped.render_story(w_stats, palette=WRAPPED_PALETTE, on_close=close_wrapped)
    st.stop()


# ─────────────────────────────────────────────────────────────────────────────
# Sidebar
# ─────────────────────────────────────────────────────────────────────────────
with st.sidebar:
    st.markdown(f'<div style="font-size:11px;font-weight:700;color:{C_PURPLE_MID};text-transform:uppercase;letter-spacing:.06em;margin-bottom:6px">Date range</div>', unsafe_allow_html=True)
 
    today        = datetime.today().date()
    default_from = (datetime.today() - timedelta(days=90)).date()
    date_range   = st.date_input("", value=(default_from, today), max_value=today, label_visibility="collapsed",
                                 key="date_range")
 
    if len(date_range) != 2:
        st.warning("Select a start and end date.")
        st.stop()
 
    from_date, to_date = str(date_range[0]), str(date_range[1])
    st.divider()
 
    with st.spinner("Loading from Jira…"):
        try:
            issues = fetch_all_issues(from_date, to_date, email, token, JIRA_FIELDS)
        except requests.HTTPError as e:
            st.error(f"Jira API error: {e}")
            st.stop()
        except Exception as e:
            st.error(f"Error: {e}")
            st.stop()
 
    if not issues:
        st.warning("No tickets found for this period.")
        st.stop()
 
    st.markdown(
        f'<div style="background:{C_GREEN_LIGHT};border-radius:6px;padding:8px 12px;'
        f'font-size:12px;color:{C_GREEN_DARK};font-weight:600">'
        f'✓ {len(issues)} tickets loaded</div>',
        unsafe_allow_html=True,
    )
    st.divider()
 
    if "fk" not in st.session_state:
        st.session_state.fk = 0
    fk = st.session_state.fk

    # Cross-filtering: fold any click from the previous run into the sidebar
    # filters BEFORE the multiselects below are created, so a click on a chart
    # re-filters the whole dashboard and the matching widget reflects it.
    # multiselect state is a list, so we wrap the clicked label in one.
    def sync_click_to_multiselect(chart_key, filter_key, axis):
        label = clicked_label(chart_key, axis)
        applied_key = f"{chart_key}__applied"
        if label is not None and label != st.session_state.get(applied_key):
            st.session_state[filter_key] = [label]
            st.session_state[applied_key] = label

    sync_click_to_multiselect(f"cf_squad_{fk}", f"sq_{fk}",  "y")
    sync_click_to_multiselect(f"cf_tag_{fk}",   f"tag_{fk}", "y")
    sync_click_to_multiselect(f"cf_month_{fk}", f"mo_{fk}",  "x")

    st.markdown(f'<div style="font-size:11px;font-weight:700;color:{C_PURPLE_MID};text-transform:uppercase;letter-spacing:.06em;margin-bottom:6px">Filters</div>', unsafe_allow_html=True)
 
    projects = sorted({(i["fields"].get("project") or {}).get("name", "Unknown") for i in issues})
    proj_sel = st.multiselect("Project",   projects,     key=f"proj_{fk}", placeholder="All Projects")

    teams    = sorted({get_team(i) for i in issues})
    team_sel = st.multiselect("Team",      teams,        key=f"team_{fk}", placeholder="All Teams")

    squads   = sorted({get_squad(i) for i in issues})
    sq_sel   = st.multiselect("Squad",     squads,       key=f"sq_{fk}",   placeholder="All Squads")

    tags     = sorted({get_issue_tag(i) for i in issues})
    tag_sel  = st.multiselect("Issue Tag", tags,         key=f"tag_{fk}",  placeholder="All Tags")

    months_avail = sorted({get_ym(i) for i in issues if get_ym(i)})
    month_labels = [label_ym(m) for m in months_avail]
    mo_sel   = st.multiselect("Month",     month_labels, key=f"mo_{fk}",   placeholder="All Months")
 
    st.markdown("<br>", unsafe_allow_html=True)
    if st.button("✕  Clear all filters", type="secondary", use_container_width=True):
        st.session_state.fk += 1
        st.rerun()
 
    st.divider()
    st.markdown(
        f'<div style="font-size:11px;color:{C_MUTED}">Refreshed {datetime.now().strftime("%d/%m/%Y %H:%M")}</div>',
        unsafe_allow_html=True,
    )
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Apply filters
# ─────────────────────────────────────────────────────────────────────────────
filtered = issues[:]
if proj_sel:  filtered = [i for i in filtered if (i["fields"].get("project") or {}).get("name") in proj_sel]
if team_sel:  filtered = [i for i in filtered if get_team(i) in team_sel]
if sq_sel:    filtered = [i for i in filtered if get_squad(i) in sq_sel]
if tag_sel:   filtered = [i for i in filtered if get_issue_tag(i) in tag_sel]
if mo_sel:
    sel_yms = {m for m in months_avail if label_ym(m) in mo_sel}
    if sel_yms: filtered = [i for i in filtered if get_ym(i) in sel_yms]

active_filters = proj_sel + team_sel + sq_sel + tag_sel + mo_sel
 
 
# ─────────────────────────────────────────────────────────────────────────────
# KPI calculations
# ─────────────────────────────────────────────────────────────────────────────
total      = len(filtered)
retained   = sum(1 for i in filtered if is_retained(i))
escalated  = total - retained
open_cnt   = sum(1 for i in filtered if not is_done(i))
done_cnt   = total - open_cnt
ret_rate   = pct(retained, total)
 
sla_issues   = [i for i in filtered if get_sla(i)["available"]]
sla_breached = sum(1 for i in sla_issues if get_sla(i)["breached"])
sla_ok       = len(sla_issues) - sla_breached
sla_rate     = pct(sla_ok, len(sla_issues)) if sla_issues else None

# Resolution speed (done tickets) & backlog aging (open tickets)
res_hours = [
    h for i in filtered
    if (h := hours_between(i["fields"].get("created"), i["fields"].get("resolutiondate"))) is not None
]
avg_res = statistics.mean(res_hours)   if res_hours else None
med_res = statistics.median(res_hours) if res_hours else None

now = datetime.now(timezone.utc)
open_aged = [
    ((now - c).total_seconds() / 3600, i)
    for i in filtered if not is_done(i)
    if (c := parse_dt(i["fields"].get("created"))) is not None
]
open_ages = [h for h, _ in open_aged]
avg_age   = statistics.mean(open_ages)   if open_ages else None
med_age   = statistics.median(open_ages) if open_ages else None
oldest_age, oldest_issue = max(open_aged, key=lambda x: x[0]) if open_aged else (None, None)

rc      = ret_color(ret_rate)
sc      = ret_color(sla_rate) if sla_rate is not None else "#97a0af"
sla_val = f"{sla_rate}%" if sla_rate is not None else "—"
 
# Most common SLA goal duration across tickets
sla_goals = [get_sla(i).get("goal", "") for i in sla_issues if get_sla(i).get("goal")]
common_goal = max(set(sla_goals), key=sla_goals.count) if sla_goals else ""
goal_label  = f"goal: {common_goal} · " if common_goal else ""
sla_sub     = f"{goal_label}{sla_breached} breached" if sla_issues else "no SLA data"
 
filter_note = " · ".join(active_filters) if active_filters else "All data"
date_label  = f"{date_range[0].strftime('%d %b %y')} → {date_range[1].strftime('%d %b %y')}"
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Page header banner
# ─────────────────────────────────────────────────────────────────────────────
st.markdown(f"""
<div class="page-header">
  <div>
    <h1>🎯 CX Tech N2 — Service Desk Dashboard</h1>
    <p>{filter_note}</p>
  </div>
  <div class="page-header-right">
    <div class="date-badge">{date_label}</div>
    <div class="refresh-label">Refreshed {datetime.now().strftime('%d/%m/%Y %H:%M')}</div>
  </div>
</div>
""", unsafe_allow_html=True)
 
 
# ─────────────────────────────────────────────────────────────────────────────
# KPI cards
# ─────────────────────────────────────────────────────────────────────────────
def kpi_card(icon, val, label, sub, color, bar_pct=None):
    bar_html = ""
    if bar_pct is not None:
        bar_html = (
            f'<div class="kpi-bar-bg">'
            f'<div class="kpi-bar" style="width:{bar_pct}%;background:{color}"></div>'
            f'</div>'
        )
    return (
        f'<div class="kpi-card">'
        f'<div class="kpi-icon">{icon}</div>'
        f'<div class="kpi-val" style="color:{color}">{val}</div>'
        f'<div class="kpi-label">{label}</div>'
        f'<div class="kpi-sub">{sub}</div>'
        f'{bar_html}'
        f'</div>'
    )
 
cols = st.columns(6)
cards = [
    ("📥", str(total),    "Total Received",  "escalated to L2",  C_PURPLE_DARK, None),
    ("✅", str(retained), "Retained (N2)",   "resolved by team", C_GREEN,       None),
    ("⬆️", str(escalated),"Escalated (L3)",  "passed to N3",     C_MAGENTA,     None),
    ("📊", f"{ret_rate}%","Retention Rate",  "",                 rc,            ret_rate),
    ("🔵", str(open_cnt), "Open",            f"{done_cnt} done", C_PURPLE_MAIN, None),
    ("⏱️", sla_val,       "Resolution SLA",  sla_sub,            sc,            sla_rate),
]
for col, (icon, val, label, sub, color, bar) in zip(cols, cards):
    with col:
        st.markdown(kpi_card(icon, val, label, sub, color, bar), unsafe_allow_html=True)

st.markdown("<br>", unsafe_allow_html=True)

# Second row — resolution speed & backlog aging
section(
    "Resolution Speed & Backlog Aging",
    "full elapsed time since ticket creation (wall-clock — not SLA business hours)",
    color=C_GREEN,
)
res_color = ret_color(pct(sum(1 for h in res_hours if h <= 40), len(res_hours))) if res_hours else "#97a0af"

# Oldest open ticket — show its key as a clickable Jira link so it's identifiable
if oldest_issue:
    ok = oldest_issue["key"]
    oldest_sub = (
        f'<a href="https://gympass.atlassian.net/browse/{ok}" target="_blank" '
        f'style="color:{C_MAGENTA};font-weight:700;text-decoration:none">{ok}</a> · since creation'
    )
else:
    oldest_sub = "—"

cols2  = st.columns(6)
cards2 = [
    ("⚡", fmt_hours(avg_res),    "Avg Resolution",    f"{len(res_hours)} resolved · since creation", res_color,     None),
    ("📐", fmt_hours(med_res),    "Median Resolution", "typical ticket · since creation",             C_PURPLE_MAIN, None),
    ("⏳", fmt_hours(avg_age),    "Avg Open Age",      f"{open_cnt} open · since creation",           C_PURPLE_MID,  None),
    ("📐", fmt_hours(med_age),    "Median Open Age",   "typical open ticket · since creation",        C_PURPLE_MAIN, None),
    ("🔺", fmt_hours(oldest_age), "Oldest Open",       oldest_sub,                                    C_MAGENTA,     None),
]
for col, (icon, val, label, sub, color, bar) in zip(cols2, cards2):
    with col:
        st.markdown(kpi_card(icon, val, label, sub, color, bar), unsafe_allow_html=True)

st.markdown("<br>", unsafe_allow_html=True)
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Monthly buckets
# ─────────────────────────────────────────────────────────────────────────────
mb = {}
for i in filtered:
    ym = get_ym(i)
    if not ym: continue
    if ym not in mb:
        mb[ym] = dict(retained=0, escalated=0, open=0, sla_ok=0, sla_br=0)
    if not is_done(i):           mb[ym]["open"]      += 1
    elif is_retained(i):         mb[ym]["retained"]   += 1
    else:                        mb[ym]["escalated"]  += 1
    sla = get_sla(i)
    if sla["available"]:
        if sla["breached"]:      mb[ym]["sla_br"]     += 1
        else:                    mb[ym]["sla_ok"]      += 1
 
months   = sorted(mb.keys())
m_labels = [label_ym(m) for m in months]
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Row 1 — Retention donut + Monthly volume
# ─────────────────────────────────────────────────────────────────────────────
section("Ticket Volume & Retention", color=C_PURPLE_MAIN)
col_d, col_v = st.columns([1, 2])
 
with col_d:
    fig = go.Figure(go.Pie(
        labels=["Retained (N2)", "Escalated (L3)", "Still Open"],
        values=[retained, escalated, open_cnt],
        hole=0.62,
        marker=dict(colors=[C_GREEN, C_MAGENTA, C_PURPLE_MID], line=dict(color="white", width=2)),
        textinfo="percent",
        textfont=dict(size=12),
        hovertemplate="<b>%{label}</b><br>%{value} tickets (%{percent})<extra></extra>",
    ))
    fig.add_annotation(
        text=f"<b>{ret_rate}%</b><br><span style='font-size:10px'>retained</span>",
        x=0.5, y=0.5, showarrow=False,
        font=dict(size=16, color=rc),
        align="center",
    )
    fig.update_layout(title=dict(text="Retention vs L3 Escalation", font=dict(size=13, color=C_PURPLE_DARK)), height=290, **chart_layout(margin=dict(l=12, r=12, t=40, b=12)))
    st.plotly_chart(fig, use_container_width=True)
 
with col_v:
    rr_line = [
        round(mb[m]["retained"] / (mb[m]["retained"] + mb[m]["escalated"]) * 100)
        if (mb[m]["retained"] + mb[m]["escalated"]) else None
        for m in months
    ]
    fig = go.Figure([
        go.Bar(name="Retained (N2)",  x=m_labels, y=[mb[m]["retained"]  for m in months],
               marker=dict(color=C_GREEN,      line=dict(width=0)), offsetgroup=0,
               hovertemplate="<b>%{x}</b><br>Retained: %{y}<extra></extra>"),
        go.Bar(name="Escalated (L3)", x=m_labels, y=[mb[m]["escalated"] for m in months],
               marker=dict(color=C_MAGENTA,    line=dict(width=0)), offsetgroup=0,
               hovertemplate="<b>%{x}</b><br>Escalated: %{y}<extra></extra>"),
        go.Bar(name="Open",           x=m_labels, y=[mb[m]["open"]      for m in months],
               marker=dict(color=C_PURPLE_MID, line=dict(width=0)), offsetgroup=0,
               hovertemplate="<b>%{x}</b><br>Open: %{y}<extra></extra>"),
        go.Scatter(
            name="Retention %", x=m_labels, y=rr_line,
            mode="lines+markers",
            line=dict(color=C_PURPLE_MAIN, width=2.5, dash="dot"),
            marker=dict(size=7, color=C_PURPLE_MAIN, line=dict(color="white", width=1.5)),
            yaxis="y2", connectgaps=True,
            hovertemplate="<b>%{x}</b><br>Retention: %{y}%<extra></extra>",
        ),
        go.Scatter(
            name="Total tickets", x=m_labels,
            y=[mb[m]["retained"] + mb[m]["escalated"] + mb[m]["open"] for m in months],
            mode="lines+markers+text",
            line=dict(color=C_PURPLE_DARK, width=2.5),
            marker=dict(size=7, color=C_PURPLE_DARK, line=dict(color="white", width=1.5)),
            text=[mb[m]["retained"] + mb[m]["escalated"] + mb[m]["open"] for m in months],
            textposition="top center",
            textfont=dict(size=10, color=C_PURPLE_DARK),
            hovertemplate="<b>%{x}</b><br>Total: %{y}<extra></extra>",
        ),
    ])
    fig.update_layout(
        title=dict(text="Monthly Ticket Volume", font=dict(size=13, color=C_PURPLE_DARK)),
        barmode="stack", height=290,
        xaxis=dict(**AXIS_DEFAULTS),
        yaxis=dict(title="Tickets", **AXIS_DEFAULTS),
        yaxis2=dict(overlaying="y", side="right", range=[0, 110], ticksuffix="%",
                    showgrid=False, tickfont=dict(color=C_PURPLE_MAIN),
                    title=dict(text="Retention %", font=dict(color=C_PURPLE_MAIN))),
        **chart_layout(),
    )
    st.plotly_chart(fig, use_container_width=True, on_select="rerun",
                    selection_mode="points", key=f"cf_month_{fk}")
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Row 2 — SLA
# ─────────────────────────────────────────────────────────────────────────────
section("Resolution SLA Performance", color=C_GREEN)
col_sd, col_sm = st.columns([1, 2])
 
with col_sd:
    if sla_issues:
        fig = go.Figure(go.Pie(
            labels=["SLA Met", "SLA Breached"],
            values=[sla_ok, sla_breached],
            hole=0.62,
            marker=dict(colors=[C_GREEN, C_MAGENTA], line=dict(color="white", width=2)),
            textinfo="percent",
            hovertemplate="<b>%{label}</b><br>%{value} tickets (%{percent})<extra></extra>",
        ))
        sla_disp = f"{sla_rate}%" if sla_rate is not None else "—"
        fig.add_annotation(
            text=f"<b>{sla_disp}</b><br><span style='font-size:10px'>SLA met</span>",
            x=0.5, y=0.5, showarrow=False,
            font=dict(size=16, color=sc), align="center",
        )
        fig.update_layout(title=dict(text="Resolution SLA Compliance", font=dict(size=13, color=C_PURPLE_DARK)), height=290, **chart_layout(margin=dict(l=12, r=12, t=40, b=12)))
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("No SLA data available for this period.")
 
with col_sm:
    fig = go.Figure([
        go.Bar(name="SLA Met",      x=m_labels, y=[mb[m]["sla_ok"] for m in months],
               marker=dict(color=C_GREEN,  line=dict(width=0)), offsetgroup=0),
        go.Bar(name="SLA Breached", x=m_labels, y=[mb[m]["sla_br"] for m in months],
               marker=dict(color=C_MAGENTA, line=dict(width=0)), offsetgroup=0),
    ])
    fig.update_layout(
        title=dict(text="Resolution SLA Breaches by Month", font=dict(size=13, color=C_PURPLE_DARK)),
        barmode="stack", height=290,
        **chart_layout(),
    )
    st.plotly_chart(fig, use_container_width=True)
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Helper: paired horizontal bar charts
# ─────────────────────────────────────────────────────────────────────────────
def render_hbar_pair(sec_title, sec_sub, items_vol, items_rate, click_key=None):
    section(sec_title, sec_sub, color=C_MAGENTA)
    col_vol, col_rate = st.columns(2)
    bar_h = max(260, len(items_vol) * 44)
 
    with col_vol:
        st.markdown('<div class="chart-cap">Volume — Retained vs Escalated</div>', unsafe_allow_html=True)
        fig = go.Figure([
            go.Bar(
                name="Retained (N2)",
                y=[s["name"] for s in items_vol], x=[s["retained"]  for s in items_vol],
                orientation="h", marker=dict(color=C_GREEN,  line=dict(width=0)), offsetgroup=0,
                hovertemplate="<b>%{y}</b><br>Retained: %{x}<extra></extra>",
            ),
            go.Bar(
                name="Escalated (L3)",
                y=[s["name"] for s in items_vol], x=[s["escalated"] for s in items_vol],
                orientation="h", marker=dict(color=C_MAGENTA, line=dict(width=0)), offsetgroup=0,
                hovertemplate="<b>%{y}</b><br>Escalated: %{x}<extra></extra>",
            ),
        ])
        fig.update_layout(
            barmode="stack", height=bar_h,
            xaxis=dict(title="Tickets", showgrid=True, gridcolor=C_BG_S1),
            yaxis=dict(showgrid=False, tickfont=dict(size=11)),
            **chart_layout(),
        )
        if click_key:
            st.plotly_chart(fig, use_container_width=True, on_select="rerun",
                            selection_mode="points", key=click_key)
            st.caption("💡 Click a bar to filter the dashboard")
        else:
            st.plotly_chart(fig, use_container_width=True)

    with col_rate:
        st.markdown('<div class="chart-cap">Retention Rate %</div>', unsafe_allow_html=True)
        rates = [pct(s["retained"], s["total"]) for s in items_rate]
        fig = go.Figure(go.Bar(
            y=[s["name"] for s in items_rate], x=rates,
            orientation="h",
            marker=dict(color=[ret_color(r) for r in rates], line=dict(width=0)),
            text=[f"  {r}%" for r in rates],
            textposition="outside",
            textfont=dict(size=11, color=C_PURPLE_DARK),
            hovertemplate="<b>%{y}</b><br>Retention: %{x}%<br>Total: %{customdata} tickets<extra></extra>",
            customdata=[s["total"] for s in items_rate],
        ))
        fig.update_layout(
            height=bar_h,
            xaxis=dict(range=[0, 118], ticksuffix="%", showgrid=True, gridcolor=C_BG_S1),
            yaxis=dict(showgrid=False, tickfont=dict(size=11)),
            showlegend=False,
            **chart_layout(),
        )
        st.plotly_chart(fig, use_container_width=True)
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Team charts  (tribe-level roll-up: Volume × Retention)
# ─────────────────────────────────────────────────────────────────────────────
team_map = {}
for i in filtered:
    tm = get_team(i)
    if tm not in team_map: team_map[tm] = dict(retained=0, escalated=0)
    if is_retained(i): team_map[tm]["retained"] += 1
    else:              team_map[tm]["escalated"] += 1

top_teams     = sorted(
    [{"name": k, **v, "total": v["retained"] + v["escalated"]} for k, v in team_map.items()],
    key=lambda x: x["total"], reverse=True,
)[:10]
teams_by_rate = sorted(top_teams, key=lambda s: pct(s["retained"], s["total"]))

render_hbar_pair(
    "Retention & Volume by Team",
    f"{len(top_teams)} of {len(team_map)} teams",
    list(reversed(top_teams)),
    teams_by_rate,
)


# ─────────────────────────────────────────────────────────────────────────────
# Squad charts
# ─────────────────────────────────────────────────────────────────────────────
squad_map = {}
for i in filtered:
    sq = get_squad(i)
    if sq not in squad_map: squad_map[sq] = dict(retained=0, escalated=0)
    if is_retained(i): squad_map[sq]["retained"] += 1
    else:              squad_map[sq]["escalated"] += 1
 
top_squads     = sorted(
    [{"name": k, **v, "total": v["retained"] + v["escalated"]} for k, v in squad_map.items()],
    key=lambda x: x["total"], reverse=True,
)[:10]
squads_by_rate = sorted(top_squads, key=lambda s: pct(s["retained"], s["total"]))
 
render_hbar_pair(
    "Top Squads by Volume",
    f"top {len(top_squads)} of {len(squad_map)}",
    list(reversed(top_squads)),
    squads_by_rate,
    click_key=f"cf_squad_{fk}",
)
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Issue tag charts
# ─────────────────────────────────────────────────────────────────────────────
issue_map = {}
for i in filtered:
    tag = get_issue_tag(i)
    if tag not in issue_map: issue_map[tag] = dict(retained=0, escalated=0)
    if is_retained(i): issue_map[tag]["retained"] += 1
    else:              issue_map[tag]["escalated"] += 1
 
top_tags     = sorted(
    [{"name": k, **v, "total": v["retained"] + v["escalated"]} for k, v in issue_map.items()],
    key=lambda x: x["total"], reverse=True,
)[:10]
tags_by_rate = sorted(top_tags, key=lambda s: pct(s["retained"], s["total"]))
 
render_hbar_pair(
    "Top Issue Tags by Volume",
    f"top {len(top_tags)} of {len(issue_map)}",
    list(reversed(top_tags)),
    tags_by_rate,
    click_key=f"cf_tag_{fk}",
)
 
 
# ─────────────────────────────────────────────────────────────────────────────
# By Area (Project)
# ─────────────────────────────────────────────────────────────────────────────
section("By Area (Project)", color=C_PURPLE_MID)
 
areas = {}
for i in filtered:
    proj = (i["fields"].get("project") or {}).get("name", "Unknown")
    if proj not in areas: areas[proj] = dict(total=0, retained=0, escalated=0, sla_br=0, sla_tot=0)
    areas[proj]["total"] += 1
    if is_retained(i): areas[proj]["retained"] += 1
    else:              areas[proj]["escalated"] += 1
    sla = get_sla(i)
    if sla["available"]:
        areas[proj]["sla_tot"] += 1
        if sla["breached"]: areas[proj]["sla_br"] += 1
 
area_rows = [
    {
        "Project":        name,
        "Total":          a["total"],
        "Retained (N2)":  a["retained"],
        "Escalated (L3)": a["escalated"],
        "Retention Rate": f"{pct(a['retained'], a['total'])}%",
        "SLA Breached":   f"{a['sla_br']} / {a['sla_tot']}" if a["sla_tot"] else "—",
    }
    for name, a in sorted(areas.items(), key=lambda x: -x[1]["total"])
]
if area_rows:
    st.dataframe(pd.DataFrame(area_rows), hide_index=True, use_container_width=True)
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Team Workload
# ─────────────────────────────────────────────────────────────────────────────
section("Team Workload", color=C_PURPLE_MID)
 
workload = {}
for i in filtered:
    name = (i["fields"].get("assignee") or {}).get("displayName", "Unassigned")
    if name not in workload: workload[name] = dict(open=0, done=0, retained=0, escalated=0)
    if not is_done(i): workload[name]["open"] += 1
    else:              workload[name]["done"] += 1
    if is_retained(i): workload[name]["retained"] += 1
    else:              workload[name]["escalated"] += 1
 
wl_rows = [
    {
        "Assignee":     name,
        "Open":         w["open"],
        "Done":         w["done"],
        "Retained":     w["retained"],
        "Escalated L3": w["escalated"],
        "Total":        w["retained"] + w["escalated"],
        "Retention %":  f"{pct(w['retained'], w['retained'] + w['escalated'])}%",
    }
    for name, w in sorted(workload.items(), key=lambda x: -(x[1]["retained"] + x[1]["escalated"]))
]
if wl_rows:
    st.dataframe(pd.DataFrame(wl_rows), hide_index=True, use_container_width=True)
 
 
# ─────────────────────────────────────────────────────────────────────────────
# All Tickets
# ─────────────────────────────────────────────────────────────────────────────
section("All Tickets", color=C_PURPLE_MID)
 
fc1, fc2, fc3, fc4 = st.columns(4)
with fc1: status_f = st.selectbox("Status", ["All", "Done", "Open / WIP"],       key=f"fs_{fk}")
with fc2: type_f   = st.selectbox("Type",   ["All", "Retained", "Escalated L3"], key=f"ft_{fk}")
with fc3: sla_f    = st.selectbox("SLA",    ["All", "Breached", "OK"],           key=f"fl_{fk}")
with fc4: search_f = st.text_input("Search summary", placeholder="Type to search…", key=f"fq_{fk}")
 
tf = filtered[:]
if status_f == "Done":         tf = [i for i in tf if is_done(i)]
if status_f == "Open / WIP":   tf = [i for i in tf if not is_done(i)]
if type_f   == "Retained":     tf = [i for i in tf if is_retained(i)]
if type_f   == "Escalated L3": tf = [i for i in tf if not is_retained(i)]
if sla_f    == "Breached":     tf = [i for i in tf if get_sla(i)["available"] and     get_sla(i)["breached"]]
if sla_f    == "OK":           tf = [i for i in tf if get_sla(i)["available"] and not get_sla(i)["breached"]]
if search_f:                   tf = [i for i in tf if search_f.lower() in (i["fields"].get("summary") or "").lower()]
 
def fmt_sla_due(sla_info):
    """Return a human-readable deadline label."""
    bt = sla_info.get("breach_time", "")
    if not bt:
        return "—"
    try:
        dt = parse_dt(bt)
        label = dt.strftime("%d %b %Y %H:%M")
        return f"⚠ {label}" if sla_info.get("breached") else label
    except Exception:
        return "—"
 
ticket_rows = [
    {
        "Key":        f"https://gympass.atlassian.net/browse/{i['key']}",
        "Summary":    (i["fields"].get("summary") or "")[:90],
        "Project":    (i["fields"].get("project") or {}).get("key", "?"),
        "Squad":      get_squad(i),
        "Assignee":   (i["fields"].get("assignee") or {}).get("displayName", "Unassigned"),
        "Status":     (i["fields"].get("status") or {}).get("name", "?"),
        "Type":       "Retained" if is_retained(i) else "Escalated L3",
        "SLA":        ("Breached" if get_sla(i)["breached"] else "OK") if get_sla(i)["available"] else "—",
        "SLA Goal":   get_sla(i).get("goal", "—") if get_sla(i)["available"] else "—",
        "Due By":     fmt_sla_due(get_sla(i)) if get_sla(i)["available"] else "—",
        "Created":    fmt_date(i["fields"].get("created")),
        "Resolution": fmt_resolution(i["fields"].get("created"), i["fields"].get("resolutiondate")),
    }
    for i in tf
]
 
if ticket_rows:
    df_t = pd.DataFrame(ticket_rows)
    st.dataframe(
        df_t,
        hide_index=True,
        use_container_width=True,
        height=420,
        column_config={
            "Key": st.column_config.LinkColumn("Key", display_text=r"browse/(\S+)$"),
        },
    )
    st.markdown("<br>", unsafe_allow_html=True)
    csv_bytes = df_t.to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        "⬇️  Download CSV",
        data=csv_bytes,
        file_name=f"N2_dashboard_{datetime.now().strftime('%Y-%m-%d')}.csv",
        mime="text/csv",
    )
else:
    st.info("No tickets match the current filters.")


# ─────────────────────────────────────────────────────────────────────────────
# Monthly Report Generator  →  one branded .pptx per squad (opens in Google Slides)
# report.py owns the Wellhub brand palette (60-30-10), so no palette is passed.
# ─────────────────────────────────────────────────────────────────────────────
def build_decks_data(all_issues, report_ym, months_all, generated_label,
                     group_by="squad", only_entities=None):
    """Compute per-entity report payloads for report.build_decks_zip().

    `group_by` is "squad" (customfield_15420) or "team" (the tribe prefix of the
    squad, e.g. DOTS-Salesforce SMB → DOTS). A Team deck rolls up all its squads.

    Metrics mirror the dashboard: KPI/retention use is_retained (open + done),
    the monthly trend uses mutually-exclusive open/retained/escalated buckets,
    and resolution/aging use full elapsed time since ticket creation.
    """
    if group_by == "team":
        group_of, scope = get_team, "Team"
    elif group_by == "all":
        group_of, scope = (lambda i: "All Areas"), "All areas"
    else:
        group_of, scope = get_squad, "Squad"
    month_issues = [i for i in all_issues if get_ym(i) == report_ym]
    now = datetime.now(timezone.utc)
    entities = sorted({group_of(i) for i in month_issues})
    if only_entities is not None:
        entities = [e for e in entities if e in only_entities]

    # Exactly the last 3 calendar months ending at the report month (0-filled
    # for any month without tickets), so the trend is always 3 consecutive bars.
    trend_months = [shift_ym(report_ym, k) for k in (2, 1, 0)]

    # Month breakdowns for the context slides (BY TEAM / BY SQUAD). Scoped per
    # deck: a Team or Squad deck only shows its own team, never other teams'
    # squads. The "All Data" deck stays org-wide.
    def _breakdown(fn, top=None, scope_issues=None):
        m = {}
        for i in (month_issues if scope_issues is None else scope_issues):
            d = m.setdefault(fn(i), {"name": fn(i), "retained": 0, "escalated": 0})
            if is_retained(i): d["retained"] += 1
            else:              d["escalated"] += 1
        rows = sorted(({**v, "total": v["retained"] + v["escalated"]} for v in m.values()),
                      key=lambda x: -x["total"])
        return rows[:top] if top else rows

    decks = []
    for ent in entities:
        ent_m = [i for i in month_issues if group_of(i) == ent]
        if group_by == "all":
            scope_m = month_issues
        else:
            ent_teams = {get_team(i) for i in ent_m}
            scope_m = [i for i in month_issues if get_team(i) in ent_teams]
        team_breakdown  = _breakdown(get_team, scope_issues=scope_m)
        squad_breakdown = _breakdown(get_squad, top=8, scope_issues=scope_m)
        total     = len(ent_m)
        retained  = sum(1 for i in ent_m if is_retained(i))
        open_cnt  = sum(1 for i in ent_m if not is_done(i))

        res_hours = [
            h for i in ent_m
            if (h := hours_between(i["fields"].get("created"), i["fields"].get("resolutiondate"))) is not None
        ]
        open_aged = [
            ((now - c).total_seconds() / 3600, i)
            for i in ent_m if not is_done(i)
            if (c := parse_dt(i["fields"].get("created"))) is not None
        ]
        oldest_age, oldest_issue = max(open_aged, key=lambda x: x[0]) if open_aged else (None, None)

        tag_map = {}
        for i in ent_m:
            t = get_issue_tag(i)
            d = tag_map.setdefault(t, {"name": t, "retained": 0, "escalated": 0})
            if is_retained(i): d["retained"] += 1
            else:              d["escalated"] += 1
        top_tags = sorted(
            ({**v, "total": v["retained"] + v["escalated"]} for v in tag_map.values()),
            key=lambda x: -x["total"],
        )[:8]

        ent_all = [i for i in all_issues if group_of(i) == ent]
        trend = []
        for ym in trend_months:
            r = e = o = 0
            for i in ent_all:
                if get_ym(i) != ym:      continue
                if not is_done(i):       o += 1
                elif is_retained(i):     r += 1
                else:                    e += 1
            trend.append({"month": label_ym(ym), "retained": r, "escalated": e, "open": o})

        decks.append({
            "squad":       ent,
            "scope":       scope,
            "month_label": label_ym(report_ym),
            "generated":   generated_label,
            "kpis": {
                "total": total, "retained": retained, "escalated": total - retained,
                "retention_rate": pct(retained, total),
                "open": open_cnt, "done": total - open_cnt,
            },
            "aging": {
                "avg_res":  fmt_hours(statistics.mean(res_hours))   if res_hours else "—",
                "med_res":  fmt_hours(statistics.median(res_hours)) if res_hours else "—",
                "avg_age":  fmt_hours(statistics.mean([h for h, _ in open_aged])) if open_aged else "—",
                "oldest_age": fmt_hours(oldest_age) if oldest_age is not None else "—",
                "oldest_key": oldest_issue["key"] if oldest_issue else "",
                "resolved_n": len(res_hours), "open_n": open_cnt,
            },
            "top_tags":  top_tags,
            "trend":     trend,
            "by_team":   team_breakdown,
            "by_squad":  squad_breakdown,
        })
    return decks


section("Monthly Report Generator", "branded .pptx per squad/team, or one full report across all areas", color=C_GREEN)

if not months_avail:
    st.info("No months available in the current date range.")
else:
    month_opts = list(reversed(months_avail))  # latest first
    rc0, rc1, rc2 = st.columns([1.3, 1, 2])
    with rc0:
        group_choice = st.radio("Group by", ["Squad", "Team", "All Data"], horizontal=True, key=f"rep_grp_{fk}")
    with rc1:
        rep_label = st.selectbox("Report month", [label_ym(m) for m in month_opts], key=f"rep_mo_{fk}")
    report_ym = next((m for m in month_opts if label_ym(m) == rep_label), month_opts[0])

    gmode = {"Squad": "squad", "Team": "team", "All Data": "all"}[group_choice]
    if gmode == "all":
        chosen = None  # one combined deck across everything
        with rc2:
            st.markdown('<div style="height:28px"></div>', unsafe_allow_html=True)
            st.caption("📦 One combined deck covering **all areas** — every squad and team aggregated.")
    else:
        group_of = get_team if gmode == "team" else get_squad
        entity_opts = sorted({group_of(i) for i in issues if get_ym(i) == report_ym})
        with rc2:
            chosen = st.multiselect(f"{group_choice}s to include", entity_opts, default=entity_opts, key=f"rep_ent_{group_choice}_{fk}")

    st.caption(
        "ℹ️ The report loads its own data: the full report month plus the two "
        "prior months (for the trend) — independent of the sidebar date range."
    )

    btn_label = "Generate full report" if gmode == "all" else f"Generate {group_choice.lower()} decks"
    if st.button(f"🛠️  {btn_label}", type="primary"):
        if gmode != "all" and not chosen:
            st.warning(f"Pick at least one {group_choice.lower()}.")
        else:
            with st.spinner("Building report…"):
                try:
                    import report
                    # Fetch a dedicated window: report month + 2 prior months, so
                    # the monthly data is complete and the trend always has 3 months.
                    ry, rm = map(int, report_ym.split("-"))
                    start_ym = shift_ym(report_ym, 2)
                    from_date = f"{start_ym}-01"
                    to_date   = f"{report_ym}-{calendar.monthrange(ry, rm)[1]:02d}"
                    report_issues = fetch_all_issues(from_date, to_date, email, token, JIRA_FIELDS)
                    decks = build_decks_data(
                        report_issues, report_ym, months_avail, datetime.now().strftime("%d %b %Y"),
                        group_by=gmode, only_entities=(set(chosen) if chosen else None),
                    )
                    st.session_state.report_zip = report.build_decks_zip(decks)
                    st.session_state.report_zip_name = (
                        f"N2_full_report_{report_ym}.zip" if gmode == "all"
                        else f"N2_{gmode}_reports_{report_ym}.zip")
                    st.session_state.report_zip_count = len(decks)
                except ImportError:
                    st.session_state.report_zip = None
                    st.error("`python-pptx` isn't installed. Run `pip install python-pptx` (it's in requirements.txt).")
                except requests.HTTPError as e:
                    st.session_state.report_zip = None
                    st.error(f"Jira API error while loading report data: {e}")

    if st.session_state.get("report_zip"):
        st.success(f"✓ {st.session_state.get('report_zip_count', 0)} deck(s) ready — 7 slides each.")
        st.download_button(
            "⬇️  Download reports (ZIP)",
            data=st.session_state.report_zip,
            file_name=st.session_state.get("report_zip_name", "N2_squad_reports.zip"),
            mime="application/zip",
        )