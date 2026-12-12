# A CV for a vacancy

[← README](../README.md)

The base is `cv/base.toml`: contacts, education, publications, languages (unchanged), a pool of achievements
for the summary, skills and experience bullets with topics (`topics`). The generator invents nothing — it only
selects and orders facts from the base for the vacancy (`jobhunter/cvgen.py`). Start from
`cv/base.example.toml`: every field is commented there.

## How bullets are picked

Score of every achievement and experience bullet:

- a vacancy **technology** in the bullet (dictionary `cv_match.TECH_RX`) — 2 points each;
- a vacancy **topic** shared with the bullet (`TOPICS`: performance, security, highload, …) — 1 point;
- **text similarity** of the bullet to the vacancy — up to 4 points: TF-IDF cosine over crudely stemmed words
  (scaling / scaled → scal), IDF over the base bullets, so words present everywhere in the CV weigh less;
- the vacancy's **industry** (`industry.classify` by company, title and text): its topics from
  `cvgen.INDUSTRY_TOPICS` are added to the vacancy's topics even when the text does not name them (fintech →
  security, SQL, migrations, reliability; e-commerce → highload, performance, integrations), so the summary and
  bullets lean towards the industry; a bullet with `industries = ["fintech"]` gets `INDUSTRY_WEIGHT` (2) points in
  vacancies of that industry. The same ranking is used by cover letters and interview prep.

Then: `pin` — always; the rest by score, from 5 to `bullets_max`. The headline is the AI variant for AI / LLM
roles, otherwise backend; summary = intro + 2–3 best achievements + closing; skills — what the vacancy has plus
`always` (at least 3 per group), the AI / LLM group only for AI roles. **Projects** (`[[projects]]` in the
base) — pet projects after experience, only when the vacancy has a topic from the project's `requires`: e.g.
`scraping` (ATS, scrapers, crawlers, job boards; in Russian vacancies «скраперы», «краулеры», «парсеры сайтов»). Other CVs, AI roles included, and the base CVs have no pet
project, so it does not mix with work experience; its bullets are picked like experience bullets, up to
`bullets_max`. The top of the `.md` has a comment: the
vacancy, Fit %, which key skills are missing, technologies and topics.

Real embeddings (sentence-transformers) are not used: ~2 GB of dependencies (PyTorch) for a few dozen bullets.

## One-page version

`one_page` / `--one-page`: denser layout, one company description, 2 achievements in the summary, no
Publications section and thesis topic (an empty `[publications].text` drops the section in any CV), one pet-project bullet. After the build the PDF pages are counted (pypdf); if more than one,
it shrinks step by step (`Limits.shrink`): first the skill groups least matching the vacancy (down to 5), then
experience bullets (the latest job down to 3, the previous one down to 1, older ones down to 1), then the
summary — until it fits. The file is `…_1p.pdf`.

## How to build

- **The CV page** (`/cv`): a link to any vacancy or pasted text. A link found in `state/jobs/<date>.json` is taken
  from that report (old reports too); one not in the reports is read from the page
  (`jobhunter/vacancy_lookup.py`: robots.txt, 1 request/s; the text comes from `JobPosting` markup, else the whole
  page). If `JobPosting` names the career site instead of the employer ("Career Hub", "Careers") or is empty, the
  company comes from the domain: `career.acme.inc` → Acme. For LinkedIn and pages that render the vacancy with
  scripts, paste the text. Next to the result: "why
  these bullets" (score, technologies, topics, similarity) and which key skills the CV lacks.
- **API:** `POST /api/cv` (`url`, `date`, `text`, `company`, `title`, `one_page`), `GET /api/cv`.
- **Command line:**

```
python cvgen.py <link or part of the title>                  # a vacancy from the last report
python cvgen.py --text vacancy.txt --company X --title "…"   # from the vacancy text
python cvgen.py <…> --one-page                               # one-page version
python cvgen.py --render cv_out/<date>/<file>.md             # rebuild the PDF after editing
```

