"""
Year Wrapped for the CX Tech N2 dashboard — a Spotify-Wrapped-style story.

Two layers, deliberately kept apart (same split as report.py):

  * compute_wrapped()  — pure function: Jira-shaped issue dicts in, a plain
    stats dict out. Field accessors (is_retained, get_squad, ...) are injected
    via `acc`, so this module never imports app.py.
  * card builders      — stats dict in, an HTML string out (one per card),
    plus render_story() which owns Streamlit navigation. streamlit is imported
    lazily inside render_story(), so everything else runs without it.

Public API:
    CARD_COUNT                                  # number of cards in the story
    compute_wrapped(issues, year, acc, today=None) -> dict
    render_card(index, stats, palette=None) -> str      # HTML for card `index`
    story_css() -> str                                  # shared CSS (animations, layout)
    present_css() -> str                                # extra CSS for presentation mode
    KEYS_JS                                             # keyboard/clicker handler script
    render_story(stats, palette=None, on_close=None, state_key="wrapped_idx")
                                                        # Streamlit UI: card + Back/Present/Close/Next

`acc` is a dict (or any object) exposing these callables, taken from app.py:
    is_retained(issue) -> bool       is_done(issue) -> bool
    get_squad(issue)   -> str        get_issue_tag(issue) -> str
    get_sla(issue)     -> dict       parse_dt(str) -> datetime | None
    hours_between(created, resolved) -> float | None
    fmt_hours(hours)   -> str
"""

import html
import statistics
from datetime import date

# Number of cards in the story: the length of CARD_BUILDERS (defined below).
CARD_COUNT = 12

DEFAULT_PALETTE = {
    "dark":       "#1B1340",   # dark purple
    "medium":     "#5B4191",   # medium purple
    "main":       "#A880FF",   # main purple
    "light":      "#DDCCFF",   # light purple
    "magenta":    "#F2496B",
    "magenta_lt": "#FFEBF1",
    "green":      "#0C8046",
    "green_dark": "#034036",
    "lime":       "#DCFF79",
    "bg":         "#FBF8EC",   # off-white
}

MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July",
               "August", "September", "October", "November", "December"]
MONTH_ABBR = [m[:3] for m in MONTH_NAMES]
WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
                 "Saturday", "Sunday"]
WEEKDAY_ABBR = [d[:3] for d in WEEKDAY_NAMES]

UNKNOWN = "Unknown"   # what get_squad / get_issue_tag return when the field is empty

TOP_SQUADS = 5
TOP_TAGS = 3
TOP_PEOPLE = 5

# Display names left out of BOTH people rankings (escalation targets and top
# reporters). Matching ignores case and extra whitespace.
# "Infra SVC Salesforce Dispatcher" is a Salesforce-to-Jira automation that creates
# tickets, so it would always be #1 on "who opens the most Jira".
# Ignored tickets still count in the share denominators; they are reported in
# the stats under "ignored" (kept separate from "app_reporters" and from
# unassigned/no-reporter, and never counted twice).
IGNORED_PEOPLE = ("Infra SVC Salesforce Dispatcher",)


# ─────────────────────────────────────────────────────────────────────────────
# Stats computation (pure)
# ─────────────────────────────────────────────────────────────────────────────
def _acc_fn(acc, name):
    return acc[name] if isinstance(acc, dict) else getattr(acc, name)


def _acc_opt(acc, name):
    """Like _acc_fn, but returns None when the accessor is not provided."""
    if isinstance(acc, dict):
        return acc.get(name)
    return getattr(acc, name, None)


def _person(raw):
    """Normalise an accessor result to {"id", "name", "is_app"} or None.

    Only a non-empty NAME counts as a person (whitespace collapsed to single
    spaces so it stays on one HTML line); the raw id is never shown.
    """
    if not isinstance(raw, dict):
        return None
    name = " ".join(str(raw.get("name") or "").split())
    if not name:
        return None
    return {"id": str(raw.get("id") or name), "name": name, "is_app": bool(raw.get("is_app"))}


def _norm_name(name):
    """Case- and whitespace-insensitive form of a display name."""
    return " ".join(str(name).split()).casefold()


def _rank_people(counts, names, total, limit):
    """Top `limit` people by count desc, then name asc, then id (deterministic).

    `counts` is keyed by account id, so different people who happen to share a
    display name stay separate rows.
    """
    rows = sorted(counts.items(), key=lambda kv: (-kv[1], names[kv[0]].casefold(), names[kv[0]], kv[0]))
    return [{"id": pid, "name": names[pid], "count": c, "share": _pct(c, total)}
            for pid, c in rows[:limit]]


def _pct(n, total):
    return round(n * 100 / total) if total else 0


def _first_max(counts):
    """Index of the largest count; ties go to the lowest index (earliest)."""
    return max(range(len(counts)), key=lambda i: (counts[i], -i))


def _ranked(counter, total, limit):
    """Top `limit` entries by count desc, then name asc (deterministic ties)."""
    rows = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    return [{"name": n, "count": c, "share": _pct(c, total), "unknown": n == UNKNOWN}
            for n, c in rows]


def _period_days(year, today):
    """Calendar days the story covers: the whole year, or Jan 1 .. `today` inclusive."""
    last = min(today, date(year, 12, 31))
    return max((last - date(year, 1, 1)).days + 1, 0)


def _trim(x):
    """One decimal, with a trailing ".0" dropped."""
    text = f"{x:.1f}"
    return text[:-2] if text.endswith(".0") else text


def fmt_interval(hours):
    """Words for 'one ticket every ...': minutes, hours or days (None if no interval)."""
    if hours is None or hours <= 0:
        return None
    if hours < 1:
        minutes = max(1, round(hours * 60))
        if minutes < 60:
            return "minute" if minutes == 1 else f"{minutes} minutes"
        hours = 1.0
    if round(hours, 1) < 24:
        h = round(hours, 1)
        return "hour" if h == 1 else f"{_trim(h)} hours"
    d = round(hours / 24, 1)
    return "day" if d == 1 else f"{_trim(d)} days"


def _top_known(pairs):
    """Most frequent name that is not UNKNOWN as {"name","count"}, ties by name; None if none."""
    counts = {}
    for name in pairs:
        if name != UNKNOWN:
            counts[name] = counts.get(name, 0) + 1
    if not counts:
        return None
    name, count = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0]
    return {"name": name, "count": count}


