""""CV vs market": a local ATS checker over the vacancies of a report.

Compares the CV not with an abstract skill list but with the fitting vacancies of a specific day
(state/jobs/<date>.json): which technologies the market requires and whether they are in the PDF CV and in the
cv/base.toml base, what the vacancies are called and whether the CV headline matches, and simple hygiene
of experience bullets (numbers, a verb at the start, length). Sends nothing anywhere.
"""
from __future__ import annotations

import json
import re
import statistics
import tomllib
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from . import config, cv_match, cvgen, settings

# which vacancies count as "your market": the role by its title
RELEVANT_TITLE_RX = re.compile(r"back[\s-]?end|python|software engineer|software developer|platform engineer|"
                               r"\bai engineer|\bml engineer|llm|full[\s-]?stack", re.I)
# what roles are called: phrase -> regex over the vacancy title
TITLE_PHRASES = {
    "Backend Engineer": r"back[\s-]?end (?:software )?engineer",
    "Backend Developer": r"back[\s-]?end developer",
    "Python Developer": r"python (?:back[\s-]?end )?developer",
    "Python Engineer": r"python (?:back[\s-]?end )?engineer",
    "Software Engineer": r"software engineer",
    "Software Developer": r"software developer",
    "Platform Engineer": r"platform engineer",
    "AI Engineer": r"\b(?:ai|ml|llm) engineer",
    "Full Stack": r"full[\s-]?stack",
}
SENIORITY = {"Senior": r"\bsenior\b|\bsr\.?\b", "Lead": r"\blead\b", "Staff": r"\bstaff\b",
             "Middle": r"\bmiddle\b|\bmid\b", "Principal": r"\bprincipal\b"}
ACTION_VERBS = set("""architected built designed developed reduced cut migrated introduced automated separated
implemented led rebuilt integrated delivered created improved optimized launched owned raised replaced moved
scaled wrote set established drove""".split())
_NUMBER_RX = re.compile(r"\d")
# words that make a CV "sound like AI" or like a list of duties (a checklist from the @zerotooffer channel)
_STOP_RX = re.compile(r"\b(?:helped|(?<!the )supported|assisted|leveraged|leveraging|utilized|utilizing|various|basic|"
                      r"responsible for|worked on|participated in|spearheaded|cutting-edge|seamless(?:ly)?|"
                      r"robust|synergy|dynamic environment|passionate)\b", re.I)
SAME_FORM_SHARE = 0.8  # share of "verb at the start" bullets — above it all bullets have one form
NUMBERS_PER_JOB_SOFT = 4  # more bullets with numbers per workplace may look inflated
BULLET_WORDS_MAX = 45  # longer — the bullet is hard to read, a candidate for shortening
TOP_KEYWORDS = 30


CV_OUT_CHOICES = 30  # how many fresh PDFs from cv_out/ to offer in the choice


def cv_path(raw: str) -> Path:
    return Path(raw) if Path(raw).is_absolute() else config.ROOT / raw


def cv_choices() -> list[dict]:
    """What the market can be compared with: the base PDFs from [cv].files and fresh PDFs from cv_out/ (newest first).

    Returns:
        [{value, label}]: value is a path as in [cv].files or relative to the project root (cv_out/...).
    """
    cv = settings.get().cv
    choices = [{"value": raw, "label": cv.names[i] if i < len(cv.names) else Path(raw).stem}
               for i, raw in enumerate(cv.files)]
    out_dir = cvgen.OUT_DIR
    pdfs = sorted(out_dir.rglob("*.pdf"), key=lambda p: -p.stat().st_mtime) if out_dir.exists() else []
    for pdf in pdfs[:CV_OUT_CHOICES]:
        rel = pdf.relative_to(config.ROOT).as_posix() if pdf.is_relative_to(config.ROOT) else str(pdf)
        # new layout: company and role are in the vacancy folder name, the file name holds only the candidate's name
        own = pdf.parent != out_dir and not re.fullmatch(r"\d{4}-\d\d-\d\d", pdf.parent.name)
        choices.append({"value": rel, "label": f"cv_out: {(pdf.parent.name if own else pdf.stem).replace('_', ' ')}"})
    return choices


