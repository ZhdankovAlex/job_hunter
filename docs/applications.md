# Applications: mail and manual events

[← README](../README.md)

## Statuses from mail

`applications.py` reads your recruiter correspondence in Gmail and builds `reports/applications.html`: for every
company — the current status (📨 applied / 🗓️ stages / ❌ rejected / 🎉 offer), how many stages, the first and
last letter dates, days of silence, the history and a link to the last letter.

- If the token has expired or was revoked, `applications.py` opens the Google sign-in window and waits 3 minutes.
  If sign-in fails or Gmail is unavailable, the page is built from the cache, the reason goes to
  `state/mail_sync.json`, and a red ⚠️ warning appears on the page and in the vacancy report; the same happens if
  mail has not been updated for more than a day. In Google Cloud "Testing" mode a token lives 7 days.
- Mail access is **read-only** (`gmail.readonly`): letters are not sent, labelled or deleted. At most 1 request
  per second.
- Letters are parsed by patterns (`jobhunter/mail.py`): the company comes from the ATS sender name (Greenhouse,
  Lever, Ashby, Workable…), the subject ("Thank you for applying to X", "… at X"), job site texts or the corporate
  domain (`jane@acme.com` → Acme). Letter type: offer > rejection > stage / application in the subject > a real
  invitation in the text (a call link, Calendly, "please share your availability") > application confirmation >
  description of stages. Only the letter's own text is parsed: quoted history ("On … wrote:", lines with ">") is
  cut off. Conditional phrases ("If you are not selected…", "if your profile fits, we will schedule an interview")
  and disclaimers count neither as a rejection nor as an invitation.
- Final status and row colour (`applications_report.effective_status`):
  - 🟢 green — stages are going (an invitation by mail, or an interview event in `applications_manual.toml`), offer;
  - 🟡 yellow — waiting: you applied, no answer yet, no more than `timeout_days` (14) days passed;
  - ⏸️ blue — paused: the last event is `paused` (for example "come back when the work permit is here"). Silence
    does not turn a pause into a rejection; a new application or stage lifts it;
  - 🟠 orange — you declined (the last event is `declined`; a new application or stage after it makes the process
    live again);
  - 🔴 red — any rejection: a rejection letter, a `rejected` event, or more than `timeout_days` days of silence
    after an application or a stage.
  A new application after a rejection is a new process: its status counts only events after the first new
  application — with stages there it is 🟢, otherwise 🟡; stages before it (for another vacancy) do not count.
- **Cancelled meetings.** A series of stage letters (pick a slot → confirmation → reminder) that ends with a
  cancellation is not a stage in the funnel; in the history such a letter is "cancelled". A "Meeting cancelled" after a
  rejection does not make it look like silence after a stage. Events written by hand in `applications_manual.toml`
  are never dropped from such a series.
- **Days of silence** — only for live processes (waiting, stages going); empty for rejections and offers; 0, not a
  negative number, for events scheduled in the future.
- "While this opportunity may not be the right fit…" in an application confirmation is a caveat, not a rejection;
  typographic apostrophes (won’t, can’t) are normalised before parsing. Letters are split into sentences before
  conditional phrases and disclaimers are cut, so parsing hundreds of letters takes well under a second.
- Times of events in `applications_manual.toml` are in this computer's time zone (summer and winter differ);
  `[mail].utc_offset_hours` sets it explicitly (useful in Docker with `TZ=UTC`).
- Applications not from mail (Telegram, LinkedIn, calls) go to `applications_manual.toml`: company, source and
  events (`applied` / `interview` / `rejected` / `declined` / `paused` / `offer` / `other`, `manual_apps.KINDS`) with a
  date, a note and an optional position (`title`, one company can have several vacancies) and vacancy `url`. If the company is also in the mail, the events are merged into one row. Events with a `url` also
  dedupe the vacancy report: a vacancy you applied to (not rejected) is hidden; after a rejection it is shown with
  a "🔁" mark.
- Where the company comes from, besides the sender and the subject: a Google Calendar invitation (the organiser's
  corporate domain), the letter text ("…position with Acme", "interest in Acme's … role"), iCIMS / Recruitee senders
  ("Acme @ icims"). A LinkedIn InMail titled "JOB OFFER AT …" is a recruiter writing first, not an offer; an offer
  mentioned in the process description of an application confirmation is not an offer either.