The result is the vacancy folder `cv_out/<date>/<Company>_<Role>/` with `<Name>_<Role>_CV[_1p].md`, `.html` and
`.pdf` (the name comes from `name` in `cv/base.toml`). The company is not in the file name: the recruiter sees the
name, and a CV built for one company must not go to another with a foreign name. `cv_out/auto/<date>/` and
`cv_out/batch/<date>/` follow the same layout. PDF is printed by headless Chrome; the Chrome path
is `settings.toml` → `[cv].chrome` or the `JOBHUNTER_CHROME` variable). Read it before sending; edit the `.md` and
`--render`. Facts change only in `cv/base.toml` — by hand or on the Profile page of the web UI
(header, Summary with achievements, experience and projects with bullets, skill groups, education; see
[web-ui.md](web-ui.md)), the letter template and stories on "Cover letter" and "Interview prep". A project appears only
for vacancies with one of its topics (`requires`), so the form will not save one without topics.

Base CVs without a vacancy: `python cvgen.py --base backend` and `--base ai` →
`cv_out/<First_Last>_Backend_CV.pdf` and `<First_Last>_Backend_AI_CV.pdf` (the name comes from `name` in
`cv/base.toml`). The default style is classic (Arial, blue headings; `settings.toml` → `[cv].style`),
`--style harvard` uses a serif font.

In the browser: "Rebuild base CVs" on the CV page (`POST /api/cv/rebuild-base`, `cvgen.rebuild_base_cvs`) builds both
variants from the current base and puts the PDFs in place of the `[cv].files`. The variant is read from the file name
or the label in `[cv].names` (`cvgen.base_variant`); other PDFs are not touched. A CV for several vacancies at once —
the "Package" page (see [web-ui.md](web-ui.md)).

Automatic CVs during a run (`cvgen.auto_build`: new vacancies with Fit ≥ `auto_fit_min`) are **off**
(`[cv].auto_max = 0`): CVs are built by the button for any vacancy.

## Cover letters

`jobhunter/cover_letter.py`, the "Cover letter" page of the web UI (`/cover`, API `POST /api/cover`). Like the CV, the letter invents nothing: achievements from `[summary]` and soft skills from
`[cover]` in `cv/base.toml` are ranked against the vacancy (technologies, topics, text similarity) and put into a
template: who you are → what you bring (hard) → how you work (soft) → a call to talk.

- **Short** (`short`) — a one-line intro, a bulleted "what I can bring", the stack overlap, a call to talk.
- **Full** (`full`) — paragraphs: intro, achievements (as a list — CV bullets are written without "I"), stack and soft
  skills.

No topic is said twice: an achievement whose topics are all covered by a picked soft skill is skipped, and the
stack overlap drops `LLM` / `AI coding agents` (`AI_TECH`) when an AI bullet is already in the letter.
The letter never lists your gaps: the vacancy's key skills missing from your experience are shown on the page
only, never in the letter text.

The template is the `[cover]` section of `cv/base.toml`; `{company}` and `{title}` are taken from the vacancy:

```toml
[cover]
greeting = "Hi {company} team,"
intro = "I'm a Backend Engineer with 5 years of Python and PostgreSQL."
opening = "Your {title} role matches what I've been doing, so I'd like to apply."
closing = "I'd be glad to have a call and discuss the role in more detail."

[[cover.soft]]
text = "I own features end to end, from design to production support."
topics = ["architecture"]
```

Without `[cover]` neutral wording is used. The template is edited on the "Template" tab of the page
(`cv_base.save_cover`): the phrases `greeting`, `intro`, `opening`, `lead_short`, `lead_full`, `closing`, `sign` and `[[cover.soft]]`. An unknown placeholder or a single brace is an error and the file is not touched; an
empty phrase uses the default (`cover_letter.DEFAULT_COVER`).

The letter is saved next to the CV: `cv_out/<date>/<Company>_<Role>/<Name>_<Role>_cover_<style>.txt`. Read and edit it before sending — the tool sends nothing.
