# How job-hunter works

[← README](../README.md)

An overview of the project: where vacancies come from, what happens to them before they reach the report, and
how CVs, cover letters, applications and the web UI work on top of the report.

This is the big picture and the reasons behind the decisions. Details, flags and settings are in the other
documents in `docs/`, linked at the end of each section. What the tool can do is described in the
[README](../README.md) and [web-ui.md](web-ui.md).

## Contents

- [The big picture](#the-big-picture)
- [Where things are](#where-things-are)
- [Collecting vacancies](#collecting-vacancies)
- [Score and Fit %](#score-and-fit-)
- [CV and cover letter for a vacancy](#cv-and-cover-letter-for-a-vacancy)
- [Applications from mail](#applications-from-mail)
- [Web UI and run control](#web-ui-and-run-control)
- [How we treat other people's sites](#how-we-treat-other-peoples-sites)
- [Design decisions and trade-offs](#design-decisions-and-trade-offs)
- [Where to look next](#where-to-look-next)

## The big picture

There are two scripts and a local web server. `applications.py` reads the mailbox, `main.py` collects vacancies.
Each script is started (by Task Scheduler / cron through `run_daily.bat`, in Docker, or by a button in the UI),
does its job and exits. There is no database, task queue or long-running background process: everything that
must survive between runs lives in files in `state/` and `reports/`.

The rest follows from that. The scripts and the server share no memory, so they talk through files: a run
writes its state to `state/progress.json` and the UI reads it; to skip a stage, the UI writes a request to
`state/progress_control.json` and the run checks it. Files are written whole through a temporary file, so a
half-written JSON can never be read.

```mermaid
flowchart LR
    subgraph Sources[Sources]
        FH[freehire.me API]
        ATS[ATS boards<br/>Greenhouse, Lever, Ashby, …]
        AGG[Aggregators, job boards,<br/>career pages]
        TG[Telegram t.me/s, optional]
    end
    Gmail[(Gmail, read-only)]
    GCal[(Google Calendar)]
    Manual[(applications_manual.toml<br/>manual events)]
    Base[(cv/base.toml)]
    Conf[(settings.toml, profile.toml,<br/>companies.txt, ats_mapping.json)]

    Gmail --> Apps[applications.py]
    Manual --> Apps
    Apps --> Mail[state/mail_cache.json]
    Apps --> AppPages[reports/applications.html<br/>reports/progress.html]

    Sources -->|robots.txt,<br/>1 request/s per site| Main[main.py]
    Conf --> Main
    Mail -->|application statuses| Main
    Manual --> Main
    Main --> Reports[reports/jobs_*.html, .md<br/>state/jobs/date.json]

    Main <-->|progress.json<br/>progress_control.json| Web[web UI]
    Reports --> Web
    AppPages --> Web
    GCal <-->|state/gcal_events.json| Web
    Web -->|＋ Event, Sent| Manual
    Web -->|on a button| Gen[CV, cover letter,<br/>interview prep, package]
    Base --> Gen
    Reports --> Gen
    Gen --> Out[cv_out/]
```

How to read it:

- **Vacancies.** `main.py` goes through the sources, drops what does not fit, computes score and Fit % and writes the
  day's report: `reports/jobs_<date>.html` and `.md`, the copy `reports/latest.html` and the vacancies with their
  text in `state/jobs/<date>.json` (the latest also in `state/jobs_latest.json`). "Reports", "Companies",
  "Package", "CV vs market", "Today" and vacancy lookup by link are built from this archive.
- **Applications.** `applications.py` reads new letters into `state/mail_cache.json`, combines them with the events
  of `applications_manual.toml` and builds two pages: `reports/applications.html` (table and kanban) and
  `reports/progress.html` (rank, badges and search analytics). `main.py` reads the same letters and events to mark
  in the report where you have already applied.
- **Feedback from the UI.** The "＋ Event" form, "Applied" in the report and "✓ Sent" in "Package" add an event to
  `applications_manual.toml`, and the server rebuilds "Applications" and "Progress" from the mail cache at once,
  without going to Gmail.
- **Calendar.** The server reads your main Google Calendar (a copy in `state/gcal_events.json`) and creates an
  event only when you press "Create in calendar".
- **Documents.** CV, cover letter, interview prep and the application package are built on a button from
  `cv/base.toml` and the vacancy text, and saved to `cv_out/`.

**Why mail first, then vacancies.** The vacancy report marks where you have already applied, and those statuses
come from fresh letters. So `applications.py` always runs first, and the web UI runs them in the same order.

**Why no database.** A day brings thousands of vacancies, not millions. Plain JSON files are easier to open,
compare and fix by hand. To know which vacancies are new, one file is enough: `state/seen.json` — a link and the
date it was first seen.

More: [pipeline.md](pipeline.md) · [configuration.md](configuration.md) · [docker.md](docker.md)

## Where things are

| Where | What |
|---|---|
| `main.py` | Collecting vacancies: 11 stages from the company list to the reports; `run()` calls the stage functions in turn, the shared state is a `RunContext` |
| `applications.py` | Mail: new letters → application statuses → the applications and progress pages |
| `cvgen.py` | The CV generator from the command line (the generator itself is `jobhunter/cvgen.py`) |
| `jobhunter/` | The main code, one module per task (see below) |
| `web/` | Web UI: a FastAPI server (`app.py` — pages and API, `models.py` — Pydantic models, `runner.py` — starting runs, `cache.py` — page cache), templates, CSS and JS |
| `cv/base.toml` | **All facts about you**: CVs, cover letters and interview prep are built from it |
| `settings.toml`, `profile.toml` | Run settings (`settings.toml` is checked by the `jobhunter/settings.py` model on the first `settings.get()`; editable from the "Search" page) and skills with weights; skill edits go to `profile_overrides.json` |
| `ats_mapping.json`, `companies.txt` | The company list and where their vacancies are — data, not code |
| `state/`, `reports/`, `cv_out/` | State between runs, reports, built CVs and letters (not in git) |
| `tests/` | Tests without network and personal files (see [testing.md](testing.md)) |

Modules in `jobhunter/` by purpose:

- **Basics:** `http` (requests to sites with limits), `models` (vacancy and company), `config`, `settings`
  (the `settings.toml` model), `keys` (normalised URLs and company names), `fsutil` (atomic file writes),
  `reasons` (codes of reject reasons), `progress` (run progress), `release_notes` (RELEASE_NOTES.md from the git
  history).
- **Vacancy sources:** `ats` (public ATS APIs and board discovery), `freehire`, `aggregators`, `sites` (job boards
  and career pages), `bigtech` (Workday, Oracle, Microsoft, Amazon), `telegram`, `freehire_companies` (a one-off
  search for new companies in the freehire catalog).
- **Selection:** `filters` (title, location, employment), `verify` (full-text checks), `stack` (the main
  language of the stack: Python or another one), `language`, `staffing`,
  `geo`, `levels`.
- **Scoring:** `relevance` (score), `cv_match` (Fit % and missing skills), `salary`, `tiers`, `industry`
  (company industry; does not change the score).
- **Results:** `report`, `html_report`, `cvgen`, `cover_letter`, `interview_prep`, `outreach`, `market_check`,
  `vacancy_lookup`, `coverage` (why a source gave nothing), `batch` (the "Package" page).
- **Applications:** `mail`, `applications_report`, `applied`, `manual_apps`, `interviews` (meetings and hiring
  processes), `gamification` and `progress_charts` (the "Progress" page), `search_insights` ("Search analytics"),
  `gcal` (Google Calendar).
- **Editing from the browser:** `cv_profile` / `cv_base` (`cv/base.toml`), `search_config` (`companies.txt`,
  `staffing_blacklist.txt`, `settings.toml`).

A source only returns vacancies and knows nothing about filters and reports. To add one, write a function that
returns vacancies and add it to the source list (`SOURCES` in `aggregators.py` or `sites.py`).

More: [configuration.md](configuration.md) · [sources.md](sources.md#fixing-ats_mappingjson)

## Collecting vacancies

The biggest part of the project. The main principle: **do not trust the site's labels**. "Remote" on a card
means nothing until the full vacancy text confirms it.

```mermaid
flowchart TD
    A[1. Companies: companies.txt] --> B[2. freehire.me: search]
    A --> C[3. ATS, aggregators, career pages<br/>8 threads]
    B --> D[4. Filters: role, location, language, freshness]
    C --> D
    D --> E[5. Duplicates, full texts,<br/>full-text checks]
    E --> F[6. Application statuses from mail]
    G[7–8. Telegram channels, optional] --> F
    F --> H[9. Fit %, score, categories, salaries]
    H --> I[11. Reports: MD, HTML, jobs_latest.json]
```

**Fast, but without load on the sites.** Hundreds of sources are processed in 8 threads, but each site gets at
most one request per second: every site has its own queue. The whole collection takes minutes, not an hour, and
no site gets extra requests.

**The board list maintains itself.** `ats_mapping.json` records which ATS a company uses and under what name. The
name is guessed automatically; if the guess fails, there is a new attempt after 30–43 days
(`RECHECK_NOT_FOUND_DAYS` + up to `RECHECK_SPREAD_DAYS`, a term of its own for each company). If a board is gone (404,
401/403/410, or an HTML page instead of data), it is searched again in the same run. Entries fixed by hand are
marked `"manual": true` and automation leaves them alone.

**Duplicates.** Two vacancies are one if their links match, or the company and the title. A vacancy found both on
freehire and on an ATS appears once, with the source `freehire + greenhouse`, and the link leads to the original.

**Freshness without a date.** Many sources do not give a publication date. Then the age counts from the day the
vacancy was first seen (`state/seen.json`), so old vacancies do not pass as new.

**Rejected vacancies stay visible.** Every rejected vacancy keeps a reason and a quote from the text. They go to
the "Rejected by filters" section and to `state/rejected_latest.tsv`. If a filter is wrong, it shows, and a
vacancy does not disappear silently.

More: [pipeline.md](pipeline.md) · [sources.md](sources.md) · [filters.md](filters.md)

## Score and Fit %

These are two different measures, do not mix them up.

- **Score** (`relevance`) — how well the vacancy suits you: skills from `profile.toml` with weights, Python /
  Backend / PostgreSQL in the title, product or not, location. The report is sorted by score.
- **Fit %** (`cv_match`) — how well your CV covers the vacancy's requirements. 85% of it is the share of key
  skills present in the CV, 15% — of nice-to-have ones. Each clear mismatch (experience, PhD, another primary
  language) takes 15 off.

Fit reads wording carefully. A skill under "nice to have" is not required. With "Python, Go or Java" one of them
is enough. A skill counts even if the CV does not name it literally but has something implying it
(`CV_ALIASES`: FastAPI implies asyncio and Pydantic). Words outside the dictionary count too: a capitalised term
that appears 3+ times or is in the vacancy title is a key skill.

More: [scoring.md](scoring.md)

## CV and cover letter for a vacancy

The main rule: **the generator writes nothing that is not in `cv/base.toml`**. It is not a request to a neural
network — there is none here. The generator only selects and orders ready-made bullets from the base.

```mermaid
flowchart LR
    V[Vacancy: link or text] --> L[Finding the text:<br/>report → page markup → whole page]
    L --> S[Scoring each bullet:<br/>technologies ×2, topics ×1, text similarity up to 4]
    B[(cv/base.toml)] --> S
    S --> CV[CV: MD → HTML → PDF via Chrome]
    S --> CL[Cover letter: short or full]
    S --> P[Interview prep]
```

**One scoring for everything.** CV, cover letter and interview prep pick bullets the same way (`cvgen.Vacancy`),
so for one vacancy they talk about the same things. Next to the result you can see why each bullet was picked:
the score, matching technologies and topics.

**No neural embeddings.** Text similarity is computed simply (TF-IDF): words are cut to a stem, and words present
all over the CV weigh less. A model like sentence-transformers would bring ~2 GB of dependencies for a few dozen
bullets.

**One page is checked, not guessed.** The short CV is rendered to PDF and its pages are counted. If there is more
than one, it shrinks step by step: skill groups first, then experience bullets, then the summary.

**Gaps are not hidden.** The generator shows which key skills of the vacancy your CV lacks, and the full letter
says so in a separate line.

More: [cv.md](cv.md) · [interview-prep.md](interview-prep.md) · [market-check.md](market-check.md)

## Applications from mail

Only the mailbox knows what happened after an application. Gmail access is read-only: letters are not sent,
marked as read or deleted.

**Letters are parsed by rules, without a neural network.** The company comes from the sender (an ATS), the
subject, the letter text or the mail domain. The letter type is chosen by priority: offer, rejection, stage,
invitation in the text, application confirmation. Quoted old letters are cut off before parsing, and conditional
phrases ("If you are not selected…") count neither as a rejection nor as an invitation.

**Silence counts too.** No answer for longer than `timeout_days` (14 days) — the application counts as rejected.
A new application to the same company after a rejection is "waiting" again.

**Not only mail.** Telegram, LinkedIn and calls go to `applications_manual.toml` (with the form in the UI or by
hand). These events are merged with the letters of the same company into one history.

**Works without mail too.** If the token has expired or Gmail is unavailable, the applications page is built from
saved letters and the reports show a red warning. Old data is better than none.

More: [applications.md](applications.md)

## Web UI and run control

The server (`python -m web`, port 8765) is available **only from this computer**. The reports contain mail,
applications and contacts, and there is no login, so the server is never exposed.

**A run is a separate process.** The server starts `applications.py` and `main.py` one after another as separate
processes. Two runs never go at once. The UI sees a run even if it was started from a terminal: it checks
`progress.json` and whether the process writing it is alive (pid and process start time).

**Progress in real time.** The page receives `progress.json` updates as they happen (SSE,
`GET /api/progress/stream`). The stages, the event feed and the time-left estimate (from past run durations in
`progress_history.json`) are drawn from it.

**Two ways to stop.**

- *Skip a stage.* The UI leaves a request in `progress_control.json`, the stage sees it between steps and ends.
  Requests already sent are aborted too (`http.cancel`). Such an abort is deliberately not an error (`Cancelled`
  inherits from `BaseException`, not `Exception`), so a source that did not finish is not marked broken.
- *Stop entirely.* The queue is cleared and the run process ends with all its children (`taskkill /T` on
  Windows). The report of the previous run stays.

**Heavy pages are cached.** "Today", "CV vs market", "Companies" and the scoring skills are computed in the background
when the server starts and after each run, and stored in `state/web_cache.json` (keyed by the modification time of
vacancies, CVs and letters), so they open instantly.

Remember: restarting the server during a run interrupts the run. Restart it when there is no running-run badge at
the bottom of the left panel.

**Pages are built by the server** (Jinja2): the same data goes to the template and to the API.

More: [web-ui.md](web-ui.md#how-pages-are-built) · [pipeline.md](pipeline.md#how-it-works)

## How we treat other people's sites

These rules cannot be turned off by a setting: all requests to sites go through one module, `http`, and there is
no other way. The test `tests/test_network_imports.py` checks it: only `jobhunter/http.py` imports
`requests` (or `urllib3`, `httpx`, `urllib.request`...). Gmail is read through google-auth: a mail API, not a site.

- **robots.txt** is read before the first request to a site. It is parsed by our own code, because Python's
  standard module does not understand `*` and `$`. Disallowed pages are not requested. If robots.txt cannot be
  opened or returns an error, the whole site is skipped.
- **At most one request per second per site** (or less often, if `Crawl-delay` asks). On 429 or 5xx the request
  is repeated after a pause. A host that times out or drops the connection on `Http.UNREACHABLE_AFTER` (2)
  requests in a row is skipped until the end of the run, and so is one that answers 429 after the retries on
  `Http.RATE_LIMITED_AFTER` (3) requests in a row.
- **Redirects follow the same rules.** `requests` does not follow them itself (`allow_redirects=False`): `Http`
  takes `Location` (relative ones too), checks robots.txt for the new address and waits for its host's pause.
  More than `Http.MAX_REDIRECTS` (5) steps or a loop — `FetchError`. A bad link (no `http(s)://` or no host) is a
  `FetchError` too, before any request. Redirects of robots.txt itself (RFC 9309) are followed by hand the same
  way, under each step's host pause; a loop or more than 5 steps — robots.txt is unavailable, the host is skipped.
- **Links from the web UI — public addresses only.** A vacancy by link is read with `Http(public_only=True)`:
  every address, redirect steps included (robots.txt redirects too), passes `check_public_url` — if any address
  of the host is loopback, link-local, LAN or `0.0.0.0`, it is a `PrivateAddress`; a host with no address found is
  a `FetchError`. The remaining risk is DNS rebinding between the check and the connection — accepted for a local tool. The plain `Http` of vacancy sources does not touch DNS:
  their addresses come from code and settings.
- **Encoding.** A `text/*` answer without `charset` is read by `requests` as ISO-8859-1, which breaks non-Latin
  text. `Http` takes the encoding from `<meta charset>` at the start of the page, UTF-8 if there is none.
- **Bot protection is not bypassed.** Sites that load vacancies with scripts or close them in robots.txt are not
  connected.
- **Nothing is sent.** No applications, no messages. LinkedIn is not read.

More: [sources.md](sources.md#rules-for-every-source)

## Design decisions and trade-offs

The project is sized for one user on one machine. The principles below are applied where they pay off, and
skipped on purpose where they would only add layers.

**What the code relies on**

- **Dependency inversion, small interfaces.** Sources do not depend on the `Http` class but on the
  `HttpClient` protocol (`jobhunter/http.py`): `get()` plus a read-only `Response`. Only Workday needs POST, so it
  takes the wider `HttpPostClient`. The test double `FakeHttp` (`tests/conftest.py`) inherits from nothing; mypy
  checks it against the protocol, so a fake that drifts from the real client fails CI.
- **Open for extension.** A new site is a function plus an entry in the `sites.SOURCES` registry (23 sites); a new
  ATS is an entry in `ats.PLATFORMS` (9 platforms). The run itself does not change.
- **Anti-corruption layer.** Adapters translate foreign formats (ATS JSON, JSON-LD, RSS, Telegram posts) into one
  `Job` (`jobhunter/models.py`). Filters, scoring and reports never know where a vacancy came from. `models`
  imports nothing from the project: it is the shared kernel every other module may depend on.
- **Validation at the boundary.** Every web endpoint declares `response_model` and its error codes
  (`errors(...)` in `web/models.py`); request bodies inherit `ApiModel`, which rejects broken input with 422.
  schemathesis checks the whole API against that contract ([testing.md](testing.md#property-based-api-check-schemathesis)).
- **One responsibility per module.** The web app keeps routes in `web/app.py`, Pydantic models in `web/models.py`,
  run control in `web/runner.py` and the page cache in `web/cache.py`. `main.run()` is a list of stage functions
  over one `RunContext`, not one long function. `jobhunter` never imports `web`, and there are no import cycles.

**What is left out on purpose (KISS)**

- **No database, queue or frontend build.** State is JSON and TOML files, pages are Jinja2, slow pages are cached
  in `state/web_cache.json` with the files' mtimes as the key. For one user this is the right size, and there is nothing to operate.
- **No full DDD.** The modules are already split by meaning: sourcing → screening and scoring → applications →
  documents → reporting. Aggregates, repositories and domain events pay off when many pieces of data change
  together and must stay consistent. Nothing like that happens here: a vacancy is collected, filtered and lands
  in a report, and that is all.
- **Global config instead of injected paths.** File paths are module constants in `jobhunter/config.py`; tests
  replace them with `monkeypatch` on `tmp_path`. The downside: a function's signature does not show that it writes
  a file. Passing a `Paths` object everywhere would fix that, but it means changing almost every function for a
  small gain.

**How it is tested**

- **A test with every fix.** Every bug found gets a test that shows it, in the same change; fixtures repeat what
  sites and mail really returned. New features are not written strictly test-first.
- **Checks on every PR:** ruff, mypy (`check_untyped_defs`), pytest with a coverage floor, and property-based
  tests of the API. See [testing.md](testing.md).

**Known debt**

- ATS responses are read through `dict.get` chains, not typed models.
- The most complex functions (cyclomatic complexity) are long chains of rules for foreign formats: the Telegram
  post parsers in `telegram.py`, `verify.check`, `cv_match.CvProfile.analyze`, `sites.manual_jobs`. They are the next
  candidates to split.

## Where to look next

| If you need to deal with… | Read |
|---|---|
| A new source or ATS | [sources.md](sources.md), `jobhunter/ats.py`, `jobhunter/sites.py` |
| A wrongly found company board | [sources.md](sources.md#fixing-ats_mappingjson) |
| Filters and full-text checks | [filters.md](filters.md), `jobhunter/verify.py` |
| Company industries, the Companies page | [industry.md](industry.md), `jobhunter/industry.py`, `tests/test_industry.py` |
| Vacancy order, score, Fit % | [scoring.md](scoring.md), `jobhunter/relevance.py`, `jobhunter/cv_match.py` |
| CV, cover letter, interview prep | [cv.md](cv.md), [interview-prep.md](interview-prep.md), `cv/base.example.toml` |
| Mail and application statuses | [applications.md](applications.md), `jobhunter/mail.py` |
| Run stages and stopping | [pipeline.md](pipeline.md), `jobhunter/progress.py` |
| A slow run or page | [pipeline.md](pipeline.md#run-speed), [web-ui.md](web-ui.md#how-pages-are-built) |
| UI pages and the API | [web-ui.md](web-ui.md), `http://127.0.0.1:8765/docs` |
| Settings and personal files | [configuration.md](configuration.md) |
| Tests, CI and the API check | [testing.md](testing.md), `tests/test_api_schema.py` |
| Running in Docker | [docker.md](docker.md) |
| Working with Claude Code: rules, skills, hooks | [claude-code.md](claude-code.md) |
