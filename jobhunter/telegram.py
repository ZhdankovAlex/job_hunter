"""Public Telegram channels through the web preview t.me/s/{channel} (no Telethon, no API)."""
import html
import logging
import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from . import config as c, filters, geo, language, progress, settings
from .http import FetchError, HttpClient
from .keys import company_key
from .models import parse_date
from .reasons import Mark
from .verify import ABROAD_OK_RX, ru_only

log = logging.getLogger(__name__)

B_OPEN, B_CLOSE = "\x01", "\x02"  # <b> borders in the post text

_MESSAGE_SPLIT = '<div class="tgme_widget_message_wrap'
_TEXT_RX = re.compile(r'<div class="tgme_widget_message_text js-message_text[^>]*>(.*?)</div>', re.S)
_EMOJI_RX = re.compile(r"<i class=\"emoji\"[^>]*>(?:<b>)?([^<]*)(?:</b>)?</i>")
_LINK_RX = re.compile(r'<a\s[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_HANDLE_RX = re.compile(r"(?<![\w/])@[A-Za-z][A-Za-z0-9_]{3,}")
_HASHTAG_RX = re.compile(r"#(\w+)")
_SALARY_RX = re.compile(
    r"(?:от|до|from|up to)?\s*[$€£]?\s*\d[\d\s.,]*(?:k|к)?\s*(?:[-–—]\s*[$€£]?\s*\d[\d\s.,]*(?:k|к)?)?\s*"
    r"(?:[$€£₽]|usd|eur|rsd|руб)",
    re.I,
)
_FORMAT_ONLY_RX = re.compile(
    r"remote|удал[её]н|hybrid|гибрид|офис|office|relocat|релокац|" + c.HOME_RX.pattern, re.I
)
_COMPANY_NAME_RX = re.compile(r"[A-Z][A-Za-z0-9 .&-]+")
_SALARY_WORD_RX = re.compile(r"зарплат|\bзп\b|вилк|salary|оклад|оплата|compensation|\bnet\b|gross", re.I)
_FIELD_EMOJI = "🏢📍💻📅🖥💰✈👉"
_REMOTE_CONTEXT_RX = re.compile(r"удал[её]н|remote|из любой точки мира|worldwide|anywhere", re.I)
_WORLDWIDE_CONTEXT_RX = re.compile(r"из любой точки мира|worldwide|anywhere|без привязки к стране", re.I)


_FORMAT_LABELS = [
    ("remote", re.compile(r"remote|удал[её]н", re.I)),
    ("hybrid", re.compile(r"hybrid|гибрид", re.I)),
    ("onsite", re.compile(r"on-?site|office|офис", re.I)),
]
_EXTRA_LABELS = [
    ("relocation support", re.compile(r"relocat|релокац", re.I)),
    ("visa", re.compile(r"\bvisa|\bвиз", re.I)),
]
_TAG_LABELS = {
    "remote": "remote", "hybrid": "hybrid", "office": "onsite", "onsite": "onsite",
    "relocation": "relocation support",
}


def _labels(table: Iterable[tuple[str, re.Pattern[str]]], *texts: str) -> list[str]:
    joined = " ".join(texts)
    return [name for name, rx in table if rx.search(joined)]


def _short_place(text: str, limit: int = 45) -> str:
    """Country/city without free text: cut at a bracket/dash, drop long ones."""
    text = re.split(r"[(—–·|]|\s-\s", text)[0].strip(" ,.)")
    if " " not in text and _labels(_FORMAT_LABELS, text):
        return ""  # "удаленно" / "Remote" is a format, not a place
    return text if len(text) <= limit else ""


def _join_location(parts: Iterable[str]) -> str:
    seen: set[str] = set()
    out: list[str] = []
    for part in filter(None, parts):
        if part.lower() not in seen and not any(part.lower() in s for s in seen):
            seen.add(part.lower())
            out.append(part)
    return ", ".join(out)


@dataclass
class TgJob:
    channel: str
    posted: datetime | None
    title: str
    company: str
    location: str  # location / format in one line
    salary: str
    url: str  # external link to the vacancy, if any
    contact: str  # @handle if there is no link
    post_url: str
    text: str = ""  # where to look for keywords
    label: str = ""
    marks: list[str] = field(default_factory=list)
    # filled in by the same checks as Job (same fields)
    applied_status: str = ""
    staffing: str = ""
    lang_required: bool = False
    is_new_today: bool = False
    relevance: int = 0
    reject: str = ""
    reject_code: str = ""
    reject_quote: str = ""
    manual_check: str = ""
    penalties: list[str] = field(default_factory=list)
    full_text: bool = True  # the post has the full vacancy text (not just a title or a summary)
    cv_have: list[str] = field(default_factory=list)
    cv_missing: list[str] = field(default_factory=list)
    cv_mismatch: list[str] = field(default_factory=list)
    cv_partial: list[str] = field(default_factory=list)
    cv_full: bool = False
    cv_pick: str = ""
    cv_fit: int = -1  # Fit % of the vacancy and the CV (cv_match.fit_percent); -1 — not computed
    grade: str = ""  # junior / middle / senior / lead — from the title or required experience (salary.grade)
    cv_file: str = ""  # PDF CV for the vacancy built automatically (cvgen.auto_build), path from the project root
    cv_core_have: list[str] = field(default_factory=list)
    cv_core_missing: list[str] = field(default_factory=list)
    cv_nice_have: list[str] = field(default_factory=list)
    cv_nice_missing: list[str] = field(default_factory=list)
    tier: int = 4
    industries: list[str] = field(default_factory=list)  # industries of the company (industry.classify)
    mismatch_lang: str = ""
    reloc_country: str = ""  # a TgJob does not go to 🌍, but verify may mark relocation in the text
    reloc_type: str = ""
    reloc_quote: str = ""
    salary_note: str = ""  # salary range: stated or estimated from the base (salary.py)
    levels_note: str = ""  # median for the vacancy country from levels.fyi (levels.py)
    levels_url: str = ""
    matched_skills: list[str] = field(default_factory=list)
    score_parts: list[Any] = field(default_factory=list)  # score terms: relevance.ScorePart (Profile.explain)
    history_marks: list[str] = field(default_factory=list)
    app_status: str = ""


# a channel post: (number, time, text HTML, forwarded from another channel)
Post = tuple[int, datetime, str, bool]
Parser = Callable[[str, int, datetime, str], list[TgJob]]
_NEVER = datetime.min.replace(tzinfo=UTC)  # a post without a date is older than any


def _to_text(raw: str) -> str:
    """Post HTML -> text; <b> is marked with B_OPEN/B_CLOSE, links stand as ⟦url⟧."""
    raw = re.sub(r"</?tg-emoji[^>]*>", "", raw)
    raw = _EMOJI_RX.sub(lambda m: m.group(1), raw)
    raw = _LINK_RX.sub(lambda m: f"{m.group(2)} ⟦{m.group(1)}⟧", raw)
    raw = re.sub(r"<br\s*/?>", "\n", raw)
    raw = re.sub(r"<b>", B_OPEN, raw)
    raw = re.sub(r"</b>", B_CLOSE, raw)
    raw = re.sub(r"<[^>]+>", "", raw)
    return html.unescape(raw).replace("\xa0", " ")


def _plain(text: str) -> str:
    text = re.sub(r"⟦[^⟧]*⟧", "", text)
    return text.replace(B_OPEN, "").replace(B_CLOSE, "").strip()


def _external_links(text: str) -> list[str]:
    return [u for u in re.findall(r"⟦([^⟧]*)⟧", text) if u.startswith("http") and "//t.me/" not in u]


def fetch_posts(http: HttpClient, channel: str, cutoff: datetime) -> list[Post]:
    """Channel posts not older than cutoff: [(post_id, datetime, html, forwarded)]."""
    posts: list[Post] = []
    before: str | None = None
    for _ in range(c.TELEGRAM_MAX_PAGES):
        r = http.get(f"https://t.me/s/{channel}", params={"before": before} if before else None)
        if r.status_code != 200:
            raise FetchError(f"t.me/s/{channel}: HTTP {r.status_code}")
        page: list[tuple[int, datetime | None, str, bool]] = []
        for chunk in r.text.split(_MESSAGE_SPLIT)[1:]:
            post = re.search(r'data-post="[^"/]+/(\d+)"', chunk)
            when = re.findall(r'<time datetime="([^"]+)" class="time"', chunk)
            texts = _TEXT_RX.findall(chunk)
            if post and when and texts:
                page.append((
                    int(post.group(1)), parse_date(when[-1]), texts[-1],
                    "tgme_widget_message_forwarded_from" in chunk,
                ))
        if not page:
            if not posts:
                raise FetchError(f"t.me/s/{channel}: no posts found (the channel is closed or the page layout changed)")
            break
        posts += [(i, d, t, f) for i, d, t, f in page if d and d >= cutoff]
        dates = [p[1] for p in page if p[1]]
        older = re.search(r'data-before="(\d+)"', r.text)
        # a page without dates ends the paging (min() over an empty list used to raise ValueError)
        if not older or not dates or min(dates) < cutoff:
            break
        before = older.group(1)
    return posts


def _vacancy_link(links: list[str]) -> str:
    """Link to the vacancy itself if it is among the post links; otherwise the first one."""
    for link in links:
        if re.search(r"vacanc|job|career|apply|position|hirify", link, re.I):
            return link
    return links[0] if links else ""


def parse_youritjob(channel: str, post_id: int, when: datetime, raw: str) -> list[TgJob]:
    """One post = one vacancy; the first bold line is 'Title, Company/format'."""
    text = _to_text(raw)
    head = re.match(rf"\s*{B_OPEN}(.*?){B_CLOSE}", text, re.S)
    if not head:
        return []
    lines = [l.strip() for l in _plain(head.group(1)).split("\n") if l.strip()]
    if not lines or "дайджест вакансий" in lines[0].lower():
        return []
    title, rest = lines[0].rstrip(","), ", ".join(lines[1:])
    if not rest and "," in title:
        title, rest = (p.strip() for p in title.split(",", 1))
    company, _, fmt = rest.rpartition(",") if "," in rest else (rest, "", "")
    if not fmt and _FORMAT_ONLY_RX.search(company):  # "QA Engineer, Remote" — no company
        company, fmt = "", company
    plain = _plain(text)
    if re.search(r"уборк", plain, re.I):  # not IT: cleaning jobs and the like
        return []
    tags = [t.lower() for t in _HASHTAG_RX.findall(plain)]
    if not tags and not c.TG_KEYWORD_RX.search(plain):
        return []
    # only short labels: place from the header, format, relocation/visa
    location = _join_location([
        _short_place(fmt, 30),
        *_labels(_FORMAT_LABELS + _EXTRA_LABELS, fmt),
        *(_TAG_LABELS[t] for t in tags if t in _TAG_LABELS),
        *(t.title() for t in tags if c.HOME_RX.fullmatch(t)),  # hashtag of the home country / city
    ])
    first_lines = [l.strip() for l in plain.split("\n") if l.strip()][:6]
    if not c.TG_ROLE_RX.search(title):
        # the first bold line is sometimes a banner ("This stack needs a Senior") — look for the title below
        for line in first_lines[1:]:
            if len(line) <= 90 and c.TG_ROLE_RX.search(line):
                title, _, employer = line.partition(" / В ")
                company = company or employer
                break
    if not location:
        # format on its own line under the header: "Lisbon | Office-based", "Remote"
        for line in first_lines[1:]:
            if len(line) <= 40 and _FORMAT_ONLY_RX.search(line):
                location = _join_location([_short_place(line, 30), *_labels(_FORMAT_LABELS + _EXTRA_LABELS, line)])
                break
    # salary range: first a line with an explicit pay word anywhere in the post, then an amount in the header
    from . import salary as salary_rules

    all_lines = plain.split("\n")
    salary = next(
        (l.strip()[:80] for l in all_lines if _SALARY_WORD_RX.search(l) and salary_rules.parse(l)), ""
    ) or next((m.group().strip() for l in all_lines[1:8] if (m := _SALARY_RX.search(l))), "")
    links = _external_links(text)
    handles = [h for h in _HANDLE_RX.findall(plain) if h.lower() != "@" + channel.lower()]
    return [TgJob(
        channel=channel, posted=when, title=title, company=company.strip() or "—",
        location=location, salary=salary, url=_vacancy_link(links),
        contact=handles[0] if handles else "", post_url=f"https://t.me/{channel}/{post_id}",
        text=plain,
    )]


def parse_af_job_board(channel: str, post_id: int, when: datetime, raw: str) -> list[TgJob]:
    """One post = a list of vacancies; blocks end with the line '👉 Apply'."""
    lines = [l.strip() for l in _to_text(raw).split("\n")]
    jobs, block, intro = [], [], None
    for line in lines:
        block.append(line)
        if "👉" not in line or not _external_links(line):
            continue
        fields: dict[str, str] = {}
        title_idx = None
        for i, l in enumerate(block):
            p = _plain(l)
            if p and p[0] in _FIELD_EMOJI:
                fields.setdefault(p[0], p[1:].lstrip("️").strip())
                if title_idx is None:
                    title_idx = next((k for k in range(i - 1, -1, -1) if _plain(block[k])), None)
        if title_idx is not None:
            if intro is None:
                intro = "\n".join(block[:title_idx])
            jobs.append((_plain(block[title_idx]), fields, _external_links(line)[0]))
        block = []
    if not jobs:
        return []  # a company story, a webinar and the like
    intro = intro or ""
    intro_plain = _plain(intro)
    # a company for the whole post ("AUTODOC сейчас активно нанимает") — the first bold text in the intro
    post_company = next(
        (b.strip() for b in re.findall(rf"{B_OPEN}(.*?){B_CLOSE}", intro)
         if _COMPANY_NAME_RX.fullmatch(b.strip())),
        "",
    )
    result = []
    for title, f, url in jobs:
        fmt = f.get("💻") or f.get("📅") or f.get("🖥") or ""
        place = f.get("📍", "")
        if not fmt and not place and _REMOTE_CONTEXT_RX.search(intro_plain):
            fmt = "remote"
            place = "Worldwide" if _WORLDWIDE_CONTEXT_RX.search(intro_plain) else ""
        location = _join_location([
            _short_place(place),
            *_labels(_FORMAT_LABELS, fmt),
            *_labels(_EXTRA_LABELS, f.get("✈", "")),
        ])
        company = f.get("🏢") or post_company or "—"
        result.append(TgJob(
            channel=channel, posted=when, title=title, company=company, location=location,
            salary=f.get("💰", "") if re.search(r"\d", f.get("💰", "")) else "", url=url, contact="", post_url=f"https://t.me/{channel}/{post_id}",
            text=f"{title} {company}",
        ))
    return result


def _ru_format(line: str) -> str:
    """'удалённо (можно за пределами РФ)', 'Москва (офис)' -> short location labels."""
    labels = _labels(_FORMAT_LABELS + _EXTRA_LABELS, line)
    if ABROAD_OK_RX.search(line):
        labels.append("worldwide")
    elif labels == ["remote"] and ru_only(line):
        labels.append("Russia")
    place = re.sub(
        r"\(.*?\)|\b(?:удал[её]нн?\w*|гибрид\w*|офис\w*|или|можно|полн\w*|график|на выбор|формат|работа)\b"
        r"|из любой точки мира|\bв\b",
        " ", line, flags=re.I,
    )
    place = re.sub(r"\s+", " ", place).strip(" ,.;:/+-")
    return _join_location([_short_place(place, 30) if place else "", *labels])


def parse_habr_digest(channel: str, post_id: int, when: datetime, raw: str) -> list[TgJob]:
    """@habr_career: a list post, one line = '<Title> в <Company> ⟦u.habr.com/…⟧. City. Format.'"""
    text = _to_text(raw)
    tags = " ".join(f"#{t}" for t in _HASHTAG_RX.findall(_plain(text)))
    jobs = []
    for line in text.split("\n"):
        m = re.match(r"\s*(.+?) в (.+?) ⟦(https?://u\.habr\.com/[^⟧]+)⟧\.?\s*(.*)", line)
        if not m:
            continue
        title, company, link, rest = (_plain(x).strip() for x in m.groups())
        fmt = " ".join([rest, "удалённо" if "#remote" in tags else ""])
        jobs.append(TgJob(
            channel=channel, posted=when, title=title, company=company, location=_ru_format(fmt) or rest[:40],
            salary="", url=link, contact="", post_url=f"https://t.me/{channel}/{post_id}",
            text=f"{title} {company} {rest} {tags}", full_text=False,
        ))
    return jobs


_ABROAD_REMOTE_RX = re.compile(r"\s*\(?\s*вне\s+(?:РФ|России)(?:\s+и\s+(?:РБ|Беларуси))?\s*\)?", re.I)


def parse_zarubezhom(channel: str, post_id: int, when: datetime, raw: str) -> list[TgJob]:
    """@zarubezhom_jobs: "**<Title> в <Company>**", "📍 place", "💎 requirements", link "Узнать подробнее … тут".

    Digests ("Дайджест вакансий…") are skipped: they only link to separate posts.
    """
    text = _to_text(raw)
    head = re.match(rf"\s*{B_OPEN}(.*?){B_CLOSE}", text, re.S)
    if not head:
        return []
    first = " ".join(_plain(head.group(1)).split())
    if re.search(r"дайджест|подборк", first, re.I) or " в " not in first:
        return []
    title, _, company = first.rpartition(" в ")
    plain = _plain(text)
    place = next((l.lstrip("📍 ").strip() for l in plain.split("\n") if l.strip().startswith("📍")), "")
    # "Remote (вне РФ и РБ)" — remote from anywhere except Russia and Belarus
    place = _ABROAD_REMOTE_RX.sub(", worldwide", place).strip(" ,")
    place = re.sub(r"(?i)удал[её]нн?о|удал[её]нка", "Remote", place)
    links = _external_links(text.split("Узнать подробнее", 1)[-1]) or _external_links(text)
    return [TgJob(
        channel=channel, posted=when, title=title.strip(), company=company.strip() or "—", location=place,
        salary="", url=links[0] if links else "", contact="", post_url=f"https://t.me/{channel}/{post_id}",
        text=plain, full_text=False,
    )]


def parse_relocatesme(channel: str, post_id: int, when: datetime, raw: str) -> list[TgJob]:
    """@relocatesme: posts of three kinds, ads without these signs are skipped.

    "**<Title> в <Company>**", "📍 place" — as in @zarubezhom_jobs;
    "**<Title>**", a format line, "Компания: X — description", "ЗП:" (salary), "Откликнуться: <link>";
    "**<Title>** ⟦link⟧", "Senior · #hybrid · Warsaw" — the company is not named.
    """
    text = _to_text(raw)
    if "📍" in text:
        return parse_zarubezhom(channel, post_id, when, raw)
    head = re.match(rf"\s*{B_OPEN}(.*?){B_CLOSE}", text, re.S)
    if not head:
        return []
    plain = _plain(text)
    lines = [l.strip() for l in plain.split("\n") if l.strip()]
    company = next((l.split(":", 1)[1].split(" — ")[0].strip() for l in lines if l.startswith("Компания:")), "")
    short = next((l for l in lines if " · " in l and "#" in l), "")
    if not company and not short:
        return []
    if company.lower() == "компания мечты":  # the channel's placeholder ("dream company") when the company is hidden
        company = ""
    if short:
        place = ", ".join(p.strip(" #") for p in short.split(" · ")[1:])
    else:
        place = _ru_format(re.sub(r"[()]", " ", lines[1]))
    pay = next((l.split(":", 1)[1].strip() for l in lines if l.startswith("ЗП:")), "")
    links = [u for u in _external_links(text) if "updatecv" not in u]
    return [TgJob(
        channel=channel, posted=when, title=" ".join(_plain(head.group(1)).split()), company=company or "—",
        location=place, salary=pay if _SALARY_RX.search(pay) else "", url=_vacancy_link(links), contact="",
        post_url=f"https://t.me/{channel}/{post_id}", text=plain, full_text=False,
    )]


def parse_jtbl(channel: str, post_id: int, when: datetime, raw: str) -> list[TgJob]:
    """@jtbl_vacancy: "**<Title> в <Industry>**", hashtags, "Требования:", "Локация: 📍…", "Контакт для отклика: @…".

    Posts do not name the company — the industry from the header is used instead ("Fintech", "Travel Tech").
    """
    text = _to_text(raw)
    head = re.match(rf"\s*{B_OPEN}(.*?){B_CLOSE}", text, re.S)
    if not head:
        return []
    first = " ".join(_plain(head.group(1)).split())
    title, sep, domain = first.rpartition(" в ")
    if not sep:
        title, domain = first, ""
    plain = _plain(text)
    place = next((l.split(":", 1)[1].strip(" 📍") for l in plain.split("\n") if l.strip().lower().startswith("локация")), "")
    place = re.sub(r"(?i)удал[её]нн?о", "Remote", place).replace("из любой точки мира", "worldwide").strip(" .")
    handles = [h for h in _HANDLE_RX.findall(plain) if h.lower() != "@" + channel.lower()]
    return [TgJob(
        channel=channel, posted=when, title=title.strip(), company=f"{domain} (company not named)" if domain else "—",
        location=place, salary="", url="", contact=handles[0] if handles else "",
        post_url=f"https://t.me/{channel}/{post_id}", text=plain,
    )]


_JOBS404_REMOTE_RX = re.compile(r"\b(?:fully\s+)?remote\b|удал[её]нн?о", re.I)
_JOBS404_ANYWHERE_RX = re.compile(r"из любой (?:точки мира|страны)|ограничений по странам[^.,]*нет", re.I)
_JOBS404_PAY_RX = re.compile(r"[$€£₽]|\b(?:pln|usd|eur|rsd|gbp)\b|\d\s*[kк]\b", re.I)  # a salary range, not a duration like «6+ месяцев»


def _jobs404_place(line: str) -> str:
    """«Удалённо, Португалия» -> «Remote, Португалия»; «Fully Remote, из любой страны» -> «Remote, worldwide»."""
    place = re.sub(r"из любой страны (ЕС|Европы)", r"\1", line, flags=re.I)  # one region, not worldwide
    place = _JOBS404_ANYWHERE_RX.sub("worldwide", place)
    remote = bool(_JOBS404_REMOTE_RX.search(place))
    parts = [p.strip(" .") for p in _JOBS404_REMOTE_RX.sub("", place).split(",") if p.strip(" .")]
    return ", ".join((["Remote"] if remote else []) + parts)


def _jobs404_digest(text: str) -> list[tuple[str, str, str, str]]:
    """Digest lines «• Title в Company ⟦link⟧ (country)» -> (title, company, link, country).

    Parsed with string operations, no regex: «• x в x в …» without a link made it backtrack for minutes.
    """
    items = []
    for line in text.split("\n"):
        line = line.strip()
        head, sep, rest = line.partition("⟦")
        url, closed, tail = rest.partition("⟧")
        if not line.startswith("•") or not sep or not closed or not url.startswith("http"):
            continue
        title, sep, company = head.lstrip("• ").rpartition(" в ")
        place = tail.strip()
        place = place[1:-1].strip() if place.startswith("(") and place.endswith(")") else ""
        if sep and title.strip():
            items.append((title.strip(), company.strip().rstrip(" ⟶→>»-–—"), url, place))
    return items


def parse_jobs404(channel: str, post_id: int, when: datetime, raw: str) -> list[TgJob]:
    """@jobs404: «Title в Company», a line «Format, countries. Salary or terms», «Требования:», «Стек:»,
    «Откликнуться тут ⟦link⟧».

    Digests («Подборка свежих REMOTE-вакансий…») — one vacancy per line «• Title в Company ⟦link⟧ (country)».
    Posts without an «Откликнуться» (apply) link — ads of the channel and of services — are skipped.
    """
    text = _to_text(raw)
    plain = _plain(text)
    lines = [line.strip() for line in plain.split("\n") if line.strip()]
    post_url = f"https://t.me/{channel}/{post_id}"
    if not lines:
        return []
    if re.match(r"подборк|дайджест", lines[0], re.I):
        return [TgJob(
            channel=channel, posted=when, title=title, company=company,
            location=", ".join(["Remote", *([place] if place else [])]), salary="", url=url, contact="",
            post_url=post_url, text=f"{title} в {company}", full_text=False,
        ) for title, company, url, place in _jobs404_digest(text)]
    title, sep, company = lines[0].rpartition(" в ")
    apply = _external_links(text.split("Откликнуться", 1)[1]) if "Откликнуться" in text else []
    if not sep or len(lines) < 2 or not apply:
        return []
    where, _, terms = lines[1].partition(". ")
    labels = ["hybrid"] if re.search(r"гибрид|hybrid", terms, re.I) else (
        ["onsite"] if re.search(r"офис|on-?site", terms, re.I) else [])
    fork = next((line.split(":", 1)[1].strip() for line in lines if line.lower().startswith("вилка:")), "")
    pay = terms.strip(" .") if _JOBS404_PAY_RX.search(terms) else fork
    return [TgJob(
        channel=channel, posted=when, title=title.strip(), company=company.strip(),
        location=", ".join(filter(None, [_jobs404_place(where), *labels])), salary=pay, url=apply[0], contact="",
        post_url=post_url, text=plain,
    )]


def parse_career_sports(channel: str, post_id: int, when: datetime, raw: str) -> list[TgJob]:
    """@career_sports (the Sports.ru channel): '**<Title>** ⟦link⟧', then '📍 format' and '🔵 level'."""
    jobs = parse_youritjob(channel, post_id, when, raw)
    for job in jobs:
        job.company = "Sports.ru"
        place = next((l.lstrip("📍 ").strip() for l in job.text.split("\n") if l.startswith("📍")), "")
        if place:
            job.location = _ru_format(place.replace("На выбор:", ""))
    return jobs


def parse_job_python(channel: str, post_id: int, when: datetime, raw: str) -> list[TgJob]:
    """@job_python: a hashtag line, then bold 'Company' and 'Title', 'Формат работы: …' (work format)."""
    text = _to_text(raw)
    plain = _plain(text)
    bolds = [_plain(b) for b in re.findall(rf"{B_OPEN}(.*?){B_CLOSE}", text, re.S)]
    bolds = [b for b in bolds if b and not b.startswith("☑")]
    if len(bolds) < 2:
        return []
    company, title = bolds[0], bolds[1]
    fmt = next((l.split(":", 1)[1].strip() for l in plain.split("\n") if l.lower().startswith("формат работы:")), "")
    from . import salary as salary_rules

    lines = plain.split("\n")
    salary = next((l.strip()[:80] for l in lines[:8] if salary_rules.parse(l)), "")
    return [TgJob(
        channel=channel, posted=when, title=title, company=company, location=_ru_format(fmt), salary=salary,
        url=_vacancy_link([u for u in _external_links(text.split(title, 1)[-1]) if channel not in u]),
        contact="",
        post_url=f"https://t.me/{channel}/{post_id}", text=plain,
    )]


def parse_pythonrabota(channel: str, post_id: int, when: datetime, raw: str) -> list[TgJob]:
    """@pythonrabota: '**<Title>** | Смотреть вакансию ⟦telegra.ph⟧', then 'Формат:', 'Компания:', 'ЗП:'.

    The full text is on telegra.ph — collect() fetches it (fill_telegraph).
    """
    text = _to_text(raw)
    head = re.match(rf"\s*{B_OPEN}(.*?){B_CLOSE}", text, re.S)
    page = next((u for u in _external_links(text) if "telegra.ph/" in u), "")
    if not head or not page:
        return []
    plain = _plain(text)
    fields: dict[str, str] = {}
    for line in plain.split("\n"):
        key, sep, value = line.partition(":")
        if sep and len(key) < 15:
            fields[key.strip().lower()] = value.strip()
    handles = [h for h in _HANDLE_RX.findall(plain) if h.lower() != "@" + channel.lower()]
    return [TgJob(
        channel=channel, posted=when, title=_plain(head.group(1)), company=fields.get("компания") or "—",
        location=_ru_format(fields.get("формат", "")), salary=fields.get("зп", ""), url=page,
        contact=handles[0] if handles else "", post_url=f"https://t.me/{channel}/{post_id}", text=plain,
        full_text=False,
    )]


def _telegraph_text(node: str | dict[str, Any]) -> str:
    if isinstance(node, str):
        return node
    inner = "".join(_telegraph_text(n) for n in node.get("children", []))
    return inner + "\n" if node.get("tag") in {"p", "li", "h3", "h4", "br", "blockquote"} else inner


def fill_telegraph(http: HttpClient, job: TgJob) -> None:
    """Full vacancy text from a telegra.ph page (public getPage API); refines the location."""
    path = job.url.split("telegra.ph/", 1)[1].split("?")[0]
    try:
        r = http.get(f"https://api.telegra.ph/getPage/{path}", params={"return_content": "true"})
        content = r.json().get("result", {}).get("content", [])
    except (FetchError, ValueError) as e:
        log.warning("telegra.ph %s: %s", path, e)
        return
    body = "".join(_telegraph_text(n) for n in content).strip()
    if not body:
        return
    job.text, job.full_text = f"{job.title}\n{body}", True
    place = next((l.split(":", 1)[1].strip() for l in body.split("\n") if l.lower().startswith("локация:")), "")
    if place:
        place = re.sub(r"(?i)удал[её]нно", "Remote", place)
        job.location = _join_location([place[:60], *(x for x in job.location.split(", ") if x not in place)])


def parse_offer_inside(channel: str, post_id: int, when: datetime, raw: str) -> list[TgJob]:
    """@JobOfferInside: '<Title> ⟦link to the ATS⟧ в <Company>', then a location line and a summary."""
    text = _to_text(raw)
    plain = _plain(text)
    lines = [l.strip() for l in plain.split("\n") if l.strip()]
    links = _external_links(text)
    if not lines or not links or " в " not in lines[0] or re.search(r"подборка|premium", lines[0], re.I):
        return []
    title, _, company = lines[0].rpartition(" в ")
    place = next((l.lstrip("🤩 ").strip() for l in lines[1:4] if l.startswith("🤩")), "")
    place = re.sub(r"(?i)где угодно", "Remote, Worldwide", place)
    place = re.sub(r"(?i)удал[её]нно", "Remote", place)
    place = re.sub(r"(?i)гибрид", "hybrid", place)
    return [TgJob(
        channel=channel, posted=when, title=title.strip(), company=company.strip() or "—",
        location=place, salary="", url=links[0], contact="",
        post_url=f"https://t.me/{channel}/{post_id}", text=plain, full_text=False,
    )]


def _field(plain: str, *names: str) -> str:
    """Value of a line "🏢 Компания: …" / "Формат: …": the first of names, without a leading emoji."""
    for line in plain.split("\n"):
        key, sep, value = line.partition(":")
        if sep and re.sub(r"^\W+", "", key).strip().lower() in names:
            return value.strip()
    return ""


def parse_hiddengurus(channel: str, post_id: int, when: datetime, raw: str) -> list[TgJob]:
    """@hiddengurus: "**<Title>**", "🏢 Компания:", "💰 ЗП:", "🌍 Формат:", "📩 Отклик: @…".

    Posts without a "Компания:" (company) line (articles about finance etc.) are skipped.
    """
    text = _to_text(raw)
    head = re.match(rf"\s*{B_OPEN}(.*?){B_CLOSE}", text, re.S)
    plain = _plain(text)
    company = _field(plain, "компания")
    if not head or not company:
        return []
    pay = _field(plain, "зп", "зарплата")
    handles = [h for h in _HANDLE_RX.findall(plain) if h.lower() != "@" + channel.lower()]
    links = _external_links(text)
    return [TgJob(
        channel=channel, posted=when, title=" ".join(_plain(head.group(1)).split()), company=company,
        # "Удалённо (РФ)": _ru_format drops brackets, so the country is kept as a word
        location=_ru_format(re.sub(r"\((?:РФ|RU)\)", "Russia", _field(plain, "формат"))),
        salary=pay if _SALARY_RX.search(pay) else "",
        url=_vacancy_link(links), contact=handles[0] if handles else "",
        post_url=f"https://t.me/{channel}/{post_id}", text=plain,
    )]


def parse_opento(channel: str, post_id: int, when: datetime, raw: str) -> list[TgJob]:
    """@opento_dev: "**<Title> / <Company>**", the next line is the location (and salary).

    A digest is several such pairs in one post, each with a link to wantapply.com.
    """
    text = _to_text(raw)
    lines = text.split("\n")
    jobs = []
    for i, line in enumerate(lines):
        # the company is after the last " / ": a title can contain "Middle+ / Senior"
        m = re.match(rf"\s*{B_OPEN}(.+) / (.+?){B_CLOSE}\s*(?:⟦([^⟧]+)⟧)?", line)
        if not m:
            continue
        title, company = (" ".join(_plain(x).replace("⚡️", "").split()) for x in m.groups()[:2])
        place = _plain(lines[i + 1]) if i + 1 < len(lines) else ""
        pay_rx = r"(?:salary:\s*)?(?:от\s*)?(?:[$€]\s?\d[\d.,]*|\d[\d\s.,]*\s*(?:\$|€|usd|eur))"
        pay = re.search(rf"{pay_rx}(?:\s*-\s*{pay_rx})?", place, re.I)
        place = re.sub(rf"(?i)salary:.*|{pay_rx}.*", "", place).strip(" .,")
        # digest links come escaped twice ("&amp;utm_…")
        link = html.unescape(m.group(3) or _vacancy_link(_external_links(text)))
        digest = sum(bool(re.match(rf"\s*{B_OPEN}.+ / ", l)) for l in lines) > 1
        jobs.append(TgJob(
            channel=channel, posted=when, title=title, company=company, location=place,
            salary=pay.group(0).strip(" .") if pay else "", url=link or "", contact="",
            post_url=f"https://t.me/{channel}/{post_id}",
            text=f"{title} {company} {place}" if digest else _plain(text), full_text=not digest,
        ))
    return jobs



_CY_PLACE_RX = re.compile(
    r"cyprus|кипр|limassol|лимасс?ол|paphos|пафос|nicosia|никоси|larnaca|ларнак", re.I
)
_CY_PREFIX_RX = re.compile(r"^(?:ищем|ищу|job opening|we'?re looking for(?: an?)?|we are looking for(?: an?)?|we are hiring|we'?re hiring|hiring|вакансия|vacancy)\b\s*:?\s*", re.I)
# a requirement or description line, not a title: «Proficiency in Python», «3+ years …»
_CY_PROSE_RX = re.compile(r"^[a-zа-яё\d•▪·-]|(?i:experience|опыт|years|proficien|знани|умени|looking for|ищем)")
_CY_COMPANY_RX = re.compile(r"\b(?:LTD|LIMITED|LLC|INC|GmbH)\b", re.I)
_CY_PLACE_NOISE_RX = re.compile(r"\b(?:office|in|or|on-?site|remote|hybrid|full-?time|only)\b", re.I)


def parse_cyithr(channel: str, post_id: int, when: datetime, raw: str) -> list[TgJob]:
    """@cyithr (vacancies in Cyprus): free format.

    A line of hashtags, then the title as the first line («Title в Company», «Title — Cyprus | Remote»,
    «Ищем … на Кипр (гибрид)») or as fields «Должность/Позиция:», «Компания:», «Локация:»; the place may also
    be a «📍 …» line. In a post with several vacancies the first one is taken.
    """
    text = _to_text(raw)
    plain = _plain(text)
    tags = [t.lower() for t in _HASHTAG_RX.findall(plain)]
    lines = [l.strip() for l in plain.split("\n") if l.strip() and not re.fullmatch(r"(?:#\w+[\s,]*)+", l.strip())]
    if not lines:
        return []
    company = _field(plain, "компания", "company").strip(" ;.")
    title = _field(plain, "должность", "позиция", "position", "role", "вакансия").strip(" ;.")
    tail = ""
    if not title:
        # 𝗙𝘂𝗹𝗹-𝗦𝘁𝗮𝗰𝗸 etc. -> plain letters; drop emoji and «Ищем» at the start
        title = _CY_PREFIX_RX.sub("", re.sub(r"^[\W_]+", "", unicodedata.normalize("NFKC", lines[0]).replace("#", "")))
        if len(title) > 90:  # the first line is an intro; look for the title in the short lines below
            title = next(
                (l for l in (re.sub(r"^[^\w•▪·-]+", "", unicodedata.normalize("NFKC", x)) for x in lines[1:8])
                 if len(l) <= 60 and c.TG_ROLE_RX.search(l) and not _CY_PROSE_RX.search(l)),
                title,
            )
        parts = re.split(r"\s+[—–|]\s+", title, maxsplit=1)
        head, tail = parts[0], parts[1] if len(parts) > 1 else ""
        m = re.match(r"(.+?)\s+на\s+(.+)$", head)  # «Product Engineer на Кипр (гибрид)»
        if m:
            head, tail = m.group(1), f"{m.group(2)} {tail}".strip()
        m = re.match(r"(.+?)\s+(?:в|at)\s+([A-ZА-ЯЁ][\w .&-]{1,40})$", head)  # «Head of Payments в Acme»
        if m and not company:
            head, company = m.group(1), m.group(2).strip()
        title = head.strip(" ,.;:")
    place = _field(plain, "локация", "location") or next(
        (re.sub(r"^📍\s*", "", l) for l in lines[:10] if l.startswith("📍")), ""
    )
    first, bar, rest = place.partition("|")
    if bar and _CY_COMPANY_RX.search(first):  # «📍 ACME LIMITED | Лимассол, Кипр | Офис»
        company, place = company or first.strip(), rest
    left = _CY_PLACE_NOISE_RX.sub("", _CY_PLACE_RX.sub("", re.sub(r"\(.*?\)", "", place)))
    left = re.sub(r"[\s,/|]+", " ", left).strip()
    fmt = " ".join([_field(plain, "формат", "format"), *(l for l in lines[:10] if l.startswith("💻"))])
    cyprus = bool(_CY_PLACE_RX.search(f"{place} {tail} {' '.join(tags)}"))
    location = _join_location([
        "Cyprus" if cyprus else "",
        # what is left of the place: names only (Poland Georgia), not «ready to relocate» or «1. QA …»
        _short_place(left, 40) if re.fullmatch(r"[A-ZА-ЯЁ][\w-]*(?: [A-ZА-ЯЁ][\w-]*)*", left) else "",
        *_labels(_FORMAT_LABELS + _EXTRA_LABELS, place, fmt, tail),
        *(_TAG_LABELS[t] for t in tags if t in _TAG_LABELS),
    ])
    from . import salary as salary_rules

    salary = next((l[:80] for l in lines[:25] if _SALARY_WORD_RX.search(l) and salary_rules.parse(l)), "") or next(
        (m.group().strip() for l in lines[:8] if (m := _SALARY_RX.search(l))), ""
    )
    handles = [h for h in _HANDLE_RX.findall(plain) if h.lower() != "@" + channel.lower()]
    return [TgJob(
        channel=channel, posted=when, title=" ".join(title.split()), company=company or "—",
        location=location, salary=salary, url=_vacancy_link(_external_links(text)),
        contact=handles[0] if handles else "", post_url=f"https://t.me/{channel}/{post_id}", text=plain,
    )]


# --- free-format channels: @deffic_vacancies, @vibecodingjob, @jobscode ---
# a field glued to the title: «Fullstack Developer (Python)Компания: Acme»
_FF_GLUED_RX = re.compile(r"(?<=\S)(?=(?:Компания|Формат(?: работы)?|Локация|Зарплата|Занятость|ЗП):)")
_FF_PREFIX_RX = re.compile(
    r"^(?:вакансия|vacancy|job\s+opening|открыта\s+вакансия|we['’]?re\s+hiring|we\s+are\s+hiring|hiring"
    r"|we['’]?re\s+looking\s+for(?:\s+an?)?|we\s+are\s+looking\s+for(?:\s+an?)?|ищем|ищу)\b[\s:–—-]*",
    re.I,
)
# «🔆Должность - Разработчик Python» — a field with a dash instead of a colon
_FF_DASH_FIELD_RX = re.compile(
    r"^\W*(должность|вакансия|позиция|компания|локация|формат(?: работы)?|зарплата)\s+[-–—]\s+(.+)", re.I
)
# the tail of the phrase after the title: «Senior DevOps Engineer to join an international…», «SRE в российскую компанию»
_FF_TAIL_RX = re.compile(r"\s+(?:to join|to work|for (?:a|an|our)|в команду|в компанию|который|которая|в [а-яё]).*$")
_FF_AT_COMPANY_RX = re.compile(r"(.+?)\s+(?:в|at)\s+[«\"]?([A-ZА-ЯЁ][\w .&-]{1,40}?)[»\"]?$")
_FF_TITLE_KEYS = ("вакансия", "должность", "позиция", "position", "role", "роль")
_FF_PLACE_KEYS = ("локация", "location", "формат", "формат работы", "work format", "format", "город")
_FF_FORMAT_LINE_RX = re.compile(r"формат|format|удал[её]н|remote|гибрид|hybrid|релокац|relocat", re.I)
_FF_TAG_LABELS = {
    "удаленка": "remote", "удалёнка": "remote", "remote": "remote", "гибрид": "hybrid",
    "relocation": "relocation support", "релокация": "relocation support",
}
_FF_RESUME_TAGS = {"резюме", "ищуработу", "resume", "cv", "lookingforjob"}


def _ff_fields(lines: list[str]) -> dict[str, str]:
    """«Key: value» fields and headings without a value («💼 Вакансия», the title on the next line)."""
    fields: dict[str, str] = {}
    for i, line in enumerate(lines):
        dash = _FF_DASH_FIELD_RX.match(line)
        if dash:
            fields.setdefault(dash.group(1).lower(), dash.group(2).strip())
            continue
        key, sep, value = line.partition(":")
        key = re.sub(r"^\W+", "", key).strip().lower()
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if sep and value.strip() and len(key) <= 20:
            fields.setdefault(key, value.strip())
        elif not sep and key == "компания и роль" and nxt:
            # «Acme — Старший разработчик Python» in one line, or company and title on two lines
            company, one_line, role = re.sub(r"^[-–•\s]+", "", nxt).partition(" — ")
            fields.setdefault("компания", company.strip())
            if one_line or i + 2 < len(lines):
                fields.setdefault("вакансия", role.strip() if one_line else lines[i + 2])
        elif not value.strip() and key in (*_FF_TITLE_KEYS, *_FF_PLACE_KEYS, "компания", "зарплата") and nxt:
            fields.setdefault(key, nxt)
    return fields


_FF_EN_FORMAT_RX = re.compile(
    r"\b(?:fully\s+)?(?:remote|hybrid|office|on-?site|full[- ]time|part[- ]time|time\s*zones?)\b", re.I
)


def _ff_place(place: str) -> str:
    """«Remote (UTC+2 to UTC+4) time zones», «гибрид (Лимассол)» -> labels and the place without format words."""
    return _join_location([_ru_format(_FF_EN_FORMAT_RX.sub(" ", place)), *_labels(_FORMAT_LABELS + _EXTRA_LABELS, place)])


def _ff_title(line: str) -> str:
    line = re.sub(r"^[\W_]+", "", unicodedata.normalize("NFKC", line))
    return _FF_PREFIX_RX.sub("", line).strip(" .,;:")


def parse_freeform(channel: str, post_id: int, when: datetime, raw: str) -> list[TgJob]:
    """Free-form recruiter posts: a line of hashtags, the title in one of the first lines
    («🔥Senior Python Developer», «We’re Hiring: …», «Python Developer в «Acme»») or in a «Вакансия:» field;
    company and place from the fields «Компания:», «Локация:», «Формат работы:», «📍 …»; the work format also
    from hashtags (#удаленка, #relocation) and from lines about the format in the text.
    """
    text = _to_text(raw)
    plain = _FF_GLUED_RX.sub("\n", _plain(text))
    tags = [t.lower() for t in _HASHTAG_RX.findall(plain)]
    if _FF_RESUME_TAGS & set(tags):
        return []
    lines = [l.strip() for l in plain.split("\n") if l.strip() and not re.fullmatch(r"(?:#\w+[\s,]*)+", l.strip())]
    fields = _ff_fields(lines[:30])
    title = next((_ff_title(fields[k]) for k in _FF_TITLE_KEYS if fields.get(k)), "")
    if not title or not c.TG_ROLE_RX.search(title):
        title = next(
            (t for t in (_ff_title(l) for l in lines[:8]) if len(t) <= 110 and c.TG_ROLE_RX.search(t)), ""
        )
    if not title:
        return []
    parts = re.split(r"\s+[—–·|]\s+", title, maxsplit=1)  # «DevOps Engineer · Remote», «QA — Globex»
    head, tail = parts[0], parts[1] if len(parts) > 1 else ""
    company = fields.get("компания") or fields.get("company") or ""
    m = _FF_AT_COMPANY_RX.match(head)
    if m and not re.match(r"[а-яё]", m.group(2)):
        head, company = m.group(1), company or m.group(2)
    head = _FF_TAIL_RX.sub("", head).strip(" .,;:")
    if tail and not company and not _FORMAT_ONLY_RX.search(tail) and len(tail) <= 40:
        company, tail = tail, ""
    if tail and company and tail.strip(" .").lower() in company.lower():
        tail = ""  # «Senior Python Developer — Acme.» together with «Компания: Acme»
    places = [fields[k] for k in _FF_PLACE_KEYS if fields.get(k)]
    # «📍 Лимассол · Ереван | гибрид»; a «📍 Формат работы» heading and a «📍 Локация: …» field
    places += [l.lstrip("📍 ") for l in lines[:12] if l.startswith("📍") and ":" not in l
               and re.sub(r"^\W+", "", l).strip().lower() not in _FF_PLACE_KEYS]
    if tail:
        places.append(tail)
    # the format in the body: «Полностью удалённый формат работы», «Work format: Remote (UTC+2…)»
    body_fmt = [l for l in lines[:40] if len(l) <= 300 and _FF_FORMAT_LINE_RX.search(l)]
    location = _join_location([
        *(_ff_place(p) for p in places[:3]),
        *_labels(_FORMAT_LABELS + _EXTRA_LABELS, *body_fmt),
        *(_FF_TAG_LABELS[t] for t in tags if t in _FF_TAG_LABELS),
    ])
    from . import salary as salary_rules

    pay = fields.get("зарплата") or fields.get("зп") or fields.get("з/п") or ""
    salary = pay[:80] if pay and salary_rules.parse(pay) else next(
        (l[:80] for l in lines[:30] if _SALARY_WORD_RX.search(l) and salary_rules.parse(l)), ""
    )
    handles = [h for h in _HANDLE_RX.findall(plain) if h.lower() != "@" + channel.lower()]
    return [TgJob(
        channel=channel, posted=when, title=" ".join(head.split()), company=company.strip(" «»\"") or "—",
        location=location, salary=salary, url=_vacancy_link(_external_links(text)),
        contact=handles[0] if handles else "", post_url=f"https://t.me/{channel}/{post_id}", text=plain,
    )]


# --- @vibejobsru: auto-posts from vibejobs.ru ---
VIBEJOBS_JOB_RX = re.compile(r"https://vibejobs\.ru/jobs/[\w-]+")
_VJ_FACT_RX = re.compile(r"<small>(Формат|Локация)</small>\s*<b>([^<]{1,80})</b>")


def _vibejobs_place(place: str) -> str:
    """«Удаленка - Онлайн», «Гибрид - Тбилиси», «Canada (Remote)», «Anywhere», «Не указано»
    -> location labels."""
    labels = _labels(_FORMAT_LABELS, place)
    if re.search(r"anywhere|worldwide|любой точки", place, re.I):
        labels += ["remote", "worldwide"]
    rest = re.sub(r"(?i)не указан\w*|удал[её]нк?а?|гибрид|офис|онлайн|remote|anywhere|worldwide|\(\s*\)", " ", place)
    rest = re.sub(r"\s+", " ", rest).strip(" -,()")
    return _join_location([rest if len(rest) <= 60 else "", *labels])


def parse_vibejobs(channel: str, post_id: int, when: datetime, raw: str) -> list[TgJob]:
    """@vibejobsru: «**Title**», «🏢 Company», «💰 Salary», «📍 Place», a truncated description
    and a link to vibejobs.ru, which has the full text (fill_vibejobs)."""
    text = _to_text(raw)
    head = re.match(rf"\s*{B_OPEN}(.*?){B_CLOSE}", text, re.S)
    plain = _plain(text)
    link = VIBEJOBS_JOB_RX.search(raw)
    if not head or not link:
        return []
    pick = {e: next((l.split(e, 1)[1].strip() for l in plain.split("\n") if l.startswith(e)), "") for e in "🏢💰📍"}
    pay = pick["💰"]
    amount = re.match(r"\d[\d\s]*", pay)
    # «481 300–574 300 $» is a yearly or wrong dollar range: keep it out of the salary base
    if re.search(r"[$€]", pay) and amount and int(re.sub(r"\D", "", amount.group())) >= 100_000:
        pay = ""
    return [TgJob(
        channel=channel, posted=when, title=" ".join(_plain(head.group(1)).split()), company=pick["🏢"] or "—",
        location=_vibejobs_place(pick["📍"]), salary=pay, url=link.group(), contact="",
        post_url=f"https://t.me/{channel}/{post_id}", text=plain, full_text=False,
    )]


def fill_vibejobs(http: HttpClient, job: TgJob) -> None:
    """Full text from the vibejobs.ru page (JSON-LD JobPosting); remote by jobLocationType."""
    from .models import html_to_text
    from .sites import _jsonld

    try:
        r = http.get(job.url)
    except FetchError as e:
        log.warning("vibejobs %s: %s", job.url, e)
        return
    posting = _jsonld(r.text, "JobPosting") if r.status_code == 200 else {}
    body = html_to_text(posting.get("description") or "").strip()
    if not body:
        return
    job.text, job.full_text = f"{job.title}\n{body}", True
    # the facts block: <small>Формат</small><b>Офис</b> … <small>Локация</small><b>Дубай, ОАЭ</b>
    facts = {k.lower(): v.strip() for k, v in _VJ_FACT_RX.findall(r.text)}
    remote = "remote" if posting.get("jobLocationType") == "TELECOMMUTE" else ""
    place = _vibejobs_place(f"{facts.get('формат', '')} {facts.get('локация', '')}".strip())
    job.location = _join_location([remote, place, *job.location.split(", ")])
    if job.company == "—":
        job.company = (posting.get("hiringOrganization") or {}).get("name") or "—"


PARSERS: dict[str, Parser] = {
    "youritjob": parse_youritjob, "af_job_board": parse_af_job_board, "JobOfferInside": parse_offer_inside,
    "job_python": parse_job_python, "pythonrabota": parse_pythonrabota, "habr_career": parse_habr_digest,
    "career_sports": parse_career_sports,
    "zarubezhom_jobs": parse_zarubezhom,
    "relocatesme": parse_relocatesme,
    "jtbl_vacancy": parse_jtbl,
    "hiddengurus": parse_hiddengurus,
    "dev_connectablejobs": parse_zarubezhom,
    "opento_dev": parse_opento,
    "cyithr": parse_cyithr,
    "jobs404": parse_jobs404,
    "deffic_vacancies": parse_freeform,
    "vibecodingjob": parse_freeform,
    "jobscode": parse_freeform,
    "vibejobsru": parse_vibejobs,
}
SHORT_POST_CHANNELS = {"af_job_board", "choicy_work", "JobOfferInside", "habr_career"}  # posts lack the full text
# channels where vacancies are reposts from company channels: forwarded posts are not skipped
FORWARDS_OK_CHANNELS = {"zarubezhom_jobs"}
SALARY_POSTS: list[TgJob] = []  # all parsed posts with a stated salary — the base for range estimates


def classify(job: TgJob) -> bool:
    """Sets the label; False — the vacancy is not shown."""
    if not filters.role_ok(job.title, job.text) or c.TG_EXCLUDE_RX.search(job.title):
        return False
    if not filters.full_time(job.title, "", job.text) or filters.residency_blocked(job.text, job.location):
        return False
    if settings.get().filters.hide_russia_only and ru_only(f"{job.location}\n{job.text}"):
        return False  # remote from Russia only
    if not c.PYTHON_RX.search(job.title):
        other = next((name for name, rx in c.TITLE_LANGS.items() if rx.search(job.title)), "")
        if other:
            job.marks.append(Mark.PYTHON_NOT_PRIMARY.detail(other))
    lang_marks, job.lang_required = language.analyze(job.title, job.text)
    job.marks += lang_marks
    if company_key(job.company) in geo.rules().referral_companies:
        job.marks.append("🤝 referral possible")
    loc = job.location
    home = bool(c.HOME_RX.search(loc))
    remote = bool(c.REMOTE_RX.search(loc))
    if not remote and not home:
        # an office in another country fits only if the employer pays for the move
        if settings.get().relocation_enabled and (geo.relocation_quote(job.text) or "relocation support" in loc):
            job.label = "🌍 office in another country, the employer helps with relocation"
            job.reloc_type = geo.RELOCATION  # verify.check does not treat the office as a reason to reject
            return True
        if settings.get().relocation_enabled and re.search(r"hybrid|гибрид", loc, re.I):
            job.label = "❓ hybrid in another country — relocation needed"
            return True
        return False  # onsite / hybrid in another country without help with the move
    if home or c.BROAD_RX.search(loc):
        if not remote:
            job.label = f"✅ {c.HOME_COUNTRY} (not remote)"
        else:
            job.label = f"✅ remote + {c.HOME_COUNTRY} or worldwide/EU" if c.HOME_COUNTRY else "✅ remote worldwide/EU"
    elif c.LOCATION_NOISE_RX.sub("", c.REMOTE_RX.sub("", re.sub(r"#\w+|удал[её]нн?[а-яё]*", "", loc, flags=re.I))):
        if not settings.get().country_bound_remote:
            return False
        job.label = "❓ remote, tied to another country"
    else:
        job.label = "❓ remote, region not stated"
    return True


def _check_aggregator_link(http: HttpClient, job: TgJob) -> None:
    job.marks.append("⚠️ via an aggregator — check that the vacancy is still open")
    try:
        status = http.get(job.url).status_code
    except FetchError as e:
        log.warning("telegram: could not check the link %s: %s", job.url, e)
        job.marks.append("link not checked")
        return
    job.marks.append("link opens" if status == 200 else f"❌ link does not open (HTTP {status})")


def collect(http: HttpClient) -> tuple[list[TgJob], list[str]]:
    """-> (vacancies, list of channels that could not be read)."""
    cutoff = datetime.now(UTC) - timedelta(days=settings.get().telegram.max_age_days)
    jobs: dict[tuple[str, str], TgJob] = {}
    failed: list[str] = []
    for channel in settings.get().telegram.channels:
        if progress.skip_requested():  # the "Skip" button: the channels already read go on
            break
        progress.item_started(f"@{channel}")
        parser = PARSERS.get(channel, parse_youritjob)
        try:
            posts = fetch_posts(http, channel, cutoff)
        except FetchError as e:
            log.warning("telegram @%s: %s", channel, e)
            failed.append(channel)
            progress.item_finished(f"@{channel}")
            continue
        found = 0
        for post_id, when, raw, forwarded in posts:
            if forwarded and channel not in FORWARDS_OK_CHANNELS:
                continue
            try:
                parsed = parser(channel, post_id, when, raw)
            except Exception:
                log.exception("telegram @%s/%s: could not parse the post", channel, post_id)
                continue
            for job in parsed:
                if channel in SHORT_POST_CHANNELS:
                    job.full_text = False
                if job.salary:
                    SALARY_POSTS.append(job)
                vibejobs = bool(VIBEJOBS_JOB_RX.match(job.url))
                if not classify(job):
                    # on vibejobs.ru the format is often only on the page («📍 Не указано»): open it when
                    # the title fits; other posts are not worth a page request
                    if not (vibejobs and not job.location and filters.role_ok(job.title, job.text)):
                        continue
                    fill_vibejobs(http, job)
                    job.marks.clear()
                    if not classify(job):
                        continue
                elif not job.full_text and ("telegra.ph/" in job.url or vibejobs):
                    (fill_vibejobs if vibejobs else fill_telegraph)(http, job)
                    job.marks.clear()
                    if not classify(job):
                        continue
                found += 1
                # the same vacancy in different posts/channels — keep the freshest
                key = (company_key(job.company), re.sub(r"[^a-zа-яё0-9]", "", job.title.lower()))
                if key not in jobs or (job.posted or _NEVER) > (jobs[key].posted or _NEVER):
                    jobs[key] = job
        log.info("telegram @%s: posts in %d days — %d, matching vacancies — %d",
                 channel, settings.get().telegram.max_age_days, len(posts), found)
        progress.event("source", f"@{channel}: posts {len(posts)}, matching vacancies {found}")
        progress.item_finished(f"@{channel}")
    result = list(jobs.values())
    for job in result:
        # aggregator sites that post links lead to: whether such a link is alive is checked separately
        hosts = settings.get().telegram.aggregator_hosts
        if hosts and any(host in job.url for host in hosts):
            _check_aggregator_link(http, job)
    return result, failed
