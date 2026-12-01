# CX Tech N2 — Service Desk Dashboard

Streamlit dashboard for the CX Tech Level 2 team, pulling live data from Jira.

---

## Local setup (VSCode)

### 1. Clone or copy the repo to your machine

### 2. Create a virtual environment
```bash
python -m venv .venv
source .venv/bin/activate        # macOS/Linux
.venv\Scripts\activate           # Windows
```

### 3. Install dependencies
```bash
pip install -r requirements.txt
```

### 4. Add your Jira credentials
```bash
cp .env.example .env
```
Edit `.env` and fill in your Jira email and API token.
Get a token at: https://id.atlassian.com/manage-profile/security/api-tokens

### 5. Run the app
```bash
streamlit run app.py
```

The dashboard opens at http://localhost:8501

---

## Deploying to Streamlit Community Cloud

### 1. Push the repo to GitHub (private repo is fine)
Make sure `.env` and `.streamlit/secrets.toml` are in `.gitignore` — they are already.

### 2. Go to https://share.streamlit.io
- Click **New app**
- Select your GitHub repo and branch
- Set **Main file path** to `app.py`
- Click **Deploy**

### 3. Add secrets (replaces .env in production)
Once deployed, go to **⋮ → Settings → Secrets** and add:
```toml
JIRA_EMAIL = "your.name@gympass.com"
JIRA_TOKEN = "your_jira_api_token_here"
```

### 4. Restrict access to your team
In the app settings, go to **Sharing** and set:
- **Who can view this app**: Specific people
- Add each teammate's `@gympass.com` email address

They'll be prompted to log in with their Google account before accessing the app.

---

## Year Wrapped

A Spotify-Wrapped-style story of the whole N2 team's year: up to fifteen
full-screen cards (intro, total tickets, compared to last year, busiest month,
retention rate, resolution speed, SLA compliance, top issue tag, top squads, who we
asked for help the most, who opens the most Jira, Day of Chaos, the N2 awards, your year in words, and a closing
recap). The number of cards is **variable**: a card whose data is missing is
skipped ("Compared to last year", "The N2 awards" and "Your year in words"), and the "n / N" counter, the
progress dots and the Next/Back bounds follow the real sequence.
(`wrapped.card_sequence(stats)` / `card_count(stats)` are the source of truth.)

- **The N2 awards** (after Day of Chaos) has three tiles, each with a winner, the
  metric and an optional runner-up. "N2" here means the **assignee of retained
  tickets** (tickets N2 kept, not escalated); tickets are credited to the assignee
  Jira holds when the data is loaded, grouped by Jira account (not by display
  name). Unassigned tickets, integration/automation accounts ("app" type) and
  `IGNORED_PEOPLE` never win. Only tickets **created and resolved in the year** (created
  in it, with a `resolutiondate` inside it) count, for all three awards; a ticket created
  in the year but resolved in the next one does not:
  - *Most tickets resolved*: the most retained tickets created and resolved in the year.
  - *Fastest resolver*: the lowest **median** wall-clock time between created and
    resolved (the same hours the dashboard uses; negative values are ignored), among
    assignees with at least `MIN_AWARD_TICKETS` (20, a constant in `wrapped.py`)
    such tickets. If nobody qualifies the tile says "Not enough data".
  - *Friday-afternoon survivor*: the most retained tickets **created on a Friday at
    or after 15:00** (in the offset Jira returns; `FRIDAY_AFTERNOON_HOUR`) that the
    person resolved. The card footnote repeats these definitions.
  Ties are broken by the metric, then the casefolded name, then the account id,
  so the result never depends on input order. A tile with no winner shows a "no
  winner yet" state; if no tile has a winner the card is skipped.
