"""A CV for a vacancy: facts selected from cv/base.toml -> Markdown draft -> HTML / PDF (Harvard template).

Nothing is invented: the summary follows a template built from the base achievements, skills and experience bullets
are selected and sorted by how well they match the vacancy (technologies from the cv_match.TECH_RX dictionary and topics
from TOPICS). The Markdown is for checking and editing by hand, the PDF is built from it.
"""
from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Literal, overload

from . import config, cv_match, settings
from .config import ROOT

BASE_FILE = config.CV_BASE_FILE
OUT_DIR = ROOT / "cv_out"


def chrome() -> str:
    """Chrome for PDF: JOBHUNTER_CHROME (container: /usr/bin/chromium) > settings.toml [cv].chrome > the Windows path."""
    return os.environ.get("JOBHUNTER_CHROME") or settings.get().cv.chrome


# Vacancy topics -> signs in the text; base bullets have their topics set by hand (topics)
TOPICS = {
    "llm": r"\bllms?\b|\brag\b|genai|generative|ai agents?|agentic|retrieval|embedding|vector",
    "ai_tools": r"copilot|cursor|claude|ai[\s-]assisted|ai coding|ai tools",
    "performance": r"performance|latency|optimi[sz]|throughput|fast",
    "highload": r"high[\s-]?load|scal(?:e|able|ability|ing)|millions? of|large[\s-]scale|traffic",
    "security": r"security|rbac|authori[sz]ation|authentication|permissions?|compliance|access control",
    "realtime": r"real[\s-]?time|websocket|streaming|low[\s-]latency",
    "reliability": r"reliab|resilien|fault[\s-]toleran|incident|on[\s-]call|availability|self[\s-]healing",
    "observability": r"observab|monitoring|metrics|alerting|prometheus|grafana",
    "migrations": r"migrat|zero[\s-]downtime|schema changes?",
    "sql": r"\bsql\b|postgres|database|query",
    "api": r"\bapis?\b|rest(?:ful)?|graphql|endpoints?|integrations?",
    "distributed": r"distributed|microservices?|event[\s-]driven|message (?:queue|broker)",
    "messaging": r"kafka|rabbitmq|queue|pub/sub|event",
    "platform": r"platform|internal tools|developer experience|infrastructure",
    "devops": r"deploy|ci/cd|kubernetes|docker|packag|release",
    "quality": r"testing|tests?\b|code review|quality",
    "architecture": r"architect|design(?:ing)? systems|system design|monolith",
    "product": r"product|customers?|users?\b|features?",
    "integrations": r"integrat|third[\s-]party|partners?",
    # the pet-project topic (projects section): job search, ATS, collecting data from websites
    "scraping": r"scrap(?:e|er|ers|ing)\b|crawl|\bats\b|applicant tracking|job boards?|hr[\s-]?tech"
                r"|talent acquisition|data extraction"
                # Russian vacancies: «скраперы» / «скрапперы» (scrapers), «краулеры» (crawlers), «парсеры сайтов»
                # (website parsers). A bare «парсер» is often about JSON or logs, so only together with sites and
                # pages. Word endings have a length limit: «\w*\s+» on a long word without spaces backtracked
                # from every position, O(n²)
                r"|скрап+(?:ер|инг)|краул|парс(?:ер|инг|ить)[а-яё]{0,3}\s(?:[а-яё]{1,15}\s)?(?:сайт|страниц|веб)"
                r"|сбор данных с сайт",
}
_TOPIC_RX = {name: re.compile(rx, re.I) for name, rx in TOPICS.items()}
# Topics that sell a backend candidate in the vacancy's industry (industry.classify): they are added to the
# vacancy's own topics even when the text does not name them, so the summary and bullets lean towards the industry.
# A base bullet can also say industries = ["fintech"] directly — then it ranks higher in vacancies of that industry.
INDUSTRY_TOPICS: dict[str, set[str]] = {
    "fintech": {"security", "sql", "migrations", "reliability"},
    "trading": {"realtime", "performance", "reliability", "highload"},
    "crypto": {"security", "reliability", "realtime"},
    "igaming": {"realtime", "highload", "reliability", "performance"},
    "ecommerce": {"highload", "performance", "integrations"},
    "healthtech": {"security", "reliability", "integrations"},
    "security": {"security", "reliability"},
}
INDUSTRY_WEIGHT = 2  # bonus for a bullet whose industries match the vacancy's industry
# always in the technology line under a workplace
# technologies always shown in the stack line of a workplace — cv/base.toml core_tech
DEFAULT_CORE_TECH = ["Python"]


def core_tech(base: dict) -> set[str]:
    return set(base.get("core_tech", DEFAULT_CORE_TECH))


def ai_only_tech(base: dict) -> set[str]:
    """Technologies only for the AI version of the CV — cv/base.toml ai_only_tech."""
    return set(base.get("ai_only_tech", []))
SKILLS_MIN_PER_GROUP = 3  # fewer makes a skill group look empty


def load_base() -> dict:
    return tomllib.loads(BASE_FILE.read_text(encoding="utf-8"))


def _techs(text: str) -> set[str]:
    return {name for name, rx in cv_match.TECH_RX.items() if rx.search(text)}


