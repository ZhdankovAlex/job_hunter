"""A CV for a vacancy (cvgen, base — cv/base.example.toml) and building the report (report, html_report)."""
import re
from datetime import UTC, date, datetime

import pytest

from jobhunter import cvgen, html_report, report
from jobhunter.models import Job

VACANCY = ("We are looking for a Senior Software Engineer. Requirements: Python, PostgreSQL, Redis, Docker, "
           "Kafka. You will design services that process millions of tasks a day.")


@pytest.fixture(scope="module")
def base():
    return cvgen.load_base()


def test_build_markdown_for_vacancy(base):
    md = cvgen.build_markdown(base, "Acme", "Senior Software Engineer", VACANCY)
    assert md.startswith("<!-- vacancy: Acme")  # a service note: which vacancy the CV was built for
    assert "\n# " in md and "## Education" in md
    assert "Python" in md and "PostgreSQL" in md
    assert "Senior Software Engineer (Backend)" in md  # the headline adapted to the vacancy title


def test_thesis_in_every_version_but_one_page(base):
    """The thesis ([education].thesis_ai — the key name is historical) is in every CV except the one-page variant."""
    with_thesis = {**base, "education": {**base["education"], "thesis_ai": "Thesis: search over code."}}
    assert "Thesis: search over code." in cvgen.build_markdown(with_thesis, "Acme", "Senior Software Engineer", VACANCY)
    assert "Thesis: search over code." in cvgen.build_markdown(with_thesis, "", "", "", generic="backend")
    one_page = cvgen.build_markdown(with_thesis, "Acme", "Senior Software Engineer", VACANCY, limits=cvgen.Limits(compact=True))
    assert "Thesis: search over code." not in one_page


def test_publications_section_only_when_filled(base):
    """An empty [publications] gives no empty "## Publications" header (it is empty in the example)."""
    assert not base["publications"]["text"]
    assert "## Publications" not in cvgen.build_markdown(base, "Acme", "Senior Software Engineer", VACANCY)
    filled = {**base, "publications": {"text": "Paper at Example Conf 2024."}}
    md = cvgen.build_markdown(filled, "Acme", "Senior Software Engineer", VACANCY)
    assert "## Publications\nPaper at Example Conf 2024." in md


def test_one_page_variant_is_shorter(base):
    full = cvgen.build_markdown(base, "Acme", "Senior Software Engineer", VACANCY)
    short = cvgen.build_markdown(base, "Acme", "Senior Software Engineer", VACANCY, limits=cvgen.Limits(compact=True))
    assert len(short) <= len(full)


def test_picks_explain_choice(base):
    picks = []
    cvgen.build_markdown(base, "Acme", "Senior Software Engineer", VACANCY, picks=picks)
    assert picks, "the picked bullets and the reasons must be recorded"



def test_industry_accent_in_summary():
    """The vacancy's industry adds its own topics (e-commerce → highload/performance, a bank → migrations/SQL);
    a bullet with industries ranks higher in vacancies of that industry."""
    items = [{"text": "Migrated a multi-terabyte database with no downtime.", "topics": ["migrations"]},
             {"text": "Built a cache that keeps pages fast under peak load.", "topics": ["performance", "highload"]},
             {"text": "Shipped a checkout integration.", "topics": [], "industries": ["ecommerce"]}]
    text = "Senior Python Developer. Backend services."
    shop = cvgen.Vacancy("Senior Python Developer", text + " Our e-commerce marketplace and online store.")
    bank = cvgen.Vacancy("Senior Python Developer", text + " We are a retail bank: deposits, lending, payments.")
    assert "ecommerce" in shop.industries and "highload" in shop.topics
    assert "fintech" in bank.industries and "migrations" in bank.topics
    assert [i["text"][:5] for i in cvgen._pick(items, shop, 1, 2)] == ["Built", "Shipp"]
    assert cvgen._pick(items, bank, 1, 1)[0]["text"].startswith("Migrated")
    assert shop.explain_item(items[2])["industries"] == ["ecommerce"]
    assert cvgen.Vacancy("", "").industries == set()

PROJECT = {"name": "job-hunter", "kind": "open-source", "link": "https://github.com/acme/job-hunter",
           "intro": "A job search pipeline.", "stack": ["Python", "FastAPI"], "requires": ["scraping"],
           "bullets": [{"text": "Aggregates vacancies from 9 ATS APIs.", "topics": ["scraping"]},
                       {"text": "Property-based API tests.", "topics": ["quality"]}]}
SCRAPING = VACANCY + " You will build web scrapers and integrations with ATS platforms (Greenhouse, Lever)."


def test_project_only_for_scraping_vacancies(base):
    """A pet project goes into the CV only for vacancies of its topic (requires): ATS, scrapers. A regular backend or
    AI vacancy and the base CVs do not get it — there it would mix with work experience."""
    b = {**base, "projects": [PROJECT]}
    assert "scraping" in cvgen.Vacancy("Backend Engineer", SCRAPING).topics
    for md in (cvgen.build_markdown(b, "Acme", "Senior Software Engineer", VACANCY),
               cvgen.build_markdown(b, "Acme", "AI Engineer", "LLM, RAG, AI agents, Python."),
               cvgen.build_markdown(b, "", "", "", generic="backend")):
        assert "## Projects" not in md and "job-hunter" not in md
    picks: list = []
    md = cvgen.build_markdown(b, "Acme", "Senior Python Developer", SCRAPING, picks=picks)
    assert md.index("## Experience") < md.index("## Projects") < md.index("## Education")
    assert "### job-hunter — open-source" in md and "9 ATS" in md and "_Python · FastAPI_" in md
    assert any(p["section"] == "job-hunter" for p in picks)
    html = cvgen.markdown_to_html(md)
    assert 'href="https://github.com/acme/job-hunter"' in html
    short = cvgen.build_markdown(b, "Acme", "Senior Python Developer", SCRAPING, limits=cvgen.Limits(compact=True))
    assert "## Projects" in short and "Property-based" not in short  # one-page: a single bullet