def compute_wrapped(issues, year, acc, today=None):
    """Compute every card's numbers for tickets *created in* `year`.

    `today` (a date) only decides whether the year is still in progress; it
    defaults to date.today(). Tickets with a missing `created` value, or one
    parsed to another year, are skipped. A `created` value the accessor cannot
    parse raises (e.g. ValueError): the caller is expected to report it.
    """
    today = today or date.today()
    is_retained   = _acc_fn(acc, "is_retained")
    is_done       = _acc_fn(acc, "is_done")
    get_squad     = _acc_fn(acc, "get_squad")
    get_issue_tag = _acc_fn(acc, "get_issue_tag")
    get_sla       = _acc_fn(acc, "get_sla")
    parse_dt      = _acc_fn(acc, "parse_dt")
    hours_between = _acc_fn(acc, "hours_between")
    fmt_hours     = _acc_fn(acc, "fmt_hours")
    # People accessors are optional: without them the two people cards show
    # their "no data" state instead of raising.
    get_assignee  = _acc_opt(acc, "get_assignee")
    get_reporter  = _acc_opt(acc, "get_reporter")
    ignored = {_norm_name(n) for n in IGNORED_PEOPLE}

    partial = today < date(year, 12, 31)
    # months_elapsed deliberately counts the in-progress month as a full month
    # (a known approximation: avg_per_month is slightly low early in a month).
    if not partial:
        months_elapsed = 12
    elif year == today.year:
        months_elapsed = today.month
    else:
        months_elapsed = 0 if year > today.year else 12

    monthly = [0] * 12
    weekdays = [0] * 7
    daily, day_attrs = {}, {}    # created date (in the ticket's own offset) -> count / [(tag, squad)]
    squads, tags = {}, {}
    total = done = retained = 0
    sla_available = sla_breached = 0
    res_hours = []
    esc_counts, esc_names = {}, {}
    rep_counts, rep_names = {}, {}
    esc_total = esc_unassigned = esc_ignored = esc_app = 0
    rep_missing = rep_app = rep_ignored = 0

    for issue in issues or []:
        fields = issue.get("fields", {})
        created = parse_dt(fields.get("created"))
        if created is None or created.year != year:
            continue
        total += 1
        monthly[created.month - 1] += 1
        weekdays[created.weekday()] += 1
        day = created.date()
        daily[day] = daily.get(day, 0) + 1
        if is_done(issue):
            done += 1
        was_retained = is_retained(issue)
        if was_retained:
            retained += 1
        squad = get_squad(issue)
        squads[squad] = squads.get(squad, 0) + 1
        tag = get_issue_tag(issue)
        tags[tag] = tags.get(tag, 0) + 1
        day_attrs.setdefault(day, []).append((tag, squad))

        # People cards: who received our escalations / who opened the tickets.
        if not was_retained:
            esc_total += 1
            if get_assignee:
                who = _person(get_assignee(issue))
                if who is None:
                    esc_unassigned += 1
                elif who["is_app"]:
                    esc_app += 1
                elif _norm_name(who["name"]) in ignored:
                    esc_ignored += 1
                else:
                    esc_counts[who["id"]] = esc_counts.get(who["id"], 0) + 1
                    esc_names.setdefault(who["id"], who["name"])
        if get_reporter:
            who = _person(get_reporter(issue))
            if who is None:
                rep_missing += 1
            elif who["is_app"]:
                rep_app += 1
            elif _norm_name(who["name"]) in ignored:
                rep_ignored += 1
            else:
                rep_counts[who["id"]] = rep_counts.get(who["id"], 0) + 1
                rep_names.setdefault(who["id"], who["name"])

        sla = get_sla(issue) or {}
        if sla.get("available"):
            sla_available += 1
            if sla.get("breached"):
                sla_breached += 1

        if fields.get("resolutiondate"):
            h = hours_between(fields.get("created"), fields.get("resolutiondate"))
            if h is not None and h >= 0:
                res_hours.append(h)

    busiest_month = busiest_weekday = None
    if total:
        m = _first_max(monthly)
        busiest_month = {"index": m + 1, "name": MONTH_NAMES[m], "count": monthly[m]}
        w = _first_max(weekdays)
        busiest_weekday = {"index": w, "name": WEEKDAY_NAMES[w], "count": weekdays[w]}

    # Day of Chaos: the single calendar day with the most tickets (ties: earliest).
    # ALL tickets count, automation-created ones included: this is about load.
    period_days = _period_days(year, today)
    chaos = None
    if total:
        best = max(daily, key=lambda d: (daily[d], -d.toordinal()))
        per_day = (total / period_days) if period_days else 0.0
        attrs = day_attrs[best]
        chaos = {
            "date": best.isoformat(),
            "label": f"{WEEKDAY_NAMES[best.weekday()]}, {best.day} {MONTH_NAMES[best.month - 1]}",
            "weekday": WEEKDAY_NAMES[best.weekday()],
            "count": daily[best],
            "per_day": per_day,
            "ratio": (daily[best] / per_day) if per_day else None,
            "top_tag": _top_known(t for t, _ in attrs),
            "top_squad": _top_known(q for _, q in attrs),
        }
    # 24/7 elapsed time: Jan 1 00:00 to the end of the year, or to the end of `today`.
    interval_hours = (period_days * 24 / total) if (total and period_days) else None

    median_h = statistics.median(res_hours) if res_hours else None
    fastest_h = min(res_hours) if res_hours else None
    sla_met = sla_available - sla_breached

    return {
        "year": year,
        "partial": partial,
        "months_elapsed": months_elapsed,
        "total": total,
        "done": done,
        "avg_per_month": (total / months_elapsed) if months_elapsed else 0.0,   # kept for callers; not displayed
        "period_days": period_days,
        "ticket_interval": {"hours": interval_hours, "label": fmt_interval(interval_hours)},
        "day_of_chaos": chaos,
        "monthly": monthly,
        "busiest_month": busiest_month,
        "retention": {
            "retained": retained,
            "escalated": total - retained,
            "rate": _pct(retained, total),
        },
        "resolution": {
            "resolved_n": len(res_hours),
            "median_hours": median_h,
            "fastest_hours": fastest_h,
            "median_label": fmt_hours(median_h) if median_h is not None else "—",
            "fastest_label": fmt_hours(fastest_h) if fastest_h is not None else "—",
        },
        "sla": {
            "available_n": sla_available,
            "breached": sla_breached,
            "met": sla_met,
            "compliance": _pct(sla_met, sla_available) if sla_available else None,
        },
        "tags": _ranked(tags, total, TOP_TAGS),
        "squads": _ranked(squads, total, TOP_SQUADS),
        "weekdays": weekdays,
        "busiest_weekday": busiest_weekday,
        # Assignees of ESCALATED (= not retained) tickets, integrations ("app"
        # accounts) excluded. share = count / all escalated tickets of the year
        # (unassigned, app and ignored ones included in the denominator).
        "escalation_targets": {
            "available": get_assignee is not None,
            "escalated_total": esc_total,
            "unassigned": esc_unassigned,
            "app_assignees": esc_app,
            "ignored": esc_ignored,
            "people": _rank_people(esc_counts, esc_names, esc_total, TOP_PEOPLE),
        },
        # Reporters over ALL tickets of the year, integrations ("app" accounts)
        # excluded. share = count / all tickets of the year.
        "top_reporters": {
            "available": get_reporter is not None,
            "tickets": total,
            "no_reporter": rep_missing,
            "app_reporters": rep_app,
            "ignored": rep_ignored,
            "people": _rank_people(rep_counts, rep_names, total, TOP_PEOPLE),
        },
    }