_WORD_RX = re.compile(r"[a-z][a-z+#.-]{2,}")
_STOP = set("""the and for with from that this into over your our you are was were has have had will can
all any not but per via its their them they who what when where which while also than then such only more most
using used use work working team teams role experience years strong ability across within about""".split())
SIMILARITY_WEIGHT = 4.0  # how many points a full text match of a bullet with the vacancy gives (cosine = 1)


def _stem(word: str) -> str:
    """A rough word stem: scaling / scaled / scales -> scal."""
    for suffix in ("ations", "ation", "ings", "ing", "ers", "ies", "ed", "es", "er", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def _tokens(text: str) -> list[str]:
    return [_stem(w) for w in _WORD_RX.findall(text.lower()) if w not in _STOP]


class _Similarity:
    """TF-IDF similarity of base bullets to the vacancy text: catches matches in meaning without an exact
    keyword ("latency" in the vacancy — a bullet about "load time") that are missing from TECH_RX and TOPICS.

    IDF is computed over the base bullets: words common to the whole CV ("PostgreSQL", "built") weigh less.
    """

    def __init__(self, items: list[str], vacancy_text: str):
        import math
        from collections import Counter

        docs = [Counter(_tokens(t)) for t in items]
        df = Counter(w for d in docs for w in d)
        n = len(docs) or 1
        self.idf = {w: math.log((n + 1) / (c + 1)) + 1 for w, c in df.items()}
        self.vac = self._vector(Counter(_tokens(vacancy_text)))

    def _vector(self, counts) -> dict[str, float]:
        import math
        vec = {w: (1 + math.log(c)) * self.idf.get(w, 1.0) for w, c in counts.items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        return {w: v / norm for w, v in vec.items()}

    def __call__(self, text: str) -> float:
        from collections import Counter
        item = self._vector(Counter(_tokens(text)))
        return sum(v * self.vac.get(w, 0.0) for w, v in item.items())


class Vacancy:
    """What matters in the vacancy: technologies, topics, whether it is an AI role, text similarity of base bullets."""

    def __init__(self, title: str, text: str, base: dict | None = None, company: str = ""):
        from . import industry

        full = f"{title}\n{text}"
        self.title, self.text = title, text
        self.techs = _techs(full)
        self.topics = {name for name, rx in _TOPIC_RX.items() if rx.search(full)}
        self.industries: set[str] = set(industry.classify(company, title, text)) - {"other"} \
            if company or title or text else set()
        self.topics |= {t for ind in self.industries for t in INDUSTRY_TOPICS.get(ind, ())}
        self.is_ai = bool(cv_match._AI_TITLE_RX.search(title) or len(cv_match._AI_TEXT_RX.findall(text)) >= 3)
        items = [] if base is None else [
            *(a["text"] for a in base["summary"]["achievements"]),
            *(b["text"] for job in base["experience"] for b in job["bullets"]),
        ]
        self.similarity = _Similarity(items, full) if items and text.strip() else None

    def score(self, text: str, topics=(), industries=()) -> float:
        """How well a base bullet fits the vacancy: a technology — 2 points, a topic — 1, text similarity — up to 4,
        the bullet's industry matches the vacancy's — INDUSTRY_WEIGHT."""
        sim = SIMILARITY_WEIGHT * self.similarity(text) if self.similarity else 0.0
        ind = INDUSTRY_WEIGHT if set(industries) & self.industries else 0
        return 2 * len(_techs(text) & self.techs) + len(set(topics) & self.topics) + sim + ind

    def item_score(self, item: dict) -> float:
        """score() for a base bullet (text, topics, industries)."""
        return self.score(item["text"], item.get("topics", []), item.get("industries", []))

    def explain(self, text: str, topics=(), industries=()) -> dict:
        """What the bullet score is made of — for the "why picked" hint in the web UI."""
        return {
            "techs": sorted(_techs(text) & self.techs),
            "topics": sorted(set(topics) & self.topics),
            "industries": sorted(set(industries) & self.industries),
            "similarity": round(self.similarity(text), 3) if self.similarity else 0.0,
            "score": round(self.score(text, topics, industries), 2),
        }

    def explain_item(self, item: dict) -> dict:
        """explain() for a base bullet (text, topics, industries)."""
        return self.explain(item["text"], item.get("topics", []), item.get("industries", []))


def _allowed(item: dict, vac: Vacancy) -> bool:
    """requires = [topics]: the bullet is only for AI roles or vacancies that have these topics (AI tools in a CV
    for a Kafka backend are noise)."""
    requires = item.get("requires")
    return not requires or vac.is_ai or bool(set(requires) & vac.topics)


def _pick(items: list[dict], vac: Vacancy, low: int, high: int) -> list[dict]:
    """pin — always; the rest by match, descending (on a tie — base order), from low to high items."""
    items = [i for i in items if _allowed(i, vac)]
    pinned = [i for i in items if i.get("pin")]
    rest = [i for i in items if not i.get("pin")]
    ranked = sorted(rest, key=lambda i: -vac.item_score(i))
    scored = [i for i in ranked if vac.item_score(i) > 0]
    chosen = pinned + scored
    for i in rest:  # fill up to the minimum in base order
        if len(chosen) >= low:
            break
        if i not in chosen:
            chosen.append(i)
    return chosen[:high]


def _skills(base: dict, vac: Vacancy, everything: bool = False) -> list[tuple[str, str]]:
    """Skill groups; everything — all items (the base CV)."""
    lines = []
    for group in base["skills"]:
        if (group.get("only_ai") and not vac.is_ai) or not _allowed(group, vac):
            continue
        everything = everything or (vac.is_ai and group.get("only_ai")) or (
            group["group"].startswith("AI-assisted") and "ai_tools" in vac.topics)
        items = [i["text"] for i in group["items"]
                 if everything or i.get("always") or _techs(i["text"]) & vac.techs]
        # the vacancy names few technologies — fill the group up to the minimum in base order so it does not look empty
        for i in group["items"]:
            if len(items) >= SKILLS_MIN_PER_GROUP:
                break
            if i["text"] not in items:
                items.append(i["text"])
        if items:
            lines.append((group["group"], ", ".join(items)))
    return lines


def _top_groups(groups: list[tuple[str, str]], vac: Vacancy, limit: int | None) -> list[tuple[str, str]]:
    """At most limit skill groups: keep those with the most vacancy technologies, keep the base order."""
    if not limit or len(groups) <= limit:
        return groups
    ranked = sorted(range(len(groups)), key=lambda i: (-len(_techs(groups[i][1]) & vac.techs), i))
    keep = set(ranked[:limit])
    return [g for i, g in enumerate(groups) if i in keep]


# How to name the role in the CV headline if the vacancy calls it that. Only honest synonyms of the default
# profile (Python backend); everything else (Java, AI Engineer, Full Stack…) is never substituted.
# The level (Senior, Lead…) comes from the headline in cv/base.toml.
# Job titles in the Experience section never change — they are the real ones.
HEADLINE_ROLES = [
    (re.compile(r"python (?:back[\s-]?end )?developer", re.I), "Python Developer"),
    (re.compile(r"python (?:back[\s-]?end )?engineer", re.I), "Python Engineer"),
    (re.compile(r"back[\s-]?end developer", re.I), "Backend Developer"),
    (re.compile(r"back[\s-]?end (?:software )?engineer", re.I), "Backend Engineer"),
    (re.compile(r"software (?:engineer|developer)", re.I), "Software Engineer (Backend)"),
]


def headline_for(title: str, headline: str) -> str:
    """CV headline for the vacancy title: "Senior Backend Engineer | Python · …" -> "Senior Software Engineer
    (Backend) | Python · …" if the vacancy is called Software Engineer. No match — the headline as in the base."""
    role, sep, rest = headline.partition(" | ")
    level = re.match(r"(?:senior|sr\.?|lead|staff|principal|middle|mid-level|junior)\s", role, re.I)
    for rx, name in HEADLINE_ROLES:
        if rx.search(title or ""):
            name = (level.group(0) if level else "") + name
            return f"{name}{sep}{rest}" if sep else name
    return headline


def _cap_items(items: str, limit: int | None) -> str:
    """"a, b, c, d" -> the first limit skills (already sorted: required and matched ones first)."""
    if not limit:
        return items
    parts = [p.strip() for p in re.split(r",\s*(?![^()]*\))", items)]  # commas inside brackets do not split
    return ", ".join(parts[:limit])


GENERIC_VARIANTS = ("backend", "ai")


def _generic_vacancy(variant: str) -> Vacancy:
    """A "vacancy" for the base CV: the AI variant unlocks AI bullets, backend does not."""
    vac = Vacancy("", "")
    vac.is_ai = variant == "ai"
    vac.topics = {"ai_tools", "llm"} if vac.is_ai else set()
    return vac


def _for_variant(item: dict, variant: str | None) -> bool:
    """generic = ["backend"] — the bullet is only for the base CV of this variant (for example, a short version of an AI bullet)."""
    only = item.get("generic")
    return not only if variant is None else (not only or variant in only)


class Limits:
    """How much of each part goes into the CV. For the one-page variant the limits shrink (see build_cv).

    Attributes:
        achievements: achievements in the Summary.
        bullets: experience bullets by position in [[experience]] (0 — the latest workplace);
            no position — bullets_max from the base.
        intro_paragraphs: paragraphs describing the company and the role.
        skill_items: skills per group (None — no limit).
        publications: the Publications section.
        project_bullets: bullets of a pet project (None — the project's bullets_max).
    """

    def __init__(self, compact: bool = False):
        self.achievements = 2 if compact else None
        # for one page: the latest workplace — up to 6 bullets, the previous one — up to 3, the rest — up to 2
        self.bullets: dict[int, int] = {0: 6, 1: 3} if compact else {}
        self.bullets_rest = 2 if compact else None
        self.intro_paragraphs = 1 if compact else None
        self.skill_items = 7 if compact else None
        self.skill_groups: int | None = None  # skill groups (those matching the vacancy best)
        self.publications = not compact
        self.project_bullets = 1 if compact else None

    def shrink(self) -> bool:
        """Removes one more least important piece; False — nothing left to shrink.

        Order: first the skill groups matching the vacancy least, then experience bullets.
        """
        if (self.skill_groups or 99) > 5:
            self.skill_groups = 6 if self.skill_groups is None else self.skill_groups - 1
        elif self.bullets.get(0, 0) > 4:
            self.bullets[0] -= 1
        elif self.bullets.get(1, 0) > 2:
            self.bullets[1] -= 1
        elif (self.skill_items or 99) > 5:
            self.skill_items = 5
        elif self.bullets.get(0, 0) > 3:
            self.bullets[0] -= 1
        elif self.bullets.get(1, 0) > 1:
            self.bullets[1] -= 1
        elif self.bullets_rest is not None and self.bullets_rest > 1:
            self.bullets_rest -= 1
        elif (self.achievements or 3) > 1:
            self.achievements = 1
        else:
            return False
        return True


def build_markdown(base: dict, company: str, title: str, text: str, url: str = "", fit: int = -1,
                   missing: list | None = None, generic: str | None = None, limits: Limits | None = None,
                   picks: list | None = None) -> str:
    """Markdown draft of a CV for a vacancy; generic = "backend" / "ai" — a base CV without a vacancy.

    The base CV has all bullets and skills in base order (AI bullets only in "ai"), the summary has
    achievements with generic where the variant is set.

    Args:
        limits: section limits (the one-page variant); None — a regular CV.
        picks: if a list is passed, it collects which bullets were picked and why (score, matches).
    """
    limits = limits or Limits()
    vac = _generic_vacancy(generic) if generic else Vacancy(title, text, base, company)
    header = (_generic_header(generic) if generic
              else _vacancy_header(vac, company, title, url, fit, missing))
    md = [
        *header,
        *_contacts(base, vac, title, generic),
        *_summary(base["summary"], vac, generic, limits, picks),
        *_skills_section(base, vac, generic, limits),
        "", "## Experience",
    ]
    for position, job in enumerate(base["experience"]):
        md += _job(base, position, job, vac, generic, limits, picks)
    md += _projects(base, vac, limits, picks) if not generic else []
    md += _education(base, limits)
    return "\n".join(md)


def _generic_header(generic: str) -> list[str]:
    """The comment at the top of a base CV: which variant and how to build the PDF."""
    return [f"<!-- base CV: {'Backend + AI' if generic == 'ai' else 'Backend'}",
            "     Build the PDF after editing: python cvgen.py --render <this file> -->"]


def _vacancy_header(vac: Vacancy, company: str, title: str, url: str, fit: int, missing: list | None) -> list[str]:
    """The comment at the top of a CV for a vacancy: the vacancy, Fit, what is missing, what the text mentions."""
    return [
        f"<!-- vacancy: {company} — {title}" + (f" — {url}" if url else ""),
        f"     Fit: {fit}%" if fit >= 0 else "     Fit: not computed",
        f"     missing key skills: {', '.join(missing)}" if missing else "     key skills from the dictionary are covered",
        f"     vacancy technologies: {', '.join(sorted(vac.techs)) or '—'}; topics: {', '.join(sorted(vac.topics)) or '—'}",
        "     Check the text, edit if needed and build the PDF: python cvgen.py --render <this file> -->",
    ]


def _contacts(base: dict, vac: Vacancy, title: str, generic: str | None) -> list[str]:
    """Name, headline (for a vacancy — adjusted to its title), contacts and links."""
    headline = base["headline"]["ai" if vac.is_ai else "backend"]
    links = " · ".join(f"[{label}]({href})" for label, href in base["links"])
    return ["", f"# {base['name']}", headline if generic else headline_for(title, headline),
            base["contacts"], links]


def _explain(section: str, items: list[dict], vac: Vacancy, picks: list | None) -> None:
    """Adds to picks (if passed) which items of the section were picked and why."""
    if picks is not None:
        picks += [{"section": section, "text": i["text"], "pin": bool(i.get("pin")),
                   **vac.explain_item(i)} for i in items]


def _summary(cfg: dict, vac: Vacancy, generic: str | None, limits: Limits, picks: list | None) -> list[str]:
    """Summary: intro, achievements (base CV — by summary_for, for a vacancy — the best matching), closing."""
    if generic:
        achievements = [a for a in cfg["achievements"] if a.get("pin") or generic in a.get("summary_for", [])]
    else:
        achievements = _pick([a for a in cfg["achievements"] if _for_variant(a, None)], vac,
                             min(2, limits.achievements or 2), limits.achievements or cfg.get("max_achievements", 3))
        _explain("Summary", achievements, vac, picks)
    return ["", "## Summary", " ".join([cfg["intro"], *(a["text"] for a in achievements), cfg["closing"]])]


def _skills_section(base: dict, vac: Vacancy, generic: str | None, limits: Limits) -> list[str]:
    """Skills: skill groups (base CV — all, for a vacancy — the matching ones), within the limits."""
    groups = _top_groups(_skills(base, vac, everything=bool(generic)), vac, limits.skill_groups)
    return ["", "## Skills", *(f"- **{group}:** {_cap_items(items, limits.skill_items)}" for group, items in groups)]


def _job(base: dict, position: int, job: dict, vac: Vacancy, generic: str | None, limits: Limits,
         picks: list | None) -> list[str]:
    """One workplace: title, dates, description, bullets and the technology line.

    A base CV gets all bullets of the variant and the whole stack (AI technologies only in "ai"); a CV for a
    vacancy gets the best matching bullets and technologies: the core ones (core_tech, tech_always) and those in
    the vacancy. position is the index in [[experience]] (0 — the latest), the bullet limit depends on it.
    """
    high = job.get("bullets_max", 6)
    cap = limits.bullets.get(position, limits.bullets_rest)
    high = min(high, cap) if cap is not None else high
    if generic:
        bullets = [b for b in job["bullets"] if _allowed(b, vac) and _for_variant(b, generic)]
        tech = [t for t in job["tech"] if vac.is_ai or t not in ai_only_tech(base)]
    else:
        bullets = _pick([b for b in job["bullets"] if _for_variant(b, None)], vac, min(5, high), high)
        tech = [t for t in job["tech"] if t in core_tech(base) or t in job.get("tech_always", [])
                or _techs(t) & vac.techs or (vac.is_ai and t in ai_only_tech(base))]
        _explain(job["company"], bullets, vac, picks)
    return ["", f"### {job['title']} — {job['company']}", f"*{job['dates']}*", "",
            *job["intro"][: limits.intro_paragraphs], "",
            *(f"- {b['text']}" for b in bullets),
            "", f"_{' · '.join(tech)}_"]


def _education(base: dict, limits: Limits) -> list[str]:
    """Publications (if filled in), Education and Languages."""
    edu = base["education"]
    publications = base.get("publications", {}).get("text", "").strip()  # empty — no section, no empty header
    # the thesis goes into every CV except the one-page variant; the thesis_ai key keeps its historical name
    # (the line used to be in the AI version only), there is no need to rename it in the base
    thesis = edu.get("thesis_ai", "").strip() if limits.publications else ""
    return [
        *(["", "## Publications", publications] if limits.publications and publications else []),
        "", "## Education", f"**{edu['degree']}** · {edu['years']}  ",
        edu["school"] + ("  " if thesis else ""),
        *([thesis] if thesis else []),
        "", "## Languages", base["languages"]["text"], "",
    ]


def _projects(base: dict, vac: Vacancy, limits: Limits, picks: list | None) -> list[str]:
    """The Projects section: pet projects, only when a vacancy topic matches the project's requires (an AI role by
    itself does not count, unlike _allowed). Otherwise a pet project would mix with work experience."""
    md: list[str] = []
    for proj in base.get("projects", []):
        if not set(proj.get("requires", [])) & vac.topics:
            continue
        high = limits.project_bullets or proj.get("bullets_max", 3)
        bullets = _pick(proj["bullets"], vac, 1, high)
        _explain(proj["name"], bullets, vac, picks)
        # link, kind, intro, stack are optional: a project from a web form may have no link or stack
        link, kind = proj.get("link", ""), proj.get("kind", "")
        md += ["", f"### {proj['name']}{f' — {kind}' if kind else ''}"]
        if link:
            md.append(f"*[{re.sub(r'^https?://', '', link)}]({link})*")
        if proj.get("intro"):
            md += ["", proj["intro"]]
        md += ["", *(f"- {b['text']}" for b in bullets)]
        if proj.get("stack"):
            md += ["", f"_{' · '.join(proj['stack'])}_"]
    return ["", "## Projects", *md] if md else []


# --- Markdown -> HTML: classic (like the desktop CV) and harvard ------------------------------



def default_style() -> str:
    """The default look: [cv] style from settings.toml (classic / harvard)."""
    return settings.get().cv.style


# Arial, dark blue headings, a line under the header, italic dates under the job title
CLASSIC_CSS = """
@page { size: A4; margin: 14mm 15mm 14mm 15mm; }
* { box-sizing: border-box; }
/* one accent colour (#1f3a5f) for the name, the line under it, sections and job titles; grey #666 — secondary */
body { font-family: Arial, Helvetica, sans-serif; font-size: 9.6pt; line-height: 1.32; color: #111; margin: 0; }
a { color: inherit; text-decoration: none; }
h1 { font-size: 22pt; font-weight: 700; color: #1f3a5f; letter-spacing: 0.3px; margin: 0; line-height: 1.1; }
.headline { color: #1f3a5f; font-size: 11.5pt; margin: 3px 0 4px; }
.contacts { color: #666; font-size: 9pt; line-height: 1.45; }
.rule { border-bottom: 1.2px solid #1f3a5f; margin: 7px 0 9px; }
h2 { font-size: 11pt; font-weight: 700; color: #1f3a5f; text-transform: uppercase; letter-spacing: 0.4px;
     margin: 10px 0 4px; break-after: avoid; }
h3 { font-size: 10.2pt; font-weight: 700; color: #1f3a5f; margin: 8px 0 0; }
.dates { color: #666; font-style: italic; font-size: 9pt; margin: 0 0 4px; }
.job-head { break-inside: avoid; break-after: avoid; }
p { margin: 0 0 5px; }
ul { list-style: none; margin: 3px 0 4px 16px; padding: 0; }
li { margin: 0 0 4px; break-inside: avoid; }
li::before { content: "\\2022\\00a0"; }
.tech { color: #666; font-style: italic; font-size: 8.8pt; margin: 2px 0 6px; }
.skills p { margin: 0 0 3px; }
.keep { break-inside: avoid; }
"""

HARVARD_CSS = """
@page { size: A4; margin: 14mm 16mm; }
body { font-family: "Times New Roman", Georgia, serif; font-size: 10.6pt; line-height: 1.3; color: #000; margin: 0; }
a { color: inherit; text-decoration: none; }
h1 { text-align: center; font-size: 21pt; letter-spacing: 1.5px; margin: 0; font-weight: 700; }
.headline { text-align: center; font-size: 11.5pt; margin: 2px 0 2px; }
.contacts { text-align: center; font-size: 9.6pt; line-height: 1.4; }
h2 { font-size: 11pt; text-transform: uppercase; letter-spacing: .6px; border-bottom: 1px solid #000;
     margin: 11px 0 5px; padding-bottom: 1px; break-after: avoid; }
.job-head { display: flex; justify-content: space-between; align-items: baseline; margin: 7px 0 2px; break-after: avoid; }
.job-head b { font-size: 10.8pt; } .job-head i { white-space: nowrap; margin-left: 12px; }
p { margin: 0 0 4px; text-align: justify; }
ul { margin: 3px 0 3px 17px; padding: 0; } li { margin: 0 0 3px; text-align: justify; break-inside: avoid; }
.tech { font-style: italic; font-size: 9.4pt; margin: 2px 0 4px; }
.skills p { margin: 0 0 2px; }
.keep { break-inside: avoid; }
"""


# the one-page variant: tighter lines and margins, smaller font (on top of classic / harvard)
COMPACT_CSS = """
@page { margin: 10mm 12mm; }
body { font-size: 9pt; line-height: 1.24; }
h1 { font-size: 21pt; } h2 { margin: 7px 0 3px; } h3 { margin: 6px 0 0; }
p { margin: 0 0 3px; } li { margin: 0 0 2px; } .tech { margin: 1px 0 3px; }
.rule { margin: 5px 0 6px; }
"""


def _inline(text: str) -> str:
    text = html.escape(text, quote=False)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', text)
    return text.replace("AES-256", "AES&#8209;256")


def markdown_to_html(md: str, style: str | None = None, compact: bool = False) -> str:
    """Own small parser: only what build_markdown writes (and edits in the same style).

    style: "classic" — the look of base CVs (Arial, blue headings), "harvard" — a serif font.
    """
    classic = style != "harvard"
    md = re.sub(r"<!--.*?-->", "", md, flags=re.S)
    lines = md.splitlines()
    out: list[str] = []
    ul, header, section = False, [], ""
    i = 0
    while i < len(lines):
        raw = lines[i]
        line = raw.strip()
        i += 1
        if ul and not line.startswith("- "):
            if re.fullmatch(r"_.+_", line) or (not line and i < len(lines) and re.fullmatch(r"_.+_", lines[i].strip())):
                # the workplace stack goes with the last bullet so it does not move to a new page alone
                tech_line = line if line else lines[i].strip()
                if not line:
                    i += 1
                last = out.pop()
                out += ["</ul>", '<div class="keep"><ul>', last, "</ul>",
                        f'<div class="tech">{_inline(tech_line[1:-1])}</div></div>']
                ul = False
                continue
            out.append("</ul>")
            ul = False
        if not line:
            continue
        if line.startswith("# "):
            out.append(f"<h1>{_inline(line[2:])}</h1>")
            while i < len(lines) and lines[i].strip() and not lines[i].startswith("#"):
                header.append(lines[i].strip())
                i += 1
            if header:
                out.append(f'<div class="headline">{_inline(header[0])}</div>')
                out.append(f'<div class="contacts">{"<br>".join(_inline(h) for h in header[1:])}</div>')
                if classic:
                    out.append('<div class="rule"></div>')
        elif line.startswith("## "):
            if section == "Skills":
                out.append("</div>")
            section = line[3:].strip()
            out.append(f"<h2>{_inline(section)}</h2>")
            if section == "Skills":
                out.append('<div class="skills">')
        elif line.startswith("### "):
            dates = ""
            if i < len(lines) and re.fullmatch(r"\*[^*].*\*", lines[i].strip()):
                dates = lines[i].strip()[1:-1]
                i += 1
            if classic:
                out.append(f'<div class="job-head"><h3>{_inline(line[4:])}</h3><div class="dates">{_inline(dates)}</div></div>')
            else:
                out.append(f'<div class="job-head"><b>{_inline(line[4:])}</b><i>{_inline(dates)}</i></div>')
        elif line.startswith("- ") and section == "Skills":
            out.append(f"<p>{_inline(line[2:])}</p>")
        elif line.startswith("- "):
            if not ul:
                out.append("<ul>")
                ul = True
            out.append(f"<li>{_inline(line[2:])}</li>")
        elif re.fullmatch(r"_.+_", line):
            out.append(f'<div class="tech">{_inline(line[1:-1])}</div>')
        else:
            text = _inline(line) + ("<br>" if raw.endswith("  ") else "")
            if out and out[-1].endswith("<br>"):
                out[-1] += text  # lines separated by "  " are one paragraph
            else:
                out.append(f"<p>{text}</p>")
    if ul:
        out.append("</ul>")
    if section == "Skills":
        out.append("</div>")
    body = "\n".join(out).replace("<br></p>", "</p>")
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>CV</title>"
            f"<style>{CLASSIC_CSS if classic else HARVARD_CSS}{COMPACT_CSS if compact else ''}</style></head>"
            f"<body>\n{body}\n</body></html>")


# Overloads: with pdf=True (the default) the PDF always exists, so the caller needs no None check
@overload
def render(md_path: Path, pdf: Literal[True] = ..., style: str | None = ..., compact: bool | None = ...) -> tuple[Path, Path]:
    ...


@overload
def render(md_path: Path, pdf: bool, style: str | None = ..., compact: bool | None = ...) -> tuple[Path, Path | None]:
    ...


def render(md_path: Path, pdf: bool = True, style: str | None = None, compact: bool | None = None) -> tuple[Path, Path | None]:
    """md -> html next to it; pdf — through headless Chrome (the way CVs were built before).

    compact — the dense layout of the one-page variant; None — by the file name (…_1p.md).
    """
    if compact is None:
        compact = md_path.stem.endswith("_1p")
    html_path = md_path.with_suffix(".html")
    html_path.write_text(markdown_to_html(md_path.read_text(encoding="utf-8"), style, compact), encoding="utf-8")
    if not pdf:
        return html_path, None
    pdf_path = md_path.with_suffix(".pdf")
    # print to a temp file and swap: Chrome silently does not overwrite a PDF open in a viewer,
    # and the old file used to stay — now it is an error with a clear message
    tmp_path = md_path.with_suffix(".tmp.pdf").resolve()  # Chrome resolves a relative path from its own folder
    tmp_path.unlink(missing_ok=True)
    subprocess.run(
        # in a container Chrome runs as root — it does not start without --no-sandbox
        [chrome(), "--headless", "--disable-gpu", "--no-pdf-header-footer",
         *(["--no-sandbox"] if sys.platform != "win32" else []),
         f"--print-to-pdf={tmp_path}", html_path.resolve().as_uri()],
        check=True, capture_output=True, timeout=120,
    )
    if not tmp_path.exists():
        raise RuntimeError(f"Chrome did not create the PDF ({chrome()})")
    try:
        os.replace(tmp_path, pdf_path)
    except PermissionError as e:
        tmp_path.unlink(missing_ok=True)
        raise RuntimeError(f"{pdf_path.name} is open in another program — close it and build again") from e
    return html_path, pdf_path


def _rel(path: Path) -> str:
    """Path from the project root (the web UI refers to files this way), and a full path outside the project."""
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)