@pytest.mark.parametrize("text", ["a" * 100_000, "парсер" * 20_000, "скрапер" * 15_000])
def test_topic_regexes_linear_on_long_text(text):
    """A 100 KB word without spaces: «парс\\w*\\s+» backtracked from every position — O(n²), 18 s."""
    import time
    start = time.perf_counter()
    cvgen.Vacancy("x", text)
    assert time.perf_counter() - start < 5  # the quadratic version took 9–18 s; headroom for --cov


@pytest.mark.parametrize("text", [
    "Будет плюсом опыт написания скрапперов.", "Опыт разработки скраперов и краулеров.",
    "Писали парсеры сайтов вакансий.",
])
def test_scraping_topic_in_russian(text):
    """A Russian vacancy about scrapers (including the double-«п» spelling) gets the scraping topic and Projects."""
    assert "scraping" in cvgen.Vacancy("Python-разработчик", text).topics


def test_markdown_to_html(base):
    html = cvgen.markdown_to_html(cvgen.build_markdown(base, "Acme", "Backend Engineer", VACANCY))
    assert "<h1>" in html and "</html>" in html


@pytest.mark.parametrize("title,expected_role", [
    ("Software Engineer, Payments", "Senior Software Engineer (Backend)"),
    ("Office Manager", "Senior Backend Engineer"),  # no match — the headline as in the base
])
def test_headline_for(title, expected_role):
    assert cvgen.headline_for(title, "Senior Backend Engineer | Python · PostgreSQL").startswith(expected_role)


def test_slug():
    assert cvgen.slug("Acme / Senior Python Developer (Remote)") == "Acme_Senior_Python_Developer_Remote"


# --- report -------------------------------------------------------------------------------------

def job(title, company="Acme", **kw):
    return Job(company=company, title=title, location="Remote", url=f"https://{company.lower()}.example/{title}",
               source="test", posted=datetime(2026, 11, 10, tzinfo=UTC),
               description="Python, PostgreSQL", **kw)


STATS = {"matched": 3, "in_applied": 0, "mapped": 1, "companies": 2, "fetched": 10, "rejected": []}


def test_report_sections():
    jobs = [job("Senior Python Developer"), job("AI Engineer (Python / LLM)", "Globex", staffing="blacklist"),
            job("Backend Engineer", "Beta", manual_check="vacancy text unavailable")]
    md = report.render(date(2026, 11, 12), jobs, dict(STATS))
    assert md.startswith("# Vacancies for 2026-11-12")
    assert "Senior Python Developer" in md
    # outsourcing — in a separate appendix, after the main sections
    assert md.index("Senior Python Developer") < md.index("Globex")
    assert "Backend Engineer" in md


def test_appendix_job_without_url():
    """The outsourcing and local-language appendices mix Job and TgJob. A Job has no post_url, so a site
    vacancy without a url crashed the whole report with AttributeError on `j.url or j.post_url`."""
    jobs = [job("Senior Python Developer"), job("Python Engineer", "Globex", staffing="blacklist"),
            job("Backend Engineer", "Beta", lang_required=True)]
    for j in jobs[1:]:
        j.url = ""
    md = report.render(date(2026, 11, 12), jobs, dict(STATS))
    assert "Globex" in md and "Beta" in md


def test_html_report_renders():
    page = html_report.render(date(2026, 11, 12), [job("Senior Python Developer")], dict(STATS))
    assert "<html" in page.lower() and "Senior Python Developer" in page


def test_html_table_numeric_headers_align_with_cells():
    """Numbers in cells are right-aligned (td.n). The header of that column must be th.n too, otherwise in a wide
    table it sits on the left while the numbers sit on the right edge, under the next column's header (it happened in
    "Most missing skills": key-skill counts read as Nice-to-have, and the "Key" column looked empty)."""
    row = '<tr><td>Kafka</td><td class="n">5 (10%)</td><td class="n">—</td></tr>'
    html = html_report._table(["Skill", "Key", "Nice-to-have"], [row], num=(1, 2))
    assert '<th>Skill</th><th class="n">Key</th><th class="n">Nice-to-have</th>' in html
    assert re.search(r"th\.n\b[^{]*\{[^}]*text-align:\s*right", html_report._CSS)

    page = html_report.render(date(2026, 11, 12), [job("Senior Python Developer")], dict(STATS))
    for table in re.findall(r"<table.*?</table>", page, re.S):
        heads = re.findall(r"<th( class=\"n\")?>", table)
        first = re.search(r"<tbody><tr>(.*?)</tr>", table, re.S)
        if not first:
            continue
        cells = re.findall(r"<td( class=\"n\")?[ >]", first.group(1))
        for i, cell in enumerate(cells[:len(heads)]):
            assert bool(cell) == bool(heads[i]), f"column {i}: td.n and th.n differ"


def test_project_without_link_renders_in_cv():
    """Link, kind, intro and stack are optional: the Projects section does not break and prints no empty link."""
    proj = {"name": "notes", "requires": ["llm"], "bullets_max": 2, "bullets": [{"text": "RAG over notes.", "topics": []}]}
    vac = cvgen.Vacancy("LLM engineer", "We build LLM agents")
    md = cvgen._projects({"projects": [proj]}, vac, cvgen.Limits(), None)
    assert "### notes" in md and "- RAG over notes." in md
    assert not any(line.startswith("*[") for line in md)