# ─────────────────────────────────────────────────────────────────────────────
# HTML helpers
# ─────────────────────────────────────────────────────────────────────────────
# NOTE: every builder returns ONE line of HTML with no blank lines or leading
# indentation — Streamlit's markdown parser would otherwise treat indented or
# blank-line-separated chunks as code blocks / paragraphs.
def _esc(value):
    """HTML-escape, and collapse any whitespace run (newlines included) to one space.

    Ticket-derived strings can contain newlines; a blank line would end the raw-HTML
    block in Streamlit's markdown parser, so everything shown goes through here.
    """
    return html.escape(" ".join(str(value).split()), quote=True)


def _num(n):
    return f"{int(n):,}"


def _pal(palette):
    merged = dict(DEFAULT_PALETTE)
    if palette:
        merged.update(palette)
    return merged


def _span(stats):
    """Wording helper for the covered period."""
    return "so far in" if stats.get("partial") else "in"


def _bars(counts, labels, highlight, base, hi, text, max_h=100):
    """A row of vertical CSS bars with a short label under each."""
    peak = max(counts) if counts else 0
    cols = []
    for i, (c, lab) in enumerate(zip(counts, labels)):
        h = max(round(c * max_h / peak), 3) if peak and c else 3
        color = hi if i == highlight else base
        cols.append(
            f'<div class="wr-bar-col" title="{_esc(lab)}: {_num(c)}">'
            f'<div class="wr-bar" style="height:{h}%;background:{color}"></div>'
            f'<span style="color:{text}">{_esc(lab)}</span></div>'
        )
    return f'<div class="wr-bars">{"".join(cols)}</div>'


def _chip(text, p):
    return f'<span class="wr-chip" style="background:{p["lime"]};color:{p["dark"]}">{_esc(text)}</span>'


def _dots(index, fg):
    dots = "".join(
        f'<i class="wr-dot{" wr-dot-on" if k <= index else ""}" style="background:{fg}"></i>'
        for k in range(CARD_COUNT)
    )
    return f'<div class="wr-dots">{dots}</div>'


# card index -> (gradient stops, foreground colour, accent colour) as palette keys
_THEMES = [
    (("dark", "medium", "main"),        "bg",   "lime"),     # 1 intro
    (("magenta", "medium", "dark"),     "bg",   "lime"),     # 2 total
    (("lime", "bg"),                    "dark", "magenta"),  # 3 busiest month
    (("green_dark", "green"),           "bg",   "lime"),     # 4 retention
    (("dark", "medium"),                "bg",   "main"),     # 5 speed
    (("medium", "magenta"),             "bg",   "lime"),     # 6 SLA
    (("main", "medium"),                "bg",   "lime"),     # 7 tag
    (("dark", "green_dark"),            "bg",   "lime"),     # 8 squads
    (("green_dark", "medium"),          "bg",   "light"),    # 9 escalation target
    (("magenta", "dark"),               "bg",   "lime"),     # 10 top reporter
    (("light", "main"),                 "dark", "magenta"),  # 11 day of chaos
    (("dark", "medium", "magenta"),     "bg",   "lime"),     # 12 recap
]


def _shell(index, eyebrow, inner, p, extra_style=""):
    stops, fg_key, accent_key = _THEMES[index]
    fg, accent = p[fg_key], p[accent_key]
    gradient = f'linear-gradient(145deg,{",".join(p[s] for s in stops)})'
    return (
        f'<div class="wr-card" data-card="{index + 1}" '
        f'style="background:{gradient};color:{fg};--wr-accent:{accent}' + (f";{extra_style}" if extra_style else "") + '">'
        f'<div class="wr-top"><span class="wr-eyebrow">{_esc(eyebrow)}</span>'
        f'<span class="wr-count">{index + 1} / {CARD_COUNT}</span></div>'
        f'<div class="wr-body">{inner}</div>'
        f'{_dots(index, fg)}'
        f'</div>'
    )


# ─────────────────────────────────────────────────────────────────────────────
# Card builders  (stats, palette) -> HTML
# ─────────────────────────────────────────────────────────────────────────────
def card_intro(stats, palette=None):
    p = _pal(palette)
    year = _esc(stats["year"])
    sub = (f"{_num(stats['total'])} tickets handled {_span(stats)} {year}. Let's look back."
           if stats["total"] else f"Let's look back at {year}.")
    inner = (
        f'<div class="wr-emoji">🎁</div>'
        f'<div class="wr-hero wr-hero-text">Your {year}<br>N2 Wrapped</div>'
        f'<div class="wr-sub">{sub}</div>'
        f'<div class="wr-sub wr-dim">CX Tech N2 · Wellhub</div>'
    )
    return _shell(0, "Welcome", inner, p)


def card_total(stats, palette=None):
    p = _pal(palette)
    label = (stats.get("ticket_interval") or {}).get("label")
    if label:
        sub = f'<div class="wr-sub">That\'s one ticket every <b>{_esc(label)}</b>, day and night.</div>'
    else:
        sub = ""
    inner = (
        f'<div class="wr-hero">{_num(stats["total"])}</div>'
        f'<div class="wr-title">tickets handled {_span(stats)} {_esc(stats["year"])}</div>'
        + sub
    )
    return _shell(1, "Total volume", inner, p)


def card_busiest_month(stats, palette=None):
    p = _pal(palette)
    bm = stats.get("busiest_month")
    if bm:
        inner = (
            f'<div class="wr-hero wr-hero-text">{_esc(bm["name"])}</div>'
            f'<div class="wr-title"><b>{_num(bm["count"])}</b> tickets — your busiest month</div>'
            + _bars(stats["monthly"], [m[0] for m in MONTH_ABBR], bm["index"] - 1,
                    base=p["medium"], hi=p["magenta"], text=p["dark"])
        )
    else:
        inner = '<div class="wr-title">No tickets yet — no busiest month to crown.</div>'
    return _shell(2, "Busiest month", inner, p)


def card_retention(stats, palette=None):
    p = _pal(palette)
    r = stats["retention"]
    inner = (
        f'<div class="wr-hero">{r["rate"]}%</div>'
        f'<div class="wr-title">of tickets were retained by N2</div>'
        f'<div class="wr-sub"><b>{_num(r["retained"])}</b> retained · '
        f'<b>{_num(r["escalated"])}</b> escalated</div>'
    )
    return _shell(3, "Retention rate", inner, p)