def cv_settings(cv: str = "") -> dict:
    """The [cv] section for cv_match.CvProfile: one chosen CV or, if cv is empty / not from cv_choices, all [cv].files.

    The choice is only from cv_choices: a path from a page address does not read arbitrary files.
    """
    section = settings.get().cv.model_dump()
    chosen = next((c for c in cv_choices() if c["value"] == cv), None) if cv else None
    if chosen:
        section.update(files=[chosen["value"]], names=[chosen["label"]])
    return section


def _cv_texts(cv: str = "") -> tuple[str, str, list[Path]]:
    """(PDF CV text, cv/base.toml base text, paths to the PDFs) — the same that cv_match reads; cv — see cv_settings."""
    section = cv_settings(cv)
    profile = cv_match.CvProfile(section)
    pdf_text = "\n".join(t for _, t in profile.cvs)
    base_file = config.CV_BASE_FILE
    base_text = base_file.read_text(encoding="utf-8") if base_file.exists() else ""
    return pdf_text, base_text, [cv_path(p) for p in section["files"]]


def _bullets(base_text: str) -> list[str]:
    """Experience bullets from the base, without **bold** markup."""
    try:
        base = tomllib.loads(base_text)
    except tomllib.TOMLDecodeError:
        return []
    return [re.sub(r"\*\*", "", b["text"]) for job in base.get("experience", []) for b in job.get("bullets", [])
            if not b.get("generic")]


def hygiene(base_text: str, pdfs: list[Path], pdf_text: str) -> dict:
    """CV checks: PDF pages, bullets with numbers / a verb / short ones, contacts, headline."""
    from pypdf import PdfReader

    bullets = _bullets(base_text)
    first_words = [re.sub(r"[^a-z]", "", b.split()[0].lower()) if b.split() else "" for b in bullets]
    words = [len(b.split()) for b in bullets]
    pages = {}
    for path in pdfs:
        if path.exists():
            pages[path.name] = len(PdfReader(str(path)).pages)
    try:
        base = tomllib.loads(base_text)
    except tomllib.TOMLDecodeError:
        base = {}
    texts = bullets + [a["text"] for a in base.get("summary", {}).get("achievements", [])]
    stop = sorted({m.group(0).lower() for t in texts for m in _STOP_RX.finditer(t)})
    # numbers per workplace: "results in numbers" is good, but numbers everywhere look inflated
    numbers_by_job = {job["company"]: sum(bool(_NUMBER_RX.search(b["text"])) for b in job.get("bullets", [])
                                          if not b.get("generic"))
                      for job in base.get("experience", [])}
    return {
        "stop_words": stop,
        "numbers_by_job": numbers_by_job,
        "pages": pages,
        "bullets": len(bullets),
        "with_numbers": sum(bool(_NUMBER_RX.search(b)) for b in bullets),
        "with_verb": sum(w in ACTION_VERBS for w in first_words),
        "long": [b[:90] + "…" for b, n in zip(bullets, words) if n > BULLET_WORDS_MAX],
        "avg_words": round(statistics.mean(words)) if words else 0,
        "no_numbers": [b[:90] + "…" for b in bullets if not _NUMBER_RX.search(b)],
        "contacts": {
            "email": bool(re.search(r"[\w.+-]+@[\w-]+\.\w+", pdf_text)),
            "LinkedIn": "linkedin.com/in/" in pdf_text.lower(),
            "phone": bool(re.search(r"\+\d[\d\s()-]{7,}", pdf_text)),
            "time zone / location": bool(re.search(r"\b(?:CET|CEST|GMT|UTC|[A-Z]{2,4}T)\b|time zone", pdf_text)
                                           or config.HOME_RX.search(pdf_text)),
        },
    }


def _seniority(jobs: list[dict], levels: Counter[str], n: int) -> list[dict]:
    """Levels in titles, most frequent first, and "no level" last (titles with none of SENIORITY)."""
    rows = levels.most_common()
    bare = sum(not any(re.search(rx, j["title"], re.I) for rx in SENIORITY.values()) for j in jobs)
    if bare:
        rows.append(("no level", bare))
    return [{"name": k, "count": v, "share": round(100 * v / n)} for k, v in rows]


