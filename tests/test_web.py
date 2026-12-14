"""Smoke test of the web UI on empty data — as on a clean machine: pages open, the cache works."""
import json
import re

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    import web.app as web
    from jobhunter import config, progress

    jobs = tmp_path / "jobs"
    jobs.mkdir()
    monkeypatch.setattr(config, "JOBS_ARCHIVE_DIR", jobs)
    monkeypatch.setattr(config, "MAIL_CACHE_FILE", tmp_path / "mail_cache.json")
    monkeypatch.setattr(config, "MANUAL_APPLICATIONS_FILE", tmp_path / "applications_manual.toml")
    monkeypatch.setattr(web.cache, "WEB_CACHE_FILE", tmp_path / "web_cache.json")
    monkeypatch.setattr(web.cache, "_memory_cache", {})
    for name in ("PROGRESS_FILE", "HISTORY_FILE", "CONTROL_FILE"):  # tests never touch the real run state
        monkeypatch.setattr(progress, name, tmp_path / f"{name.lower()}.json")
    return TestClient(web.app), web, jobs


@pytest.mark.parametrize("path", ["/today", "/pipeline", "/sources", "/batch", "/calendar", "/profile", "/applications",
                                  "/progress", "/search", "/api/skills", "/cv", "/cover", "/prep", "/reports", "/market",
                                  "/api/market", "/companies", "/api/companies"])
def test_pages_open_without_data(client, path):
    http, _, _ = client
    assert http.get(path).status_code == 200


def test_sidebar_sections_tree(client):
    """The panel — 4 sections by the day's flow + "Settings" at the bottom; each page is in exactly one section."""
    http, web, _ = client
    sections = [*web.NAV, web.SETTINGS]
    assert [s[1] for s in sections] == ["Today", "Vacancies", "Applications", "Documents", "Settings"]
    keys = [key for s in sections for key, _, _ in s[3]]
    assert len(keys) == len(set(keys))
    assert {web.section_of(k)[0] for k in keys} == {s[0] for s in sections}  # type: ignore[index]
    assert web.section_of("companies")[0] == "vacancies"  # type: ignore[index]
    assert web.section_of("nope") is None
    for key in keys:
        assert http.get(f"/{key}").status_code == 200


