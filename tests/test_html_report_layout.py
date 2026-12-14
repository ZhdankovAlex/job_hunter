"""The vacancies report like the "Reports" screen of the prototype: a narrow table + a preview of the selected vacancy on the right."""
import re
from datetime import UTC, date, datetime

from jobhunter import html_report
from jobhunter.models import Job

DAY = date(2026, 11, 12)
STATS = {"matched": 1, "in_sheet": 0, "mapped": 1, "companies": 1, "fetched": 1, "rejected": []}


def make_job(title="Senior Python Developer", company="Acme", fit=86, **kw) -> Job:
    j = Job(company=company, title=title, location="Remote", url=f"https://{company.lower()}.example/{title}",
            source="test", posted=datetime(2026, 11, 11, tzinfo=UTC), description="Python, PostgreSQL", **kw)
    j.cv_fit = fit
    j.cv_have, j.cv_core_have, j.cv_core_missing = ["Python"], ["Python"], ["Kafka"]
    j.cv_nice_missing = ["Go"]
    return j


def page_for(*jobs) -> str:
    return html_report.render(DAY, list(jobs), dict(STATS))


def test_row_has_only_five_narrow_columns():
    row = html_report._main_row(make_job(), DAY, is_top=False, idx=3)
    cells = re.findall(r"<td[^>]*>(.*?)</td>", row)
    assert len(cells) == 5
    assert '<span class="fitb hi">86</span>' in cells[0]
    assert "<b>Senior Python Developer</b>" in cells[1] and cells[2] == "Acme" and cells[3] == "Remote"
    assert cells[4] == "yesterday"  # the salary is only in the preview
    assert 'data-i="3"' in row and 'data-fit="86"' in row and 'data-url="https://acme.example/' in row
    # the CV / letter buttons and skills are not in the row, but in the preview
    assert "/cv?" not in re.sub(r'data-url="[^"]*"', "", row) and "pill" not in row


def test_page_header_filters_and_split():
    page = page_for(make_job())
    head = page[page.index('<header class="topbar">'):page.index("</header>")]
    assert f"<h1>Report for {html_report.short(DAY)}</h1>" in head and "1 vacancy" in head
    assert 'id="q"' in head and '<select id="mode"' in head and '<select id="fit"' in head
    # the modes of the former pills are kept: Fit ≥ 80 is in the second select
    for mode in ("all", "new", "top", "ok", "full", "reloc", "check"):
        assert f'<option value="{mode}" data-label=' in head, mode
    assert '<option value="80" data-label="Fit ≥ 80">Fit ≥ 80 (1)</option>' in head
    head_row = re.search(r'<table id="jobs"><thead><tr>(.*?)</tr>', page).group(1)
    assert re.findall(r"<th[^>]*>([^<]+)</th>", head_row) == ["Fit", "Role", "Company", "Format", "Date"]
    assert '<aside class="panel pv" id="pv"' in page
    # between the table and the preview there is a border you can drag; the preview width is remembered
    assert '<div class="gutter" id="gutter" role="separator"' in page
    assert page.index('<div class="gutter"') < page.index('<aside class="panel pv"')
    assert "var(--pv-w, " in html_report._JOBS_CSS and "'report-pv-w'" in html_report._JOBS_JS


def test_applied_button_disabled_while_company_in_progress():
    """"Applied" is inactive if the company already has an application in progress (waiting, stages, on hold) — the
    "📬" mark next to it says so; the reason is in the hint. After a rejection the button works again."""
    def button(**kw) -> str:
        return html_report._actions(make_job(**kw))

    assert "disabled" not in button() and ">Applied</a>" in button()
    waiting = button(app_status="🟡 Waiting for an answer — 1 day without an answer, Dec 3")
    assert '<button class="btn" type="button" disabled' in waiting and "Waiting for an answer" in waiting
    assert "<a " not in waiting
    assert "disabled" in button(app_status="🟢 In stages, Dec 1") and "disabled" in button(app_status="⏸️ On hold")
    for done in ({"app_status": "🔴 Rejected — a rejection by mail, Sep 3"},
                 {"app_status": "🟠 Declined by you, Dec 2"}):
        assert "disabled" not in button(**done), done