def pdf_pages(pdf_path: Path) -> int:
    from pypdf import PdfReader
    return len(PdfReader(str(pdf_path)).pages)


ONE_PAGE_ATTEMPTS = 8  # how many times to shrink the one-page variant


def build_cv(company: str, title: str, text: str, url: str = "", one_page: bool = False,
             out_dir: Path | None = None, style: str | None = None) -> dict:
    """A whole CV for a vacancy: Fit, Markdown, PDF; one_page — shrink until it fits on one page.

    Args:
        company, title, text, url: the vacancy (the text as full as possible: the selection is based on it).
        one_page: the one-page variant (shorter Summary and company descriptions, fewer bullets and skills).
        out_dir: the day folder; files go into its <Company>_<Role>/ subfolder (cv_out/<date>/ by default).

    Returns:
        {md, pdf, html, pages, fit, missing, techs, topics, picks, one_page_fit} — paths relative to ROOT.
    """
    from datetime import date

    holder = type("Job", (), {"title": title, "company": company, "mismatch_lang": ""})()
    cv_match.CvProfile(settings.get().cv.model_dump()).analyze(holder, text)
    base = load_base()
    folder = vacancy_dir(out_dir or OUT_DIR / date.today().isoformat(), company, title)
    folder.mkdir(parents=True, exist_ok=True)
    md_path = folder / f"{cv_stem(base, title)}{'_1p' if one_page else ''}.md"
    limits = Limits(compact=one_page)
    pages = 0
    for _ in range(ONE_PAGE_ATTEMPTS if one_page else 1):
        picks: list = []
        md_path.write_text(build_markdown(base, company, title, text, url, holder.cv_fit, holder.cv_core_missing,
                                          limits=limits, picks=picks), encoding="utf-8")
        html_path, pdf_path = render(md_path, style=style, compact=one_page)
        pages = pdf_pages(pdf_path)
        if not one_page or pages <= 1 or not limits.shrink():
            break
    vac = Vacancy(title, text)
    return {
        "md": _rel(md_path), "pdf": _rel(pdf_path), "html": _rel(html_path),
        "pages": pages, "one_page_fit": pages <= 1,
        "fit": holder.cv_fit, "missing": list(holder.cv_core_missing),
        "techs": sorted(vac.techs), "topics": sorted(vac.topics), "picks": picks,
    }