- Letters that look like an application / stage / rejection but have no clear company go to "Company not
  identified" at the bottom. Fix company spelling in `settings.toml` → `[mail.company_aliases]`; for letters where the
  company is nowhere, bind a sender (part of the name or address, also searched in the signature) in
  `[mail.sender_company]`; your own name in senders goes to `[mail].own_names`.
- **Funnel.** At the top of the page, above the mail line: "Applied N → screening → technical → final → offer" — how many companies got at least to
  each stage, % of applications. The stage is the furthest one by the words in letter subjects and notes (tech /
  live coding / take-home / with the team — tech interview; final / CTO / founder — final; other invitations —
  screening; cancelled meetings and "next: …" plans do not count). The "Got to" column shows it per company; links
  open in a new tab.
- Rows are grouped by status (stages and offer → waiting → paused → rejected), the freshest first inside a group;
  a click on a column header sorts by it, the filter buttons above the table narrow it. The same page has a kanban by
  status, a company card with the history and "upcoming calls" — see [web-ui.md](web-ui.md#pages).
- **Applying again** (`reapply_note`): after silence or your own "declined" — at once; after a real rejection (a letter
  or a `rejected` event) — `REAPPLY_MONTHS` (6) months after the application, with the date.
- The mail cache is `state/mail_cache.json`, the token — `state/gmail_token.json` (`state/` is in `.gitignore`).

`--no-applied` (for both `main.py` and `applications.py`) ignores `applications_manual.toml`.

## Manual events and Google Calendar

Your own events are edited and deleted right on "Applications": a click on an event in the company card opens it in
the form above the report (`manual_apps.update_event` / `delete_event`, tomlkit, so comments stay). Letters from the
mail are not edited. A future event has a "📅" link: in the report opened from disk it is a Google Calendar template
(an hour, `CALENDAR_MINUTES`), in the web UI it opens a preview — title, duration, local and UTC time, description.

**Google Calendar** (`jobhunter/gcal.py`). An event is created only when you press "Create in calendar", without
guests, so Google sends no invitations; it is marked so the same event is not created twice (409). Access is separate
from mail: scope `calendar.events`, the same OAuth client `gmail_client.json`, its own token `state/gcal_token.json`.
"Connect calendar" opens the Google sign-in window and waits up to 5 minutes (`LOGIN_TIMEOUT_SECONDS`); the Calendar
API has to be enabled in Google Cloud. Without a connection, "open template" still works. The same token reads the
calendar for the "Calendar" page (a copy in `state/gcal_events.json`) and for "Upcoming calls" — your future events
and, if connected, the calendar events that look like a call (a video link, Calendly, "interview" in the text) or name
a company from "Applications", for 14 days (`UPCOMING_DAYS`).

## The Progress page

`jobhunter/gamification.py` builds `reports/progress.html` together with the Applications page
(`applications.build_page`); in the web UI it is the "Progress" item of the left panel. No network and no external
services: only application events, CVs built in `cv_out/` and the vacancies of the latest report
(`state/jobs/<date>.json`). Rewards are only for your own actions; employer decisions (a stage, an offer, a rejection)
are memorable events, without points and without "the goal is an offer". There is no daily quota: it pushes towards
sending applications blindly. Top to bottom: four tiles, "Activity over the year", "Trends", "Where XP comes from"
next to recent wins, badges, collapsed "Search analytics".

- **Tiles** — the rank with XP and a bar to the next rank, the streak (and the best one), this week against the goal
  with the weekly record, goal weeks in a row (current, record, total).
- **XP** ("Where XP comes from": weight × times and a total) over the whole history: an application 10, a tailored
  application 20 (`cv_out/` has a `<Company>_<role>` CV), a ping to a recruiter 5. No XP for stages and rejections.
  Ranks (`RANKS`): Scout (0) → Organizer (400) → Active candidate (1200) → Strategist (3000) → Search expert (6000).
- 🔥 **Streak** — workdays in a row with a useful action: an application, a stage or a ping to a recruiter (an `other`
  event in `applications_manual.toml`; a recruiter's letter with a `thread` is not our action). Saturday and Sunday
  neither break nor extend it; an empty today does not reset it until the day is over.
- **Next step** (`next_step`, shown on "Today") — one challenge, the first rule that fits: an interview within 7 days →
  prep (`/prep`); "waiting for an answer" longer than `PING_AFTER_DAYS` (7) days → follow up with up to three
  companies; the latest report has vacancies with Fit ≥ `LEAD_FIT` (80%) at companies you haven't applied to → look
  at them; otherwise — how many applications are left to the weekly goal. 🎯 **Weekly goal** — `weekly_goal`
  applications (8 by default), `[gamification]` in `settings.toml`; several letters from one company in a day count as
  one application.
- **Recent wins** (`recent_wins`) — up to 5 events within 30 days by significance: an offer, a final, a technical
  round, screening (one of each kind, the freshest), new badges (up to two), a weekly and a streak record.
- **Badges** (`TRACKS`, `SINGLES`) — one collection, each badge has a rarity: common / rare / legendary (the 1st, 2nd,
  3rd tier of a track). Six tracks: applications with a tailored CV 5 / 20 / 50, companies with screening 3 / 10 / 30,
  with a technical round 1 / 5 / 12, a workday streak 5 / 10 / 20, goal weeks in a row 2 / 3 / 5, rejections
  10 / 40 / 100 (about resilience, not points). One-offs: 🧊 Icebreaker (you wrote to a recruiter first and they
  answered), 📈 On target (application → screening conversion of 15%+, with 20+ applications), 🏁 Finalist. The
  screen shows one row, up to 8 first (`SHOWCASE`: recently earned and the closest to earning); "All badges" opens the
  rest. A badge earned since the page was last opened is marked "new" (`localStorage`, `jobhunter.progress.badges`).
- **Activity over the year** (`hex_grid`, `YEAR_WEEKS` = 53) — squares: columns are weeks, rows are days Mon–Sun; the
  shade of `--accent` shows how many of your own actions the day had (levels follow quartiles). Below: active days,
  actions and the busiest day.
- **Trends** (`jobhunter/progress_charts.py`, `daily`) — stacked columns by day: applications, stages and calls,
  correspondence (recruiter letters in a thread and your own pings), rejections; one company on one day counts once in
  each series. 30 / 90 days (`PERIODS`) or all time, counts or shares; the tiles show the sums for the period and the
  difference from the previous one, a click hides a series.
- **Search analytics** (`jobhunter/search_insights.py`, collapsed):
  - **Conclusions** — "what is seen → what it most likely means → what to do", with a link. Thresholds are
    constants in the module: rejection speed (from `MIN_REJECTS` = 10 rejections: 30% or more arriving within a
    day is an automatic filter — with a high Fit of those vacancies look at the search settings, otherwise at
    "CV vs market"), Fit against outcome (from `MIN_BUCKET` = 5 companies above and below 80%), the funnel (from
    `MIN_APPLIED` = 20 companies). Not enough data — one card saying so.
  - **Interviews** (`jobhunter/interviews.py`) — letters and your notes about one meeting are merged into one, with its
    kind (screening, technical, live coding, take-home, system design, final…) and round; reschedules and cancelled
    series are handled; a process is the meetings up to an outcome. Shows meetings, companies, median days to the first
    meeting, and kinds, rounds and outcomes (silent after `SILENCE_DAYS` = 30 days without letters).
  - **Fit and outcome** — by Fit groups: applied, got to a stage, rejected, silent for more than 14 days.
  - **From application to rejection** — the median and columns by buckets of days.

## Connecting Gmail and Google Calendar

Done once. Mail and calendar share one OAuth client but keep separate tokens, so you can connect just one of them.

1. https://console.cloud.google.com → create a project (for example `job-hunter`).
2. "APIs & Services" → "Library" → **Gmail API** → Enable. For the calendar, also **Google Calendar API** → Enable.
3. "OAuth consent screen" → type **External** → fill in the name and your email → add the mailbox you use for
   job search to "Test users".
4. "Credentials" → "Create credentials" → **OAuth client ID** → type **Desktop app** → download the JSON and put it
   in the project root as `gmail_client.json` (it is in `.gitignore`).
5. Run `.venv\Scripts\python.exe applications.py` — a Google sign-in window opens: sign in to that mailbox and allow
   reading. The first run reads all letters for a year (≈1 letter per second), later only new ones. The token is
   saved to `state/gmail_token.json`.
6. Calendar: start the web UI (`python -m web`) and press **"Connect calendar"** on the "Calendar" page (or in the
   "📅" preview on "Applications"). A Google sign-in window opens: sign in to the same account and allow access to
   events (scope `calendar.events`: read and create, no settings or calendar list). The window waits up to
   5 minutes. The token is saved to `state/gcal_token.json`, and the "Calendar" page starts showing events.

Google warns that the app is not verified: it is your own client in testing mode, press "Continue". The button
returns 409 — there is no `gmail_client.json` in the project root. "Calendar API has not been used" — step 2 was
skipped for the calendar. To disconnect mail or the calendar, delete its token from `state/`.