def test_preview_template_per_row_with_actions_and_why_fit():
    page = page_for(make_job(), make_job("Backend Engineer", "Globex", fit=55))
    assert page.count('<template id="pv-') == 2 and 'data-i="1"' in page
    pv = page[page.index('<template id="pv-0">'):page.index("</template>")]
    # the title is a link to the vacancy; of the buttons only "Applied", no bold primary one
    assert '<h2><a href="https://acme.example/Senior Python Developer" target="_blank"' in pv
    assert ">Applied</a>" in pv and "btn primary" not in pv
    for label in ("Vacancy ↗", "1 page", "Letter", "Prep", "CV for the vacancy", "to a recruiter", "referral"):
        assert label not in pv, label
    assert "Acme recruiter" in pv.replace("%20", " ") and "engineering manager" not in pv.replace("%20", " ")
    assert "<h3>Why this Fit</h3>" in pv
    assert '<span class="pill ok">Python</span>' in pv and '<span class="pill warn">Kafka</span>' in pv
    assert '<span class="pill">Go</span>' in pv
    # the details are collapsed by default
    more = pv[pv.index('<details class="more">'):]
    assert "<summary>Details</summary>" in more and "<details class=\"more\" open" not in pv
    for label in ("Geo", "Salary", "Source", "Score"):
        assert f"<dt>{label}</dt>" in more, label
    assert "<dt>Status</dt>" not in pv


def test_date_column_sorts_as_number():
    """The "Date" sort key is a number: an ISO date string is a year for parseFloat, and the sort didn't work."""
    old = make_job()
    old.posted = datetime(2026, 10, 1, tzinfo=UTC)
    keys = [float(re.findall(r'data-sort="([^"]*)"', html_report._main_row(j, DAY, False))[-1])
            for j in (make_job(), old)]
    assert keys[0] > keys[1]


def test_location_lists_are_shortened():
    codes = ", ".join(["AD", "AE", "AL", "AO", "AT", "AZ", "BA", "BE", "BG", "BH"] * 6)
    assert html_report.short_location(codes + " (remote)") == "Worldwide (remote)"
    europe = ("Amsterdam, Netherlands; Remote - Europe; Albania, Andorra, Austria, Belgium, "
              "Bosnia and Herzegovina, Bulgaria, Croatia")
    assert html_report.short_location(europe) == "Amsterdam, Netherlands; Remote - Europe"
    assert html_report.short_location("Poland, Germany, Spain, Portugal, Italy, France") == "6 countries"
    assert html_report.short_location("Berlin, Germany") == "Berlin, Germany"
    assert html_report.short_location("") == "Remote"
    j = make_job()
    j.location = codes
    row = html_report._main_row(j, DAY, False)
    assert ">Worldwide</td>" in row and f'title="{codes}"' in row


def test_preview_marks_only_about_applications():
    """The preview has only the application / rejection / company-in-the-table marks; penalties, the range, caveats — no."""
    j = make_job()
    j.penalties, j.app_status, j.referral = ["level"], "interview Dec 5", True
    pv = html_report._preview(j, DAY, is_top=False)
    assert "📬 interview Dec 5" in pv and "penalty" not in pv and "referral" not in pv


def test_fit_badge_levels():
    assert html_report._fit_badge(make_job(fit=80)) == '<span class="fitb hi">80</span>'
    assert html_report._fit_badge(make_job(fit=60)) == '<span class="fitb mid">60</span>'
    assert html_report._fit_badge(make_job(fit=59)) == '<span class="fitb">59</span>'
    assert html_report._fit_badge(make_job(fit=-1)) == '<span class="fitb">—</span>'


def test_keyboard_and_disk_mode():
    """↑/↓ through the list (no j/k: a stray letter moved the selection); the preview is from <template>, no requests:
    the report works opened from disk too."""
    page = page_for(make_job())
    for key in ("'ArrowDown'", "'ArrowUp'"):
        assert key in html_report._JOBS_JS
    assert "'j'" not in html_report._JOBS_JS and "'k'" not in html_report._JOBS_JS
    assert "fetch(" not in page and "/api/" not in page
    assert page.index(html_report.THEME_JS) < page.index("<style>")


def test_empty_report_renders():
    page = html_report.render(DAY, [], {})
    assert "No vacancies in the report" in page and '<table id="jobs"' not in page
