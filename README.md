# job-hunter

[![CI](https://github.com/ZhdankovAlex/job_hunter/actions/workflows/ci.yml/badge.svg)](https://github.com/ZhdankovAlex/job_hunter/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
[![Checked with mypy](https://img.shields.io/badge/mypy-checked-2a6db2)](https://mypy-lang.org/)
[![codecov](https://codecov.io/gh/ZhdankovAlex/job_hunter/graph/badge.svg)](https://codecov.io/gh/ZhdankovAlex/job_hunter)
[![Ruff](https://img.shields.io/badge/lint-ruff-261230)](https://github.com/astral-sh/ruff)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit)](https://pre-commit.com/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

A self-hosted job search assistant with a local web UI. Every day it collects vacancies from public
ATS boards (Greenhouse, Lever, Ashby, Workable, …), job aggregators, big-tech career sites,
[freehire.me](https://freehire.me) and, optionally, Telegram channels; drops the ones that do not fit;
ranks the rest against your CV and builds a report. A separate script reads your mailbox (read-only)
and tracks the status of every application. The web UI starts the day with a summary, shows a live run, the
reports, your applications and calendar, builds a CV and a cover letter for a vacancy, prepares you for the
interview and lets you edit the CV base and search settings in the browser.

The default profile is a **Python backend engineer** looking for remote work (worldwide / Europe),
work in their home country, or relocation paid by the employer. Everything — skills, weights,
countries, sources — is configured in plain TOML files.

## What it does

- **Collects** vacancies from ~10 kinds of sources in parallel, 1 request per second per host.
- **Filters** by the full vacancy text, not just the source's labels: role, location ("remote" that is
  really "in our London office twice a week"), primary language, required experience, full-time only,
  staffing agencies. Every rejected vacancy keeps the reason and a quote from the text.
- **Ranks** by relevance to your profile (`profile.toml`), freshness and a Fit % against your CV.
- **Estimates salary**: the range stated in the vacancy, an estimate from the collected ranges, and the
  country median from [levels.fyi](https://www.levels.fyi).
- **Tracks applications** from Gmail (read-only) plus manual events (Telegram, LinkedIn, calls): a table or a
  kanban by status, a company card with the history, and when you can apply again.
- **Shows a calendar** — a read-only copy of Google Calendar with the calls about your applications; an event is
  created only when you press the button.
- **Starts the day with a summary** ("Today"): the next step, strong vacancies without an application, upcoming
  calls and who has been silent for more than a week.
- **Tracks progress**: a weekly goal, a streak, XP and badges for your own actions, and "Search analytics" —
  rejection speed, Fit against outcome, the funnel and interviews.
- **Builds a CV** for any vacancy from your own facts (`cv/base.toml`) — selects and orders, never invents.
- **Writes a cover letter** for a vacancy from the same facts: short and bulleted, or full in paragraphs.
- **Prepares a package of applications**: the report's high-Fit vacancies with a CV and a letter for each in one
  click; "Sent" records the application.
- **Prepares for interviews**: requirements matched to your experience, gaps, a bank of stories for behavioural
  questions, an HR call checklist.
- **Shows the market by industry**: who is hiring in fintech, devtools, e-commerce…, how many vacancies, where you
  have already applied.

## Ethics and limits

- The tool **never sends anything**: no applications, no messages, no writes to your mailbox.
  Gmail access is `gmail.readonly`.
- LinkedIn is not scraped. The outreach helper only builds LinkedIn *search links* and message drafts
  for you to send yourself.
- `robots.txt` is checked before the first request to every host; disallowed URLs are skipped.
- At most 1 request per second per host (slower where a site asks for it).
- The web UI listens on `127.0.0.1` only: reports contain your mail, applications and contacts.

## Screenshots

Screenshots are taken on demo data: vacancies are public, applications and the CV are fictional.

| | |
|---|---|
| ![Today](docs/img/today.png) | ![Pipeline](docs/img/pipeline.png) |
| Today: the next step, strong vacancies, upcoming calls | Pipeline: a finished run by stages |
| ![Report](docs/img/reports.png) | ![Package](docs/img/batch.png) |
| Report: vacancies with score, Fit % and filters | Application package: CVs and letters for several vacancies |
| ![Applications](docs/img/applications.png) | ![Calendar](docs/img/calendar.png) |
| Applications: statuses from mail and manual events, the funnel on top | Calendar: calls of the week and preparation |
| ![Progress](docs/img/progress.png) | ![Profile](docs/img/profile.png) |
| Progress: rank, streak, activity over a year and trends | Profile: the CV base edited from the browser |
| ![CV](docs/img/cv.png) | ![Cover letter](docs/img/cover.png) |
| A CV for a vacancy and why each bullet was picked | A cover letter for a vacancy and why each point was picked |
| ![Interview prep](docs/img/prep.png) | ![CV vs market](docs/img/market.png) |
| Interview preparation | CV vs market |
| ![Search](docs/img/search.png) | ![Sources](docs/img/sources.png) |
| Search settings: skills and their weights | Sources of the last run |
| ![Companies](docs/img/companies.png) |  |
| Companies by industry: who is hiring, the market per industry |  |

## Quick start

You need Python 3.11+ and Google Chrome or Chromium (used to render PDF CVs). Commands are for
Windows; on Linux / macOS use `.venv/bin/python`.

```bash
python -m venv .venv
```

```bash
.venv\Scripts\pip install -r requirements.txt
```

The project runs out of the box on the example files (`*.example.*`). To make it yours, copy the
examples without `.example` — your copies are in `.gitignore`:

```bash
copy settings.example.toml settings.toml
```

```bash
copy companies.example.txt companies.txt
```

```bash
copy profile.example.toml profile.toml
```

```bash
copy cv\base.example.toml cv\base.toml
```

Start the web UI (`http://127.0.0.1:8765/`, it opens on "Today") and press "Start run" (a running run can be
skipped stage by stage or stopped entirely with "⏹ Stop run"):

```bash
.venv\Scripts\python.exe -m web
```

Or run from a terminal — mail first, then vacancies:

```bash
.venv\Scripts\python.exe applications.py
```

```bash
.venv\Scripts\python.exe main.py
```

A quick first run on a few companies, without the slower sources:

```bash
.venv\Scripts\python.exe main.py --only "GitLab,PostHog,Supabase" --no-freehire --no-aggregators
```

The main report is `reports/latest.html`. Mail needs `gmail_client.json` — a Google OAuth client of type
"Desktop app" (see [docs/applications.md](docs/applications.md)); everything else works without it. The same client
connects Google Calendar: enable the Calendar API, then press "Connect calendar" on the "Calendar" page (step by
step in [docs/applications.md](docs/applications.md#connecting-gmail-and-google-calendar)).
Daily runs via Task Scheduler / cron or Docker: [docs/pipeline.md](docs/pipeline.md),
[docs/docker.md](docs/docker.md).

## Make it yours

| File | What to change |
|---|---|
| `settings.toml` | Home country (`[home]`), relocation countries, sources, freehire queries, Telegram channels, salary threshold |
| `companies.txt` | Companies whose ATS boards are checked every run, with a priority 0–3 |
| `profile.toml` | Skills from your CV with weights and pattern, score adjustments |
| `cv/base.toml` | Facts for CV generation and interview prep: experience, achievements, skills, stories |
| `cv/*.pdf` | Your current CVs, for Fit % (paths in `settings.toml` → `[cv].files`) |

## Documentation

| File | About |
|---|---|
| [docs/architecture.md](docs/architecture.md) | How the project works: the big picture, design decisions and trade-offs, known debt |
| [docs/web-ui.md](docs/web-ui.md) | Web UI pages (Today · Vacancies · Applications · Documents · Settings), Ctrl+K, the mini window, skipping and stopping a run, the design system, API |
| [docs/pipeline.md](docs/pipeline.md) | Run stages, progress, what makes a run fast, `main.py` flags, daily runs |
| [docs/sources.md](docs/sources.md) | ATS boards, freehire, aggregators, career pages, Telegram, fixing `ats_mapping.json` |
| [docs/filters.md](docs/filters.md) | Filters, full-text checks, home country and relocation, languages, staffing |
| [docs/scoring.md](docs/scoring.md) | Report layout, categories, score and skills, Fit %, salaries and levels.fyi |
| [docs/cv.md](docs/cv.md) | CV generator for a vacancy, one-page version, cover letters |
| [docs/applications.md](docs/applications.md) | Application statuses from mail and manual events, Google Calendar, "Progress" and "Search analytics" |
| [docs/outreach.md](docs/outreach.md) | Contacts at the company and message drafts |
| [docs/interview-prep.md](docs/interview-prep.md) | Interview preparation for a vacancy |
| [docs/market-check.md](docs/market-check.md) | CV vs market: a local ATS checker |
| [docs/industry.md](docs/industry.md) | Company industries, the Companies page, industries and brands in `companies.txt` |
| [docs/docker.md](docs/docker.md) | Running in Docker |
| [docs/configuration.md](docs/configuration.md) | Where things are: settings, code, data, personal files and examples |
| [docs/testing.md](docs/testing.md) | Tests, property-based API check (schemathesis), linter, mypy and CI on every pull request |
| [docs/claude-code.md](docs/claude-code.md) | Developing with Claude Code: CLAUDE.md, project skills, hooks and why there are so few |
| [RELEASE_NOTES.md](RELEASE_NOTES.md) | What was added or fixed and when — built from the git history after every push to main |

## Development

Tests run without network and personal files, in 10–20 seconds; CI runs ruff, mypy and the tests with a
coverage floor on every pull request ([docs/testing.md](docs/testing.md)). Why the code is shaped the way it
is: [design decisions and trade-offs](docs/architecture.md#design-decisions-and-trade-offs).

```bash
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

```bash
.venv\Scripts\python.exe -m pytest
```

The same checks as git hooks, before every commit:

```bash
.venv\Scripts\pre-commit install
```

## License

[MIT](LICENSE)
