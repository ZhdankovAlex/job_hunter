# Order, score, skills, Fit, salaries

[← README](../README.md)

## Report layout

1. `📬 Applications` — application counters and who to follow up with.
2. `🆕 New in the last day` — vacancies seen for the first time today (`state/seen.json` keeps links between runs;
   a second run on the same day does not reset the section). Companies where an interview is in progress are
   not shown here or in the tops.
3. `⭐ Top to review` — up to 15 vacancies with a ✅ status, read full text and no blocking penalties, with
   outreach links and message drafts.
4. `📊` missing skills — which skills your CV lacks most often across matching vacancies.
5. `🎯 Top N by relevance` — the best by score (`top_limit`, `top_per_company`).
6. Appendix: ✅, ❓, 🌍 by country, groups by company priority, Telegram, staffing, local language, rejected.

The HTML report (`reports/latest.html`) is a narrow table (Fit, role, company, format, date) with the same data,
a search box, a "Show" select (all, new, top, priority companies, confirmed, full match, salary ≥ threshold,
relocation, check) and a Fit threshold (≥ 80, ≥ 60); a click on a header sorts. Long country lists in "Format" are
shortened (from 50 countries — "Worldwide"). The preview of the selected vacancy on the right has the title link,
the marks about your applications, the "Applied" button, "Why this Fit" and collapsed details (geo, salary, grade,
source, score); it works when the file is opened from disk.

## Order: categories

Vacancies are sorted by category first, then by freshness within the category (up to 3 days, a week, two
weeks, a month, older; `AGE_BUCKETS`), and only then by score (`jobhunter/tiers.py`): a fresh vacancy with
skill gaps goes above an old perfect match — a fresh one has a better chance of an invitation. A vacancy
without a date counts as "up to a month". Right after the category comes money: a vacancy whose stated range
is entirely below `[salary] min_monthly_eur` goes to the end of its category (0 — no threshold). Next come target
industries: a vacancy from an industry listed in `priority_industries` (`settings.toml`, codes from
`jobhunter/industry.py`, empty by default) goes above the others within its category, and its industry tag in the
HTML report is highlighted (`tiers.is_priority_industry`).

The category is not shown in the report — it only sets the order. Categories: 1) Backend, 2) ML / AI, 3) DevOps / platform (including roles that are operations by text),
4) other — full-stack, frontend, data / analytics and vacancies whose key stack is not in the CV.

## Relevance score

`profile.toml` has the skills from your CV (name, weight, pattern) and adjustments in `[scoring]`: Python /
Backend / PostgreSQL in the title, product vs platform, company priority from `companies.txt`
(`company_priority_per_point`), location, primary language, experience, Fit. Skills and weights can also be
changed on the "Search" page of the web UI, tab "Scoring skills" (saved to `profile_overrides.json` on top of `profile.toml`).

### What the score is made of

`Profile.explain` returns the terms of the score (`relevance.ScorePart`: kind, name, points); the score is their sum
(`relevance.total`), and `Profile.score` is the same sum plus the matched skills. Terms with zero points are not shown.
Term names are the skills from `profile.toml`, `location` (the location adjustment) and `[scoring]` keys
(`title_python`, `outsourcing_text`, `penalty_onsite`, `cv_missing_each` or `cv_missing_cap` — whichever fired…):
the name tells which weight to tune. The terms stay in the vacancy (`score_parts`) and show in the reports:

- **HTML report**, "Rejected by filters": the raw score is underlined with dots; on hover, a tooltip with one line
  per term and the total: `Python +3`, `title_python +100`, `outsourcing_text -1000`, `= -895`. The raw score counts
  only skills and the role title (`Profile.base_explain`). The preview shows just the number.
- **Markdown report**: in the "🎯 Top N" and "⭐ Top for review" tables, next to the score in small print —
  skills as one sum and the other terms: `**-895** <sub>skills +5, title_python +100, outsourcing_text -1000</sub>`.

## CV matching