def auto_build(jobs: list, day) -> int:
    """A CV for every new vacancy with Fit ≥ [cv] auto_fit_min (Backend and ML / AI categories).

    Puts .md and .pdf into cv_out/auto/<date>/<Company>_<Role>/, the path goes to job.cv_file. At most [cv] auto_max per run
    (the best-fitting first). -> how many were built.
    """
    import logging

    from . import progress, tiers

    log = logging.getLogger(__name__)
    cfg = settings.get().cv
    picked = [j for j in jobs if j.is_new_today and getattr(j, "cv_fit", -1) >= cfg.auto_fit_min
              and j.tier in (tiers.BACKEND, tiers.ML) and not getattr(j, "staffing", "")
              and not getattr(j, "lang_required", False)]
    picked.sort(key=lambda j: (-j.cv_fit, -j.relevance))
    if not picked:
        return 0
    out_dir = OUT_DIR / "auto" / day.isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)
    base = load_base()
    built = 0
    progress.set_total(len(picked[:cfg.auto_max]))
    for j in picked[:cfg.auto_max]:
        if progress.skip_requested():
            break
        progress.step(f"{j.company} — {j.title}")
        text = getattr(j, "description", "") or getattr(j, "text", "")
        folder = vacancy_dir(out_dir, j.company, j.title)
        folder.mkdir(exist_ok=True)
        md_path = folder / f"{cv_stem(base, j.title)}.md"
        try:
            md_path.write_text(build_markdown(base, j.company, j.title, text, j.url or getattr(j, "post_url", ""),
                                              j.cv_fit, j.cv_core_missing), encoding="utf-8")
            _, pdf_path = render(md_path)
        except Exception as e:  # one CV must not break the report
            log.warning("CV for %s — %s: %s", j.company, j.title, e)
            continue
        j.cv_file = pdf_path.relative_to(ROOT).as_posix()
        built += 1
    log.info("CVs for vacancies: built %d (Fit ≥ %d%%, new, Backend / ML) -> %s", built, cfg.auto_fit_min, out_dir)
    return built