def analyze(day: str = "", cv: str = "") -> dict:
    """The "CV vs market" report over the vacancies of the day (by default — of the last report).

    cv — which PDF to compare with (a value from cv_choices); empty — with all of [cv].files.

    Returns:
        {day, total, relevant, fit: {median, share80}, keywords: [...], titles: [...], seniority: [...],
         headline, hygiene}. keywords: technology, share of vacancies where it is key, where it is in the CV
         ("pdf" — in the PDF CV, "base" — only in the base, "" — nowhere).
    """
    files = sorted(config.JOBS_ARCHIVE_DIR.glob("*.json"))
    path = next((f for f in files if f.stem == day), files[-1] if files else None)
    if path is None:
        return {"day": "", "total": 0, "relevant": 0}
    jobs = json.loads(path.read_text(encoding="utf-8"))
    relevant = [j for j in jobs if RELEVANT_TITLE_RX.search(j["title"]) and j.get("text")]
    section = cv_settings(cv)
    pdf_text, base_text, pdfs = _cv_texts(cv)
    profile = cv_match.CvProfile(section)

    core: Counter[str] = Counter()
    fits = []
    for job in relevant:
        holder = type("Job", (), {"title": job["title"], "company": job["company"], "mismatch_lang": ""})()
        profile.analyze(holder, job["text"])
        fits.append(holder.cv_fit)
        core.update(n for n in [*holder.cv_core_have, *holder.cv_core_missing] if n in cv_match.TECH_RX)

    def where(name: str) -> str:
        return "pdf" if _mentions(name, pdf_text) else "base" if _mentions(name, base_text) else ""

    n = len(relevant) or 1
    keywords = [{"name": name, "count": c, "share": round(100 * c / n), "in_cv": where(name),
                 "partial": settings.get().cv.partial.get(name, "")}  # AWS: S3 only — present, but with a caveat
                for name, c in core.most_common(TOP_KEYWORDS)]
    titles: Counter[str] = Counter()
    levels: Counter[str] = Counter()
    for job in relevant:
        for phrase, rx in TITLE_PHRASES.items():
            if re.search(rx, job["title"], re.I):
                titles[phrase] += 1
        for level, rx in SENIORITY.items():
            if re.search(rx, job["title"], re.I):
                levels[level] += 1
    try:
        headlines = tomllib.loads(base_text).get("headline", {})
    except tomllib.TOMLDecodeError:
        headlines = {}
    headline = " / ".join(headlines.values())
    measured = [f for f in fits if f >= 0]
    return {
        "day": path.stem, "total": len(jobs), "relevant": len(relevant),
        "fit": {"median": round(statistics.median(measured)) if measured else None,
                "share80": round(100 * sum(f >= 80 for f in measured) / len(measured)) if measured else 0},
        "keywords": keywords,
        "titles": [{"name": k, "count": v, "share": round(100 * v / n),
                    "in_headline": bool(re.search(TITLE_PHRASES[k], headline, re.I))} for k, v in titles.most_common()],
        "seniority": _seniority(relevant, levels, n),
        "headline": headline,
        "hygiene": hygiene(base_text, pdfs, pdf_text),
        "days": [f.stem for f in reversed(files)],
        "cv": cv if len(section["files"]) == 1 and section["files"][0] == cv else "",
    }


LINKEDIN_MIN_SHARE = 10  # technologies rarer than this do not get into "what the profile lacks"


def _mentions(name: str, text: str) -> bool:
    """The technology name from cv_match.TECH_RX is in the text (or its synonym from CV_ALIASES)."""
    alias = cv_match.CV_ALIASES.get(name)
    return bool(cv_match.TECH_RX[name].search(text) or (alias and re.search(alias, text, re.I)))


