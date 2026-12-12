"""Candidates from the freehire company catalog: the catalog meets remote Python vacancies, exclusions, order."""
import json

import pytest
from conftest import RouteHttp

from jobhunter import freehire, freehire_companies as fc


@pytest.fixture(autouse=True)
def files(tmp_path, monkeypatch):
    monkeypatch.setattr(freehire, "CACHE_DIR", tmp_path / "cache")


def company(slug, name, **over):
    return {"slug": slug, "name": name, "industries": ["fintech"], "hq_country": "de", "collections": [], **over}


def job(company_slug, title="Senior Python Engineer", source="greenhouse", external_id="", **over):
    return {"public_slug": f"{company_slug}-{title}", "company_slug": company_slug, "company": company_slug,
            "title": title, "source": source, "external_id": external_id or f"{company_slug}:1", **over}


CATALOG = [
    company("acme", "Acme"),
    company("globex", "Globex"),
    company("known", "Known Corp"),
    company("hire", "Best Recruiters"),
    company("quiet", "Quiet"),  # in the catalog, but no vacancies
]
JOBS = [
    job("acme"), job("acme", "Backend Engineer"), job("acme", "Junior Python Developer"),
    job("globex", source="lever", external_id="globex:abc"),
    job("known"), job("hire"),
    job("outside"),  # the company is not in the filtered catalog
]


def route(method, url, params):
    rows = CATALOG if url.endswith("/companies") else JOBS
    offset, limit = int(params["offset"]), int(params["limit"])
    return json.dumps({"data": rows[offset:offset + limit], "meta": {"total": len(rows)}})


def test_candidates_filtered_and_ordered(monkeypatch):
    monkeypatch.setattr(fc, "PAGE", 3)  # paging of the catalog and the vacancies
    http = RouteHttp(route)
    cands = fc.collect(freehire.Freehire(http, {}), known=["Known Corp"])
    assert [c.name for c in cands] == ["Acme", "Globex"]  # by the number of vacancies
    by = {c.name: c for c in cands}
    assert by["Acme"].jobs == 2  # junior is not counted
    assert by["Acme"].ats == {"greenhouse: acme"}
    assert by["Globex"].ats == {"lever: globex"}
    # the catalog filter goes to the API as is
    catalog_call = next(p for _, u, p in http.calls if u.endswith("/companies"))
    assert catalog_call["regions"] == fc.CATALOG_FILTER["regions"]


def test_banned_company_skipped(use_settings):
    use_settings(banned_companies=["Acme"])
    cands = fc.collect(freehire.Freehire(RouteHttp(route), {}), known=[])
    assert "Acme" not in {c.name for c in cands}


def test_format_table():
    c = fc.Candidate("Acme", "acme", jobs=2, titles=["Backend"], ats={"greenhouse: acme"}, hq="DE")
    assert "Acme | 2 | greenhouse: acme | DE |  | Backend" in fc.format_table([c])
