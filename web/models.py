"""API Pydantic models: request bodies (ApiModel — strict checks at the boundary), responses and errors."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictStr,
    field_validator,
    model_validator,
)

from jobhunter import cv_profile


class ErrorDetail(BaseModel):
    detail: str


class ValidationIssue(BaseModel):
    loc: list[str | int]
    msg: str
    type: str


class Unprocessable(BaseModel):
    detail: list[ValidationIssue] | str = Field(
        description="A list of pydantic errors (the body does not match the schema) or a text to show in the UI "
                    "(bad regex, neither a link nor a vacancy text…)")


ERROR_TEXT = {400: "The request body could not be parsed (not JSON / not UTF-8)", 404: "Not found",
              409: "Conflicts with the current state: a run is / is not going on, the name is taken", 422: "Invalid data",
              502: "An external service (Google) did not answer or answered with an error"}


def errors(*codes: int) -> dict[int | str, dict[str, Any]]:
    """Endpoint error codes for OpenAPI: FastAPI itself describes only 422 and only as a list of pydantic errors,
    but endpoints also return their own 422 as a string (the UI shows it) — schemathesis checks both."""
    return {c: {"model": Unprocessable if c == 422 else ErrorDetail, "description": ERROR_TEXT[c]} for c in codes}


def _has_surrogate(value: object) -> bool:
    if isinstance(value, str):
        return any("\ud800" <= ch <= "\udfff" for ch in value)
    if isinstance(value, dict):
        return any(_has_surrogate(k) or _has_surrogate(v) for k, v in value.items())
    if isinstance(value, list):
        return any(_has_surrogate(v) for v in value)
    return False


class ApiModel(BaseModel):
    """A request body. JSON allows "\\ud800", a lone surrogate: a string with it cannot be encoded to UTF-8, and
    writing it to a file failed (500) or, worse, truncated the file. Rejected on input: 422, like any bad input."""

    @model_validator(mode="before")
    @classmethod
    def no_surrogates(cls, data: object) -> object:
        if _has_surrogate(data):
            raise ValueError("the text has broken characters (lone UTF-16 surrogates)")
        return data


class RunRequest(ApiModel):
    """What to run."""
    kind: str = Field("all", description="all — mail, then vacancies (like run_daily.bat); main — only "
                                          "vacancies; applications — only mail", pattern="^(all|main|applications)$")
    skip: list[Literal["mail", "telegram", "freehire", "aggregators"]] = Field(
        default_factory=list, description="Stages turned off in advance: mail — do not run applications.py; "
                                          "telegram / freehire / aggregators — the --no-… flags of main.py")


class RunStarted(BaseModel):
    scripts: list[str] = Field(description="Commands in start order")


class Report(BaseModel):
    date: str = Field(description="YYYY-MM-DD")
    file: str = Field(description="File name: open /files/reports/<file>")
    size_kb: int
    built: str = Field(description="Build time, HH:MM")
    md: bool = Field(description="A Markdown version sits next to it")


class BuiltCv(BaseModel):
    name: str = Field(description="\"Company — Role\" from the first line of the .md, otherwise the file name")
    vacancy: str = Field(description="Link to the vacancy or ''")
    pdf: str
    md: str = Field(description="Link to the Markdown draft or ''")
    one_page: bool
    mtime: float
    built: str = Field(description="DD.MM HH:MM")


class Skill(BaseModel):
    name: str
    pattern: str = Field(description="Regular expression (case-insensitive)")
    base_weight: int = Field(description="Weight from profile.toml")
    weight: int = Field(description="Weight with the edit from profile_overrides.json")
    disabled: bool
    added: bool = Field(description="Your own skill, added from the UI")
    matches: int = Field(description="Fitting vacancies of the last report that mention the skill")
    share: int = Field(description="% of fitting vacancies")
    invalid: bool = Field(False, description="The pattern does not compile")


class SkillsReport(BaseModel):
    skills: list[Skill]
    relevant: int = Field(description="Fitting vacancies in the last report")
    day: str = Field(description="Day of the last report or ''")


class MarketFit(BaseModel):
    median: int | None = Field(description="Median CV-to-vacancy match, %; null — not measured")
    share80: int = Field(description="% of vacancies with a match of 80% or more")


class MarketKeyword(BaseModel):
    name: str
    count: int
    share: int = Field(description="% of fitting vacancies where the technology is a key one")
    in_cv: Literal["pdf", "base", ""] = Field(description="pdf — in the PDF CV, base — only in the base, '' — nowhere")
    partial: str = Field(description="A caveat: present, but partly (AWS: only S3) or ''")


class MarketTitle(BaseModel):
    name: str
    count: int
    share: int
    in_headline: bool = Field(description="The phrase is in the CV headline")


class MarketLevel(BaseModel):
    name: str
    count: int
    share: int


class MarketAdvice(BaseModel):
    text: str = Field(description="The first sentence of the advice — a list line")
    more: str = Field("", description="The rest of the advice; '' — a one-sentence advice")
    important: bool = Field(description="\"Important\" (the role title, technologies missing from the PDF) or a \"tip\"")
    category: str = Field(description="title, technologies or hygiene")


class MarketHygiene(BaseModel):
    stop_words: list[str] = Field(description="Filler words in experience bullets")
    numbers_by_job: dict[str, int] = Field(description="Company -> bullets with numbers")
    pages: dict[str, int] = Field(description="PDF -> pages")
    bullets: int
    with_numbers: int
    with_verb: int = Field(description="Bullets starting with an action verb")
    long: list[str] = Field(description="Too long bullets (the beginning)")
    avg_words: int
    no_numbers: list[str] = Field(description="Bullets without numbers (the beginning)")
    contacts: dict[str, bool] = Field(description="Contact -> found in the PDF")


class LinkedinRequest(ApiModel):
    """The headline and About of a profile — the user pastes the text, LinkedIn is not read."""
    text: str = Field(min_length=1, max_length=20000, description="The first line is the headline, then About")
    day: str = Field("", description="Vacancy day YYYY-MM-DD; empty — the latest")


class LinkedinKeyword(BaseModel):
    name: str
    share: int = Field(description="% of the matching vacancies where the technology is a key one")
    in_text: bool


class LinkedinTitle(BaseModel):
    name: str
    share: int
    in_headline: bool


class LinkedinCheck(BaseModel):
    headline: str = Field(description="The first non-empty line of the text")
    keywords: list[LinkedinKeyword]
    titles: list[LinkedinTitle]
    missing: list[str] = Field(description="Frequent (≥10%) market technologies absent from the text")
    missing_titles: list[str] = Field(description="Frequent titles of your role absent from the headline")


class MarketCvChoice(BaseModel):
    value: str = Field(description="A path as in [cv].files or from the project root (cv_out/…)")
    label: str


class MarketReport(BaseModel):
    """Without vacancies in the archive — only day='', total=0, relevant=0 and advice."""
    day: str
    total: int = Field(description="Vacancies of the day")
    relevant: int = Field(description="Fitting by title and with a text")
    fit: MarketFit | None = None
    keywords: list[MarketKeyword] = []
    titles: list[MarketTitle] = []
    seniority: list[MarketLevel] = []
    headline: str = Field("", description="CV headlines joined with \" / \"")
    hygiene: MarketHygiene | None = None
    days: list[str] = Field([], description="Archive days, newest first")
    advice: list[MarketAdvice] = Field(description="Conclusions: what to fix in the CV, most useful first")
    cv: str = Field("", description="Which PDF it was compared with; '' — with all of [cv].files")
    cvs: list[MarketCvChoice] = Field([], description="What to choose from: [cv].files and fresh PDFs from cv_out/")


class Source(BaseModel):
    """Common fields; the rest comes from state/sources_latest.json and ats_mapping.json as is (ATS: platform, slug…)."""
    model_config = ConfigDict(extra="allow")

    name: str
    kind: str = Field(description="ats / aggregator / site / career_page / …")
    jobs: int = Field(description="Vacancies the source gave")
    passed: int | None = Field(None, description="Of them passed the filter; null — a run without the filter stage")
    error: str = Field(description="Error or ''")
    reason: str = Field(description="Why there are no vacancies in the report (a gaps.groups key) or ''")
    detail: str
    checked: str = Field(description="When the board was checked, if it matters for the reason, or ''")
    robots: str = Field("", description="robots.txt outcome over the source's hosts: ok / disallowed (path closed) / "
                                         "unavailable (robots.txt not read) or '' — there were no requests")
    robots_hosts: str = Field("", description="Hosts with this outcome, comma-separated; '' for ok")
    platform: str | None = Field(None, description="ATS platform; null — board not found")
    slug: str | None = None


class SourceKind(BaseModel):
    sources: int
    jobs: int
    empty: int = Field(description="No vacancies and no error")
    errors: int


class FreehireQuery(BaseModel):
    name: str
    title: str
    params: dict[str, Any]
    total: int | None = Field(description="Vacancies on the site; null — before the first run")
    fetched: int | None = Field(description="Fetched; null — before the first run")
    skipped: bool = Field(description="The query is off (relocation, for example)")


class GapGroup(BaseModel):
    key: str
    title: str
    hint: str
    count: int


class GapRow(BaseModel):
    name: str
    reason: str
    detail: str
    checked: str


class Gaps(BaseModel):
    groups: list[GapGroup]
    rows: list[GapRow]
    reports: int | None = Field(description="Reports the companies were looked up in")


class SourcesReport(BaseModel):
    built: str = Field(description="Run time DD.MM HH:MM or ''")
    rows: list[Source]
    kinds: dict[str, SourceKind]
    telegram: list[str]
    freehire: list[FreehireQuery]
    gaps: Gaps


class SkipRequest(ApiModel):
    """Which stage of the running run to skip."""
    stage: str = Field(description="Stage key from /api/progress (stages[].key); the stage must be running and skippable")


class CompanyJob(BaseModel):
    title: str
    url: str
    day: str


class CompanyRow(BaseModel):
    name: str
    industries: list[str]
    by: str = Field(description="Where the industry comes from: `list` (known companies / companies.txt) or `vacancies`")
    vacancies: int = Field(description="Vacancies over all days, without repeats by title")
    last: str = Field(description="The last day with a vacancy or ''")
    status: str = Field(description="Application status or ''")
    board: str = Field(description="Link to the ATS board or ''")
    jobs: list[CompanyJob]


class SkillShare(BaseModel):
    name: str
    share: int = Field(description="% of the industry's vacancies")


class IndustryMarket(BaseModel):
    industry: str
    label: str
    vacancies: int
    remote_share: int | None = Field(description="% remote among vacancies with a known format; null — unknown")
    salaries: int = Field(description="Vacancies with a salary range")
    salary_median: float | None = Field(description="Median of the range middle, EUR/month; null — fewer than 3 ranges")
    skills: list[SkillShare]


class CompaniesReport(BaseModel):
    companies: list[CompanyRow]
    counts: dict[str, int] = Field(description="Companies per industry code")
    labels: dict[str, str] = Field(description="Industry code -> label")
    vacancies: int = Field(description="Archive vacancies without repeats")
    market: list[IndustryMarket]


class CvRequest(ApiModel):
    """Which vacancy to build a CV for: a link from a report, any link, or pasted text."""
    url: str = Field("", description="Link to the vacancy. First looked up in saved reports (state/jobs/), "
                                     "otherwise the page is read (robots.txt, 1 request/s)")
    date: str = Field("", description="Date YYYY-MM-DD of the report the button was clicked in — looked up there first")
    text: str = Field("", description="Vacancy text; if set, the link is not read")
    company: str = Field("", description="Company (refines or replaces the one found)")
    title: str = Field("", description="Vacancy title (refines or replaces the one found)")
    one_page: bool = Field(False, strict=True, description="One-page variant: shrinks until it fits")


class CvPick(BaseModel):
    section: str = Field(description="Summary or a company from the experience")
    text: str
    pin: bool = Field(description="The bullet is pinned in the base (present in every version)")
    techs: list[str] = Field(description="Vacancy technologies found in the bullet")
    topics: list[str] = Field(description="Vacancy topics shared with the bullet")
    similarity: float = Field(description="Text similarity of the bullet to the vacancy (TF-IDF, 0–1)")
    score: float = Field(description="Total score: technology 2, topic 1, similarity up to 4")


class CvResult(BaseModel):
    company: str
    title: str
    source: str = Field(description="Where the vacancy came from: report date, page — from the page, text — pasted")
    pdf: str = Field(description="Link to the PDF")
    md: str = Field(description="Link to the Markdown draft (it can be edited and rebuilt: cvgen.py --render)")
    pages: int
    one_page: bool
    fit: int = Field(description="Fit % of the CV to the vacancy")
    missing: list[str] = Field(description="Key vacancy skills missing from the CV")
    techs: list[str]
    topics: list[str]
    picks: list[CvPick] = Field(description="Picked bullets and why")


class BaseCvBuilt(BaseModel):
    label: str = Field(description="The label from [cv].names")
    variant: str = Field(description="Variant: backend or ai")
    file: str = Field(description="The [cv].files file replaced by the fresh PDF")
    pdf: str = Field(description="Link to the copy in cv_out/")
    pages: int


class CoverRequest(CvRequest):
    style: Literal["short", "full"] = Field("short", description="short — bulleted, full — in paragraphs")


class SkillChange(ApiModel):
    """A skill edit: weight and / or turning off. Applies from the next run."""
    weight: int | None = Field(None, ge=-30, le=30, description="New weight; negative is a penalty for the skill in a vacancy")
    disabled: bool | None = Field(None, strict=True, description="true — the skill does not count in the score")

    @field_validator("weight", mode="before")
    @classmethod
    def weight_not_bool(cls, value: object) -> object:
        return _not_bool(value)


def _not_bool(value: object) -> object:
    """A weight is a number. Pydantic in lax mode would take true as 1, and strict=True would reject 3.0 too (an
    integer by JSON Schema) — so only bool is cut off."""
    if isinstance(value, bool):
        raise ValueError("the weight is an integer, not true/false")
    return value


class NewSkill(ApiModel):
    """Your own skill: name, regular expression (case-insensitive) and weight."""
    name: str = Field(min_length=1, max_length=60)
    pattern: str = Field(min_length=1, description="Regular expression, searched in the vacancy title and text")
    weight: int = Field(2, ge=-30, le=30)

    @field_validator("weight", mode="before")
    @classmethod
    def weight_not_bool(cls, value: object) -> object:
        return _not_bool(value)


class ApplicationEvent(ApiModel):
    """An application event: written to applications_manual.toml, the applications page is rebuilt from the letter cache."""
    company: str = Field(min_length=1, pattern=cv_profile.NAME_PATTERN,
                         description="Company — as in the report, the event is merged with letters by it; not only spaces")
    kind: Literal["applied", "interview", "rejected", "declined", "paused", "offer", "other"] = Field(
        description="applied — applied, interview — a stage, rejected — rejected, declined — declined by you, "
                    "paused — on hold, offer — offer, other — a note")
    note: str = Field("", description="What happened")
    url: str = Field("", description="Link to the vacancy: reports will mark it \"🔁 already applied\"")
    title: str = Field("", max_length=300, description="Position — one company can have several vacancies")
    source: str = Field("", description="Where: company site, LinkedIn, Telegram…")
    date: datetime | None = Field(None, description="Event time; now by default")

    @field_validator("date", mode="before")
    @classmethod
    def iso_date(cls, value: object) -> object:
        """Only an ISO string, as in the schema: pydantic would also take a number (Unix seconds) — "0" would become 1970."""
        if value is not None and not isinstance(value, str | datetime):
            raise ValueError("the date is an ISO 8601 string, e.g. 2026-11-18T10:00")
        return value


class ManualEventOut(BaseModel):
    """An event from applications_manual.toml — for the edit form."""
    company: str = Field(description="The block company")
    source: str = Field(description="Where — shared by the block")
    date: str = Field(description="The time as in the file, ISO 8601")
    kind: str
    note: str
    title: str = Field(description="Position")
    url: str


class EventRef(ApiModel):
    """An event address in the file — as in the report: the block company, the date as in the file, the kind."""
    company: str = Field(min_length=1, max_length=300, pattern=cv_profile.NAME_PATTERN)
    date: str = Field(min_length=1, max_length=40, description="The event time as in the file, ISO 8601")
    kind: str = Field(min_length=1, max_length=20)


class ApplicationEventChange(ApiModel):
    """An event edit: which one (ref) and what it becomes (event; an empty date — the previous one)."""
    ref: EventRef
    event: ApplicationEvent


class ProfileLink(BaseModel):
    label: str = Field(description="Label in the CV: github.com/example")
    url: str = Field(description="Address: https://github.com/example")


class Profile(BaseModel):
    """The CV header from cv/base.toml: name, contacts (email · phone · location) and links."""
    name: str = Field(description="Name — the first line of the CV")
    role: str = Field(description="The role under the name: the part of [headline] before \"|\"")
    email: str = Field(description="Email from the contacts line")
    phone: str = Field(description="Phone from the contacts line")
    location: str = Field(description="The rest of contacts: city, time zone, work format")
    links: list[ProfileLink] = Field(description="Links under the contacts, in the same order")
    file: str = Field(description="The base file it was read from: base.toml or base.example.toml")


class ProfileLinkIn(ApiModel):
    label: str = Field("", description="Label; empty — the address without https://")
    url: str = Field(pattern=f"^{cv_profile.URL_PATTERN}$", description="Address: http(s)://, no spaces")


class ProfileUpdate(ApiModel):
    """New name, contacts and links: they replace the name, contacts and links keys in cv/base.toml, the rest is untouched."""
    name: str = Field(pattern=cv_profile.NAME_PATTERN, description="Name")
    role: str = Field("", pattern=r"^[^|]*$", description="The role under the name, no \"|\"; empty — leave as is")
    email: str = Field("", pattern=f"^({cv_profile.EMAIL_PATTERN})?$", description="Email; empty — remove from contacts")
    phone: str = Field("", pattern=f"^({cv_profile.PHONE_PATTERN})?$",
                       description="Phone: digits (at least 6), spaces, + ( ) -; empty — remove from contacts")
    location: str = Field("", description="City / time zone; empty — remove from contacts")
    links: list[ProfileLinkIn] = Field(default_factory=list, description="Links in display order")


# --- CV base: Summary with achievements and experience (cv/base.toml) ---------------------------------------

_TEXT = Field(pattern=cv_profile.NAME_PATTERN, description="Item text (Markdown: **bold** — the first words)")
_TOPICS: Any = Field(default_factory=list, description="Item topics for matching to a vacancy — TOPICS keys from cvgen.py")
_REQUIRES: Any = Field(default_factory=list, description="Item only for AI roles or vacancies that have these topics")
_EXTRA_OUT: Any = Field(default_factory=dict, description="Other keys of the item (the form does not show them) — as in the file")
_EXTRA_IN: Any = Field(default_factory=dict, description="Other keys of the item — send back as they came from GET; "
                                                    "keys edited by form fields are ignored here")


def _json_int(value: object) -> object:
    """An integer from JSON: 18 and 18.0 — yes (the same thing for JSON Schema), true and "18" — no (pydantic in
    lax mode takes them, the schema does not; schemathesis catches both)."""
    if isinstance(value, bool | str):
        raise ValueError("an integer is required")
    return value


JsonInt = Annotated[int, BeforeValidator(_json_int)]
TomlInt = Annotated[JsonInt, Field(ge=-(2**63), le=2**63 - 1)]
ExtraValue = StrictStr | StrictBool | TomlInt | Annotated[StrictFloat, Field(allow_inf_nan=False)] | list[StrictStr]
ExtraKey = Annotated[str, Field(min_length=1, max_length=64)]
Variant = Literal["backend", "ai"]


class Achievement(BaseModel):
    """An achievement for the Summary: [[summary.achievements]]."""
    text: str = _TEXT
    pin: bool = Field(False, description="In every version of the CV")
    topics: list[str] = _TOPICS
    summary_for: list[str] = Field(default_factory=list, description="In the base CV of this variant: backend / ai")
    requires: list[str] = _REQUIRES
    extra: dict[str, Any] = _EXTRA_OUT


class CvSummary(BaseModel):
    """[summary]: Summary = intro + 2–3 achievements that fit the vacancy best + closing."""
    intro: str = Field(description="The first sentence of the Summary")
    closing: str = Field(description="The last sentence of the Summary")
    max_achievements: int = Field(description="At most this many achievements in the Summary")
    achievements: list[Achievement]
    file: str = Field(description="The base file: base.toml or base.example.toml")


class Bullet(BaseModel):
    """An experience bullet: [[experience.bullets]]."""
    text: str = _TEXT
    pin: bool = Field(False, description="In every version of the CV")
    topics: list[str] = _TOPICS
    generic: list[str] = Field(default_factory=list, description="Only in the base CV of this variant: backend / ai")
    requires: list[str] = _REQUIRES
    extra: dict[str, Any] = _EXTRA_OUT


class Job(BaseModel):
    """A workplace: [[experience]]."""
    title: str = Field(description="Job title")
    company: str = Field(description="Company")
    dates: str = Field(description="Dates: Jan 2022 – Present")
    bullets_max: int = Field(6, description="At most this many bullets in the CV")
    intro: list[str] = Field(default_factory=list, description="Paragraphs under the workplace header")
    tech: list[str] = Field(default_factory=list, description="Stack; the CV shows those in the vacancy and the main ones")
    tech_always: list[str] = Field(default_factory=list, description="Technologies always shown")
    bullets: list[Bullet]
    extra: dict[str, Any] = _EXTRA_OUT


class CvExperience(BaseModel):
    jobs: list[Job]
    file: str = Field(description="The base file: base.toml or base.example.toml")


class AchievementIn(ApiModel):
    text: str = _TEXT
    pin: StrictBool = False
    topics: list[str] = _TOPICS
    summary_for: list[Variant] = Field(default_factory=list, description="backend / ai")
    requires: list[str] = _REQUIRES
    extra: dict[ExtraKey, ExtraValue] = _EXTRA_IN


class CvSummaryUpdate(ApiModel):
    """A new [summary]: items are matched with the file by position, comments in the file stay."""
    intro: str = Field("", description="The first sentence of the Summary")
    closing: str = Field("", description="The last sentence of the Summary")
    max_achievements: JsonInt = Field(3, ge=1, le=10, description="At most this many achievements in the Summary")
    achievements: list[AchievementIn] = Field(min_length=1, description="Achievements in display order")


class BulletIn(ApiModel):
    text: str = _TEXT
    pin: StrictBool = False
    topics: list[str] = _TOPICS
    generic: list[Variant] = Field(default_factory=list, description="backend / ai")
    requires: list[str] = _REQUIRES
    extra: dict[ExtraKey, ExtraValue] = _EXTRA_IN


class JobIn(ApiModel):
    title: str = Field(pattern=cv_profile.NAME_PATTERN, description="Job title")
    company: str = Field(pattern=cv_profile.NAME_PATTERN, description="Company")
    dates: str = Field(pattern=cv_profile.NAME_PATTERN, description="Dates")
    bullets_max: JsonInt = Field(6, ge=1, le=30, description="At most this many bullets in the CV")
    intro: list[str] = Field(default_factory=list, description="Paragraphs under the header")
    tech: list[str] = Field(default_factory=list, description="Stack")
    tech_always: list[str] = Field(default_factory=list, description="Technologies always shown")
    bullets: list[BulletIn] = Field(min_length=1, description="Bullets in display order")
    extra: dict[ExtraKey, ExtraValue] = _EXTRA_IN


class CvExperienceUpdate(ApiModel):
    """New experience: workplaces and bullets are matched with the file by position, comments in the file stay."""
    jobs: list[JobIn] = Field(min_length=1, description="Workplaces top to bottom, as in the CV")


class Project(BaseModel):
    """A side project: [[projects]]. On the CV it is the Projects section, only if the vacancy topic is in requires."""
    name: str = Field(description="Name")
    kind: str = Field(description="Kind: open-source, pet-project")
    link: str = Field(description="Link")
    intro: str = Field(description="One phrase about the project")
    stack: list[str] = Field(default_factory=list, description="Stack — a line under the bullets")
    requires: list[str] = Field(default_factory=list, description="Topics: the project goes to the CV only for vacancies about one of them")
    bullets_max: int = Field(3, description="How many bullets at most on the CV")
    bullets: list[Bullet]
    extra: dict[str, Any] = _EXTRA_OUT


class CvProjects(BaseModel):
    projects: list[Project]
    file: str = Field(description="The base file: base.toml or base.example.toml")


class ProjectIn(ApiModel):
    name: str = Field(pattern=cv_profile.NAME_PATTERN, description="Name")
    kind: str = Field("", max_length=200, description="Kind: open-source, pet-project")
    link: str = Field("", max_length=500, description="Link")
    intro: str = Field("", max_length=2000, description="One phrase about the project")
    stack: list[str] = Field(default_factory=list, description="Stack")
    requires: list[str] = Field(min_length=1, description="Topics (TOPICS keys): the project goes to the CV only for vacancies about one of them")
    bullets_max: JsonInt = Field(3, ge=1, le=30, description="How many bullets at most on the CV")
    bullets: list[BulletIn] = Field(min_length=1, description="Bullets in display order")
    extra: dict[ExtraKey, ExtraValue] = _EXTRA_IN


class CvProjectsUpdate(ApiModel):
    """New projects: matched to the file by order, comments in the file stay; an empty list removes the section."""
    projects: list[ProjectIn] = Field(description="Projects top to bottom, as on the CV")


class SkillItem(BaseModel):
    text: str = Field(description="A skill: Python, PostgreSQL")
    always: bool = Field(False, description="Show on any CV, not only when it is in the vacancy")
    extra: dict[str, Any] = _EXTRA_OUT


class SkillGroup(BaseModel):
    """A group of the CV Skills section: [[skills]]."""
    group: str = Field(description="Group name: Languages and frameworks")
    only_ai: bool = Field(False, description="The group is only for AI / LLM vacancies")
    requires: list[str] = _REQUIRES
    items: list[SkillItem]
    extra: dict[str, Any] = _EXTRA_OUT


class CvSkills(BaseModel):
    groups: list[SkillGroup]
    file: str = Field(description="The base file: base.toml or base.example.toml")


class SkillItemIn(ApiModel):
    text: str = Field(max_length=200, pattern=cv_profile.NAME_PATTERN, description="A skill: Python, PostgreSQL")
    always: StrictBool = False
    extra: dict[ExtraKey, ExtraValue] = _EXTRA_IN


class SkillGroupIn(ApiModel):
    group: str = Field(pattern=cv_profile.NAME_PATTERN, description="Group name")
    only_ai: StrictBool = False
    requires: list[str] = _REQUIRES
    items: list[SkillItemIn] = Field(min_length=1, description="Skills in display order")
    extra: dict[ExtraKey, ExtraValue] = _EXTRA_IN


class CvSkillsUpdate(ApiModel):
    """New skill groups: matched to the file by order, comments in the file stay."""
    groups: list[SkillGroupIn] = Field(min_length=1, description="Groups top to bottom, as on the CV")


class CoverFields(BaseModel):
    """Phrases of the [cover] template; {company}, {title} come from the vacancy."""
    greeting: str = Field(description="Greeting: Hi {company} team,")
    intro: str = Field(description="Who I am in one phrase; empty — the first phrase of the Summary")
    opening: str = Field(description="Why I write: Your {title} role matches…")
    lead_short: str = Field(description="Heading of the list in the short letter")
    lead_full: str = Field(description="Heading of the list in the full letter")
    closing: str = Field(description="The call to action")
    sign: str = Field(description="Sign-off before the name: Best regards,")


class SoftItem(BaseModel):
    """Soft skills ("how I work"): [[cover.soft]] — picked for a vacancy by topics and text."""
    text: str = Field(description="A first-person phrase")
    topics: list[str] = _TOPICS
    requires: list[str] = _REQUIRES
    extra: dict[str, Any] = _EXTRA_OUT


class CvCover(BaseModel):
    fields: CoverFields = Field(description="Phrases as in the file; empty — the letter uses the default phrase")
    defaults: CoverFields = Field(description="Default phrases (cover_letter.DEFAULT_COVER)")
    soft: list[SoftItem]
    file: str = Field(description="The base file: base.toml or base.example.toml")


_PHRASE = Field("", max_length=1000, description="Empty — the default phrase")


class CoverFieldsIn(ApiModel):
    greeting: str = _PHRASE
    intro: str = _PHRASE
    opening: str = _PHRASE
    lead_short: str = _PHRASE
    lead_full: str = _PHRASE
    closing: str = _PHRASE
    sign: str = _PHRASE


class SoftItemIn(ApiModel):
    text: str = _TEXT
    topics: list[str] = _TOPICS
    requires: list[str] = _REQUIRES
    extra: dict[ExtraKey, ExtraValue] = _EXTRA_IN


class CvCoverUpdate(ApiModel):
    """A new letter template: phrases and "how I work"; comments in the file stay."""
    fields: CoverFieldsIn
    soft: list[SoftItemIn] = Field(description='"How I work" in file order; an empty list removes them')


Question = Literal["initiative", "early_detection", "pushback", "research", "incident", "ownership"]
_STAR: Any = Field("", max_length=3000)


class Story(BaseModel):
    """A STAR story for behavioral questions: [[stories]]."""
    title: str = Field(description="Short title")
    questions: list[str] = Field(default_factory=list, description="Question keys (interview_prep.BEHAVIORAL)")
    topics: list[str] = _TOPICS
    draft: bool = Field(False, description="A draft — check the wording")
    source: str = Field("", description="The job or project of the base the story is built on")
    situation: str = Field(description="Situation — what was before")
    action: str = Field(description="Action — what you did")
    result: str = Field(description="Result — what came out, in numbers")
    extra: dict[str, Any] = _EXTRA_OUT


class CvStories(BaseModel):
    stories: list[Story]
    sources: list[str] = Field(description="Jobs and projects of the base — options for source")
    file: str = Field(description="The base file: base.toml or base.example.toml")


class StoryIn(ApiModel):
    title: str = Field(pattern=cv_profile.NAME_PATTERN, max_length=200, description="Short title")
    questions: list[Question] = Field(default_factory=list, description="Which questions it fits")
    topics: list[str] = _TOPICS
    draft: StrictBool = False
    source: str = Field("", max_length=200, description="Job or project")
    situation: str = _STAR
    action: str = _STAR
    result: str = _STAR
    extra: dict[ExtraKey, ExtraValue] = _EXTRA_IN


class CvStoriesUpdate(ApiModel):
    """New stories: matched to the file by order, comments stay; an empty list removes the section."""
    stories: list[StoryIn]


class TopicsRequest(ApiModel):
    text: str = Field(max_length=5000, description="Item text")


class TopicsSuggestion(BaseModel):
    topics: list[str] = Field(description="Topics from TOPICS (cvgen.py) found in the text")


class Education(BaseModel):
    degree: str = Field(description="Degree: B.Sc. in Computer Science")
    years: str = Field(description="Years: 2016 – 2020")
    school: str = Field(description="University")
    thesis_ai: str = Field("", description="Thesis — a line under the university (except the one-page CV); empty — none")


class CvOther(BaseModel):
    """The bottom sections of the CV: Education, Languages, Publications."""
    education: Education
    languages: str = Field(description="[languages].text: English — C1 · German — B2")
    publications: str = Field(description="[publications].text; the one-page CV variant has no such section")
    file: str = Field(description="The base file: base.toml or base.example.toml")


class EducationIn(ApiModel):
    degree: str = Field("", max_length=300, description="Degree")
    years: str = Field("", max_length=100, description="Years")
    school: str = Field("", max_length=300, description="University")
    thesis_ai: str = Field("", max_length=1000, description="Thesis; empty — remove")


class CvOtherUpdate(ApiModel):
    """New education, languages and publications; the rest of the base is untouched."""
    education: EducationIn
    languages: str = Field("", max_length=1000, description="Languages in one line")
    publications: str = Field("", max_length=3000, description="Publications in one line")


class BatchItem(BaseModel):
    """A package vacancy: how to apply, what is built, whether the application is sent."""
    url: str
    company: str
    title: str
    location: str
    fit: int = Field(description="Fit % of the CV to the vacancy")
    remote: bool | None = Field(description="Remote: yes / no / unknown")
    status: str = Field(description="An earlier application to the company (\"🔴 Rejected …\") or ''")
    cv: str = Field(description="Link to the CV PDF or '' — not built yet")
    md: str = Field(description="Link to the Markdown prototype of the CV or ''")
    cover: str = Field(description="Link to the letter (.txt) or ''")
    sent: str = Field(description="The \"sent\" date YYYY-MM-DD or ''")
    applied: str = Field(description="An application to this very vacancy link in the log (status) or ''")
    industries: list[str] = Field(description="Industry codes (jobhunter/industry.py INDUSTRIES, other — the rest)")


class BatchList(BaseModel):
    day: str = Field(description="Report date YYYY-MM-DD or '' — no reports")
    days: list[str] = Field(description="Reports with saved vacancies, newest first")
    fit_min: int = Field(description="The Fit threshold — [cv] auto_fit_min")
    items: list[BatchItem]


class BatchRequest(ApiModel):
    """A package vacancy: a link from the report."""
    url: str = Field(min_length=1, description="Link to the vacancy from the package list")
    day: str = Field("", pattern=r"^(\d{4}-\d{2}-\d{2})?$", description="Report date; '' — the latest")


# --- search settings: companies, staffing agencies, settings.toml ------------------------------------------

class CompanyConfigRow(BaseModel):
    """A company from companies.txt."""
    name: str
    score: int = Field(description="Priority score 0–3")
    note: str
    industries: list[str] = Field(description="Industry codes (jobhunter/industry.py INDUSTRIES)")
    brands: list[str] = Field(description="Brands / products: a vacancy under a brand counts for the company")
    staffing: bool = Field(description="Listed in staffing_blacklist.txt — an agency, its vacancies go to the Staffing app")


class CompaniesConfig(BaseModel):
    companies: list[CompanyConfigRow]
    industries: list[str] = Field(description="Allowed industry codes")
    file: str


class CompanyIn(ApiModel):
    """A company to write to companies.txt; staffing — the "agency" flag (staffing_blacklist.txt)."""
    name: str = Field(min_length=1, max_length=120)
    score: JsonInt = Field(0, ge=0, le=3)
    note: str = Field("", max_length=300)
    industries: list[str] = []
    brands: list[str] = []
    staffing: StrictBool = False


class StaffingList(BaseModel):
    text: str = Field(description="The whole staffing_blacklist.txt, with comments")
    names: int = Field(description="Agency names")
    patterns: int = Field(description="re: patterns")
    file: str


class StaffingUpdate(ApiModel):
    """New text of staffing_blacklist.txt: a line is a name, "re: <regex>" is a pattern, "#" is a comment."""
    text: str = Field(max_length=200_000)


class SettingsField(BaseModel):
    key: str
    label: str
    kind: Literal["bool", "int", "float", "str", "list"]
    value: bool | int | float | str | list[str]


class SettingsSection(BaseModel):
    key: str
    label: str
    toml: str = Field(description="The section as in the file, with comments; '' — no section, defaults apply")


class SearchSettings(BaseModel):
    file: str = Field(description="Where it was read from: settings.toml or the example")
    fields: list[SettingsField]
    sections: list[SettingsSection]


class SettingsFieldsUpdate(ApiModel):
    """Simple settings.toml keys: {key: value}; lists as strings."""
    values: dict[str, bool | int | float | str | list[str]] = Field(min_length=1)


class SettingsSectionUpdate(ApiModel):
    """A settings.toml section as a TOML fragment ([boards] …); empty — the section is removed."""
    toml: str = Field(max_length=200_000)


# --- Google Calendar ------------------------------------------------------------------------------------------------

class CalendarStatus(BaseModel):
    """Whether the calendar is connected (state/gcal_token.json exists) and whether sign-in is possible (gmail_client.json)."""
    connected: bool
    can_login: bool


class CalendarRequest(EventRef):
    """An applications_manual.toml event to put in the calendar, and the edits from the preview."""
    minutes: int = Field(60, ge=5, le=480, description="Duration, minutes")
    summary: str = Field("", max_length=300, description="Title in the calendar; empty — \"Company: note\"")


class CalendarDraft(BaseModel):
    """What will be created in the calendar: the preview. No guests — Google sends no invitations."""
    key: str = Field(description="A private property of the jobhunter event: company|date as in the file|kind")
    summary: str
    description: str
    start: str = Field(description="ISO 8601 with a zone")
    end: str
    minutes: int
    local: str = Field(description="The time by this computer's clock, \"dd.mm hh:mm–hh:mm\"")
    utc: str = Field(description="The same time in UTC")
    past: bool = Field(description="The event is already over")
    existing: str = Field("", description="Link to this event in the calendar if it is already created")
    error: str = Field("", description="The calendar did not answer on the \"already created\" check")


class CalendarCreated(BaseModel):
    id: str
    link: str = Field(description="Link to the event in Google Calendar")


class UpcomingCall(BaseModel):
    when: str = Field(description="ISO 8601 with a zone")
    title: str
    company: str = Field(description="A company from Applications, if recognised")
    stage: str = Field(description="The stage by the words in the title (screening / live coding / final …); empty — not a stage")
    kind: str = Field(description="The kind of the file event; empty — the event is only from the calendar")
    date: str = Field(description="The event date as in the file (for the \"add to calendar\" button); empty — from the calendar")
    link: str = Field(description="Link to the event in Google Calendar")
    in_calendar: bool


class Upcoming(BaseModel):
    """Upcoming calls: your own future events from applications_manual.toml and call-like ones from the calendar."""
    connected: bool
    error: str
    days: int
    items: list[UpcomingCall]


class AgendaEvent(BaseModel):
    id: str
    title: str
    start: str = Field(description="ISO 8601 with a zone; for an all-day event — the date YYYY-MM-DD")
    end: str = Field(description="Like start; for an all-day event — the day after the last (as in Google)")
    all_day: bool
    location: str
    description: str = Field(description="The event description, up to 2000 characters")
    link: str = Field(description="Link to the event in Google Calendar")
    video: str = Field(description="Link to the video call (Meet, Zoom, Teams…); empty — none")
    status: str
    key: str = Field(description="A hunter mark: the event was created from Applications; empty — no")
    company: str = Field(description="A company from Applications or from \"@ Company\" in a stage; empty — not recognised")
    type: str = Field(description="stage — a hiring stage, task — a reminder, empty — other")
    stage: str = Field(description="The stage by the words in the title (screening / live coding / final …); empty — not a stage")
    label: str = Field(description="A short label: \"Company — stage\" or the title without emoji")


class AgendaPrep(BaseModel):
    """The nearest call of the copy and a link to the preparation for it."""
    company: str
    stage: str
    label: str
    start: str
    link: str = Field(description="/prep?company=…&stage=…[&url=…]")


class Agenda(BaseModel):
    """A copy of the main Google Calendar (state/gcal_events.json) for the window start…end."""
    connected: bool
    error: str = Field(description="Why it was not refreshed; the events are then from the previous copy")
    fetched: str = Field(description="When the copy was downloaded, ISO 8601; empty — never")
    start: str = Field(description="Start of the copy window, YYYY-MM-DD")
    end: str = Field(description="End of the copy window (exclusive), YYYY-MM-DD")
    items: list[AgendaEvent]
    prep: AgendaPrep | None = Field(description="The nearest call; null — none ahead")
