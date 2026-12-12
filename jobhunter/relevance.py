"""Relevance of a vacancy to the profile from profile.toml (skills from the CV)."""
from __future__ import annotations

import logging
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import config, geo
from .reasons import Mark, has_mark, mark_detail

if TYPE_CHECKING:
    from .models import Checked, Job
    from .telegram import TgJob

log = logging.getLogger(__name__)

_TITLE_PYTHON_RX = re.compile(r"python|django|fastapi|flask", re.I)
_TITLE_BACKEND_RX = re.compile(r"back[\s-]?end|б[эе]к[\s-]?енд", re.I)
_TITLE_DATABASE_RX = re.compile(r"postgres|database|\bdb\b|\bdbaas\b", re.I)
_TITLE_SENIOR_RX = re.compile(r"\bsenior\b|\bsr\.?\b|старш|сеньор", re.I)
_TITLE_PRODUCT_RX = re.compile(r"\bproduct\b|продукт", re.I)
_TITLE_PLATFORM_RX = re.compile(r"platform|infrastructure|\binfra\b|internal tools|платформ", re.I)
_OUTSOURCING_RX = re.compile(
    r"our clients?\b|for (?:a|one of our) client|outstaff\w*|outsourc\w*|staff augmentation|"
    r"consultancy|наш(?:его|их)? клиент|аутстаф\w*|аутсорс\w*",
    re.I,
)
_CYRILLIC_RX = re.compile(r"[а-яё]", re.I)
# Russian in the requirements or a Russian-speaking team (the russian_language adjustment in profile.toml)
_RU_SPEAKING_RX = re.compile(
    r"russian[\s-]speak\w*|native russian|fluent (?:in )?russian|russian (?:language )?(?:is )?(?:a )?(?:plus|must|required)|"
    r"(?:knowledge of|speak\w*) russian|русскоязычн\w+|русскоговорящ\w+|на русском языке",
    re.I,
)
_LETTER_RX = re.compile(r"[a-zа-яё]", re.I)
# title adjustments: a key in [scoring] of profile.toml; the first four also count in the "base score" of rejected ones
_TITLE_RULES = (
    (_TITLE_PYTHON_RX, "title_python"),
    (_TITLE_BACKEND_RX, "title_backend"),
    (_TITLE_DATABASE_RX, "title_database"),
    (_TITLE_SENIOR_RX, "title_senior"),
    (_TITLE_PRODUCT_RX, "title_product"),
    (_TITLE_PLATFORM_RX, "title_platform"),
)


@dataclass(frozen=True)
class ScorePart:
    """A term of the score: kind is skill (a skill from the CV), location (location adjustment) or rule ([scoring] key)."""

    kind: str
    name: str
    points: int


def total(parts: list[ScorePart]) -> int:
    """The score is the sum of its terms."""
    return sum(p.points for p in parts)


def skill_names(parts: list[ScorePart]) -> list[str]:
    return [p.name for p in parts if p.kind == "skill"]


def parts_text(parts: list[ScorePart]) -> str:
    """One line per term plus the total — for the tooltip on the score in the HTML report."""
    if not parts:
        return ""
    return "\n".join([*(f"{p.name} {p.points:+d}" for p in parts), f"= {total(parts)}"])


def parts_short(parts: list[ScorePart]) -> str:
    """Short, for Markdown: skills as one sum, then the other terms."""
    skills = [p.points for p in parts if p.kind == "skill"]
    rest = [f"{p.name} {p.points:+d}" for p in parts if p.kind != "skill"]
    return ", ".join([*([f"skills {sum(skills):+d}"] if skills else []), *rest])


@dataclass(frozen=True)
class Skill:
    """A skill from the CV: name for the report, weight and pattern to search in the vacancy text."""

    name: str
    weight: int
    rx: re.Pattern[str]


# Skill edits from the web UI (the "Skills" page) — on top of profile.toml, so its comments stay untouched:
# {"skills": {name: {"weight": N} | {"disabled": true}}, "added": [{name, pattern, weight}]}
OVERRIDES_FILE = config.ROOT / "profile_overrides.json"


