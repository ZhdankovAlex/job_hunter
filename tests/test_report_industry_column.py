"""The "Industry" column in reports instead of "Category" (the role type stays a sort key)."""
from datetime import date
from pathlib import Path

from jobhunter import html_report, industry, report
from jobhunter.models import Job


def make_job(industries: list[str]) -> Job:
    j = Job("Acme", "Python Developer", "Remote", "https://example.com/1", "test")
    j.industries = industries
    return j


def test_labels_text_skips_other_and_marks_empty():
    assert industry.labels_text(["igaming", "other"]) == "iGaming / betting"
    assert industry.labels_text(["fintech", "crypto"]) == "Banks / fintech, Crypto / web3"
    assert industry.labels_text([]) == "—" and industry.labels_text(["other"]) == "—"


def test_html_industry_in_preview_not_in_row():
    """The report's narrow table has no industry (the filter finds it); the industry tags are in the vacancy preview."""
    job, day = make_job(["igaming"]), date(2026, 1, 1)
    row = html_report._main_row(job, day, is_top=False)
    assert "tag ind" not in row and "iGaming" not in row
    assert "igaming / betting" in row  # data-q: the text filter finds the vacancy by industry
    pv = html_report._preview(job, day, is_top=False)
    assert "tag ind" in pv and "iGaming / betting" in pv and "Backend" not in pv


def test_html_preview_without_industry_has_no_tags():
    assert "tag ind" not in html_report._preview(make_job([]), date(2026, 1, 1), is_top=False)


def test_markdown_headers_say_industry():
    src = Path(report.__file__).read_text(encoding="utf-8")
    assert "| Category |" not in src and src.count("| Industry |") == 1
