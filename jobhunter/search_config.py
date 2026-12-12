"""Search settings from the browser: companies.txt, staffing_blacklist.txt and the filters / sources of settings.toml.

companies.txt is edited line by line: a company's line is replaced in place, comments and groups ("# --- Score 3 ---")
stay; duplicates of one company (by norm_name) are merged into the first line on edit — the same way
`companies.load_companies` merges them. staffing_blacklist.txt is edited as a whole text (it has groups with
comments), `re:` patterns are checked before writing; the "intermediary" flag of a company appends or removes its line.

settings.toml goes through tomlkit, like cv/base.toml in `cv_base`: only values change, comments and order stay.
Simple keys (lists, numbers, flags) are edited as fields, complex sections ([freehire], [places] ...) as a TOML
fragment. The whole new text is checked by `settings.parse`; on an error the file is not touched. With no own
settings.toml the first edit creates it from the settings.example.toml next to it.
"""
from __future__ import annotations

import re
import threading
import tomllib
from pathlib import Path
from typing import Any

import tomlkit
from tomlkit.exceptions import TOMLKitError

from . import config, settings
from .companies import load_companies
from .fsutil import atomic_write_bytes
from .industry import INDUSTRIES
from .keys import company_key
from .models import norm_name

WRITE_LOCK = threading.RLock()  # PUTs run in a thread pool: read-edit-write cycles must not interleave

# Simple top-level keys: edited as form fields. The order is the order on the page.
FIELDS: dict[str, str] = {
    "relocation_countries": "Relocation countries (the order is the order of the report subsections)",
    "any_country": "Relocation to any country if the employer pays for it",
    "exclude_countries": "Countries I will not move to even with relocation",
    "relocation_enabled": "Show the relocation section",
    "country_bound_remote": "Show remote jobs bound to another country",
    "max_age_days": "Vacancies older than this many days are not shown",
    "priority_companies": "Priority companies (a softer role filter, no freshness window)",
    "priority_industries": "Target industries — ranked higher in the report",
    "top_limit": "\"Top by relevance\": rows",
    "top_per_company": "\"Top by relevance\": at most this many vacancies of one company",
    "must_report_companies": "Companies that always get a row in the summary",
    "referral_companies": "Companies where a referral is possible",
    "hide_previous_rejections": "Companies that rejected me go to a separate section at the end of the report",
    "blocked_urls": "Vacancy links that are not shown",
    "banned_companies": "Ban list: vacancies of these companies are not shown anywhere",
}
# Sections: edited as a TOML fragment (nested tables, arrays of tables).
SECTIONS: dict[str, str] = {
    "freehire": "freehire.me — the main source: limits, shared parameters and queries",
    "boards": "Job boards (jobhunter/sites.py): search addresses and number of pages",
    "bigtech": "Big tech: queries and pages",
    "career_pages": "Company career pages",
    "manual_jobs": "Vacancies added by hand by link",
    "places": "Cities and other names of countries",
    "relocation_companies": "Companies that usually relocate people, by country",
    "ats_overrides": "Manual ATS board override",
    "salary": "Salary range: minimum and currency rates",
}


# --- companies.txt -------------------------------------------------------------------------------------------


def _read_lines(path: Path) -> tuple[list[str], str]:
    raw = path.read_bytes() if path.exists() else b""
    newline = "\r\n" if b"\r\n" in raw else "\n"
    return raw.decode("utf-8").replace("\r\n", "\n").split("\n"), newline


def _write_lines(path: Path, lines: list[str], newline: str) -> None:
    text = "\n".join(lines)
    if not text.endswith("\n"):
        text += "\n"
    try:
        data = text.replace("\n", newline).encode("utf-8")
    except UnicodeEncodeError as e:
        raise ValueError("the text has broken characters (lone UTF-16 surrogates)") from e
    atomic_write_bytes(path, data)


def staffing_keys() -> set[str]:
    """company_key of every name in staffing_blacklist.txt (without `re:` patterns)."""
    lines, _ = _read_lines(config.STAFFING_FILE)
    return {company_key(s) for s in (x.strip() for x in lines)
            if s and not s.startswith("#") and not s.lower().startswith("re:")}


def read_companies() -> dict[str, Any]:
    """Companies from companies.txt (duplicates merged, file order) with the "intermediary" flag."""
    staff = staffing_keys()
    rows = [{"name": c.name, "score": c.score, "note": c.note, "industries": c.industries,
             "brands": c.brands, "staffing": company_key(c.name) in staff}
            for c in load_companies(config.COMPANIES_FILE)] if config.COMPANIES_FILE.exists() else []
    return {"companies": rows, "industries": INDUSTRIES, "file": config.COMPANIES_FILE.name}


