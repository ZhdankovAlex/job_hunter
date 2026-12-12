"""Web API of the settings, CV base, batch, application events and calendar: status codes and what reaches the files.

No network, no Chrome: every file the endpoints write is a copy in tmp (the same idea as tests/test_api_schema.py).
"""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import web.app as web
from jobhunter import batch, config, cvgen, settings as jh_settings

ROOT = Path(__file__).resolve().parent.parent
LONG = "We build a Python backend: FastAPI, PostgreSQL, Kafka, Docker. " * 20
JOB = {"url": "https://boards.greenhouse.io/acme/1", "company": "Acme", "title": "Senior Python Developer",
       "location": "Remote", "text": LONG, "fit": 85, "remote": True, "channel": ""}


@pytest.fixture
def http(tmp_path, monkeypatch):
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    (jobs / "2026-12-03.json").write_text(json.dumps([JOB]), encoding="utf-8")
    reports = tmp_path / "reports"
    reports.mkdir()
    monkeypatch.setattr(config, "JOBS_ARCHIVE_DIR", jobs)
    monkeypatch.setattr(config, "REPORTS_DIR", reports)
    monkeypatch.setattr(config, "MAIL_CACHE_FILE", tmp_path / "mail_cache.json")
    monkeypatch.setattr(config, "MAIL_SYNC_FILE", tmp_path / "mail_sync.json")
    monkeypatch.setattr(config, "MANUAL_APPLICATIONS_FILE", tmp_path / "applications_manual.toml")
    monkeypatch.setattr(config, "GCAL_TOKEN_FILE", tmp_path / "gcal_token.json")
    monkeypatch.setattr(config, "GCAL_CACHE_FILE", tmp_path / "gcal_events.json")
    monkeypatch.setattr(config, "GMAIL_CLIENT_FILE", tmp_path / "gmail_client.json")  # missing: no sign-in window
    monkeypatch.setattr(batch, "BATCH_DIR", tmp_path / "batch")
    monkeypatch.setattr(cvgen, "OUT_DIR", tmp_path / "cv_out")
    monkeypatch.setattr(web, "ROOT", tmp_path)
    monkeypatch.setattr(web.cache, "WEB_CACHE_FILE", tmp_path / "web_cache.json")
    monkeypatch.setattr(web.cache, "_memory_cache", {})
    base = tmp_path / "cv" / "base.toml"
    base.parent.mkdir()
    base.write_bytes(cvgen.BASE_FILE.read_bytes())
    monkeypatch.setattr(cvgen, "BASE_FILE", base)
    monkeypatch.setattr(config, "CV_BASE_FILE", base)
    for attr in ("COMPANIES_FILE", "STAFFING_FILE", "SETTINGS_FILE"):
        copy = tmp_path / getattr(config, attr).name
        copy.write_bytes(getattr(config, attr).read_bytes())
        monkeypatch.setattr(config, attr, copy)
    monkeypatch.setattr(jh_settings, "_current", None)
    return TestClient(web.app)


# --- search settings ------------------------------------------------------------------------------------------


def test_search_page_and_api(http):
    assert http.get("/search").status_code == 200
    r = http.post("/api/search/companies", json={"name": "Zeta", "score": 1, "industries": ["fintech"]})
    assert r.status_code == 201 and r.json()["industries"] == ["fintech"]
    assert http.post("/api/search/companies", json={"name": "zeta"}).status_code == 409
    assert http.put("/api/search/companies/Nope", json={"name": "Nope"}).status_code == 404
    assert http.post("/api/search/companies", json={"name": "Eta", "industries": ["x"]}).status_code == 422
    assert [c["name"] for c in http.get("/api/search/companies").json()["companies"]].count("Zeta") == 1
    assert http.delete("/api/search/companies/Zeta").status_code == 204
    assert http.delete("/api/search/companies/Zeta").status_code == 404
    assert http.put("/api/search/staffing", json={"text": "re: ("}).status_code == 422
    assert http.get("/api/search/staffing").json()["names"] >= 0
    assert http.put("/api/search/settings", json={"values": {"cv": "x"}}).status_code == 422
    assert http.put("/api/search/settings/nope", json={"toml": ""}).status_code == 404
    assert http.get("/api/search/settings").json()["fields"]


