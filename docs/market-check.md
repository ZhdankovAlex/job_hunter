# CV vs market

[← README](../README.md)

The "CV vs market" page of the web UI (`/market`, API `GET /api/market`, `?day=`, `?cv=`), code —
`jobhunter/market_check.py`.
A local ATS checker: the CV is compared not with an abstract list of skills but with the matching vacancies of a
specific day (`state/jobs/<date>.json`, the archive of every report with texts).

- which technologies the market asks for and whether they are in your PDF CV (`[cv].files` in `settings.toml`)
  and in `cv/base.toml`; what is in the base but did not get into the PDF;
- what the matching vacancies are called and whether your CV headline matches;
- bullet hygiene: numbers, a verb at the start, length; contacts and time zone / location;
- conclusions: "What to fix" rows marked "important" (your own role title, technologies missing in the PDF) or
  "tip".

The CV to compare is chosen on the page: all of `[cv].files` (default), one of them or a recent PDF from `cv_out/`.
"LinkedIn profile" (`POST /api/market/linkedin`) runs the same check on a headline and About text you paste: nothing
is read from LinkedIn and the text is not saved.

Nothing is sent anywhere: everything is computed from local files.