def _clean(value: str, field: str) -> str:
    value = " ".join(value.split())
    if "|" in value:
        raise ValueError(f"{field}: the \"|\" sign separates the fields of companies.txt — remove it")
    return value


def _csv(values: list[str], field: str) -> list[str]:
    return list(dict.fromkeys(v for v in (_clean(x, field).replace(",", " ").strip() for x in values) if v))


def company_line(row: dict[str, Any]) -> str:
    """A companies.txt line; empty trailing fields are not written (like in a hand-filled file)."""
    name = _clean(row["name"], "Name")
    if not name or name.startswith("#"):
        raise ValueError("The name is empty or starts with \"#\"")
    unknown = [i for i in row.get("industries", []) if i not in INDUSTRIES]
    if unknown:
        raise ValueError(f"Unknown industries: {', '.join(unknown)} (codes — jobhunter/industry.py INDUSTRIES)")
    fields = [name, str(int(row.get("score", 0))), _clean(row.get("note", ""), "Note"),
              ",".join(row.get("industries", [])), ",".join(_csv(row.get("brands", []), "Brands"))]
    while fields[-1] == "":
        fields.pop()
    if fields == [name, "0"]:  # "a line without | = score 0"
        fields.pop()
    return "|".join(fields)


def _company_rows(lines: list[str], name: str) -> list[int]:
    key = norm_name(name)
    return [i for i, raw in enumerate(lines)
            if raw.strip() and not raw.strip().startswith("#") and norm_name(raw.split("|")[0].strip()) == key]


def set_staffing(name: str, flag: bool, old: str = "") -> None:
    """The "intermediary" flag: append a line to staffing_blacklist.txt or remove the lines with this name."""
    lines, newline = _read_lines(config.STAFFING_FILE)
    keys = {company_key(n) for n in (name, old) if n}
    kept = [x for x in lines if not (x.strip() and not x.strip().startswith("#")
                                     and not x.strip().lower().startswith("re:") and company_key(x) in keys)]
    if flag:
        while kept and not kept[-1].strip():
            kept.pop()
        kept.append(name.strip())
    if kept != lines:
        _write_lines(config.STAFFING_FILE, kept, newline)


def save_company(row: dict[str, Any], old: str = "") -> dict[str, Any]:
    """A new company (old is empty) or an edit of the company old; returns the row as in read_companies.

    Raises:
        KeyError: there is no company old.
        FileExistsError: a company with this name already exists (new one or a rename).
        ValueError: bad fields.
    """
    with WRITE_LOCK:
        line = company_line(row)
        lines, newline = _read_lines(config.COMPANIES_FILE)
        same = _company_rows(lines, row["name"])
        if old:
            at = _company_rows(lines, old)
            if not at:
                raise KeyError(old)
            if norm_name(old) != norm_name(row["name"]) and same:
                raise FileExistsError(row["name"])
        else:
            if same:
                raise FileExistsError(row["name"])
            at = []
        if at:
            lines[at[0]] = line
            for i in reversed(at[1:]):
                del lines[i]
        else:
            while lines and not lines[-1].strip():
                lines.pop()
            lines.append(line)
        _write_lines(config.COMPANIES_FILE, lines, newline)
        if "staffing" in row:
            set_staffing(line.split("|")[0], bool(row["staffing"]), old)
    return next(c for c in read_companies()["companies"] if norm_name(c["name"]) == norm_name(row["name"]))


def delete_company(name: str) -> None:
    """Removes all lines of a company from companies.txt (staffing_blacklist.txt is not touched).

    Raises:
        KeyError: there is no such company.
    """
    with WRITE_LOCK:
        lines, newline = _read_lines(config.COMPANIES_FILE)
        at = _company_rows(lines, name)
        if not at:
            raise KeyError(name)
        for i in reversed(at):
            del lines[i]
        _write_lines(config.COMPANIES_FILE, lines, newline)


# --- staffing_blacklist.txt ----------------------------------------------------------------------------------


def read_staffing() -> dict[str, Any]:
    lines, _ = _read_lines(config.STAFFING_FILE)
    entries = [x.strip() for x in lines if x.strip() and not x.strip().startswith("#")]
    return {"text": "\n".join(lines).rstrip("\n") + "\n" if lines != [""] else "",
            "names": sum(not e.lower().startswith("re:") for e in entries),
            "patterns": sum(e.lower().startswith("re:") for e in entries), "file": config.STAFFING_FILE.name}