def test_root_opens_today(client):
    http, _, _ = client
    r = http.get("/", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"] == "/today"


def test_today_summary_lists_strong_vacancies(client):
    http, web, jobs = client
    (jobs / "2026-11-30.json").write_text(json.dumps([
        {"company": "Acme", "fit": 91, "title": "Senior Backend Engineer", "url": "https://example.com/a",
         "location": "Remote"}]), encoding="utf-8")
    data = web.today_summary()
    assert data["leads"]["strong"] == 1 and data["leads"]["jobs"][0]["title"] == "Senior Backend Engineer"
    assert data["step"]["title"] and data["rank"]["name"] and data["week"]["goal"] > 0
    page = http.get("/today").text
    assert "Senior Backend Engineer" in page


def test_reports_mode_param_is_validated(client, monkeypatch):
    """/reports?mode=new passes the "Show" mode to the page; anything but a short word is dropped."""
    http, web, _ = client
    monkeypatch.setattr(web, "report_list", lambda: [{"date": "2026-11-30", "file": "jobs_2026-11-30.html",
                                                      "size_kb": 1, "built": "10:00", "md": False}])
    assert http.get("/reports?file=jobs_2026-11-30.html&mode=new").status_code == 200
    assert http.get("/reports?file=jobs_2026-11-30.html&mode=<x>").status_code == 200  # not echoed, not an error


def _run(status, stages, script="applications"):
    return {"script": script, "status": status, "elapsed": 100, "eta_total": None,
            "stages": [{"key": k, "status": s} for k, s in stages]}


def test_run_between_scripts_is_still_running(client):
    """Mail has finished, main.py has not written progress.json yet: that is not "the run is over" but the move to
    the next queue script. The end is only when the last script's done is written."""
    _, web, _ = client
    mail_done = _run("done", [("mail", "done")])
    d = web.run_state(dict(mail_done), ["main.py --no-telegram"])
    assert d["status"] == "running" and d["stage"] == "" and d["next_script"] == "main.py" and d["percent"] == 0
    assert web.run_state(dict(mail_done), ["applications.py", "main.py"])["status"] == "running"
    assert web.run_state(dict(mail_done), [])["status"] == "done"  # the queue is empty — the run really ended
    main_done = _run("done", [("fit", "done")], script="main")
    assert web.run_state(dict(main_done), ["main.py"])["status"] == "done"  # the last script wrote done
    failed = _run("failed", [("mail", "failed")])
    assert web.run_state(dict(failed), ["main.py"])["status"] == "failed"  # a failure is not hidden


def test_run_percent_is_one_number_for_strip_and_tab(client):
    """One overall % of a run for the bar, the badge and the tab: by time (run history), without history — by the
    number of stages; done — 100."""
    _, web, _ = client
    stages = [("a", "done"), ("b", "skipped"), ("c", "running"), ("d", "pending")]
    assert web.run_state(_run("running", stages), [])["percent"] == 50
    timed = _run("running", stages) | {"elapsed": 40, "eta_total": 960}
    assert web.run_state(timed, [])["percent"] == 4
    assert web.run_state(_run("done", stages), [])["percent"] == 100
    assert web.run_state(_run("failed", stages), [])["percent"] == 50


def test_prep_focus_on_company_and_stage(client):
    """/prep?company=&stage= (the button from "Today"): a title and a checklist for the stage; no link — the company's
    vacancies from the report archive to choose from."""
    http, _web, jobs = client
    (jobs / "2026-11-30.json").write_text(json.dumps([
        {"company": "Acme", "fit": 91, "title": "Lead Engineer", "url": "https://example.com/a1"},
        {"company": "Acme", "fit": 85, "title": "Senior Engineer", "url": "https://example.com/a2"}]), encoding="utf-8")
    assert http.get("/prep", params={"company": "Acme", "stage": "system design"}).status_code == 200
    assert http.get("/prep", params={"company": "Acme", "stage": "nonsense"}).status_code == 200  # falls back to technical
    from jobhunter import gamification as gm
    assert [v["title"] for v in gm.company_vacancies("Acme", jobs)] == ["Lead Engineer", "Senior Engineer"]


def test_skills_counts_are_cached_per_pattern(client):
    http, web, jobs = client
    (jobs / "2026-11-12.json").write_text(json.dumps([
        {"title": "Python Backend Developer", "company": "A", "text": "Python and PostgreSQL"},
        {"title": "Python Developer", "company": "B", "text": "Python, Kafka"},
    ]), encoding="utf-8")
    first = http.get("/api/skills").json()
    assert first["relevant"] == 2
    python = next(s for s in first["skills"] if s["name"] == "Python")
    assert python["matches"] == 2 and python["share"] == 100
    cached = web.cache._memory_cache["skills"]["value"]["matches"]
    assert python["pattern"] in cached
    assert http.get("/api/skills").json() == first  # the second time — from the cache, the same answer
    assert json.loads(web.cache.WEB_CACHE_FILE.read_text(encoding="utf-8"))["skills"]["value"]["relevant"] == 2


def test_reports_are_not_cached_by_browser(client):
    """Reports are rebuilt under the same name: the browser must check with the server every time."""
    http, _, _ = client
    assert http.get("/files/reports/no-such-report.html").headers["cache-control"] == "no-cache"
    assert "cache-control" not in http.get("/pipeline").headers


@pytest.mark.parametrize("path", ["/profile", "/cv", "/cover", "/prep", "/market", "/companies", "/search", "/sources"])
def test_page_head_rendered(client, path):
    """The ui.page_head macro: a page starts with the standard header with h1 — on empty data too."""
    http, _, _ = client
    main = http.get(path).text.split('<main class="page">', 1)[1].lstrip()
    assert main.startswith('<header class="page-head">'), main[:200]
    assert "<h1>" in main.split("</header>", 1)[0]


@pytest.mark.parametrize("path", ["/market"])  # "Applications" and "Progress" read reports/ — not substituted here
def test_empty_state_without_data(client, path):
    """No data — the ui.empty state with a hint on what to do, not a bare line."""
    http, _, _ = client
    assert '<div class="empty">' in http.get(path).text


def test_cv_list_refreshes_after_build(client):
    """After a build "Built CVs" updates without a reload: cv.js takes the #cv-built section from a fresh /cv
    (also when the list was empty — then the table replaces the empty state)."""
    http, _, _ = client
    assert 'id="cv-built"' in http.get("/cv").text
    js = http.get("/static/cv.js").text
    assert "getElementById('cv-built')" in js and "await refreshList()" in js


def test_foreign_host_rejected(client):
    """DNS rebinding: evil.test resolves to 127.0.0.1 and the browser sends Host: evil.test — rejected."""
    c, _, _ = client
    assert c.get("/progress", headers={"host": "evil.test"}).status_code == 400
    assert c.get("/progress", headers={"host": "127.0.0.1:8765"}).status_code == 200


def test_cross_site_post_rejected(client):
    c, _, _ = client
    r = c.post("/api/runs/current/stop", headers={"origin": "https://evil.test"})
    assert r.status_code == 403
    r = c.post("/api/runs/current/stop", headers={"sec-fetch-site": "cross-site"})
    assert r.status_code == 403


def test_tests_never_see_real_run_state(client):
    """Tests neither read nor write the real state/progress*.json: "Stop" takes the pid from there and kills the
    process — pytest used to kill a live run (test_same_origin_post_passes below)."""
    from jobhunter import config, progress
    real = config.ROOT / "state"
    for path in (progress.PROGRESS_FILE, progress.HISTORY_FILE, progress.CONTROL_FILE):
        assert path.parent != real, path


def test_same_origin_post_passes(client):
    """Own Origin reaches the handler: no run going — 409."""
    c, _, _ = client
    headers = {"host": "127.0.0.1:8765", "origin": "http://127.0.0.1:8765", "sec-fetch-site": "same-origin"}
    assert c.post("/api/runs/current/stop", headers=headers).status_code == 409


@pytest.mark.parametrize("url", ["foo", "ftp://example.com/job", "https://", "http://[bad"])
def test_bad_vacancy_url_is_422_not_500(client, url):
    """A link without http(s) never reaches Http: 422 with a clear message (was a 500 from requests.MissingSchema)."""
    c, _, _ = client
    for path in ("/api/cv", "/api/prep", "/api/cover"):
        r = c.post(path, json={"url": url})
        assert r.status_code == 422, (path, r.text)
        assert "http://" in r.json()["detail"]
    page = c.get("/prep", params={"url": url})
    assert page.status_code == 200 and "http://" in page.text


@pytest.mark.parametrize("url", ["http://127.0.0.1:8765/api/runs", "http://169.254.169.254/latest/meta-data",
                                 "http://192.168.1.1/", "http://router.lan/", "http://[::1]/", "http://0.0.0.0/"])
def test_vacancy_url_in_local_network_is_422(client, monkeypatch, url):
    """A link to this computer or the LAN is not read — 422 before any request (DNS is faked in conftest)."""
    c, web, _ = client
    fetched = []
    monkeypatch.setattr(web.vacancy_lookup, "fetch", lambda u, http=None: fetched.append(u))
    for path in ("/api/cv", "/api/prep", "/api/cover"):
        r = c.post(path, json={"url": url})
        assert r.status_code == 422, (path, r.text)
        assert "local network" in r.json()["detail"]
    page = c.get("/prep", params={"url": url})
    assert page.status_code == 200 and "local network" in page.text
    assert fetched == []


def test_vacancy_lookup_fetch_is_public_only(monkeypatch):
    from jobhunter import vacancy_lookup

    with pytest.raises(vacancy_lookup.VacancyNotFound, match="local network"):
        vacancy_lookup.fetch("http://10.0.0.1/job")


def test_skills_page_redirects_to_search(client):
    """"Search settings" holds everything that affects vacancy selection; the old /skills address leads to its tab."""
    http, web, _ = client
    keys = [key for s in [*web.NAV, web.SETTINGS] for key, _, _ in s[3]]
    assert "search" in keys and "skills" not in keys
    r = http.get("/skills", follow_redirects=False)
    assert r.status_code in (301, 302, 307, 308) and r.headers["location"] == "/search#skills"


def test_api_market_linkedin(client):
    http, _, jobs = client
    assert http.post("/api/market/linkedin", json={"text": "Backend"}).status_code == 409  # no runs yet
    (jobs / "2026-12-01.json").write_text(json.dumps([
        {"title": "Senior Python Developer", "company": "A", "text": "Python, Kafka, PostgreSQL required"},
    ]), encoding="utf-8")
    assert http.post("/api/market/linkedin", json={"text": ""}).status_code == 422
    r = http.post("/api/market/linkedin", json={"text": "Senior Python Developer\nKafka"})
    assert r.status_code == 200, r.text
    assert r.json()["headline"] == "Senior Python Developer"


def test_ddmm_filter_shortens_iso_dates() -> None:
    """Dates in the UI are DD.MM: an ISO date and a date with a time are shortened, anything else is left alone."""
    from web.app import ddmm, templates
    assert ddmm("2026-12-07") == "07.12"
    assert ddmm("2026-12-07 16:20") == "07.12 16:20"
    assert ddmm("07.12 10:44") == "07.12 10:44"
    assert ddmm("") == "" and ddmm(None) == ""
    assert templates.env.filters["ddmm"] is ddmm


def test_status_pill_filter_renders_one_component() -> None:
    """An application status ("🔴 Rejected — rejection by mail, 24.11") — a pill with a dot and grey details, no emoji."""
    from web.app import status_pill
    html = str(status_pill("🔴 Rejected — rejection by mail, 24.11"))
    assert '<span class="pill s-rejected">Rejected</span>' in html
    assert "rejection by mail, 24.11" in html and "🔴" not in html
    assert str(status_pill("🟡 Waiting for an answer, 03.12")).startswith('<span class="pill s-waiting">Waiting for an answer</span>')
    assert str(status_pill("")) == ""
    assert str(status_pill("<b>something else</b>")) == "&lt;b&gt;something else&lt;/b&gt;"


def test_nav_counter_counts_companies_in_process(client, monkeypatch) -> None:
    """The counter of "Applications" — companies with stages going or an offer."""
    from types import SimpleNamespace

    from jobhunter import applications_report as ar
    _, web, _ = client
    items = [("acme", None, ar.ACTIVE, ""), ("globex", None, ar.OFFER, ""), ("initech", None, ar.REJECTED, "")]
    monkeypatch.setattr(ar, "StatusIndex", lambda: SimpleNamespace(items=items))
    assert web.nav_counts() == {"applications": 2, "apps_total": 3}
    web.cache.WEB_CACHE_FILE.unlink(missing_ok=True)
    web.cache._memory_cache.clear()
    monkeypatch.setattr(ar, "StatusIndex", lambda: SimpleNamespace(items=items[2:]))
    assert web.nav_counts() == {"applications": 0, "apps_total": 1}


def test_sidebar_sections_markup(client):
    """The sidebar is flat: a section has a label and all its pages, the section of the open page is marked cur."""
    http, web, _ = client
    keys = [key for s in [*web.NAV, web.SETTINGS] for key, _, _ in s[3]]
    html = http.get("/companies").text
    assert '<div class="nav-sec cur" data-sec="vacancies">' in html
    assert '<div class="nav-sec" data-sec="documents">' in html
    assert '<div class="nav-sec-label nav-label">Documents</div>' in html
    assert '<a href="/companies" class="on" title="Companies" aria-current="page">' in html
    for key in keys:
        assert f'href="/{key}"' in html  # the pages of every section are visible
    assert 'data-sec="today"' not in html  # a one-page section is a plain link


def test_today_layout(client, tmp_path):
    """Today: a header with "Start run" and "Review new", "Next step", two tiles and the rank strip,
    strong vacancies on the left, calls and "reply due" on the right; the run block is a compact strip with "Stop" and a link
    to Pipeline (pipeline.js drives it through the same ids)."""
    http, _, jobs = client
    (jobs / "2026-11-30.json").write_text(json.dumps([
        {"company": "Acme", "fit": 91, "title": "Senior Backend Engineer", "url": "https://example.com/a",
         "location": "Remote"}]), encoding="utf-8")
    page = http.get("/today").text
    assert 'class="page-head"' in page and 'href="/reports?file=jobs_2026-11-30.html"' in page
    assert "Next step" in page and page.count('class="tile kpi"') == 2
    # gamification is one strip with a link to Progress: rank, streak, XP to the next one
    strip = page.split('class="card rank-strip"', 1)[1].split("</section>", 1)[0]
    assert "streak" in strip and "XP" in strip
    assert re.findall(r"<a [^>]*>[^<]*</a>", strip) == ['<a class="push small" href="/progress">Progress →</a>']
    assert "Senior Backend Engineer" in page and 'href="https://example.com/a"' in page
    assert "Reply due" in page and 'id="calls"' in page
    for id_ in ("run-strip", "headline", "overall-fill", "overall-pct", "overall-eta", "stop-btn", "script", "subline"):
        assert f'id="{id_}"' in page
    assert 'href="/pipeline"' in page and "http://127.0.0.1" not in page  # the step links are relative


def test_today_review_new_opens_report_on_new_mode(client, monkeypatch):
    """"Review new" opens the report right on "New" (mode `new` of the "Show" select in the report), not on all
    collected vacancies: /reports?…&mode=new hands the mode to the frame, reports.html sets it after load."""
    http, web, jobs = client
    (jobs / "2026-11-30.json").write_text("[]", encoding="utf-8")
    assert 'href="/reports?file=jobs_2026-11-30.html&amp;mode=new"' in http.get("/today").text
    monkeypatch.setattr(web, "report_list", lambda: [{"date": "2026-11-30", "file": "jobs_2026-11-30.html",
                                                      "size_kb": 1, "built": "10:00", "md": False}])
    page = http.get("/reports?file=jobs_2026-11-30.html&mode=new").text
    assert 'data-mode="new"' in page and "getElementById('mode')" in page
    assert 'data-mode="<' not in http.get("/reports?file=jobs_2026-11-30.html&mode=<x>").text  # a foreign value is ignored
    assert "data-mode" not in http.get("/reports?file=jobs_2026-11-30.html").text.split("<iframe", 1)[1].split(">", 1)[0]


def test_applications_head_in_one_row(client, monkeypatch):
    """Applications: a one-line header with "N companies", a search and the main button "＋ Add application";
    "＋ Event" and "↻ Refresh mail" are secondary."""
    http, web, _ = client
    monkeypatch.setattr(web, "nav_counts", lambda: {"apps_total": 3})
    main = http.get("/applications").text.split('<main class="full">', 1)[1].lstrip()
    head = main.split("</header>", 1)[0]
    assert main.startswith('<header class="page-head">') and "<h1>Applications</h1>" in head
    assert '<span class="count">3 companies</span>' in head and 'id="apps-q"' in head
    assert re.findall(r"<button([^>]*)>", head) == [' id="toggle-form"', ' data-run="applications"',
                                                     ' id="add-applied" class="primary"']


def test_command_palette_lists_every_page(client):
    """Ctrl+K: the go-to dialog is on every page, and its list is the same sections as in the sidebar (NAV + SETTINGS)."""
    http, web, _ = client
    html = http.get("/today").text
    assert '<dialog class="cmdk" id="cmdk"' in html and 'id="cmdk-open"' in html
    raw = re.search(r'<script id="cmdk-pages" type="application/json">(.*?)</script>', html, re.S)
    assert raw
    pages = [key for sec in json.loads(raw.group(1)) for key, _, _ in sec[3]]
    assert pages == [key for s in [*web.NAV, web.SETTINGS] for key, _, _ in s[3]]


def test_search_settings_page_has_skill_weights(client):
    """Search settings is everything that affects vacancy selection, in tabs; the first is skill weights (formerly "Skills").
    The old /skills address leads there, and Pipeline has a button to it."""
    http, web, _ = client
    keys = [key for s in [*web.NAV, web.SETTINGS] for key, _, _ in s[3]]
    assert "search" in keys and "skills" not in keys
    page = http.get("/search").text
    assert 'data-pane="skills"' in page and 'data-tab="skills"' in page and 'id="skill-table"' in page
    r = http.get("/skills", follow_redirects=False)
    assert r.status_code in (301, 302, 307, 308) and r.headers["location"] == "/search#skills"
    assert 'href="/search"' in http.get("/pipeline").text


def test_page_head_keeps_title_count_and_context_in_one_group() -> None:
    """The count and the context are one grey line "117 · …" in a group with h1 (.page-name, a shared baseline),
    not separate elements centred in the row: they used to stand at different heights."""
    from web.app import templates
    ui = templates.env.get_template("_ui.html").module
    html = str(ui.page_head("Companies", 117, ctx="17 industries"))
    assert '<div class="page-name"><h1>Companies</h1><span class="page-ctx"><span class="count">117</span> · 17 industries</span></div>' in html
    assert templates.env.filters["plural"](3, "company", "companies") == "3 companies"


def test_sources_tabs_and_open_table(client, monkeypatch, tmp_path):
    """Sources: sections as tabs in the header, the table of all sources is open at once, a filter and search above it."""
    http, web, _ = client
    sources = tmp_path / "sources.json"
    sources.write_text(json.dumps({
        "Acme": {"kind": "ats", "jobs": 5, "error": "", "platform": "lever", "slug": "acme", "robots": "ok"},
        "Globex": {"kind": "ats", "jobs": 0, "error": "", "robots": "disallowed", "robots_hosts": "globex.example"},
    }), encoding="utf-8")
    monkeypatch.setattr(web, "SOURCES_FILE", sources)
    monkeypatch.setattr(web.coverage, "gaps", lambda s: {
        "groups": [{"key": "no_board", "title": "Board not found", "hint": "", "count": 1}],
        "rows": [{"name": "Globex", "reason": "no_board", "detail": "", "checked": "2026-12-03"}], "reports": 1})
    html = http.get("/sources").text
    head = html.split('<header class="page-head">', 1)[1].split("</header>", 1)[0]
    assert "2 sources" in head
    for tab in ("all", "telegram", "freehire"):
        assert f'data-tab="{tab}"' in head
        assert f'data-pane="{tab}"' in html
    assert "<details class=\"card fold\"" not in html
    pane = html.split('data-pane="all"', 1)[1].split('data-pane="telegram"', 1)[0]
    assert pane.index('data-seg="gap"') < pane.index('id="q"') < pane.index('id="sources"')
    for column in ("Source", "Type", "Vacancies fetched", "Last run", "robots.txt", "Why empty"):
        assert f">{column}</th>" in pane
    assert "lever / acme" in pane and "checked 03.12" in pane
    assert '<span class="warn" title="globex.example">closed</span>' in pane  # robots.txt outcome from the run
    assert '<span class="ok">open</span>' in pane


def test_pipeline_layout(client) -> None:
    """Pipeline: a header with the last run and the start buttons, the stages as a strip above the tabs
    "Feed / Where vacancies come from / What is dropped" (three columns to the screen bottom stood almost empty)."""
    from jobhunter import progress
    http, _, _ = client
    page = http.get("/pipeline").text
    assert "no runs yet" in page
    progress.PROGRESS_FILE.write_text(json.dumps({"started": "2026-12-10T12:16:21"}), encoding="utf-8")
    page = http.get("/pipeline").text
    head = page.split('class="page-head"', 1)[1].split("</header>", 1)[0]
    assert "last run 10.12 12:16" in head
    for part in ('data-run="all"', 'data-run="main"', 'data-run="applications"', 'id="stop-btn"', 'href="/search"'):
        assert part in head
    assert page.index('class="skip-opts"') > page.index("</header>")
    assert [page.index(f'data-pane="{name}"') for name in ("log", "src", "drop")] == sorted(
        page.index(f'data-pane="{name}"') for name in ("log", "src", "drop"))
    assert page.index('id="stages"') < page.index('class="pf-tabs"') < page.index('id="feed"')
    for id_ in ("now", "skip-btn", "tiles", "kinds", "rejects", "errors-box"):
        assert f'id="{id_}"' in page


def test_today_layout_like_prototype(client, monkeypatch, tmp_path):
    """Today: the header with "Start a run" and "Review new", the next step, two tiles and the rank strip,
    strong vacancies on the left, calls and silent companies on the right; the run block is a compact strip."""
    http, _, jobs = client
    (jobs / "2026-11-30.json").write_text(json.dumps([
        {"company": "Acme", "fit": 91, "title": "Senior Backend Engineer", "url": "https://example.com/a",
         "location": "Remote"}]), encoding="utf-8")
    page = http.get("/today").text
    assert 'class="page-head"' in page and 'href="/reports?file=jobs_2026-11-30.html"' in page
    assert page.count('class="tile kpi"') == 2
    # gamification is one link strip to Progress: rank, streak, XP to the next one
    strip = page.split('class="card rank-strip"', 1)[1].split("</section>", 1)[0]
    assert "XP" in strip
    assert len(re.findall(r'<a [^>]*href="/progress"', strip)) == 1
    assert "Senior Backend Engineer" in page and 'href="https://example.com/a"' in page
    assert 'id="calls"' in page
    for id_ in ("run-strip", "headline", "overall-fill", "overall-pct", "overall-eta", "stop-btn", "script", "subline"):
        assert f'id="{id_}"' in page
    assert 'href="/pipeline"' in page and "http://127.0.0.1" not in page  # the step links are relative


def test_nav_counter_shows_companies_in_process(client, monkeypatch) -> None:
    """Applications in the menu shows the number of companies with stages or an offer; zero is hidden."""
    from types import SimpleNamespace

    from jobhunter import applications_report as ar
    http, web, _ = client
    items = [("acme", None, ar.ACTIVE, ""), ("globex", None, ar.OFFER, ""), ("initech", None, ar.REJECTED, "")]
    monkeypatch.setattr(ar, "StatusIndex", lambda: SimpleNamespace(items=items))
    assert '<span class="nav-count nav-label">2</span>' in http.get("/today").text
    web.cache.WEB_CACHE_FILE.unlink()  # the disk cache too: otherwise the page takes the previous counter
    web.cache._memory_cache.clear()
    monkeypatch.setattr(ar, "StatusIndex", lambda: SimpleNamespace(items=items[2:]))
    assert 'class="nav-count' not in http.get("/today").text


def test_pipeline_layout_like_prototype(client) -> None:
    """Pipeline: the header with the last run and start buttons, stages as a strip above the tabs
    log / where vacancies come from / what is dropped."""
    from jobhunter import progress
    http, _, _ = client
    page = http.get("/pipeline").text
    progress.PROGRESS_FILE.write_text(json.dumps({"started": "2026-12-10T12:16:21"}), encoding="utf-8")
    page = http.get("/pipeline").text
    head = page.split('class="page-head"', 1)[1].split("</header>", 1)[0]
    assert "10.12 12:16" in head
    for part in ('data-run="all"', 'data-run="main"', 'data-run="applications"', 'id="stop-btn"', 'href="/search"'):
        assert part in head
    assert page.index('class="skip-opts"') > page.index("</header>")
    assert [page.index(f'data-pane="{name}"') for name in ("log", "src", "drop")] == sorted(
        page.index(f'data-pane="{name}"') for name in ("log", "src", "drop"))
    assert page.index('id="stages"') < page.index('class="pf-tabs"') < page.index('id="feed"')
    for id_ in ("now", "skip-btn", "tiles", "kinds", "rejects", "errors-box"):
        assert f'id="{id_}"' in page