def card_resolution(stats, palette=None):
    p = _pal(palette)
    r = stats["resolution"]
    if r["resolved_n"]:
        inner = (
            f'<div class="wr-hero">{_esc(r["median_label"])}</div>'
            f'<div class="wr-title">median time to resolve a ticket</div>'
            f'<div class="wr-sub">Fastest fix: <b>{_esc(r["fastest_label"])}</b> · '
            f'across {_num(r["resolved_n"])} resolved tickets</div>'
        )
    else:
        inner = (
            '<div class="wr-hero wr-hero-text">—</div>'
            '<div class="wr-title">No resolved tickets to time yet.</div>'
            '<div class="wr-sub">Check back once some tickets are closed.</div>'
        )
    return _shell(4, "Resolution speed", inner, p)


def card_sla(stats, palette=None):
    p = _pal(palette)
    s = stats["sla"]
    if s["compliance"] is not None:
        inner = (
            f'<div class="wr-hero">{s["compliance"]}%</div>'
            f'<div class="wr-title">of tickets stayed within SLA</div>'
            f'<div class="wr-sub"><b>{_num(s["met"])}</b> on time · '
            f'<b>{_num(s["breached"])}</b> breached · '
            f'{_num(s["available_n"])} tickets with an SLA</div>'
        )
    else:
        inner = (
            '<div class="wr-hero wr-hero-text">No SLA data</div>'
            f'<div class="wr-title">No SLA was tracked on {_esc(stats["year"])} tickets.</div>'
            '<div class="wr-sub">Nothing to measure here — on to the next one.</div>'
        )
    return _shell(5, "SLA compliance", inner, p)


def card_tag(stats, palette=None):
    p = _pal(palette)
    tags = stats["tags"]
    if tags:
        top = tags[0]
        name = _esc(top["name"])
        if top["unknown"]:
            name += " " + _chip("no tag set", p)
        rest = "".join(
            f'<li><span>{i}. {_esc(t["name"])}</span><b>{_num(t["count"])}</b></li>'
            for i, t in enumerate(tags[1:], start=2)
        )
        inner = (
            f'<div class="wr-hero wr-hero-text wr-hero-md">{name}</div>'
            f'<div class="wr-title"><b>{_num(top["count"])}</b> tickets · '
            f'{top["share"]}% of everything</div>'
            + (f'<ul class="wr-list">{rest}</ul>' if rest else "")
        )
    else:
        inner = '<div class="wr-title">No tags to rank yet.</div>'
    return _shell(6, "Top issue tag", inner, p)


def card_squads(stats, palette=None):
    p = _pal(palette)
    squads = stats["squads"]
    if squads:
        peak = squads[0]["count"] or 1
        rows = []
        for i, s in enumerate(squads, start=1):
            name = _esc(s["name"])
            if s["unknown"]:
                name += " " + _chip("no squad set on ticket", p)
            width = max(round(s["count"] * 100 / peak), 4)
            rows.append(
                f'<div class="wr-rank"><span class="wr-rank-n">{i}</span>'
                f'<div class="wr-rank-main"><div class="wr-rank-name">{name}</div>'
                f'<div class="wr-rank-track"><div class="wr-rank-fill" '
                f'style="width:{width}%;background:{p["lime"] if i == 1 else p["main"]}"></div></div></div>'
                f'<span class="wr-rank-count">{_num(s["count"])}'
                f'<small>{s["share"]}%</small></span></div>'
            )
        inner = (
            '<div class="wr-title wr-title-lg">Squads sending you the most work</div>'
            + "".join(rows)
        )
    else:
        inner = '<div class="wr-title">No squads to rank yet.</div>'
    return _shell(7, "Top squads", inner, p)


def _people_card(index, eyebrow, people, p, tagline, unit, share_text, fallback, footnote=""):
    """Podium layout: the #1 person as a hero, then ranks 2-5 as bars."""
    if not people:
        title, sub = fallback
        inner = (
            '<div class="wr-emoji">🫶</div>'
            f'<div class="wr-title wr-title-lg">{_esc(title)}</div>'
            f'<div class="wr-sub">{_esc(sub)}</div>'
        )
        return _shell(index, eyebrow, inner, p)
    top = people[0]
    peak = top["count"] or 1
    rows = []
    for i, person in enumerate(people[1:], start=2):
        width = max(round(person["count"] * 100 / peak), 4)
        rows.append(
            f'<div class="wr-rank"><span class="wr-rank-n">{i}</span>'
            f'<div class="wr-rank-main"><div class="wr-rank-name wr-clamp2">{_esc(person["name"])}</div>'
            f'<div class="wr-rank-track"><div class="wr-rank-fill" '
            f'style="width:{width}%;background:{p["main"]}"></div></div></div>'
            f'<span class="wr-rank-count">{_num(person["count"])}'
            f'<small>{person["share"]}%</small></span></div>'
        )
    inner = (
        f'<div class="wr-hero wr-hero-text wr-name wr-clamp2">{_esc(top["name"])}</div>'
        f'<div class="wr-title">{_esc(tagline)}</div>'
        f'<div class="wr-sub"><b>{_num(top["count"])}</b> {_esc(unit)} · '
        f'<b>{top["share"]}%</b> {_esc(share_text)}</div>'
        + "".join(rows)
        + (f'<div class="wr-foot">{_esc(footnote)}</div>' if footnote else "")
    )
    return _shell(index, eyebrow, inner, p)


def _plural(n, one, many):
    return f"{_num(n)} {one if n == 1 else many}"


def card_escalation_target(stats, palette=None):
    p = _pal(palette)
    et = stats.get("escalation_targets") or {}
    total, unassigned = et.get("escalated_total", 0), et.get("unassigned", 0)
    if not et.get("available"):
        fallback = ("No assignee data", "Assignees weren't loaded for these tickets.")
    elif not total:
        fallback = (f"No escalations {_span(stats)} {stats['year']}",
                    "Nothing to hand off. The team kept it all in-house. 🎉")
    else:
        fallback = ("No named assignee on escalations",
                    f"None of the {_plural(total, 'escalated ticket', 'escalated tickets')} "
                    "went to a named person.")
    parts = []
    if unassigned:
        parts.append(f"{_plural(unassigned, 'escalated ticket', 'escalated tickets')} with no "
                     "assignee not ranked")
    automation = (et.get("app_assignees") or 0) + (et.get("ignored") or 0)
    if automation:
        parts.append(f"{_plural(automation, 'automation ticket', 'automation tickets')} not ranked")
    note = ("; ".join(parts) + ".") if parts else ""
    return _people_card(8, "Who we asked for help the most", et.get("people") or [], p,
                        "was our most-called escalation partner 🤝",
                        "escalations", "of everything we escalated", fallback, note)