# --- CV base: projects, skills, cover template, stories, profile role ------------------------------------------


def _bullet(text, **kw):
    return {"text": text, "pin": False, "topics": [], "generic": [], "requires": [], "extra": {}, **kw}


def test_api_projects_and_skills_reach_generated_cv(http):
    projects = http.get("/api/cv-base/projects").json()["projects"]
    projects[0]["bullets"].insert(0, _bullet("**Scores 3000 vacancies** a day.", pin=True))
    assert http.put("/api/cv-base/projects", json={"projects": projects}).status_code == 200
    groups = http.get("/api/cv-base/skills").json()["groups"]
    groups[0]["items"].append({"text": "Litestar", "always": True, "extra": {}})
    assert http.put("/api/cv-base/skills", json={"groups": groups}).status_code == 200
    md = cvgen.build_markdown(cvgen.load_base(), "Acme", "Python Developer", "Python scraping of job boards")
    assert "**Scores 3000 vacancies** a day." in md and "Litestar" in md
    no_topics = {**projects[0], "requires": []}
    assert http.put("/api/cv-base/projects", json={"projects": [no_topics]}).status_code == 422  # would never reach the CV


def test_api_cover_template(http):
    cover = http.get("/api/cv-base/cover").json()
    assert cover["fields"]["greeting"] and cover["defaults"]["greeting"]
    fields = {**cover["fields"], "greeting": "Hello {company} people,"}
    r = http.put("/api/cv-base/cover", json={"fields": fields, "soft": cover["soft"]})
    assert r.status_code == 200 and r.json()["fields"]["greeting"] == "Hello {company} people,"
    bad = {**fields, "greeting": "Hi {oops}"}
    assert http.put("/api/cv-base/cover", json={"fields": bad, "soft": cover["soft"]}).status_code == 422
    assert http.get("/cover").status_code == 200


def test_api_stories_and_question_keys(http):
    from jobhunter import interview_prep
    from web.models import Question

    assert set(Question.__args__) == set(interview_prep.BEHAVIORAL) == set(interview_prep.BEHAVIORAL_LABELS)  # type: ignore[attr-defined]
    stories = http.get("/api/cv-base/stories").json()
    new = {"title": "Cut the build time", "questions": ["initiative"], "topics": [], "draft": True, "source": "",
           "situation": "Slow builds.", "action": "Cached layers.", "result": "10 min -> 2 min.", "extra": {}}
    r = http.put("/api/cv-base/stories", json={"stories": [*stories["stories"], new]})
    assert r.status_code == 200 and r.json()["stories"][-1]["title"] == "Cut the build time"
    assert http.put("/api/cv-base/stories", json={"stories": [{**new, "questions": ["nope"]}]}).status_code == 422
    assert http.get("/prep").status_code == 200


def test_profile_role(http):
    profile = http.get("/api/profile").json()
    assert "role" in profile
    body = {k: v for k, v in profile.items() if k != "links"} | {"links": profile["links"], "role": "Staff Engineer"}
    assert http.put("/api/profile", json=body).json()["role"] == "Staff Engineer"
    assert http.put("/api/profile", json={**body, "role": "a|b"}).status_code == 422


def test_api_rebuild_base_pdf_locked(http, monkeypatch):
    def locked():
        raise RuntimeError("A_Backend_CV.pdf is open in another program")
    monkeypatch.setattr(cvgen, "rebuild_base_cvs", locked)
    r = http.post("/api/cv/rebuild-base")
    assert r.status_code == 409 and "open in another program" in r.json()["detail"]
    monkeypatch.setattr(cvgen, "rebuild_base_cvs", list)
    assert http.post("/api/cv/rebuild-base").status_code == 409  # nothing to rebuild


