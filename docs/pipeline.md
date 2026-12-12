# Pipeline and progress

[← README](../README.md)

## Running from a terminal

```bash
.venv\Scripts\python.exe applications.py
```

```bash
.venv\Scripts\python.exe main.py
```

Order matters: mail first, then vacancies — the vacancy report takes application statuses from the fresh
mail cache. `run_daily.bat` runs them the same way. Use the interpreter from `.venv`: the system Python
has no Google libraries, and `applications.py` fails on `import google.auth`.

- `applications.py` takes seconds; the first run (and a run after the token expires) opens a Google
  sign-in window in the browser.
- `main.py` takes from a minute (a few companies) to ~10 minutes (hundreds of sources at 1 request/s per host).

`main.py` flags: `--only "GitLab,PostHog"`, `--limit N`, `--rediscover` (search ATS slugs again),
`--no-aggregators`, `--no-freehire`, `--no-telegram`, `--no-applied` (do not compare with your applications).

## Where to look

| File | What is inside |
|---|---|
| `reports/latest.html` | The main report: a narrow table (Fit, role, company, format, date) with filters and sorting, and a preview of the selected vacancy (apply, recruiter search, "why this Fit", details). It works when opened from disk. Always the last run |
| `reports/jobs_YYYY-MM-DD.html` / `.md` | The same report by date; Markdown is the full text version with all sections |
| `reports/applications.html` | Applications: status per company, mail history, who to follow up with |
| `reports/progress.html` | "Progress": rank, streak, badges, "Search analytics" — built together with the applications |
| `cv_out/YYYY-MM-DD/<Company>_<Role>/` | CVs (MD + PDF) and cover letters for vacancies — from the CV, Cover letter and Package pages |
| `errors.log` | Warnings and errors of the current (last) run |
| `errors.prev.log` | The same for the run before it |
| `state/progress.json` | What the run is doing right now (see below) |

## Daily runs

Windows Task Scheduler (the path is `run_daily.bat` in the project folder):

```bash
schtasks /Create /TN "job-hunter" /TR "C:\path\to\job-hunter\run_daily.bat" /SC DAILY /ST 09:00
```

Output goes to `last_run.log`. Remove the task: `schtasks /Delete /TN "job-hunter" /F`.
On Linux / macOS use cron with `.venv/bin/python applications.py && .venv/bin/python main.py`.
In Docker the daily run is set by `JOBHUNTER_DAILY_AT` — see [docker.md](docker.md).

## Stages

Both scripts split the work into stages and keep `state/progress.json` (`jobhunter/progress.py`).

**`main.py`:**

| # | Stage | What it does | Counter |
|---|---|---|---|
| 1 | Company list | `companies.txt` | — |
| 2 | freehire.me: search | Search queries from `settings.toml` | result pages |
| 3 | ATS boards, aggregators, career pages | Greenhouse / Lever / Ashby / Workable / …, Arbeitnow, Remote OK, Himalayas, sites without an ATS — in parallel | sources |
| 4 | Filters and freshness | Role, location, language, vacancy age | vacancies |
| 5 | freehire.me: full texts and checks | Duplicates of found vacancies, missing texts, full-text checks | — |
| 6 | Applications | `applications_manual.toml` and statuses from the mail cache ("applied" marks) | — |
| 7 | Telegram channels | Web preview t.me/s/… (if enabled) | channels |
| 8 | Telegram vacancy checks | The same full-text checks on the post; a post without the full text gets it from the company's ATS board (same title) and is checked again | vacancies |
| 9 | CV matching, scores, salaries | Fit %, categories, relevance, salary ranges | — |
| 10 | CVs for vacancies | PDFs for new vacancies with a high Fit (off by default) | CVs |
| 11 | Reports | MD, HTML, `latest.html`, `jobs_latest.json` and the copy `state/jobs/<date>.json` — vacancies with text, Fit, industries, remote flag and salary | — |

**`applications.py`:** Gmail: new letters (counter — letters) → applications from `applications_manual.toml` →
the applications page (`reports/applications.html` and `reports/progress.html`). The mail stage can be skipped.

## Progress line in the terminal

When run in a terminal, a live line is drawn at the bottom and the log is printed above it:

```
[3/11] ATS boards, aggregators, career pages ████████░░░░░░░░░░░░░░░░ 41/120 34% · ~1:12 · GitLab
```

Stage number and name, a bar by the stage counter, ETA for the stage and the source being processed.
When run by a scheduler or with output redirected to a file, the line is not drawn.

## Pipeline from another window

```bash
.venv\Scripts\python.exe -m jobhunter.progress
```

Redrawn every second while the run is going; `--once` prints one snapshot. Icons: `✔` done, `▶` running,
`·` ahead, `–` skipped (for example `--no-telegram`), `✖` failed. Below are the run counters (collected,
passed filters, new, rejected) and the last 5 warnings. A run whose process ended without finishing
(window closed, process killed) is shown as "interrupted"; one stopped by the button in the web UI — as
"stopped" (`status: "stopped"`). A run counts as alive only if the process with `pid` is alive and started at
the time recorded in `pid_started` (within `PID_START_TOLERANCE`, 2 s): after a run ends the OS hands its pid
to other processes.

## Run speed

The network is slower than everything else, but we do not want to push it: at most 1 request per second per host
(`apply.workable.com` — once in 6 s, `t.me` — once in 2 s, `config.HOST_INTERVALS`) and with a robots.txt check.
So a run gets faster not by loading other people's sites harder, but by doing nothing extra and not waiting in vain.

