# Web UI

[← README](../README.md)

```bash
.venv\Scripts\python.exe -m web
```

Opens `http://127.0.0.1:8765/` (the start page is "Today", `/today`) in the browser (`--port N`, `--no-browser`).
The server listens on the local address only: reports contain mail, applications and contacts. API docs —
`http://127.0.0.1:8765/docs`. Requests with a foreign `Host` (not `127.0.0.1` / `localhost`) get 400 — protection
against DNS rebinding; state-changing requests (POST/PUT/PATCH/DELETE) from other sites' pages (`Origin` is not
ours, or `Sec-Fetch-Site` is not `same-origin` / `none`) get 403. A vacancy link (`/api/cv`, `/api/cover`,
`/api/prep`, `/prep?url=`) must start with `http://` or `https://` and must not point to this computer or the local
network (loopback, link-local, LAN, `0.0.0.0`, redirects included) — otherwise 422 and the page is not read.

## Pages

| Page | What is there |
|---|---|
| **Today** | The start page (`/` leads here). In the header: "Start run" (like on "Pipeline"; the "skip …" checkboxes are the ones ticked there) and "Review new" (the latest report with the "New" filter — `/reports?file=…&mode=new`). While a run is going, a strip shows the stage, overall progress and ETA, "Stop" and a link to "Pipeline". Below: **Next step** (`gamification.next_step`: an interview → follow up → strong vacancies → the weekly goal; for an interview — the stage, a hint and a link to prep); tiles with the number of vacancies in the latest report (and how many have Fit ≥ `LEAD_FIT`, 80) and applications this week against the goal; a line with the rank, streak and XP left, linking to "Progress"; strong vacancies of the report with no application to the company yet; upcoming calls (a row like "Upcoming" on Calendar: a "stage" pill, or "task" for a note, "Company — stage", without a company — the event title, the date on the right) and "Reply due" (`gamification.reply_due`, the first 6): "waiting for an answer" longer than `PING_AFTER_DAYS` (7) days — "follow up", stages without movement for `StatusIndex.NUDGE_AFTER_DAYS` (5) days — "ask about the next step"; your own replies are not visible in mail (the cache holds incoming only), so "Remind" in the application card clears it — a future note means no silence. Computed from the mail cache, the applications journal and the latest report (cache key `today`, recomputed when they change and once a day) |
| **Pipeline** | A live run. Header buttons: "▶ Start run" (everything, like `run_daily.bat`), "Vacancies only", "Mail only", "Search settings"; "⏹ Stop run" while a run is going. Then the run card (status, the "skip mail / Telegram / freehire / aggregators" checkboxes, the overall bar and ETA), a row of stage cards, and while a stage runs a "Now" block (its bar, what is being processed, "⏭ Skip stage"). Below: counters and tabs (`#log`, `#src`, `#drop`) — the feed of events (found, rejected with a reason, source totals, with a filter by kind) with warnings under it (a traceback under "details"), "Where vacancies come from" (bars by source kind and a "Source · Found · Passed the filter · Errors" table of the last run; sources without vacancies and errors are hidden, their number is above the table) and "What is dropped" |
| **Reports** | All `reports/jobs_*.html` by date (the list on the left hides with "Report list"; the choice is remembered), any opens inside the page; `?mode=new` opens it with the "New" filter. The report is a narrow table (Fit, role, company, format, date; a click on a header sorts) with a filter by text, a "Show" select (all, new, top, priority companies, confirmed, full match, salary ≥ threshold, relocation, check — with the number of rows) and a Fit threshold (≥ 80, ≥ 60); the numbers in both selects are recounted with the other filters applied: "New" with Fit ≥ 80 is how many new ones have Fit ≥ 80. A preview of the selected row is on the right: a title link, the marks about your applications, one "Applied" button (inactive while there is an application to the company in progress), contacts from the text and a LinkedIn recruiter search, "Why this Fit" and collapsed "Details" (geo, salary, grade, source, score). Drag the border between the table and the preview to resize it (double click — default). Keys: ↑/↓ — through the list, Enter — open the vacancy, / — the filter. Below: collapsed sections (previously rejected, rejected by filters — hover the raw score for what it is made of, see [scoring.md](scoring.md#what-the-score-is-made-of) — missing skills, staffing) |
| **Package** | Batch applications (`jobhunter/batch.py`): the report's vacancies with Fit ≥ `[cv].auto_fit_min`, a Python / backend role in the title, not "office only", not an internship / junior / testing role and not on the ban list, best Fit first. Filters: industry and "all / not applied yet". "Build all" (or "Build" in a row) writes a PDF CV and a short letter to `cv_out/batch/<date>/`; a vacancy without a company gets a `[company]` placeholder in the letter. You apply yourself; "✓ Sent" writes an `applied` event to `applications_manual.toml`. "🎤" opens interview prep. What is built and sent is in `state/batch/<date>.json` |
| **Companies** | Companies by industry over all archive days: the market by industry (vacancies, remote share, median salary, most requested technologies), then companies with their vacancies, last day, application status and board; your own companies without vacancies — to search by hand. `?industry=`, "only with vacancies"; "edit" opens the company in "Search" (see [industry.md](industry.md)). While the summary is recomputed the previous one is shown with a note, and the page reloads itself |
| **Applications** | Header: "Applications · N companies", a search by company or role (`?q=`), "＋ Event", "↻ Refresh mail" and "＋ Add application". Below, `reports/applications.html`: five funnel tiles (applied / screening / technical / final / offer), a "Table / Kanban" switch and filters, including "Can reapply". One row per company, grouped by status (in progress → waiting → paused → rejected). Kanban columns: offer, stages going, waiting, paused, declined, rejected (collapsed by default); a card can be dropped into a column — the event form opens with the kind and today's date, and you save it. A click on a row or a card opens the company card: status, whether you can apply again and why, a timeline with meeting stages and links to letters, CVs and letters from `cv_out/`. Manual events are edited or deleted right there. In the page frame the card has "Note / Stage / Remind" buttons: the "＋ Event" form with the company, kind and position (the row's role); "Remind" is a "Follow up" note `REMIND_DAYS` (7) days ahead; you save it yourself. "Days" is the silence of live processes; for closed ones (offer, pause, rejection) it is the process length in grey: from the last application (without one — from the first event) to the last event. Above the report: "Upcoming calls" for 14 days; "📅" on a future event opens a preview and creates it in Google Calendar only when you press "Create in calendar" (see [applications.md](applications.md)). Buttons work only in the web UI; a report opened from disk is read-only |
| **Calendar** | A read-only copy of your main Google Calendar (`/calendar`): week / month / list, the current-day line, working hours 09:00–19:00 (wider if an event needs it). An event is labelled "Company — stage" (matched against the companies in "Applications"), coloured by kind (stage, task, other). The card of an event links to Google Calendar, the video call, "Applications" and prep. On the right — "Coming up" and "Prep" for the next call. The saved copy `state/gcal_events.json` is shown first, then refreshed from Google. Not connected — a "Connect calendar" button |
| **Progress** | `reports/progress.html` — tiles (rank and XP, streak, the week against the goal, goal weeks in a row), the activity map of the year, "Trends" (events by day over 30 / 90 days or all time, counts or shares), "Where XP comes from" and recent wins, the badge collection, and a collapsed "Search analytics" with conclusions, interviews, Fit against outcome and days to rejection. Built together with the Applications page. Details — [applications.md](applications.md#the-progress-page) |
| **CV** | A CV for a vacancy by link or text, full or one page. On the left the form and "Base CVs" (the files of `[cv].files` and "Rebuild base CVs": Backend and Backend + AI from the current base), on the right the result and why each bullet was picked; below — the list of built CVs (see [cv.md](cv.md)) |
| **Cover letter** | Two tabs (`#build`, `#template`). "Build": a short or full letter for a vacancy; the text can be edited, copied or downloaded, with missing key skills and why each point was picked. "Template": the phrases of the letter top to bottom and the "how I work" phrases (`[cover]`, `[[cover.soft]]` in `cv/base.toml`); see [cv.md](cv.md#cover-letters) |
| **Interview prep** | Two tabs (`#build`, `#stories`). "Build": prep for a vacancy by link or text; with `?company=&stage=` — a block for that stage (hint and checklist, and the company's vacancies from the report archive if there is no link). "Stories": the STAR story bank `[[stories]]` (see [interview-prep.md](interview-prep.md)) |
| **CV vs market** | An ATS-style check over a day's vacancies: what to fix, market technologies and where they are in your CV, vacancy titles against your headline, bullet hygiene and a "LinkedIn profile" check of a headline and About you paste (nothing is read from LinkedIn and the text is not saved). `?day=`, `?cv=` — which PDF to compare (see [market-check.md](market-check.md)) |
| **Profile** | The CV base edited from the browser, five tabs (kept in the address: `#head`, `#summary`, `#exp`, `#skills`, `#edu`) with one "Save" for the open tab. **Header**: name, role (part of the `[headline]` lines before `\|`), email, city, phone, links. **Summary**: intro, closing, max achievements and the achievements. **Experience** (workplaces and their bullets) and **Projects** (a project appears only for vacancies with one of its topics, so it cannot be saved without topics). **Skills**: the groups of the CV Skills section, with "always" per skill and "only AI roles" per group. **Education**: degree, university, years, thesis, languages, publications. List items are compact rows; a click opens editing, 📌 pins, ⋮⋮ drags, ✕ deletes, topic hints "found in the text" add topics. `jobhunter/cv_base.py` writes through tomlkit: only changed values change, comments stay, unknown keys are kept; saves go one at a time. No `cv/base.toml` yet — the first save creates it from the example |
| **Search** | Everything that affects which vacancies are downloaded and scored, on tabs (`/search`; the old `/skills` address leads to `/search#skills`). **Scoring skills**: weights and the share of vacancies; on / off, weight (negative is a penalty), your own skills — saved to `profile_overrides.json` on top of `profile.toml`. **Companies**: `companies.txt` as a table (priority 0–3, note, industries, brands, "staffing"), plus the ban list (`banned_companies`) and `staffing_blacklist.txt` as text. **Filters and sources**: simple `settings.toml` keys as fields and source sections as TOML; the whole file is checked before writing, an error leaves it untouched. No `settings.toml` yet — the first edit creates it from the example. Changes apply from the next run |
| **Sources** | Every source of the last run on tabs ("All sources", "Telegram channels", "freehire.me queries"): tiles by kind, a table of source, type, vacancies received, last run and **why it is empty** (`jobhunter/coverage.py`: request error, marked VERIFY in `companies.txt`, own page without an ATS, board not found, empty board, no vacancies, none matching in the last 14 days), filters "in the report / no vacancies", by type and reason, search. The source table has a robots.txt column: the check outcome over the source's hosts — open / closed (some path is disallowed) / unavailable (the file was not read, the host is skipped); the hosts are in the hint; "—" — no requests or an older run |

Navigation is the left panel, in sections that follow a day (`NAV` and `SETTINGS` in `web/app.py`): **Today**;
**Vacancies** (Reports, Companies, Package); **Applications** (Applications, Calendar, Progress); **Documents** (CV,
Cover letter, Interview prep, CV vs market, Profile); **Settings** at the bottom (Search, Sources, Pipeline). Next to
"Applications" is the number of companies with stages or an offer. Old addresses still work.

## Panel, keys and theme

- **Collapse** shrinks the panel to icons; the browser remembers it (below 760 px it is always collapsed).
- **Ctrl+K** (or "Go to" under the logo) opens a box: type part of a page or section name, ↑/↓, Enter, Esc. It works
  with focus inside a report frame too.
- **Theme** (in "Settings"): dark (default) → light → system, stored in `localStorage` (`theme`). Reports,
  "Applications" and "Progress" in a frame switch together with the UI; opened from disk they follow the system.

## Run status outside the page

- The pill at the bottom of the panel on every page (`web/static/pill.js`, polls `/api/progress` every 3 s), the
  browser tab icon and title prefix (`● 40% …`, `✓ Done …`, `✕ Failed …`). "Done" fades 10 s after you have seen it.
  If the server does not answer, the pill, the tab and the "Today" and "Pipeline" pages say "no connection" instead
  of freezing on the last snapshot.
- **Mini window** (`web/static/mini.js`): a button next to "Start run" opens a small always-on-top window with the
  stage, percent and ETA (Document Picture-in-Picture, Chrome and Edge only). It lives while the tab that opened it
  stays on the same page.
- **Notification**: the link next to it asks for browser permission; one notification per run when the whole queue
  finishes. A hunter tab has to be open.

## Skip a stage or stop a run

**In advance.** The "skip mail / Telegram / freehire / aggregators" checkboxes. "Skip mail" means
`applications.py` is not run; the others add `--no-…` flags to `main.py`. The browser remembers them
(`localStorage`, `jobhunter.skip`). "Vacancies only" takes all of them except mail, "Mail only" takes none.

**During a run — skip a stage.** "⏭ Skip stage" is there for the freehire, sources, Telegram, CV and mail stages.
The UI writes the request to `state/progress_control.json`, the stage checks it between steps
(`progress.skip_requested()`) and stops within a second or two. On the sources stage it also aborts requests already
running (`http.cancel`). What the stage collected goes on, and the stage is marked "skipped by hand at N of M".
Skipped mail is not an error: the letters read so far are saved, but the last sync time is not updated, so the report
keeps its warning.

**During a run — stop it.** "⏹ Stop run" (`POST /api/runs/current/stop`) asks for confirmation, ends the running
script with its child processes and does not start the next one in the queue. What this run collected is not saved;
the reports of the previous run stay. It works for a run started from a terminal or a scheduler too. The run is
then shown as "stopped" (`stopped` in `progress.json`), not "interrupted".

## How a run starts

A run started from the UI is a child process of the server: Ctrl+C in the server window does not stop it, but
**restarting or closing the server interrupts a running run** — restart it when nothing is running (the pill is
empty). An interrupted run is marked "interrupted"; the previous reports stay.

Only one run at a time. The UI sees a run started from a terminal or a scheduler too: it checks
`state/progress.json` and whether the process that writes it is alive (the same pid and start time). A run started
from the UI writes its output to `last_run.log`.

## How pages are built

Pages are built by the server, there is no separate frontend and no build step:

- **The same data for the page and the API.** Every page has a function that prepares its data
  (`companies_report`, `market_report`, `skills_payload`, `sources_payload`, `progress_payload`…). Its result goes
  into a Jinja2 template (`web/templates/<page>.html`), and the API returns the same result. "The page says one
  thing, the API another" cannot happen.
- **Filters are URL parameters.** On "Companies" `?industry=fintech&empty=0`: a click changes the address and the
  server returns an already filtered page. JavaScript (`web/static/`, no build) is used only where there is no
  other way: run progress over SSE, forms, editing, the panel, theme and Ctrl+K.
- **One style base.** `web/static/tokens.css` holds the palette (dark by default and light), fonts, the size scale
  `--fs-xs`…`--fs-xl` (12 · 13 · 14 · 16 · 20 px), weights, radii and the spacing scale `--sp-1`…`--sp-6`
  (4 · 8 · 12 · 16 · 24 · 32 px). The UI loads it before `app.css`; the pages in `reports/` (the report,
  "Applications", "Progress") embed it in full (`html_report.TOKENS_CSS`), so they open without the server. Font
  sizes and spacing come only from the scales, colors only from the tokens: `tests/test_styles.py` checks it. The
  PDF CV (styles in `cvgen.py`) is print layout and is not part of the base. Reports built earlier keep their old
  styles until the next run.
- **One header and one rhythm.** A page starts with the `ui.page_head` macro: one line with the title, a grey context,
  a "?" hint with the explanation of the page, and the actions on the right. `main.page` is a column of blocks with
  the same gaps everywhere. Pages in a frame keep their own layout.
- **Heavy computations are cached** in `state/web_cache.json`, keyed by the modification time of the files they
  depend on ("Today", "CV vs market", "Companies", scoring skills, form hints). The "Companies" page does not wait
  during a run: with a stale key it serves the previous summary while one shared recompute runs in the background
  (`cache.cached(..., stale_ok=True)`). The cache is warmed up when the server starts and after each run
  (`warm_caches`); `JOBHUNTER_NO_WARM=1` turns that off. Board links are not part of the key — they are added per
  request.
- **Responses and errors** — see "Code and API" below.

## Design system: how to build a new page

Tokens are in `web/static/tokens.css`, components in `web/static/app.css`, markup in the macros of
`web/templates/_ui.html`. Do not invent sizes, colors or field styles on a page: if a new look is needed, add a
component or a token first. `tests/test_styles.py` checks the rules.

**Tokens.** Layers `--bg` → `--panel` → `--card` → `--chip`; text `--fg`, `--fg-2`, `--muted`; `--line`; `--accent`,
`--ok`, `--warn`, `--bad`, `--info` and their `-soft` variants for backgrounds; text on an accent fill —
`--on-accent`; control height `--ctl-h` (30 px) and `--ctl-h-sm` (24 px); shadows `--sh-1`, `--sh-2`; the focus ring
`--focus`. Text contrast is at least 4.5:1 in both themes.

**Theme.** Without `data-theme` on `<html>` the theme is dark (`:root`); `data-theme="light"` is light, `"system"`
follows `prefers-color-scheme`. A script in `<head>` (`base.html`, and `html_report.THEME_JS` in the pages of
`reports/`) sets the attribute before rendering, so the page does not flash. The light palette is written twice in
`tokens.css` — for `data-theme="light"` and for the system light theme; add a new color to `:root` and both light
blocks.

**Layouts** are classes, not inline styles (`style=` in templates is only data: a bar width, `--n`): `.cols-2` /
`.cols-4` / `.cols-5`, `.cols-aside` (a form on the left and the result on the right), `.cols-rail`, `.stack`,
`.row`, `.narrow` (forms and documents up to 880 px). A block label is an `h2`, a hint is `.hint`, page sections are
`.pf-tabs`.

**Components.**

| What | Class / macro | When |
|---|---|---|
| Button | `button`, `<a class="btn">` | One height `--ctl-h`. `.primary` — the main action, `.danger` — stops or deletes, `.ghost` — secondary, `.sm` — row actions |
| Toggle filters | `.toggles` with `button`, selected `.on` | A row of pills above a list or a table |
| Field | `input`, `select`, `textarea` | Shared styles. A label above — `<label class="field">`, a checkbox — `<label class="check">` |
| Form | `.form`, `ui.form_actions(status_id)` | A column of fields; rows — `.row2`, `.row3` |
| One-line form | `.form-inline` | A link or search and a button in one row |
| Page header | `ui.page_head(title, count, lead, ctx)` | The first row of every page except pages in a frame |
| Hint | `ui.help(text)` | "?" with an explanation over the page |
| Card | `.card`, `ui.card_head(title, count)` | A page block |
| Table | `<div class="table-wrap"><table class="data">` | The wrapper scrolls on a narrow screen; numbers — `.num` |
| Chip, badge | `.chip` (`.on`), `.tag` (`.accent`, `.ok`, `.warn`, `.bad`, `.info`) | A chip is a clickable filter, a badge is a short mark |
| Application status | `{{ status\|status_pill }}` | A dot of the status colour and its name |
| Fit | `<span class="fit">` (`.hi` from 80) | A small badge with a number |
| Empty state | `ui.empty(text, hint)` | "No data" and what to do to get some |
| Status | `<span class="status">` | "Saving…", "✔ saved", "⚠️ error" next to a button |

Whole-page actions go to the right of the title row (`<div class="page-actions">` inside `ui.page_head`); form
actions go to the bottom of the form (`ui.form_actions`, the primary button last); card actions to the card header.

**A new page.**

```jinja
{% extends "base.html" %}
{% import "_ui.html" as ui %}
{% block title %}Example · job-hunter{% endblock %}
{% block content %}
{% set lead %}What the page shows and where the data comes from — <code>state/example.json</code>.{% endset %}
{% call ui.page_head("Example", items|length, lead, ctx="from the last run") %}
  <div class="page-actions"><button class="primary" id="refresh">↻ Refresh</button></div>
{% endcall %}

<form class="card form" id="example-form">
  <label>Name <input name="name" required></label>
  {% call ui.form_actions("example-status") %}<button class="primary" type="submit">Save</button>{% endcall %}
</form>

<section class="card">
  {% call ui.card_head("Records", items|length) %}<input id="q" type="search" placeholder="Search…">{% endcall %}
  {% if items %}<div class="table-wrap"><table class="data">…</table></div>
  {% else %}{{ ui.empty("No records yet", "Add the first one with the form above.") }}{% endif %}
</section>
{% endblock %}
```

Then add the page to `NAV` (`web/app.py`) and to the "Pages" table above. Check it in the light and dark theme and
on a narrow screen (375 px): the page must not scroll horizontally.

The pages in `reports/` embed the same tokens, and their filters, search field and badges repeat the UI components
(`html_report._CSS`, `gamification.CSS`), so they do not look foreign inside a frame.

## Code and API

Code: `web/app.py` (FastAPI: pages and API), `web/models.py` (Pydantic models of requests and responses),
`web/runner.py` (starting runs and the schedule), `web/cache.py` (cache of slow pages), `web/templates/` (Jinja2),
`web/static/` (CSS and JS without a build).

API (details at `/docs`):

- run: `GET /api/progress`, `GET /api/progress/stream` (SSE), `POST /api/runs`, `POST /api/runs/current/skip`,
  `POST /api/runs/current/stop`;
- reports and sources: `GET /api/reports`, `GET /api/sources`;
- CV and letters: `POST /api/cv`, `GET /api/cv`, `POST /api/cv/rebuild-base`, `POST /api/cover`,
  `GET|PUT /api/profile`, `GET|PUT /api/cv-base/summary`, `GET|PUT /api/cv-base/experience`,
  `GET|PUT /api/cv-base/projects`, `GET|PUT /api/cv-base/skills`, `GET|PUT /api/cv-base/cover`,
  `GET|PUT /api/cv-base/stories`, `GET|PUT /api/cv-base/other`, `POST /api/cv-base/topics`;
- market and companies: `GET /api/market` (`?day=`, `?cv=`), `POST /api/market/linkedin`, `GET /api/companies`;
- search settings: `GET|POST /api/skills`, `PUT|DELETE /api/skills/{name}`, `GET|POST /api/search/companies`,
  `PUT|DELETE /api/search/companies/{name}`, `GET|PUT /api/search/staffing`, `GET|PUT /api/search/settings`,
  `PUT /api/search/settings/{section}`;
- applications, prep, package: `POST /api/applications/events`, `GET|PUT|DELETE /api/applications/events` (one
  manual event), `POST /api/prep`, `GET /api/batch`, `POST /api/batch/build`, `POST /api/batch/sent`;
- calendar: `GET /api/calendar`, `POST /api/calendar/connect`, `POST /api/calendar/preview`,
  `POST /api/calendar/events`, `GET /api/calendar/upcoming`, `GET|POST /api/calendar/agenda`.

**Responses.** Read endpoints have a `response_model`: the structure is visible in `/docs`, and schemathesis checks
real responses against it ([testing.md](testing.md#property-based-api-check-schemathesis)). `/api/progress` has no
model on purpose: `progress.json` is written by another process. Error codes are in the schema too: 400 — the body
could not be parsed, 404 — not found, 409 — conflicts with the current state, 405 — with the full `Allow` header.
In a 422 `detail` is either a list of Pydantic errors or a string the UI shows as is. Input types are strict: a bool
is only `true`/`false`, a weight is an integer, an event date is an ISO string. Strings with broken characters (lone
UTF-16 surrogates) are rejected on input: they cannot be written to a file.
