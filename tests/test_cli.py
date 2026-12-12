"""Entry points in the root: main.py, applications.py, cvgen.py: argument parsing and the "no file / error"
branches.

The stages have their own tests (test_main_run.py runs main.run as a whole); here is the wiring around them.
No network and no personal files, everything written goes to tmp_path.
"""
import json
import logging
import sys
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

import applications
import cvgen as cvgen_cli
import main
from jobhunter import config, cvgen, keys, mail, progress
from jobhunter.models import Job


@pytest.fixture
def state(tmp_path, monkeypatch):
    """Run files and errors.log go to a temp folder; after the test neither a run nor its log handlers are left."""
    monkeypatch.setattr(progress, "PROGRESS_FILE", tmp_path / "progress.json")
    monkeypatch.setattr(progress, "HISTORY_FILE", tmp_path / "progress_history.json")
    monkeypatch.setattr(progress, "CONTROL_FILE", tmp_path / "progress_control.json")
    monkeypatch.setattr(config, "ERRORS_LOG", tmp_path / "errors.log")
    monkeypatch.setattr(progress, "rotate_errors_log", lambda: None)
    # basicConfig would attach handlers to the root logger for all later tests: only close the file
    monkeypatch.setattr(logging, "basicConfig", lambda **kw: [h.close() for h in kw.get("handlers", [])])
    yield tmp_path
    progress._current = None
    root = logging.getLogger()
    for h in [h for h in root.handlers if isinstance(h, progress._ErrorCollector)]:
        root.removeHandler(h)


def _status(tmp_path) -> str:
    return json.loads((tmp_path / "progress.json").read_text(encoding="utf-8"))["status"]


# --- main.py ---

def test_main_parse_args(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "--only", "Acme,Globex", "--limit", "3", "--no-telegram"])
    args = main.parse_args()
    assert (args.only, args.limit, args.no_telegram, args.no_freehire) == ("Acme,Globex", 3, True, False)


def test_main_parse_args_rejects_bad_limit(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "--limit", "many"])
    with pytest.raises(SystemExit) as e:
        main.parse_args()
    assert e.value.code == 2


def test_main_finishes_pipeline(state, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "--no-telegram"])
    monkeypatch.setattr(main, "setup_logging", lambda: None)
    seen = []
    monkeypatch.setattr(main, "run", seen.append)
    main.main()
    assert seen[0].no_telegram is True
    assert _status(state) == "done"