- **Your year in words** (after the awards, before the recap) is a word cloud of the
  ticket `summary` field for all tickets of the year (automation-created ones
  included). Words are lowercased; URLs, e-mail addresses, Jira keys (`ABC-123`),
  anything containing a digit or underscore, words shorter than 3 or longer than 24
  characters, and English/Portuguese/Spanish stop words are removed. Words are
  counted by **document frequency** (how many tickets contain them, not how many
  times). Two filters keep it safe and useful:
  - *privacy floor:* a word must be in at least `max(5, 0.1% of the year's tickets)`
    tickets, so a customer's or a person's name seen in one or two tickets can never
    show up (a customer name that is in 5+ tickets still can: remove it with the blocklist);
  - *people:* every word part of the display names of the people in the data (reporters,
    escalation assignees, award assignees; split on spaces, dots, hyphens and apostrophes,
    parts under 3 characters ignored, also without accents) is dropped, so a colleague's
    own name never appears, however often it is typed. Side effect: if someone in the data
    is called e.g. Mark, Rose, Will or Grace, that ordinary word is removed from the cloud
    for everyone. `WORD_BLOCKLIST` is for customer names and noise words, not for people;
  - *boilerplate:* words in more than 40% of all tickets (templated summaries) are dropped.
  `WORD_BLOCKLIST` in `wrapped.py` (casefolded words, empty by default) drops anything
  else that is just noise, the same way `IGNORED_PEOPLE` works for people. The top 30
  words are drawn in six sizes with colours from the brand palette (no randomness: the
  same data always looks the same), plus "The word of the year". So the cloud always fits
  a projector screen, it draws at most ~260 characters of words and long words get smaller sizes. If fewer than 8
  words survive the filters the card is skipped. The thresholds are constants in
  `wrapped_words.py`.