def base_variant(path: str, label: str = "") -> str | None:
    """Which base variant a file from [cv].files holds: "ai", "backend" or None (someone else's PDF, left alone)."""
    text = f"{Path(path).stem} {label}"
    if re.search(r"(?:^|[\W_])AI(?:$|[\W_])", text, re.I):
        return "ai"
    return "backend" if re.search(r"back[\s_-]?end", text, re.I) else None


def build_base(variant: str, pdf: bool = True, style: str | None = None) -> tuple[Path, Path, Path | None]:
    """The base CV without a vacancy (variant: backend / ai) in cv_out/<Name>_Backend[_AI]_CV.md, PDF next to it.

    Returns:
        (md, html, pdf or None when pdf=False).
    """
    base = load_base()
    person = person_slug(base)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    md_path = OUT_DIR / f"{person}_Backend{'_AI' if variant == 'ai' else ''}_CV.md"
    md_path.write_text(build_markdown(base, "", "", "", generic=variant), encoding="utf-8")
    html_path, pdf_path = render(md_path, pdf=pdf, style=style)
    return md_path, html_path, pdf_path


def rebuild_base_cvs() -> list[dict]:
    """Rebuild the base PDFs from the current base and put them in place of the files from [cv].files.

    The loop "Profile -> rebuild -> CV vs market": the market is compared with these PDFs. A file whose variant
    cannot be told from its name and label (base_variant) is left alone. Each variant is built once.

    Returns:
        [{label, variant, file, pdf, pages}]: file is the path from [cv].files, pdf is the copy in cv_out/ (from the root).
    """
    cv = settings.get().cv
    built: dict[str, Path] = {}
    result = []
    for i, raw in enumerate(cv.files):
        label = cv.names[i] if i < len(cv.names) else Path(raw).stem
        variant = base_variant(raw, label)
        if variant is None:
            continue
        if variant not in built:
            built[variant] = build_base(variant)[2] or Path()
        target = Path(raw) if Path(raw).is_absolute() else ROOT / raw
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copyfile(built[variant], target)
        except PermissionError as e:
            raise RuntimeError(f"{target.name} is open in another program: close it and rebuild") from e
        result.append({"label": label, "variant": variant, "file": raw, "pdf": _rel(built[variant]),
                       "pages": pdf_pages(target)})
    return result