def card_top_reporter(stats, palette=None):
    p = _pal(palette)
    tr = stats.get("top_reporters") or {}
    if not tr.get("available"):
        fallback = ("No reporter data", "Reporters weren't loaded for these tickets.")
    else:
        fallback = ("No named reporters", "None of these tickets has a person as reporter.")
    parts = []
    automation = (tr.get("app_reporters") or 0) + (tr.get("ignored") or 0)
    if automation:
        parts.append(f"{_plural(automation, 'automation ticket', 'automation tickets')} not ranked")
    if tr.get("no_reporter"):
        parts.append(f"{_plural(tr['no_reporter'], 'ticket', 'tickets')} with no reporter not ranked")
    note = ("; ".join(parts) + ".") if parts else ""
    return _people_card(9, "Who opens the most Jira", tr.get("people") or [], p,
                        "keeps the queue interesting 🎫",
                        "tickets opened", "of all tickets", fallback, note)


def _ratio_text(ratio):
    """'7.8 times a normal day', or a plain phrase when the day was barely above average."""
    if ratio is None:
        return ""
    r = round(ratio, 1)
    if r <= 1.0:
        return "a day just like any other"
    return f"{_trim(r)} times a normal day"


def card_chaos(stats, palette=None):
    p = _pal(palette)
    c = stats.get("day_of_chaos")
    if not c:
        inner = '<div class="wr-title">No tickets yet — no day of chaos to crown.</div>'
        return _shell(10, "Day of Chaos", inner, p, extra_style="--wr-tile:rgba(27,19,64,.09)")
    ratio = _ratio_text(c.get("ratio"))
    tiles = []
    for what, key in (("Top tag", "top_tag"), ("Top squad", "top_squad")):
        top = c.get(key)
        if top:
            tiles.append(f'<div class="wr-tile"><b>{_esc(top["name"])}</b>'
                         f'<span>{what} · {_plural(top["count"], "ticket", "tickets")}</span></div>')
    drivers = f'<div class="wr-grid wr-grid-2">{"".join(tiles)}</div>' if tiles else ""
    bw = stats.get("busiest_weekday")
    weekday = (f'<div class="wr-sub wr-dim">{_esc(bw["name"])}s are your busiest weekday '
               f'({_plural(bw["count"], "ticket", "tickets")})</div>') if bw else ""
    inner = (
        f'<div class="wr-chaos-date">{_esc(c["label"])}</div>'
        f'<div class="wr-hero">{_num(c["count"])}</div>'
        f'<div class="wr-title"><b>tickets in a single day</b>'
        + (f' · {_esc(ratio)}' if ratio else "") + '</div>'
        + drivers + weekday
    )
    return _shell(10, "Day of Chaos", inner, p, extra_style="--wr-tile:rgba(27,19,64,.09)")


def card_recap(stats, palette=None):
    p = _pal(palette)
    bm = stats.get("busiest_month")
    comp = stats["sla"]["compliance"]
    top_squad = stats["squads"][0]["name"] if stats["squads"] else "—"
    tiles = [
        (_num(stats["total"]), "tickets"),
        (f'{stats["retention"]["rate"]}%', "retained"),
        (stats["resolution"]["median_label"], "median resolution"),
        (f"{comp}%" if comp is not None else "—", "within SLA"),
        (bm["name"] if bm else "—", "busiest month"),
        (top_squad, "top squad"),
    ]
    grid = "".join(
        f'<div class="wr-tile"><b>{_esc(v)}</b><span>{_esc(lab)}</span></div>'
        for v, lab in tiles
    )
    year = stats["year"]
    closing = (f"Thank you — here's to the rest of {_esc(year)}! 🥂" if stats["partial"]
               else f"Thank you — here's to {_esc(year + 1)}! 🥂")
    inner = (
        f'<div class="wr-title wr-title-lg">Your {_esc(year)} in numbers</div>'
        f'<div class="wr-grid">{grid}</div>'
        f'<div class="wr-sub">{closing}</div>'
    )
    return _shell(CARD_COUNT - 1, "That's a wrap", inner, p)


def card_empty(stats, palette=None):
    """Friendly fallback shown instead of the story when the year has no tickets."""
    p = _pal(palette)
    inner = (
        '<div class="wr-emoji">🌱</div>'
        f'<div class="wr-hero wr-hero-text wr-hero-md">Nothing to wrap for {_esc(stats["year"])} yet</div>'
        '<div class="wr-sub">No tickets were created in this year. '
        'Try another year from the sidebar.</div>'
    )
    return (
        f'<div class="wr-card" data-card="0" style="background:linear-gradient(145deg,'
        f'{p["dark"]},{p["medium"]});color:{p["bg"]};--wr-accent:{p["lime"]}">'
        f'<div class="wr-top"><span class="wr-eyebrow">Year Wrapped</span></div>'
        f'<div class="wr-body">{inner}</div></div>'
    )


CARD_BUILDERS = [
    card_intro, card_total, card_busiest_month, card_retention, card_resolution,
    card_sla, card_tag, card_squads, card_escalation_target, card_top_reporter,
    card_chaos, card_recap,
]
assert len(CARD_BUILDERS) == CARD_COUNT == len(_THEMES)


def render_card(index, stats, palette=None):
    """HTML for the 0-based card `index` (clamped into range)."""
    index = max(0, min(int(index), CARD_COUNT - 1))
    return CARD_BUILDERS[index](stats, palette)