def linkedin_check(report: dict, text: str) -> dict:
    """A LinkedIn profile against the same market: the user pastes the text (LinkedIn itself is not read).

    The first non-empty line is the headline, all together — the headline and About. The check is the same as for
    the CV: frequent market technologies in the text and role names in the headline.

    Returns:
        {headline, keywords: [{name, share, in_text}], titles: [{name, share, in_headline}],
         missing: [frequent technologies that are absent], missing_titles: [role synonyms absent from the headline]}.
    """
    headline = next((line.strip() for line in text.splitlines() if line.strip()), "")
    keywords = [{"name": k["name"], "share": k["share"], "in_text": _mentions(k["name"], text)}
                for k in report.get("keywords", []) if k["name"] in cv_match.TECH_RX]
    titles = [{"name": t["name"], "share": t["share"],
               "in_headline": bool(re.search(TITLE_PHRASES[t["name"]], headline, re.I))}
              for t in report.get("titles", []) if t["name"] in TITLE_PHRASES]
    return {
        "headline": headline, "keywords": keywords, "titles": titles,
        "missing": [k["name"] for k in keywords if not k["in_text"] and k["share"] >= LINKEDIN_MIN_SHARE],
        "missing_titles": [t["name"] for t in titles if not t["in_headline"] and t["name"] in ROLE_SYNONYMS
                           and t["share"] >= LINKEDIN_MIN_SHARE],
    }


def advice(report: dict) -> list[str]:
    """Conclusions for the page: what to fix in the CV, most useful first (the order is ADVICE_RULES)."""
    return [text for rule, _, _ in ADVICE_RULES if (text := rule(report))]


# the end of the first sentence: a period, a space and the start of the next one — "cv/base.toml" and "(for example, ...)" are not cut
_SENTENCE_RX = re.compile(r"(?<=\.)\s+(?=[A-ZА-ЯЁ\"(«])")


def advice_items(report: dict) -> list[dict]:
    """advice() for page rows: {text — the first sentence, more — the rest (collapsed), important, category}.

    Importance and category come from ADVICE_RULES; the texts do not change: text + " " + more == the advice.
    """
    items = []
    for rule, important, category in ADVICE_RULES:
        if full := rule(report):
            text, _, more = _SENTENCE_RX.sub("\n", full, count=1).partition("\n")
            items.append({"text": text, "more": more, "important": important, "category": category})
    return items


# role names: the CV generator substitutes honest backend synonyms itself (cvgen.HEADLINE_ROLES),
# the rest (AI Engineer, Full Stack, Platform) is not a rename, but a different profile
ROLE_SYNONYMS = {"Software Engineer", "Software Developer", "Python Developer", "Python Engineer",
                 "Backend Developer", "Backend Engineer"}


def _missing_titles(report: dict, same_role: bool) -> list[dict]:
    """Frequent (≥10%) vacancy titles missing from the CV headline: synonyms of your role or other roles."""
    return [t for t in report.get("titles", [])
            if not t["in_headline"] and t["share"] >= 10 and (t["name"] in ROLE_SYNONYMS) == same_role]


def _titles_list(titles: list[dict]) -> str:
    return ", ".join(f'"{t["name"]}" ({t["share"]}%)' for t in titles)


def _keywords(report: dict, min_share: int, keep: Callable[[dict], object]) -> list[dict]:
    return [k for k in report.get("keywords", []) if keep(k) and k["share"] >= min_share]


def _keywords_list(keywords: list[dict]) -> str:
    return ", ".join(f"{k['name']} ({k['share']}%)" for k in keywords)


def _advice_same_role(report: dict) -> str | None:
    same_role = _missing_titles(report, same_role=True)
    if not same_role:
        return None
    return (f"Your role is also called this, but your headline does not say so: {_titles_list(same_role)}. Recruiters "
            f"and ATS search by role title. Fix your LinkedIn headline (people find you by it) and the base PDFs, for "
            f"example: \"Senior Backend / {same_role[0]['name']} | Python · PostgreSQL · …\". The \"📄 CV\" button "
            "already does this: the headline follows the vacancy title.")


def _advice_other_role(report: dict) -> str | None:
    other_role = _missing_titles(report, same_role=False)
    if not other_role:
        return None
    return (f"Frequent, but different roles: {_titles_list(other_role)}. No need to rename yourself. If you have "
            "related experience (for example, RAG / LLM for AI roles), you can apply to backend positions in such "
            "teams: the CV generator puts an LLM / RAG headline for AI vacancies.")