_TRANSLIT = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                     ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s",
                      "t", "u", "f", "h", "ts", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"]))


def person_slug(base: dict) -> str:
    """"JANE DOE" from cv/base.toml -> Jane_Doe: the start of a CV file name."""
    return "_".join(w.capitalize() for w in base["name"].split()) or "CV"


def vacancy_dir(day_dir: Path, company: str, title: str) -> Path:
    """The vacancy folder inside a day: cv_out/<date>/<Company>_<Role>/. A person finds the CV by it, and so does
    the "tailored CV" XP (gamification.tailored_stems)."""
    return day_dir / f"{slug(company)}_{slug(title)}"


def cv_stem(base: dict, title: str) -> str:
    """CV file name without the extension: <Name>_<Role>_CV. The company is not in the name: the recruiter sees the
    file, and a CV made for one company must not be sent to another by mistake with the first one's name on it."""
    return f"{person_slug(base)}_{slug(title)}_CV"


def slug(text: str) -> str:
    """File name from a title: Cyrillic is transliterated ("Запускай Технологии" -> Zapuskay_Tehnologii)."""
    text = "".join(_TRANSLIT.get(ch.lower(), ch).capitalize() if ch.isupper() and ch.lower() in _TRANSLIT
                   else _TRANSLIT.get(ch, ch) for ch in text)
    return re.sub(r"[^\w]+", "_", text, flags=re.ASCII).strip("_")[:40] or "cv"