# ─────────────────────────────────────────────────────────────────────────────
# CSS
# ─────────────────────────────────────────────────────────────────────────────
def story_css():
    """Layout + CSS-only entrance animations for the story cards."""
    return """<style>
  /* Story mode: centre everything in a ~720px column */
  [data-testid="stMainBlockContainer"], .block-container { max-width: 760px !important; margin: 0 auto; }
  .wr-card {
      position: relative; display: flex; flex-direction: column;
      min-height: 70vh; padding: 28px 32px 22px; border-radius: 28px;
      box-shadow: 0 18px 50px rgba(27,19,64,.28); overflow: hidden;
      font-family: Inter, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
      animation: wr-scale .45s ease-out both;
  }
  .wr-top { display: flex; justify-content: space-between; align-items: center; }
  .wr-eyebrow {
      font-size: 12px; font-weight: 800; letter-spacing: .14em; text-transform: uppercase;
      color: var(--wr-accent); animation: wr-fade .6s ease-out .1s both;
  }
  .wr-count { font-size: 12px; font-weight: 700; opacity: .7; }
  .wr-body { flex: 1; display: flex; flex-direction: column; justify-content: center; gap: 14px; padding: 18px 0; }
  .wr-emoji { font-size: 64px; animation: wr-pop .7s cubic-bezier(.2,1.4,.4,1) .15s both; }
  .wr-hero {
      font-size: clamp(72px, 15vw, 132px); font-weight: 900; line-height: .95;
      letter-spacing: -.03em; animation: wr-pop .7s cubic-bezier(.2,1.4,.4,1) .2s both;
      overflow-wrap: anywhere;
  }
  .wr-hero-text { font-size: clamp(44px, 9vw, 84px); line-height: 1.02; }
  .wr-hero-md   { font-size: clamp(36px, 7vw, 60px); }
  .wr-title { font-size: 22px; font-weight: 700; line-height: 1.25; animation: wr-rise .6s ease-out .45s both; }
  .wr-title-lg { font-size: 26px; font-weight: 800; }
  .wr-title b, .wr-sub b { color: var(--wr-accent); }
  .wr-sub { font-size: 16px; line-height: 1.4; opacity: .92; animation: wr-rise .6s ease-out .65s both; }
  .wr-dim { opacity: .65; font-size: 13px; }
  .wr-chip {
      display: inline-block; vertical-align: middle; font-size: 11px; font-weight: 800;
      letter-spacing: .04em; padding: 3px 10px; border-radius: 999px; margin-left: 6px;
  }
  .wr-bars { display: flex; align-items: flex-end; gap: 6px; height: 140px; margin-top: 10px; animation: wr-rise .6s ease-out .8s both; }
  .wr-bar-col { flex: 1; height: 100%; display: flex; flex-direction: column; justify-content: flex-end; align-items: center; gap: 4px; }
  .wr-bar { width: 100%; border-radius: 6px 6px 2px 2px; min-height: 3px; }
  .wr-bar-col span { font-size: 11px; font-weight: 700; }
  .wr-list { list-style: none; margin: 4px 0 0; padding: 0; animation: wr-rise .6s ease-out .7s both; }
  .wr-list li { display: flex; justify-content: space-between; padding: 8px 0; border-top: 1px solid rgba(255,255,255,.25); font-size: 17px; }
  .wr-rank { display: flex; align-items: center; gap: 14px; animation: wr-rise .5s ease-out .5s both; }
  .wr-rank:nth-child(3) { animation-delay: .6s; } .wr-rank:nth-child(4) { animation-delay: .7s; }
  .wr-rank:nth-child(5) { animation-delay: .8s; } .wr-rank:nth-child(6) { animation-delay: .9s; }
  .wr-rank-n { font-size: 30px; font-weight: 900; width: 28px; color: var(--wr-accent); }
  .wr-rank-main { flex: 1; min-width: 0; }
  .wr-clamp2 { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; overflow-wrap: anywhere; }
  .wr-name { font-size: clamp(36px, 7vw, 60px); line-height: 1.05; }
  .wr-foot { font-size: 12px; opacity: .7; animation: wr-rise .6s ease-out 1s both; }
  .wr-rank-name { font-size: 16px; font-weight: 700; margin-bottom: 4px; overflow-wrap: anywhere; }
  .wr-rank-track { height: 10px; background: rgba(255,255,255,.18); border-radius: 6px; overflow: hidden; }
  .wr-rank-fill { height: 100%; border-radius: 6px; transform-origin: left; animation: wr-grow .8s ease-out .6s both; }
  .wr-rank-count { font-size: 20px; font-weight: 800; text-align: right; }
  .wr-rank-count small { display: block; font-size: 11px; font-weight: 600; opacity: .7; }
  .wr-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 12px; }
  .wr-grid-2 { grid-template-columns: repeat(2, 1fr); }
  .wr-chaos-date { font-size: clamp(26px, 6vw, 44px); font-weight: 900; line-height: 1.05; letter-spacing: -.02em; overflow-wrap: anywhere; animation: wr-pop .7s cubic-bezier(.2,1.4,.4,1) .15s both; }
  .wr-tile { background: var(--wr-tile, rgba(255,255,255,.12)); border-radius: 16px; padding: 14px 16px; animation: wr-rise .5s ease-out .5s both; }
  .wr-tile b { display: block; font-size: 26px; font-weight: 900; overflow-wrap: anywhere; }
  .wr-tile span { font-size: 11px; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; opacity: .75; }
  .wr-dots { display: flex; gap: 6px; justify-content: center; padding-top: 6px; }
  .wr-dot { width: 7px; height: 7px; border-radius: 50%; opacity: .28; }
  .wr-dot-on { opacity: .95; }
  @keyframes wr-scale { from { opacity: 0; transform: scale(.96); } to { opacity: 1; transform: scale(1); } }
  @keyframes wr-fade  { from { opacity: 0; } to { opacity: 1; } }
  @keyframes wr-rise  { from { opacity: 0; transform: translateY(18px); } to { opacity: 1; transform: translateY(0); } }
  @keyframes wr-pop   { from { opacity: 0; transform: scale(.6); } to { opacity: 1; transform: scale(1); } }
  @keyframes wr-grow  { from { transform: scaleX(0); } to { transform: scaleX(1); } }
  @media (prefers-reduced-motion: reduce) { .wr-card, .wr-card * { animation: none !important; } }
</style>"""