**Network**

- *In parallel across hosts.* Sources (ATS boards, aggregators, career pages) are processed in 8 threads
  (`config.WORKERS`, `main.py`). The limit is per host (`jobhunter/http.py`), so threads hit the limit of their own
  host, not each other: while one waits for Greenhouse, another reads Lever.
- *An unreachable host — once.* After 2 network errors in a row (`Http.UNREACHABLE_AFTER`) the host is skipped
  until the end of the run; a successful response resets the counter. Twenty vacancies of one dead site do not
  wait for the timeout twenty times.
- *Do not look for what is not there.* If a company board is not found on any ATS, this is written to
  `ats_mapping.json`, and the next search happens only after 30–43 days, not on every run: to
  `RECHECK_NOT_FOUND_DAYS` 0–13 days are added by a hash of the name (`RECHECK_SPREAD_DAYS`, `ats.recheck_days`), so
  companies checked on one day do not all come due on one day.
- *Caches between runs.* Mail: only new letters are downloaded, the rest come from `state/mail_cache.json`.
  levels.fyi — once in 7 days per country (`levels.CACHE_DAYS`). The CV PDF text is parsed once and kept in
  `state/cv_text.json` by path and modification time.

**Text parsing**

Vacancy and letter texts are parsed with regexes, and a few unlucky patterns ran in quadratic time: unnoticeable
on normal text, seconds on a long one. What was found and how it was fixed:

- *Letters* (`mail.py`). Patterns with `[^.!?]*` on both sides cut out conditional phrases and disclaimers and
  re-scanned the sentence at every position. Now a letter is split into sentences first, and the pattern checks
  each one separately: a few hundred letters — 0.4 s instead of ~13 s, the same result.
- *CV matching* (`cv_match.py`, computed for every vacancy). Technologies are first searched with one combined
  pattern of all of them, and only on a match — one by one. "The term is already in the CV / in the dictionary"
  answers are cached: within one run the same terms appear thousands of times. Together this gave ×2.5 on vacancy
  analysis with the same result.
- *Links in a vacancy text* (`cv_match._unknown_terms`). The pattern `\S+\.(?:com|io|…)\S*` on a long word without
  spaces (base64, a long link) backtracked from every position: 65 KB of text — 9 s. Now the text is split into
  words, and each is checked with a short pattern. Found by schemathesis on `/api/cover`
  ([testing.md](testing.md#property-based-api-check-schemathesis)).

A rule for the future: a regex that walks a long text is checked on 50–100 KB without spaces and dots.
`tests/test_mail.py` has a speed test on a long letter for this, `tests/test_api_schema.py` — on a long vacancy.

**After a run**

The web UI recomputes "Today", "CV vs market", "Companies", the scoring skills and form hints in the background
right away (`warm_caches`), so after a run they open instantly ([web-ui.md](web-ui.md#how-pages-are-built)).

## How it works

- A script creates `progress.Pipeline(name, stages)`; `progress.start(stage, total)` starts a stage
  (closing the previous one), `progress.step(what)` is a step, `progress.count(...)` sets the totals.
- Modules (`telegram.py`, `freehire.py`, `mail.py`, `cvgen.py`) call `progress` directly; without an active
  run the calls do nothing, so modules also work on their own (for example `cvgen.py` from the command line).
- Parallel sources are wrapped in `progress.tracked(name, function, …)`: while the request runs, the source
  is listed as "processing now".
- The file is written at most every 0.5 s via a temporary file and `os.replace` — a reader never sees half a
  JSON. Log warnings (WARNING and above) of the whole run go to `errors`, each with a `group`
  (`progress.error_group`): `action` — needs a human (a board is gone or moved, a company has no board, a list was
  cut by a limit), `code` — a code problem (a response format changed, an exception), `site` — another site's
  failure (HTTP errors, SSL, timeouts). An entry from `log.exception` also has `trace` — the traceback (the last
  8000 characters, `MAX_TRACE`); on the Pipeline page it expands under "details".
- `errors.log` holds only the current run: a new run moves it to `errors.prev.log`. "Run everything" is two
  scripts in a row; the second gets `JOBHUNTER_CONTINUE_RUN=1` (set by the web UI and `run_daily.bat`) and appends
  to the same file.
- An exception or Ctrl+C marks the current stage and the run as `failed`.
- `progress.event(kind, text)` is the event feed of the whole run (up to 5000 events): `found` — a vacancy passed the filters,
  `reject` — rejected with a reason, `source` — a source total. `progress.tally(group, key)` builds breakdowns:
  `rejects` (rejection reasons, grouped in `main._reason_group`) and `source_kinds` (vacancies by source kind).
- After a successful run the stage durations go to `state/progress_history.json` (last 5 runs);
  `progress.eta_total` adds the current stage ETA and the medians of past runs for the remaining stages.

`state/progress.json` format (the web UI reads it):

```json
{
 "script": "main", "pid": 1234, "pid_started": 1762340473.2, "status": "running",
 "started": "2026-11-05T12:01:13", "updated": "2026-11-05T12:01:17", "elapsed": 4,
 "stage": "sources", "eta_stage": 344, "last_item": "GitLab",
 "active": [{"item": "PostHog", "seconds": 4}],
 "stages": [{"key": "sources", "title": "ATS boards, …", "status": "running",
             "done": 17, "total": 120, "started": "…", "finished": null, "note": ""}],
 "counters": {"fetched": 0}, "errors": [{"time": "…", "level": "WARNING", "message": "…"}]
}
```