def read_overrides() -> dict[str, Any]:
    import json
    try:
        data = json.loads(OVERRIDES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"skills": data.get("skills", {}), "added": data.get("added", [])}


def write_overrides(data: dict[str, Any]) -> None:
    import json
    # encode before opening the file: on UnicodeEncodeError write_text would leave it empty and lose the edits
    OVERRIDES_FILE.write_bytes(json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8"))


def skill_table(path: Path = config.PROFILE_FILE) -> list[dict[str, Any]]:
    """All skills with edits applied: name, pattern, base_weight, weight, disabled, added (own, from the UI)."""
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    over = read_overrides()
    rows = []
    for item in [*data.get("skills", []), *({**a, "added": True} for a in over["added"])]:
        change = over["skills"].get(item["name"], {})
        base = int(item.get("weight", 1))
        rows.append({
            "name": item["name"], "pattern": item["pattern"], "base_weight": base,
            "weight": int(change.get("weight", base)), "disabled": bool(change.get("disabled")),
            "added": bool(item.get("added")),
        })
    return rows


class Profile:
    """Skills and score adjustments loaded from profile.toml (+ edits from profile_overrides.json)."""

    def __init__(self, path: Path = config.PROFILE_FILE) -> None:
        """Reads profile.toml and the edits; invalid patterns are skipped and written to errors.log."""
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        self.weights: dict[str, int] = data.get("scoring", {})
        self.skills: list[Skill] = []
        for item in skill_table(path):
            if item["disabled"]:
                continue
            try:
                rx = re.compile(item["pattern"], re.I)
            except re.error as e:
                log.warning("profile: invalid skill pattern %r (%s)", item["name"], e)
                continue
            self.skills.append(Skill(item["name"], item["weight"], rx))

    def _w(self, key: str) -> int:
        return int(self.weights.get(key, 0))

    def _rule(self, key: str, times: int = 1) -> list[ScorePart]:
        """A term for a [scoring] key; weight 0 (no such key in profile.toml) adds no term."""
        points = self._w(key) * times
        return [ScorePart("rule", key, points)] if points else []

    def _skill_parts(self, full: str) -> list[ScorePart]:
        """Matched skills by weight, descending."""
        matched = sorted((s for s in self.skills if s.rx.search(full)), key=lambda s: -s.weight)
        return [ScorePart("skill", s.name, s.weight) for s in matched]

    def _title_parts(self, title: str, rules: tuple[tuple[re.Pattern[str], str], ...]) -> list[ScorePart]:
        return [part for rx, key in rules if rx.search(title) for part in self._rule(key)]

    def _text_parts(self, job: Checked, title: str, text: str, full: str, marks: list[str]) -> list[ScorePart]:
        """Outsourcing, vacancy language, Go/JVM, years of experience — by the text and the language filter's marks."""
        parts = self._rule("outsourcing_text") if _OUTSOURCING_RX.search(text) else []
        letters = _LETTER_RX.findall(full)
        in_russian = bool(letters) and len(_CYRILLIC_RX.findall(full)) / len(letters) > 0.3
        if in_russian or has_mark(marks, Mark.RUSSIAN) or _RU_SPEAKING_RX.search(full):
            parts += self._rule("russian_language")
        has_python_title = bool(_TITLE_PYTHON_RX.search(title))
        mismatch = has_mark(marks, Mark.PYTHON_NOT_PRIMARY) or getattr(job, "language_mismatch_warning", False)
        go = (
            getattr(job, "mismatch_lang", "") == "Go"
            or mark_detail(marks, Mark.PYTHON_NOT_PRIMARY) == "Go"
            or (not has_python_title and bool(config.GO_REQUIRED_RX.search(text)))
        )
        if go:
            parts += self._rule("go_required")
        elif mismatch:
            parts += self._rule("language_mismatch")
        if config.JVM_SPRING_RX.search(full):
            parts += self._rule("jvm_spring")
        if config.YEARS_8_PLUS_RX.search(full):
            parts += self._rule("years_8_plus")
        if has_mark(marks, Mark.LOCAL_NICE):
            parts += self._rule("local_language_nice")
        if has_mark(marks, Mark.NOT_ENGLISH) and not in_russian:
            parts += self._rule("not_english")
        return parts

    def _job_parts(self, job: Checked) -> list[ScorePart]:
        """Company priority from companies.txt and the text check penalties (verify.py)."""
        parts = self._rule("company_priority_per_point", getattr(job, "score", 0))
        for penalty in getattr(job, "penalties", []):
            parts += self._rule(f"penalty_{penalty}")
        return parts

    def _cv_parts(self, job: Checked) -> list[ScorePart]:
        """Match with the CV: a full one goes up, gaps and mismatches go down (not below cv_missing_cap)."""
        parts = self._rule("cv_full_match") if getattr(job, "cv_full", False) else []
        missing = len(getattr(job, "cv_missing", []))
        if missing:
            each, cap = missing * self._w("cv_missing_each"), self._w("cv_missing_cap")
            key, points = ("cv_missing_each", each) if each >= cap else ("cv_missing_cap", cap)
            parts += [ScorePart("rule", key, points)] if points else []
        return parts + self._rule("cv_mismatch_each", len(getattr(job, "cv_mismatch", [])))

    def _freehire_parts(self, job: Checked) -> list[ScorePart]:
        """freehire fields: relocation support, a EUR salary range from 60k a year."""
        extra = getattr(job, "extra", None) or {}
        enrichment = extra.get("enrichment") or {}
        parts = self._rule("freehire_relocation") if enrichment.get("relocation") == "supported" else []
        if enrichment.get("salary_currency") == "EUR":
            yearly = {"year": 1, "month": 12}.get(enrichment.get("salary_period") or "year", 0)
            top_salary = max(enrichment.get("salary_min") or 0, enrichment.get("salary_max") or 0)
            if top_salary * yearly >= 60000:
                parts += self._rule("salary_eur_60k")
        return parts

    def explain(self, job: Checked, text: str, marks: list[str], location_points: int) -> list[ScorePart]:
        """Terms of the score: skills (by weight, descending), location, [scoring] adjustments; score = total(parts).

        job — Job or TgJob; text — where to look for skills; marks — marks already set
        (language etc.); location_points — location adjustment.
        """
        title = job.title
        full = f"{title}\n{text}"
        return [
            *self._skill_parts(full),
            *([ScorePart("location", "location", location_points)] if location_points else []),
            *self._title_parts(title, _TITLE_RULES),
            *self._text_parts(job, title, text, full, marks),
            *self._job_parts(job),
            *self._cv_parts(job),
            *self._freehire_parts(job),
        ]

    def score(self, job: Checked, text: str, marks: list[str], location_points: int) -> tuple[int, list[str]]:
        """Relevance score and matched skills (by weight, descending) — the sum of explain() terms."""
        parts = self.explain(job, text, marks, location_points)
        return total(parts), skill_names(parts)

    def base_explain(self, job: Checked, text: str) -> list[ScorePart]:
        """Terms of the "base score": only skills and the role title — no penalties or location adjustments."""
        return [*self._skill_parts(f"{job.title}\n{text}"), *self._title_parts(job.title, _TITLE_RULES[:4])]

    def location_points(self, job: Job) -> int:
        """Location adjustment for a vacancy from an ATS/aggregator."""
        if job.reloc_type == geo.RELOCATION:
            return self._w("location_relocation")
        if job.reloc_type == geo.RESIDENTS_ONLY:
            return self._w("location_residents")
        if job.reloc_type:
            return self._w("location_country")
        if job.manual_check:
            return 0  # ❓ location not confirmed by the text
        return self._w("location_other_country") if job.location_check else self._w("location_remote_ok")

    def tg_location_points(self, job: TgJob) -> int:
        """Location adjustment for a vacancy from Telegram (by its label)."""
        return self._w("location_remote_ok") if job.label.startswith("✅") and not job.manual_check else 0