def _advice_in_base(report: dict) -> str | None:
    in_base = _keywords(report, 5, lambda k: k["in_cv"] == "base")
    if not in_base:
        return None
    return (f"In the cv/base.toml base, but not in the PDF CV: {_keywords_list(in_base)} — rebuild the base CVs "
            "(cvgen.py --base …).")


def _advice_gaps(report: dict) -> str | None:
    gaps = _keywords(report, 10, lambda k: not k["in_cv"])
    if not gaps:
        return None
    return (f"Gaps — often required, but missing from the CV: {_keywords_list(gaps)}. This is about experience, not "
            "wording: if you have it — add it to the base, if not — these are candidates to learn.")


def _advice_partial(report: dict) -> str | None:
    partial = _keywords(report, 10, lambda k: k["partial"])
    if not partial:
        return None
    return "Partly present: " + ", ".join(f"{k['name']} — {k['partial']} ({k['share']}%)" for k in partial) + "."


def _advice_pages(report: dict) -> str | None:
    long_cvs = [name for name, pages in report.get("hygiene", {}).get("pages", {}).items() if pages > 1]
    if not long_cvs:
        return None
    return (f"The PDF CV is longer than one page ({', '.join(long_cvs)}). For the Western market with 6 years "
            "of experience one page is better — the \"1 page\" button in the report and on the CV page builds it.")


def _advice_stop_words(report: dict) -> str | None:
    words = report.get("hygiene", {}).get("stop_words")
    if not words:
        return None
    return ("Words that make the CV sound like a list of duties or like AI: "
            + ", ".join(f"\"{w}\"" for w in words) + " — replace them with a concrete action and result.")


def _advice_same_form(report: dict) -> str | None:
    h = report.get("hygiene", {})
    if not (h.get("bullets") and h["with_verb"] >= SAME_FORM_SHARE * h["bullets"]):
        return None
    return (f"All bullets have one form: {h['with_verb']} of {h['bullets']} start with a past-tense verb. "
            "Sameness gives away a template (and AI) — start some bullets with the result or the problem, "
            "add a couple of short ones.")


def _advice_numbers(report: dict) -> str | None:
    """Numbers in bullets: too many for one workplace — or, if there is no such workplace, too few overall."""
    h = report.get("hygiene", {})
    heavy = [f"{job} ({n})" for job, n in h.get("numbers_by_job", {}).items() if n > NUMBERS_PER_JOB_SOFT]
    if heavy:
        return (f"Numbers in almost every bullet: {', '.join(heavy)} bullets with numbers. A measurable result is "
                "strong, but numbers everywhere can look inflated: keep the weightiest, and in the rest show the scale "
                "or who uses it. (Opinions differ: some advice says \"numbers everywhere\", some \"no more "
                "than two or three per workplace\".)")
    if h.get("bullets") and h["with_numbers"] < h["bullets"] / 2:
        return (f"Few bullets with a measurable result: {h['with_numbers']} of {h['bullets']} — where there is a "
                "result (time, volume, share), show it.")
    return None


def _advice_long(report: dict) -> str | None:
    long = report.get("hygiene", {}).get("long")
    if not long:
        return None
    return (f"Long bullets (more than {BULLET_WORDS_MAX} words): {len(long)} — readers spend 5 seconds on them, "
            "one idea per bullet is better.")


# advice rules, most useful first: role title, skills, bullet hygiene; a rule returns the text or None.
# "Important" (True) is what makes a CV not found or filtered out by skills: the title of your own role and technologies
# absent from the PDF. The rest is a tip. The third item is the category, the label on the right of the row
ADVICE_RULES: tuple[tuple[Callable[[dict], str | None], bool, str], ...] = (
    (_advice_same_role, True, "title"), (_advice_other_role, False, "title"),
    (_advice_in_base, True, "technologies"), (_advice_gaps, True, "technologies"),
    (_advice_partial, False, "technologies"),
    (_advice_pages, False, "hygiene"), (_advice_stop_words, False, "hygiene"), (_advice_same_form, False, "hygiene"),
    (_advice_numbers, False, "hygiene"), (_advice_long, False, "hygiene"),
)