def save_staffing(text: str) -> dict[str, Any]:
    """Writes staffing_blacklist.txt as a whole; a bad `re:` pattern is a ValueError, the file is not touched."""
    lines = text.replace("\r\n", "\n").split("\n")
    for n, raw in enumerate(lines, 1):
        s = raw.strip()
        if s.lower().startswith("re:"):
            try:
                re.compile(s[3:].strip(), re.I)
            except re.error as e:
                raise ValueError(f"line {n}: bad pattern {s!r} ({e})") from e
    with WRITE_LOCK:
        _, newline = _read_lines(config.STAFFING_FILE)
        _write_lines(config.STAFFING_FILE, [x.rstrip() for x in lines], newline)
    return read_staffing()


# --- settings.toml -------------------------------------------------------------------------------------------


def _kind(key: str) -> str:
    ann = settings.Settings.model_fields[key].annotation
    kinds: dict[Any, str] = {bool: "bool", int: "int", float: "float", str: "str"}
    return kinds.get(ann, "list")


def _load_settings() -> tuple[Any, str, Path]:
    src = config.local_or_example(config.SETTINGS_FILE)  # the own file was deleted while the server ran — the example again
    raw = src.read_bytes()
    newline = "\r\n" if b"\r\n" in raw else "\n"
    return tomlkit.parse(raw.decode("utf-8").replace("\r\n", "\n")), newline, src


def read_settings() -> dict[str, Any]:
    """Fields and sections of the search settings: values (with defaults) and the sections' TOML fragments as in the file."""
    doc, _, src = _load_settings()
    s = settings.parse(tomlkit.dumps(doc), src.name)
    fields = [{"key": k, "label": label, "kind": _kind(k), "value": getattr(s, k)} for k, label in FIELDS.items()]
    sections = []
    for key, label in SECTIONS.items():
        part = tomlkit.document()
        if key in doc:
            part[key] = doc[key]
        sections.append({"key": key, "label": label, "toml": tomlkit.dumps(part).strip() + "\n" if key in doc else ""})
    return {"file": src.name, "fields": fields, "sections": sections}


def _commit(doc: Any, newline: str, src: Path) -> None:
    """Checks the whole file with the model and writes it; the new settings take effect in this process (settings.use)."""
    text = tomlkit.dumps(doc)
    try:
        new = settings.parse(text, src.name)
    except settings.SettingsError as e:
        raise ValueError(f"not written — {e}") from e
    try:
        data = text.replace("\n", newline).encode("utf-8")
    except UnicodeEncodeError as e:
        raise ValueError("the text has broken characters (lone UTF-16 surrogates)") from e
    dst = src.with_name("settings.toml") if src.name == "settings.example.toml" else src
    atomic_write_bytes(dst, data)
    config.SETTINGS_FILE = dst
    settings.use(new)


def save_fields(values: dict[str, Any]) -> dict[str, Any]:
    """Changes simple keys (FIELDS); lists lose empty strings and repeats.

    Raises:
        KeyError: the key is not in FIELDS.
        ValueError: the value does not pass the settings model — the file is not touched.
    """
    unknown = [k for k in values if k not in FIELDS]
    if unknown:
        raise KeyError(", ".join(unknown))
    with WRITE_LOCK:
        doc, newline, src = _load_settings()
        for key, value in values.items():
            if isinstance(value, list):
                value = list(dict.fromkeys(v for v in (" ".join(str(x).split()) for x in value) if v))
            old = doc.get(key)
            old = old.unwrap() if hasattr(old, "unwrap") else old  # tomlkit gives bool as is, no unwrap
            if key not in doc or old != value:
                doc[key] = value
        _commit(doc, newline, src)
    return read_settings()


def save_section(key: str, text: str) -> dict[str, Any]:
    """Replaces the section key with a TOML fragment (an empty fragment removes the section, defaults apply).

    Raises:
        KeyError: the section is not in SECTIONS.
        ValueError: the fragment does not parse, has other keys, or the settings do not pass the model.
    """
    if key not in SECTIONS:
        raise KeyError(key)
    text = text.replace("\r\n", "\n")
    try:
        tomllib.loads(text)
        part = tomlkit.parse(text)
    except (tomllib.TOMLDecodeError, TOMLKitError) as e:
        raise ValueError(f"the fragment does not parse as TOML: {e}") from e
    other = [k for k in part if k != key]
    if other:
        raise ValueError(f"the fragment holds only [{key}], not {', '.join(other)}")
    with WRITE_LOCK:
        doc, newline, src = _load_settings()
        if key in part:
            doc[key] = part[key]
        elif key in doc:
            del doc[key]
        _commit(doc, newline, src)
    return read_settings()