# ─────────────────────────────────────────────────────────────────────────────
# Streamlit story UI  (streamlit is imported lazily so the rest stays testable)
# ─────────────────────────────────────────────────────────────────────────────
# Best-effort keyboard / presentation-clicker control. A components.html iframe
# runs this script, which attaches capture-phase key listeners to the PARENT
# document and clicks the story's real Streamlit buttons. Notes:
#  * Dedupe: every rerun re-creates the iframe and re-runs this script, so the
#    previous listeners (stored on window.parent) are removed before new ones
#    are added; otherwise one key press would advance several cards.
#  * Handled keys are preventDefault()ed and stopped on keydown AND keyup (so
#    Space can't also click a focused control natively), and the focused element
#    is blurred after our click.
#  * Enter/Space on a button focused with the KEYBOARD (:focus-visible, e.g. via
#    Tab) are left alone so that button does its own job; a button focused by a
#    mouse click does not (clickers send Enter/Space meaning "next"), and mouse
#    clicks blur their button. Arrows, PageUp/PageDown and Esc work regardless.
#  * Inert when no `.wr-card` is on the page (after Close) and when focus is in
#    a text field or a ctrl/meta/alt modifier is held.
#  * Buttons are found via the `st-key-<key>` class (Streamlit >= 1.39), falling
#    back to matching the button text. Everything is in try/catch and silent.
KEYS_JS = """<script>
(function () {
  try {
    var parent = window.parent;
    var doc = parent.document;
    var NEXT = {"ArrowRight": 1, "ArrowDown": 1, " ": 1, "Spacebar": 1, "PageDown": 1, "Enter": 1};
    var BACK = {"ArrowLeft": 1, "ArrowUp": 1, "PageUp": 1};
    var TARGETS = {
      next: ["wrapped_next", "Next"],
      back: ["wrapped_back", "Back"],
      exit: ["wrapped_exit_present", "Exit present"]
    };

    if (parent.__wrappedKeys) {
      doc.removeEventListener("keydown", parent.__wrappedKeys.down, true);
      doc.removeEventListener("keyup", parent.__wrappedKeys.up, true);
      doc.removeEventListener("click", parent.__wrappedKeys.click, true);
      parent.__wrappedKeys = null;
    }

    function isButton(el) {
      return !!(el && el.tagName && el.tagName.toLowerCase() === "button");
    }

    // True only for a button focused via the keyboard. :focus-visible is false
    // for mouse-focused buttons; if the browser lacks it we assume mouse focus
    // so clickers keep working (the click handler below also blurs buttons).
    function keyboardFocusedButton(el) {
      try {
        return isButton(el) && el.matches(":focus-visible");
      } catch (err) {
        return false;
      }
    }

    function actionFor(e) {
      if (e.ctrlKey || e.metaKey || e.altKey) return null;
      if (!doc.querySelector(".wr-card")) return null;
      var t = e.target;
      var tag = t && t.tagName ? t.tagName.toLowerCase() : "";
      if (tag === "input" || tag === "textarea" || tag === "select" || (t && t.isContentEditable)) return null;
      // Enter/Space on a button the user reached with the KEYBOARD (Tab) press
      // that button natively. A button focused by a MOUSE click must not swallow
      // clicker Enter/Space, which then mean Next.
      if ((e.key === "Enter" || e.key === " " || e.key === "Spacebar") &&
          (keyboardFocusedButton(t) || keyboardFocusedButton(doc.activeElement))) return null;
      if (NEXT[e.key]) return "next";
      if (BACK[e.key]) return "back";
      if (e.key === "Escape" || e.key === "Esc") return "exit";
      return null;
    }

    function findButton(name) {
      var spec = TARGETS[name];
      var holder = doc.querySelector(".st-key-" + spec[0]);
      var btn = holder ? (holder.tagName === "BUTTON" ? holder : holder.querySelector("button")) : null;
      if (btn) return btn;
      var all = doc.querySelectorAll("button");
      for (var i = 0; i < all.length; i++) {
        if ((all[i].textContent || "").indexOf(spec[1]) !== -1) return all[i];
      }
      return null;
    }

    function onKeyDown(e) {
      try {
        var a = actionFor(e);
        if (!a) return;
        e.preventDefault();
        e.stopPropagation();
        if (e.repeat) return;
        var btn = findButton(a);
        if (btn && !btn.disabled) btn.click();
        var ae = doc.activeElement;
        if (ae && ae.blur && ae !== doc.body) ae.blur();
      } catch (err) {}
    }

    function onKeyUp(e) {
      try {
        if (!actionFor(e)) return;
        e.preventDefault();
        e.stopPropagation();
      } catch (err) {}
    }

    // After a MOUSE click (detail > 0) on a story button, drop its focus so a
    // later clicker Enter/Space cannot re-press that button.
    function onClick(e) {
      try {
        if (!e.detail || !doc.querySelector(".wr-card")) return;
        var b = e.target && e.target.closest ? e.target.closest("button") : null;
        if (b) setTimeout(function () { try { b.blur(); } catch (err) {} }, 0);
      } catch (err) {}
    }

    parent.__wrappedKeys = {down: onKeyDown, up: onKeyUp, click: onClick};
    doc.addEventListener("keydown", onKeyDown, true);
    doc.addEventListener("keyup", onKeyUp, true);
    doc.addEventListener("click", onClick, true);
  } catch (err) {}
})();
</script>"""


# Vertical space (px) present mode reserves around the card: container padding,
# the 8px gaps between the story's (mostly zero-height) Streamlit elements, the
# ~40px controls row and a few px of slack. Measured in headless Chrome at
# 1920x1080, 1366x768 and 1280x720 (see tests/test_wrapped.py for the guard).
PRESENT_RESERVE_PX = 128
PRESENT_SHORT_VIEWPORT_PX = 960   # below this height the compact rules apply


