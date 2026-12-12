"""Batch applications (jobhunter/batch.py, the "Package" page backend): selection, order, build, "sent"."""
import json
import tomllib
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

import web.app as web
from jobhunter import batch, config, cvgen, manual_apps

LONG = "We build a Python backend: FastAPI, PostgreSQL, Kafka, Docker. " * 20
JOBS = [
    {"url": "https://boards.greenhouse.io/acme/1", "company": "Acme", "title": "Senior Python Developer",
     "location": "Remote", "text": LONG, "fit": 85, "remote": True, "channel": ""},
    {"url": "https://globex.wd3.myworkdayjobs.com/x/2", "company": "Globex", "title": "Python Backend Engineer",
     "location": "Remote, EU", "text": LONG, "fit": 95, "remote": None, "channel": ""},
    {"url": "https://t.me/pyjobs/3", "company": "Initech", "title": "Backend Developer (Python)",
     "location": "", "text": LONG, "fit": 81, "remote": None, "channel": "pyjobs"},
    {"url": "https://example.com/low", "company": "Low", "title": "Python Developer", "location": "",
     "text": LONG, "fit": 60, "remote": True, "channel": ""},
    {"url": "https://example.com/office", "company": "Office", "title": "Python Developer", "location": "Berlin",
     "text": LONG, "fit": 90, "remote": False, "channel": ""},
    {"url": "https://example.com/pm", "company": "Pm", "title": "Product Manager", "location": "",
     "text": LONG, "fit": 90, "remote": True, "channel": ""},
    {"url": "https://example.com/intern", "company": "Intern", "title": "Python Developer Intern", "location": "",
     "text": LONG, "fit": 100, "remote": True, "channel": ""},
    {"url": "https://example.com/qa", "company": "Qa", "title": "Automation Engineer (Python Testing)",
     "location": "", "text": LONG, "fit": 100, "remote": True, "channel": ""},
    {"url": "https://jobs.example.org/mail", "company": "Mailco", "title": "Python Engineer", "location": "",
     "text": LONG + " Send your CV to hr@mailco.io", "fit": 82, "remote": True, "channel": ""},
]