def test_api_rebuild_base(http, tmp_path, monkeypatch):
    monkeypatch.setattr(cvgen, "rebuild_base_cvs", lambda: [
        {"label": "Backend", "variant": "backend", "file": "cv/A_Backend_CV.pdf", "pdf": "cv_out/A.pdf", "pages": 1}])
    r = http.post("/api/cv/rebuild-base")
    assert r.status_code == 200 and r.json()[0]["pdf"] == "/files/cv_out/A.pdf"


# --- batch ----------------------------------------------------------------------------------------------------


def test_batch_api(http, monkeypatch):
    r = http.get("/api/batch")
    assert r.status_code == 200 and r.json()["day"] == "2026-12-03"
    assert [i["company"] for i in r.json()["items"]] == ["Acme"]
    assert http.get("/api/batch?day=nope").status_code == 422
    assert http.post("/api/batch/build", json={"url": "https://example.com/unknown"}).status_code == 404
    assert http.post("/api/batch/sent", json={"url": "https://example.com/unknown"}).status_code == 404
    r = http.post("/api/batch/sent", json={"url": JOB["url"]})
    assert r.status_code == 200 and r.json()["sent"]
    assert http.get("/batch").status_code == 200


# --- application events ---------------------------------------------------------------------------------------


def test_application_events_get_change_delete(http):
    r = http.post("/api/applications/events", json={"company": "Acme", "kind": "interview", "note": "screening",
                                                    "title": "Python Developer", "date": "2026-12-10T14:00:00"})
    assert r.status_code == 201
    ref = {"company": "Acme", "date": r.json()["date"], "kind": "interview"}
    got = http.get("/api/applications/events", params=ref)
    assert got.status_code == 200 and got.json()["title"] == "Python Developer"
    event = {"company": "Acme", "kind": "paused", "note": "on hold", "title": "Python Developer", "url": "", "source": ""}
    r = http.put("/api/applications/events", json={"ref": ref, "event": event})
    assert r.status_code == 200 and r.json()["kind"] == "paused"
    assert http.get("/api/applications/events", params=ref).status_code == 404  # the kind changed
    ref["kind"] = "paused"
    assert http.delete("/api/applications/events", params=ref).status_code == 204
    assert http.delete("/api/applications/events", params=ref).status_code == 404


# --- Google Calendar (not connected) --------------------------------------------------------------------------


def test_calendar_not_connected(http):
    assert http.get("/api/calendar").json() == {"connected": False, "can_login": False}
    assert http.post("/api/calendar/connect").status_code == 409  # no gmail_client.json
    r = http.post("/api/applications/events", json={"company": "Acme", "kind": "interview", "note": "call",
                                                    "date": "2099-01-10T14:00:00"})
    ref = {"company": "Acme", "date": r.json()["date"], "kind": "interview"}
    draft = http.post("/api/calendar/preview", json=ref)
    assert draft.status_code == 200 and draft.json()["summary"] == "Acme: call" and draft.json()["existing"] == ""
    assert "utc" in draft.json()
    assert http.post("/api/calendar/events", json=ref).status_code == 409  # not connected
    assert http.post("/api/calendar/preview", json={**ref, "company": "Nope"}).status_code == 404
    agenda = http.get("/api/calendar/agenda").json()
    assert agenda["connected"] is False and agenda["items"] == [] and agenda["prep"] is None
    refreshed = http.post("/api/calendar/agenda").json()
    assert refreshed["error"].startswith("The calendar is not connected")
    assert http.post("/api/calendar/agenda?start=2026-13-45").status_code == 422
    assert http.post("/api/calendar/agenda?start=2026-12-10&end=2026-12-01").status_code == 422
    assert http.post("/api/calendar/agenda?start=2020-01-01&end=2026-12-01").status_code == 422  # window too long
    assert http.get("/api/calendar/upcoming").json()["connected"] is False
    assert http.get("/calendar").status_code == 200