`jobhunter/cv_match.py` reads your CVs from `settings.toml` (`[cv].files`, PDF; without them — `cv/base.toml`)
and compares them with the vacancy text using a technology dictionary. Each vacancy gets "✔ full match" or
"missing: …" (required technologies not in the CV; nice-to-have and alternatives like "X, Y or Z" do not count),
"mismatch: …" (experience, English level, degree, another primary language) and which CV to send (the first
one for AI / ML roles). A skill counts without the exact word if the CV has something implying it (`CV_ALIASES`):
for example FastAPI → Pydantic, S3 → AWS (partially).

### Fit %

`cv_match.fit_percent`: dictionary skills are **key** (title and normal requirements) or **nice-to-have** (only
next to "nice to have", "a plus", "preferred"); a skill required anywhere without a caveat is key. Alternatives
("Python, Go or Java") do not penalise if you have one of them. A technology after "except", "excluding",
"other than", "not" (or Russian «кроме») in the same part of a sentence is not a requirement: "any framework
except Django" does not make Django a gap. Fit = 85% × share of covered key skills +
15% × share of covered nice-to-have; a key skill weighs by the number of mentions (1–10). Terms outside the
dictionary also count: a capitalised word in the middle of a sentence that appears 3+ times or is in the title
is a key skill (except the company, generic words from `_GENERIC_TERMS` — industries such as Sports or Betting
included —, field labels like "Industry: …" or "Location: …" and what your CV has). Minus 15 for each
mismatch and 3 for a partial match. In HTML — a Fit badge (green from 80, `html_report.FIT_HI`; yellow from 60,
`FIT_MID`; grey below), the Fit threshold filter and the "Why this Fit" block in the preview: matched (key and
nice-to-have), not in the CV (key), a plus (nice-to-have), caveats (mismatches and partial matches) and which CV.

## Salary ranges

`jobhunter/salary.py` keeps a base of vacancies with an explicit salary (`state/salary_samples.json`, 180 days)
and converts everything to EUR per month (rates in `[salary.rates_to_eur]`). Samples are grouped into the
global market and Russian-language Telegram channels (`[telegram].cis_channels`). Every vacancy shows either the
stated range or an estimate: the interquartile range of the same role and grade. It is a market reference, not a
company's offer. Amounts in roubles and tenge count as monthly unless the text says "per year" / "annual":
130,000 ₽ is a month, not a year.

### levels.fyi: country median

In the details of the preview (HTML) and as the "📊" mark (Markdown): "levels.fyi, Germany: median ≈
€5.9K/month, 25–75%: €4.6K–7.2K", with a link (`jobhunter/levels.py`).

- The country comes from the vacancy location (`levels.LOCATIONS`). "Remote Europe / EU / CET" — Europe as a
  whole; plain remote / worldwide — your home country (`[home]`), or Europe if it is not in the table: remote
  pay usually depends on the worker's country.
- Data: Software Engineer, all grades, total compensation (salary + bonus + stock) reported by people.
- The source is the Markdown pages levels.fyi serves to agents (`…/locations/<country>.md`): by their
  robots.txt they may be read and quoted with a link, not used to train models. Requests go through
  `http.py` (robots.txt, 1 request/s), cached in `state/levels_cache.json` for 7 days.

## Grade

The vacancy grade (`salary.grade`) comes from the title (junior / middle / senior / lead). If the title has none,
it comes from the required experience ("1–3 years", "5+ years of experience"): up to 1 year — junior, 2–3 — middle,
4–7 — senior, 8+ — lead. The grade is in the details of the preview, and the salary estimate is taken for that grade.

## Applications in the report

- `## 📬 Applications` at the top: 🟢 / 🟡 / 🟠 / 🔴 counters and "follow up" — stages followed by 5+ days of
  silence. Vacancies of companies you applied to get a "📬 status, date" mark. The source is the local mail
  cache and `applications_manual.toml` (no Gmail requests); `run_daily.bat` runs `applications.py` first.