def test_main_failed_run_is_marked_and_reraised(state, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py"])
    monkeypatch.setattr(main, "setup_logging", lambda: None)

    def boom(args):
        raise RuntimeError("broken")

    monkeypatch.setattr(main, "run", boom)
    with pytest.raises(RuntimeError):
        main.main()
    assert _status(state) == "failed"


def test_setup_logging_writes_warnings_to_errors_log(state):
    main.setup_logging()  # basicConfig is patched by the fixture: the file is opened and closed, nothing attached
    assert (state / "errors.log").exists()


# --- applications.py ---

@pytest.fixture
def no_mail(state, monkeypatch):
    """Gmail is unavailable, the mail cache is empty, pages go to tmp."""
    def offline():
        raise ConnectionError("no network")

    monkeypatch.setattr(mail, "fetch_messages", offline)
    monkeypatch.setattr(mail, "cached_messages", lambda: [])
    monkeypatch.setattr(mail, "save_sync", lambda error="": None)
    monkeypatch.setattr(mail, "stale_warning", lambda: "")
    monkeypatch.setattr(config, "REPORTS_DIR", state / "reports")
    monkeypatch.setattr(sys, "argv", ["applications.py"])
    return state


def test_applications_without_gmail_builds_page_from_cache_and_exits_1(no_mail):
    with pytest.raises(SystemExit) as e:
        applications.main()
    assert e.value.code == 1
    assert (no_mail / "reports" / "applications.html").exists()
    assert (no_mail / "reports" / "progress.html").exists()
    assert _status(no_mail) == "done"  # mail failed but the page is built: the run has not failed


def test_applications_with_mail_exits_0(no_mail, monkeypatch):
    monkeypatch.setattr(mail, "fetch_messages", lambda: ([], "me@example.com"))
    applications.main()  # no SystemExit
    assert "applications.html" in [p.name for p in (no_mail / "reports").iterdir()]


def test_applications_crash_marks_run_failed(no_mail, monkeypatch):
    def broken(*a, **kw):
        raise ValueError("broken template")

    monkeypatch.setattr(applications, "build_page", broken)
    with pytest.raises(ValueError):
        applications.main()
    assert _status(no_mail) == "failed"


# --- cvgen.py ---

JOBS = [
    {"company": "Acme", "title": "Senior Python Developer", "url": "https://example.com/jobs/1", "text": "Python"},
    {"company": "Globex", "title": "Backend Engineer", "url": "https://example.com/jobs/2", "text": "Go"},
    {"company": "Globex", "title": "Data Engineer", "url": "https://example.com/jobs/3", "text": "SQL"},
]


@pytest.fixture
def jobs_file(tmp_path, monkeypatch):
    path = tmp_path / "jobs_latest.json"
    path.write_text(json.dumps(JOBS), encoding="utf-8")
    monkeypatch.setattr(cvgen_cli, "JOBS_FILE", path)
    return path


def test_find_job_by_url_and_by_name(jobs_file):
    assert cvgen_cli.find_job("https://example.com/jobs/2/")["title"] == "Backend Engineer"
    assert cvgen_cli.find_job("acme")["company"] == "Acme"


def test_find_job_not_found_explains_how(jobs_file):
    with pytest.raises(SystemExit) as e:
        cvgen_cli.find_job("Initech")
    assert "--text" in str(e.value.code)


def test_find_job_without_report_file(tmp_path, monkeypatch):
    monkeypatch.setattr(cvgen_cli, "JOBS_FILE", tmp_path / "missing.json")
    with pytest.raises(SystemExit) as e:
        cvgen_cli.find_job("Acme")
    assert "not found" in str(e.value.code)


def test_find_job_ambiguous_lists_candidates(jobs_file, capsys):
    with pytest.raises(SystemExit) as e:
        cvgen_cli.find_job("globex")
    assert e.value.code == 1
    out = capsys.readouterr().out
    assert "Backend Engineer" in out and "Data Engineer" in out


@pytest.fixture
def fake_cv(tmp_path, monkeypatch):
    """Сборка и рендер подменены: тест проверяет только, что и с чем вызвал CLI."""
    calls: dict = {}

    def render(md_path, pdf=True, style="classic"):
        calls["render"] = (md_path, pdf, style)
        return md_path.with_suffix(".html"), (md_path.with_suffix(".pdf") if pdf else None)

    def build_cv(company, title, text, url="", one_page=False, style="classic"):
        calls["build_cv"] = (company, title, text, url, one_page, style)
        return {"fit": 80, "pages": 1, "md": "cv.md", "pdf": "cv.pdf"}

    monkeypatch.setattr(cvgen, "render", render)
    monkeypatch.setattr(cvgen, "build_cv", build_cv)
    monkeypatch.setattr(cvgen, "OUT_DIR", tmp_path / "cv_out")
    return calls


def test_cvgen_render_only(fake_cv, tmp_path, monkeypatch, capsys):
    md = tmp_path / "X.md"
    monkeypatch.setattr(sys, "argv", ["cvgen.py", "--render", str(md), "--no-pdf", "--style", "harvard"])
    cvgen_cli.main()
    assert fake_cv["render"] == (md, False, "harvard")
    assert "X.html" in capsys.readouterr().out


def test_cvgen_render_warns_when_one_page_overflows(fake_cv, tmp_path, monkeypatch, capsys):
    """--render does not squeeze: after manual edits _1p can become two pages, and that must be said."""
    md = tmp_path / "X_1p.md"
    monkeypatch.setattr(cvgen, "render", lambda path, pdf=True, style=None: (path.with_suffix(".html"), path.with_suffix(".pdf")))
    monkeypatch.setattr(cvgen, "pdf_pages", lambda path: 2)
    monkeypatch.setattr(sys, "argv", ["cvgen.py", "--render", str(md)])
    cvgen_cli.main()
    assert "2 pages" in capsys.readouterr().out
    monkeypatch.setattr(cvgen, "pdf_pages", lambda path: 1)
    cvgen_cli.main()
    assert "pages" not in capsys.readouterr().out


def test_cvgen_from_text_file(fake_cv, tmp_path, monkeypatch, capsys):
    text = tmp_path / "vacancy.txt"
    text.write_text("Python, PostgreSQL", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["cvgen.py", "--text", str(text), "--company", "Acme", "--one-page"])
    cvgen_cli.main()
    assert fake_cv["build_cv"][:5] == ("Acme", "Vacancy", "Python, PostgreSQL", "", True)
    assert "Fit 80%" in capsys.readouterr().out


def test_cvgen_from_report(fake_cv, jobs_file, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["cvgen.py", "https://example.com/jobs/1"])
    cvgen_cli.main()
    assert fake_cv["build_cv"][:4] == ("Acme", "Senior Python Developer", "Python", "https://example.com/jobs/1")


@pytest.mark.parametrize(("variant", "suffix"), [("backend", "_Backend_CV.md"), ("ai", "_Backend_AI_CV.md")])
def test_cvgen_base_variant(fake_cv, monkeypatch, variant, suffix):
    monkeypatch.setattr(sys, "argv", ["cvgen.py", "--base", variant, "--no-pdf"])
    cvgen_cli.main()
    md_path, pdf, _ = fake_cv["render"]
    assert md_path.name.endswith(suffix) and md_path.read_text(encoding="utf-8")
    assert pdf is False


def test_cvgen_without_arguments_is_usage_error(fake_cv, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["cvgen.py"])
    with pytest.raises(SystemExit) as e:
        cvgen_cli.main()
    assert e.value.code == 2
    assert fake_cv == {}


# --- main.py: pure functions between the stages ---

def _job(location="Berlin", posted=None, source="greenhouse", url="https://example.com/jobs/1", **kw):
    return Job("Acme", "Senior Python Developer", location, url, source, posted=posted, **kw)


def test_merge_duplicates_joins_locations_and_keeps_best_section():
    old = _job("Berlin", posted=datetime(2026, 11, 1, tzinfo=UTC), location_check=True)
    new = _job("Remote; Berlin", posted=datetime(2026, 11, 20, tzinfo=UTC), source="lever",
               url="https://example.com/jobs/2")
    other = Job("Globex", "Backend Engineer", "Warsaw", "https://example.com/g", "lever")

    merged = main.merge_duplicates([old, new, other])

    assert len(merged) == 2
    job = merged[0]
    assert job.url == "https://example.com/jobs/2"  # the row is from the fresher vacancy
    assert job.location == "Berlin; Remote"
    assert job.sources == ["greenhouse", "lever"]
    assert job.location_check is False  # ✅ (no location check) beats ❓


_TEAM_A = "Payments team. Build ledger services in Python, PostgreSQL, Kafka. Own reconciliation and payouts."
_TEAM_B = "Search team. Ranking and retrieval in Python, Elasticsearch, embeddings. Own relevance experiments."


def test_merge_duplicates_keeps_different_postings_with_same_title():
    """Two teams, one title: different IDs in the URL and different text are two vacancies, no text is lost."""
    a = _job("Berlin", url="https://boards.example.com/acme/jobs/4012345", description=_TEAM_A)
    b = _job("Berlin", url="https://boards.example.com/acme/jobs/4098765", description=_TEAM_B)
    merged = main.merge_duplicates([a, b])
    assert sorted(j.description for j in merged) == sorted([_TEAM_A, _TEAM_B])


def test_merge_duplicates_joins_same_text_with_different_ids():
    """One vacancy posted for two locations: different IDs, same text, one row."""
    a = _job("Berlin", url="https://boards.example.com/acme/jobs/4012345", description=_TEAM_A)
    b = _job("Madrid", url="https://boards.example.com/acme/jobs/4012399", description=_TEAM_A + " Madrid office.")
    merged = main.merge_duplicates([a, b])
    assert len(merged) == 1 and merged[0].location == "Berlin; Madrid"


def test_norm_url_and_url_ids():
    assert keys.norm_url("https://www.Example.com/Jobs/1/?utm_source=x&gh_jid=42") == "example.com/jobs/1?gh_jid=42"
    assert keys.url_ids("https://a.example/j/1234567") == {"1234567"}


def test_is_fresh_by_posted_date_and_by_first_seen():
    today = date(2026, 11, 25)
    assert main.is_fresh(_job(posted=datetime(2026, 11, 10, tzinfo=UTC)), {}, today, 30)
    assert not main.is_fresh(_job(posted=datetime(2026, 9, 1, tzinfo=UTC)), {}, today, 30)
    assert main.is_fresh(_job(), {}, today, 30)  # no date and never seen: new
    seen = {keys.norm_url("https://example.com/jobs/1"): "2026-09-01"}
    assert not main.is_fresh(_job(), seen, today, 30)


def test_load_seen_missing_or_broken_file(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(config, "SEEN_FILE", tmp_path / "seen.json")
    assert main.load_seen() == {}
    (tmp_path / "seen.json").write_text("{broken", encoding="utf-8")
    assert main.load_seen() == {}
    assert "broken" in caplog.text


def test_must_report_explains_why_board_is_missing(use_settings):
    names = ["Acme", "Globex", "Initech", "Umbrella"]
    use_settings(must_report_companies=names)
    ats = SimpleNamespace(
        failures={"Umbrella": "HTTP 500"},
        mapping={"Acme": {"platform": "greenhouse"}, "Initech": {"platform": None, "empty_board": "lever/initech"}},
    )
    fetched = [_job(), _job(url="https://example.com/jobs/2")]

    rows = {r[0]: r[1:] for r in main.must_report(ats, fetched, fetched[:1])}

    assert rows["Acme"] == (2, 1, "")
    assert rows["Globex"][2].startswith("check not finished")
    assert "empty board lever/initech" in rows["Initech"][2]
    assert rows["Umbrella"][2] == "HTTP 500"