@pytest.fixture
def env(tmp_path, monkeypatch):
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    (jobs / "2026-12-02.json").write_text(json.dumps(JOBS[:1]), encoding="utf-8")
    (jobs / "2026-12-03.json").write_text(json.dumps(JOBS), encoding="utf-8")
    monkeypatch.setattr(config, "JOBS_ARCHIVE_DIR", jobs)
    monkeypatch.setattr(config, "MAIL_CACHE_FILE", tmp_path / "mail_cache.json")
    monkeypatch.setattr(config, "MANUAL_APPLICATIONS_FILE", tmp_path / "applications_manual.toml")
    monkeypatch.setattr(config, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(batch, "BATCH_DIR", tmp_path / "batch")
    monkeypatch.setattr(cvgen, "OUT_DIR", tmp_path / "cv_out")
    built = []

    def fake_cv(company, title, text, url="", one_page=False, out_dir=None, style=None):  # Chrome builds the PDF — absent in CI
        built.append((company, out_dir))
        return {"pdf": "cv_out/batch/x.pdf", "md": "cv_out/batch/x.md", "pages": 1, "fit": 85, "missing": [],
                "techs": [], "topics": [], "picks": []}
    monkeypatch.setattr(cvgen, "build_cv", fake_cv)
    return tmp_path, built


def test_candidates_filter_and_order(env):
    day, items = batch.candidates()
    assert day == "2026-12-03"
    # low Fit, "office only", not a Python role, an internship, testing — not in the package; ordered by Fit
    assert [i["company"] for i in items] == ["Globex", "Acme", "Mailco", "Initech"]


def test_old_report(env):
    assert [i["company"] for i in batch.candidates("2026-12-02")[1]] == ["Acme"]
    assert batch.candidates("2026-01-01") == ("2026-01-01", [])
    assert batch.candidates("../etc")[1] == []  # not a date — not a file path
    assert batch.report_days() == ["2026-12-03", "2026-12-02"]


def test_build_and_sent(env):
    tmp_path, built = env
    url = JOBS[0]["url"]
    item = batch.build_item(url)
    assert item["cv"] == "cv_out/batch/x.pdf" and item["cover"].endswith("_cover_short.txt")
    assert built == [("Acme", tmp_path / "cv_out" / "batch" / "2026-12-03")]
    cover = (tmp_path / "cv_out" / "batch" / "2026-12-03").glob("*/*_cover_short.txt")  # inside the vacancy folder
    assert "Acme" in next(cover).read_text(encoding="utf-8")
    item = batch.mark_sent(url)
    assert item["sent"] and item["cv"]  # the mark does not wipe what is built
    batch.mark_sent(url)  # a second "sent" does not duplicate the event
    events = tomllib.loads((tmp_path / "applications_manual.toml").read_text(encoding="utf-8"))["application"]
    assert len(events) == 1 and events[0]["company"] == "Acme"
    assert events[0]["events"][0]["title"] == "Senior Python Developer"
    assert next(i for i in batch.candidates()[1] if i["url"] == url)["sent"] == item["sent"]


def test_broken_state_file_is_ignored(env):
    batch.BATCH_DIR.mkdir(parents=True)
    (batch.BATCH_DIR / "2026-12-03.json").write_text("{not json", encoding="utf-8")
    assert batch.load_state("2026-12-03") == {}
    (batch.BATCH_DIR / "2026-12-03.json").write_text("[1]", encoding="utf-8")
    assert batch.load_state("2026-12-03") == {}


def test_telegram_without_company(env):
    jobs = [{**JOBS[2], "company": "—"}]  # how the Telegram parser writes a vacancy without a company name
    (config.JOBS_ARCHIVE_DIR / "2026-12-04.json").write_text(json.dumps(jobs), encoding="utf-8")
    _, built = env
    batch.build_item(jobs[0]["url"])
    assert built[0][0] == batch.NO_COMPANY  # a visible placeholder in the letter, not "Hi  team"


def test_applied_in_journal(env):
    """An application to the same vacancy written not from the "Package" page is visible too ("not applied yet" filter)."""
    manual_apps.add_event("Acme", "applied", url=JOBS[0]["url"])
    item = next(i for i in batch.candidates()[1] if i["company"] == "Acme")
    assert item["applied"] and not item["sent"]


def test_paused_application_counts_as_in_progress(env):
    """A vacancy on hold is still "in the log": the page must not offer to apply to it again."""
    manual_apps.add_event("Globex", "paused", url=JOBS[1]["url"])
    item = next(i for i in batch.candidates()[1] if i["company"] == "Globex")
    assert item["applied"] == "Paused"


def test_unknown_url(env):
    with pytest.raises(LookupError):
        batch.build_item("https://example.com/low")  # Fit below the threshold — not in the package


def test_short_company_name_applied_elsewhere(env):
    """An application to "42" is written with a link to the company site, the report has the vacancy from an aggregator:
    the links differ, and a name shorter than 3 letters used to be skipped by StatusIndex altogether — now an exact
    name match counts."""
    job = {**JOBS[0], "url": "https://go.connectablejobs.com/research-platform-1", "company": "42"}
    (config.JOBS_ARCHIVE_DIR / "2026-12-04.json").write_text(json.dumps([job]), encoding="utf-8")
    manual_apps.add_event("42", "applied", url="https://www.42.com/careers/research-platform-engineer")
    item = batch.candidates()[1][0]
    assert item["applied"] == "" and item["status"]


def test_api(env):
    client = TestClient(web.app)
    data = client.get("/api/batch").json()
    assert data["day"] == "2026-12-03" and data["fit_min"] == 80 and data["items"]
    assert data["items"][0]["applied"] == ""
    r = client.post("/api/batch/build", json={"url": JOBS[0]["url"]})
    assert r.status_code == 200 and r.json()["cv"] == "/files/cv_out/batch/x.pdf"
    assert client.post("/api/batch/sent", json={"url": "https://nope.example"}).status_code == 404
    assert client.post("/api/batch/sent", json={"url": JOBS[0]["url"], "day": "2026-12-03"}).json()["sent"]
    page = client.get("/batch?day=2026-12-03").text
    assert JOBS[0]["company"] in page and "/prep?url=" + quote(JOBS[0]["url"]) + "&amp;date=2026-12-03" in page