def present_css():
    """Extra CSS for presentation mode: hide Streamlit chrome, fill the screen."""
    return """<style>
  /* Present mode: hide sidebar, header/toolbar and page padding */
  [data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"],
  [data-testid="collapsedControl"], [data-testid="stHeader"], header,
  [data-testid="stToolbar"] { display: none !important; }
  [data-testid="stMainBlockContainer"], .block-container {
      max-width: min(1560px, 97vw) !important; padding: 8px 0 0 !important;
  }
  [data-testid="stMainBlockContainer"] [data-testid="stVerticalBlock"] { gap: 8px !important; }
  /* Fixed-height card: the controls row below it always stays on screen */
  .wr-card { box-sizing: border-box; height: calc(100vh - %(reserve)spx); min-height: 0; margin-bottom: 16px; padding: clamp(16px, 3vh, 48px) clamp(24px, 4vw, 72px); }
  .wr-card .wr-eyebrow, .wr-card .wr-count { font-size: clamp(13px, min(1.5vw, 2.6vh), 24px); }
  .wr-card .wr-emoji { font-size: clamp(56px, 9vh, 130px); }
  .wr-card .wr-hero { font-size: clamp(80px, min(20vw, 30vh), 280px); }
  .wr-card .wr-hero-text { font-size: clamp(48px, min(10vw, 15vh), 150px); }
  .wr-card .wr-hero-md { font-size: clamp(40px, min(8vw, 12vh), 104px); }
  .wr-card .wr-title { font-size: clamp(20px, min(3vw, 4.6vh), 54px); }
  .wr-card .wr-title-lg { font-size: clamp(24px, min(3.4vw, 5.2vh), 62px); }
  .wr-card .wr-sub { font-size: clamp(16px, min(2vw, 3.2vh), 34px); }
  .wr-card .wr-dim { font-size: clamp(13px, min(1.5vw, 2.4vh), 24px); }
  .wr-card .wr-chip { font-size: clamp(11px, min(1.2vw, 1.9vh), 19px); }
  .wr-card .wr-bars { height: clamp(120px, 24vh, 320px); gap: clamp(6px, 1vw, 16px); }
  .wr-card .wr-bar-col span { font-size: clamp(11px, min(1.3vw, 2vh), 21px); }
  .wr-card .wr-list li { font-size: clamp(16px, min(2vw, 3.2vh), 34px); }
  .wr-card .wr-rank-n { font-size: clamp(26px, min(3.8vw, 5.6vh), 60px); width: clamp(26px, 3.8vw, 60px); }
  .wr-card .wr-rank-name { font-size: clamp(16px, min(2vw, 3.2vh), 34px); }
  .wr-card .wr-rank-name.wr-clamp2 { -webkit-line-clamp: 1; }   /* hero keeps 2 lines; list rows 1 */
  .wr-card .wr-name { font-size: clamp(34px, min(6.5vw, 8vh), 90px); }
  .wr-card .wr-foot { font-size: clamp(11px, min(1.2vw, 1.9vh), 19px); }
  .wr-card .wr-rank-track { height: clamp(8px, 1.4vh, 18px); }
  .wr-card .wr-rank-count { font-size: clamp(20px, min(2.6vw, 4vh), 44px); }
  .wr-card .wr-rank-count small { font-size: clamp(11px, min(1.2vw, 1.9vh), 19px); }
  .wr-card .wr-grid { grid-template-columns: repeat(3, 1fr); gap: clamp(8px, 1.4vh, 16px); }
  .wr-card .wr-grid-2 { grid-template-columns: repeat(2, 1fr); }
  .wr-card .wr-chaos-date { font-size: clamp(28px, min(4.6vw, 7vh), 72px); }
  .wr-card .wr-tile { padding: clamp(8px, 1.6vh, 18px) clamp(10px, 1.2vw, 18px); }
  .wr-card .wr-tile b { font-size: clamp(22px, min(3vw, 5vh), 56px); line-height: 1.1; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; }
  .wr-card .wr-tile span { font-size: clamp(10px, min(1.1vw, 1.8vh), 18px); }
  .wr-card .wr-dot { width: clamp(6px, .8vw, 13px); height: clamp(6px, .8vw, 13px); }
  /* Short screens (laptops, 720p projectors): tighten the vertical rhythm */
  @media (max-height: %(short)spx) {
    .wr-card .wr-body { gap: 8px; padding: 6px 0; }
    .wr-card .wr-hero { font-size: clamp(72px, min(18vw, 27vh), 240px); }
    .wr-card .wr-hero-text { font-size: clamp(44px, min(9vw, 13vh), 120px); }
    .wr-card .wr-bars { height: clamp(100px, 20vh, 200px); }
    .wr-card .wr-list li { padding: 5px 0; }
    .wr-card .wr-tile b { font-size: clamp(20px, min(2.6vw, 4.2vh), 40px); }
    .wr-card .wr-tile { padding: 8px 12px; }
    .wr-card .wr-name { font-size: clamp(30px, min(5.6vw, 8.4vh), 76px); }
    .wr-card .wr-rank { gap: 10px; }
    .wr-card .wr-rank-n { font-size: clamp(22px, min(3.2vw, 4.6vh), 44px); }
    .wr-card .wr-rank-name { font-size: clamp(14px, min(1.8vw, 2.8vh), 28px); margin-bottom: 2px; }
    .wr-card .wr-rank-count { font-size: clamp(17px, min(2.2vw, 3.4vh), 36px); line-height: 1.1; }
    .wr-card .wr-rank-track { height: 6px; }
  }
  /* Very large displays (e.g. 2560x1440): the clamp() caps stop growing, so scale
     the card body up a little instead of leaving it sparse. */
  @media (min-height: 1200px) and (min-width: 2200px) {
    .wr-card .wr-body { zoom: 1.25; }
  }
  /* Unobtrusive "Exit present" control */
  .st-key-wrapped_exit_present button { opacity: .4; font-size: 12px; min-height: 0; transition: opacity .2s; }
  .st-key-wrapped_exit_present button:hover { opacity: 1; }
  /* Key hint: fades out after a few seconds (CSS only) */
  .wr-hint {
      position: fixed; left: 50%%; bottom: 14px; transform: translateX(-50%%); z-index: 1000;
      padding: 6px 16px; border-radius: 999px; font: 600 13px Inter, -apple-system, sans-serif;
      background: rgba(27,19,64,.78); color: #FBF8EC; pointer-events: none;
      animation: wr-hint 6s ease-out forwards;
  }
  @keyframes wr-hint { 0%%, 70%% { opacity: 1; } 100%% { opacity: 0; visibility: hidden; } }
</style>""" % {"reserve": PRESENT_RESERVE_PX, "short": PRESENT_SHORT_VIEWPORT_PX}


HINT_HTML = '<div class="wr-hint">← → / Space to navigate · Esc to exit</div>'


def render_story(stats, palette=None, on_close=None, state_key="wrapped_idx", keyboard=True):
    """Draw the current card plus Back / Present / Close / Next controls.

    The 0-based card index lives in st.session_state[state_key]; presentation
    mode in st.session_state["wrapped_present"]. `on_close` is called (as a
    button callback, before the rerun) when Close is pressed, which also leaves
    presentation mode. When the year has no tickets, a friendly empty card and
    only Close are shown.
    """
    import streamlit as st

    last = CARD_COUNT - 1
    empty = not stats.get("total")
    present = bool(st.session_state.get("wrapped_present")) and not empty

    def _go(delta):
        cur = st.session_state.get(state_key, 0)
        st.session_state[state_key] = max(0, min(last, cur + delta))

    def _set_present(value):
        st.session_state["wrapped_present"] = value

    def _close():
        st.session_state["wrapped_present"] = False
        if on_close:
            on_close()

    # Each <style> block MUST be its own st.markdown element: concatenated as
    # "</style><style>" on one line, CommonMark ends the HTML block at the first
    # </style> and renders the second block's CSS as visible markdown text.
    st.markdown(story_css(), unsafe_allow_html=True)
    if present:
        st.markdown(present_css(), unsafe_allow_html=True)
    idx = max(0, min(last, int(st.session_state.get(state_key, 0))))
    st.session_state[state_key] = idx

    st.markdown(card_empty(stats, palette) if empty else render_card(idx, stats, palette),
                unsafe_allow_html=True)
    if present:
        st.markdown(HINT_HTML, unsafe_allow_html=True)   # own element: animation plays once

    if empty:
        st.button("✕ Close", key="wrapped_close", on_click=_close, use_container_width=True)
        return

    back, pres, close, nxt = st.columns(4)
    with back:
        st.button("← Back", key="wrapped_back", on_click=_go, args=(-1,),
                  disabled=idx == 0, use_container_width=True)
    with pres:
        if present:
            st.button("Exit present", key="wrapped_exit_present", on_click=_set_present,
                      args=(False,), use_container_width=True)
        else:
            st.button("🖥️ Present", key="wrapped_present_btn", on_click=_set_present,
                      args=(True,), use_container_width=True)
    with close:
        st.button("✕ Close", key="wrapped_close", on_click=_close, use_container_width=True)
    with nxt:
        st.button("Next →", key="wrapped_next", on_click=_go, args=(1,),
                  disabled=idx == last, type="primary", use_container_width=True)

    if keyboard:
        try:
            import streamlit.components.v1 as components
            components.html(KEYS_JS, height=0)
        except Exception:
            pass  # keys are a nicety; buttons are the primary navigation
