# Interview preparation

[← README](../README.md)

The "Interview prep" page of the web UI (`/prep`, API `POST /api/prep`), code — `jobhunter/interview_prep.py`.
It opens from the "🎤" button in "Package", from "Today" and "Calendar" (with the company and the stage of the
interview) or by a vacancy link. With `?company=&stage=` a block for that stage comes first (a hint and a checklist,
`gamification.STAGE_CHECKS`; without a link — the company's vacancies from the report archive). Everything is built from the
facts in `cv/base.toml` — nothing is invented:

- vacancy requirements that are in your experience, and the experience bullet that proves each;
- requirements that are not in your experience (say so honestly and show something close);
- a draft "tell me about yourself" in English: current role → the company in one sentence → tasks in the
  vacancy's words → matching stack → earlier experience, shorter (its tenure comes from that job's `dates`:
  "almost four years"; unparsable dates — the sentence without tenure);
- stories from the `[[stories]]` bank in `cv/base.toml` for typical behavioural questions (initiative,
  early_detection, pushback, research, incident, ownership), matched to the vacancy;
- an HR call checklist (salary — with the levels.fyi median for the vacancy country, see [scoring.md](scoring.md))
  and questions to ask the company.

Stories with `draft = true` are drafts: check the wording and add details the base does not have.

Stories are edited on the "Stories" tab of the page (`#stories`, `PUT /api/cv-base/stories`): title, the questions it
answers, topics, the draft flag, Situation / Action / Result and `source` — the workplace or project it is based on.
"Draft from a bullet" fills Action and Result from that bullet; Situation is for you to write: the tool invents
nothing.