- **Compared to last year** sits right after the total card. It compares the year
  with the **same dates one year earlier**: a completed year against the whole
  previous year, a year in progress (Jan 1 to today's month/day) against Jan 1 to the
  same month/day a year before (Feb 29 falls back to Feb 28). The hero is the change in
  ticket volume in % with an arrow, in a deliberately neutral colour scheme (more
  tickets is neither good nor bad); the tiles show the retention-rate change in
  percentage points, the median resolution time change in % (faster/slower) and the
  top issue tag. Percentages are whole numbers, and are left out when last year's
  value is 0 or missing.
  - *Resolution is compared like for like.* For a year in progress the current
    median only holds tickets resolved so far (the slow ones are still open), while
    last year's same-dates tickets have had a whole year to close. So last year's
    resolutions count only up to the same month/day of last year (`resolved_until` in
    `compute_wrapped`, set by `prior_resolution_cutoff`); a later resolution is treated as
    still open for the resolution-time numbers of last year only. Nothing else of last
    year's stats changes. For a completed year both sides are whole years and no cutoff applies.
  - *"New #1 issue tag"* is shown only for a genuine change: this year's leading tag is
    a real tag and is not among the tags that led (or tied for the lead) last year, and
    vice versa. A tie flip, or an "Unknown" on either side, is not flagged; an "Unknown"
    leader is shown with the same "no tag set" label as the tag card.
  It costs a **second Jira request** (the loading spinner says so) with the same
  fields. If that request fails, or last year has no tickets, the card is
  skipped and the rest of the story works as usual (a small toast says so on a
  failure). **It depends on the saved Jira filter** (`FILTER_ID` in `app.py`):
  if the filter did not describe last year the same way (different squads, labels
  or fields then), the comparison is only as good as that filter.

- **Total tickets** shows "one ticket every X", from 24/7 elapsed time: the period
  is Jan 1 00:00 to the end of the year (a completed year) or to the end of today
  (a year in progress), divided by the number of tickets. Under an hour it is whole
  minutes, up to a day it is hours with one decimal, beyond that days with one decimal.
- **Day of Chaos** is the single calendar day with the most tickets created (by
  the created date in the offset Jira returns, the same convention as the month
  counts; ties go to the earliest date). It shows the count, how many times a
  normal day that is (the average per calendar day elapsed in the period), the top
  tag and top squad of that day (left out when they are "Unknown"), and a one-line
  weekday insight. All tickets count, automation-created ones included: it is
  about load, not people.

The two people cards are defined as follows:
- **Who we asked for help the most:** the *assignee* of tickets N2 escalated
  (tickets not retained by N2), ranked by count; the share is of all escalated
  tickets of the year.
- **Who opens the most Jira:** the *reporter* over all tickets of the year; the
  share is of all tickets.
- People are grouped by Jira account (two people with the same display name stay
  separate). Unassigned tickets (or ones whose person has no display name) and
  Jira integrations/automation accounts (account type "app", as reporter or as
  assignee) are not ranked, and the card footnote says how many.
  `IGNORED_PEOPLE` in `wrapped.py` lists display names (case- and
  whitespace-insensitive) excluded from both rankings. It defaults to
  `("Infra SVC Salesforce Dispatcher",)`, a Salesforce-to-Jira automation that
  creates tickets and would otherwise always be #1 reporter. The card footnotes
  say how many automation tickets were excluded.

- **Open it:** in the sidebar, pick a year (the current year or one of the two
  before it) under **Year Wrapped** and click **🎁 Open Wrapped**.
- **Navigate:** **Next →** / **← Back** buttons (keyboard keys also work, see below), and **✕ Close** to return to the dashboard.
- **Present mode:** click **🖥️ Present** under the card to hide the sidebar and
  Streamlit chrome and scale the card to fill the screen, up to ~1560px wide (for a projector). Leave
  with **Exit present** or **Esc**; **Close** also leaves it.
- **Keys / clicker:** Next = →, ↓, Space, Page Down, Enter. Back = ←, ↑, Page Up.
  Esc = exit present mode. A presentation clicker that sends these keys works.
  Enter/Space on a focused button press that button; use arrows or Page Up/Down
  with a clicker. Key control is best-effort (a small script clicks the on-screen
  buttons), so the buttons always remain as a fallback.
- **Rough early in the year:** "today" counts as a full day in the ticket interval, the
  Day of Chaos "normal day" and the year-over-year windows, so in the first days of
  January (Jan 1-3) those figures are rough. The "normal day" is the average over
  calendar days, weekends included.
- **Screen sizes:** the present-mode layout was measured by hand in headless Chrome at
  1024x768, 1280x720, 1366x768, 1440x900, 1920x1080 and 2560x1440, including with
  long-name and long-word stress data. Only part of that is covered by the automated
  tests (they guard the layout budget at a few sizes, not the rendered result), and the
  measuring scripts are not in the repo. Safari, Firefox and a real clicker or projector
  were not tested. Smaller screens (e.g. 1024x600) are not supported.
- **Data quality:** the comparison card and the word cloud are only as good as the
  data behind them. "Compared to last year" depends on the saved Jira filter
  describing last year the same way as this year; the word cloud depends on
  ticket summaries being meaningful (and is deliberately conservative about rare
  words).
- **Data:** it loads its own full calendar year from Jira (Jan 1 → today for the
  current year, so wording is "so far"), independent of the sidebar date range
  and filters, plus the same dates one year earlier for the comparison card. It always covers all squads and teams.
- **Code:** `wrapped.py` holds the stats computation and card rendering (no
  dependency on `app.py`); `app.py` only wires the sidebar entry and story mode.

---

## Tests

```bash
python -m unittest discover -s tests -v
```

Uses the standard library only. The Streamlit smoke tests in
`tests/test_wrapped_ui.py` are skipped automatically if Streamlit's `AppTest`
isn't available.

---

## Updating the dashboard

1. Edit `app.py` in VSCode
2. `git add . && git commit -m "your message" && git push`
3. Streamlit Community Cloud redeploys automatically within ~30 seconds

---

## Repo structure

```
cx-n2-dashboard/
├── app.py              # Main dashboard
├── report.py           # Monthly .pptx report builder (no Streamlit dependency)
├── wrapped.py          # Year Wrapped: stats computation + story cards
├── wrapped_words.py    # Year Wrapped: summary tokenizer + word filters (no Streamlit dependency)
├── jira_users.py       # Jira user object -> person (used by app.py and the tests)
├── tests/              # unittest suite (python -m unittest discover -s tests)
├── requirements.txt    # Python dependencies
├── .env.example        # Template for local credentials
├── .gitignore          # Keeps secrets out of git
└── README.md
```
