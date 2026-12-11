"""Candidate companies from the freehire catalog: those that are not in companies.txt or the applications log.

The catalog (`/companies`) is filtered like a link to freehire.me/companies (regions, remote regions, industries,
company type). What remains are companies that have remote Python/backend vacancies right now
(`/agent/jobs/search`), minus those already in companies.txt, in the applications log and in `banned_companies`.
The most vacancies come first.

Run: `python -m jobhunter.freehire_companies` prints the shortlist. The network goes through Http and the Freehire cache.
Edit CATALOG_FILTER / JOBS_FILTER below to narrow the search (industries, regions, skills).
"""
from __future__ import annotations

import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field

from . import geo, manual_apps
from .companies import load_companies
from .freehire import Freehire
from .http import FetchError
from .keys import company_key

# the catalog filter: the same parameters as in a freehire.me/companies link (add "industries" to narrow it)
CATALOG_FILTER = {
    "regions": "global,eu",
    "remote_regions": "global,eu",
    "company_type": "product,startup",
}
# the vacancies that decide "has Python/backend remote"
JOBS_FILTER = {
    "skills": "python",
    "work_mode": "remote",
    "category": "backend,software_engineering,ai_engineering",
    "company_type": "product,startup",
    "regions": "global,eu",
    "posted_within_days": "60",
}
PAGE = 100
MAX_CATALOG_PAGES = 30
MAX_JOB_PAGES = 10
REQUESTS_BUDGET = 45  # one-off check; a repeat within cache_hours comes from the cache
# the vacancy source on freehire that is the company's own ATS (the rest are aggregators and boards)
ATS_SOURCES = {
    "greenhouse", "lever", "ashby", "workable", "smartrecruiters", "teamtailor", "recruitee", "bamboohr",
    "breezy", "rippling", "personio", "workday", "successfactors", "jazzhr", "zohorecruit", "manatal",
    "pinpoint", "join", "bizneo", "jobvite", "icims", "comeet", "homerun", "dover",
}
# the level is not marked on many vacancies (the seniority filter loses some companies), so junior is judged by the title
JUNIOR_TITLE_RX = re.compile(r"junior|intern\b|internship|trainee|fresher|graduate|thesis|est[aá]gio|part.time", re.I)
STAFFING_NAME_PARTS = ("recruit", "staffing", "talent")


@dataclass
class Candidate:
    name: str
    slug: str
    jobs: int = 0
    titles: list[str] = field(default_factory=list)
    ats: set[str] = field(default_factory=set)
    industries: list[str] = field(default_factory=list)
    hq: str = ""


def _ats(raw: dict) -> str:
    """'greenhouse: acme' from the source and external_id of a vacancy; empty if the ATS cannot be guessed."""
    source = str(raw.get("source") or "")
    if source not in ATS_SOURCES:
        return ""
    board, sep, _ = str(raw.get("external_id") or "").partition(":")
    return f"{source}: {board}" if sep and board else source


def _pages(fh: Freehire, path: str, params: dict[str, str], max_pages: int) -> list[dict]:
    rows: list[dict] = []
    for page in range(max_pages):
        body = fh._get(path, {**params, "limit": str(PAGE), "offset": str(page * PAGE)})
        rows += body.get("data") or []
        total = int((body.get("meta") or {}).get("total", 0))
        if (page + 1) * PAGE >= total:
            break
    return rows


def collect(fh: Freehire, known: Iterable[str]) -> list[Candidate]:
    """Catalog companies with open remote Python vacancies that are not among `known` (names)."""
    known_keys = {company_key(n) for n in known if n}
    catalog = {c["slug"]: c for c in _pages(fh, "/companies", CATALOG_FILTER, MAX_CATALOG_PAGES) if c.get("slug")}
    params = {**JOBS_FILTER, "sort": "created_at", "order": "desc"}
    found: dict[str, Candidate] = {}
    for raw in _pages(fh, "/agent/jobs/search", params, MAX_JOB_PAGES):
        slug = raw.get("company_slug") or ""
        company = catalog.get(slug)
        if not company:
            continue
        name = company.get("name") or raw.get("company") or slug
        if (company_key(name) in known_keys or geo.banned(name)
                or any(p in name.lower() for p in STAFFING_NAME_PARTS)):
            continue
        if JUNIOR_TITLE_RX.search(raw.get("title") or ""):
            continue
        cand = found.get(slug)
        if cand is None:
            cand = found[slug] = Candidate(name, slug, industries=company.get("industries") or [],
                                           hq=(company.get("hq_country") or "").upper())
        cand.jobs += 1
        if len(cand.titles) < 3:
            cand.titles.append(raw.get("title") or "")
        if ats := _ats(raw):
            cand.ats.add(ats)
    return sorted(found.values(), key=lambda c: (-c.jobs, c.name.lower()))


def known_companies() -> list[str]:
    """companies.txt + the applications log (applications_manual.toml and mail)."""
    return [c.name for c in load_companies()] + manual_apps.companies()


def format_table(cands: list[Candidate]) -> str:
    lines = ["Company | vacancies | ATS | HQ | industries | examples"]
    for c in cands:
        lines.append(" | ".join([
            c.name, str(c.jobs), ", ".join(sorted(c.ats)) or "?", c.hq or "?",
            ", ".join(c.industries[:3]), "; ".join(c.titles),
        ]))
    return "\n".join(lines)


def main() -> int:
    from . import settings
    from .http import Http

    fh = Freehire(Http(), {**settings.get().freehire.model_dump(), "max_requests": REQUESTS_BUDGET})
    try:
        cands = collect(fh, known_companies())
    except FetchError as e:
        print(f"freehire: {e}", file=sys.stderr)
        return 1
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    print(format_table(cands))
    print(f"\ncandidates {len(cands)}; network requests {fh.requests}, from cache {fh.cache_hits}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
