"""Score breakdown in the reports: HTML — a tooltip on the number, Markdown — briefly next to the score."""
from datetime import date

from jobhunter import html_report, report
from jobhunter.models import Job
from jobhunter.relevance import ScorePart

PARTS = [ScorePart("skill", "Python", 3), ScorePart("skill", "Kafka", 2),
         ScorePart("rule", "title_python", 100), ScorePart("rule", "outsourcing_text", -1000)]


def make_job(parts=PARTS) -> Job:
    j = Job("Acme", "Python Developer", "Remote", "https://example.com/1", "test")
    j.score_parts = list(parts)
    j.relevance = sum(p.points for p in parts)
    return j


def test_html_preview_shows_score_without_parts():
    """The preview shows only the number; the breakdown lives in Markdown and in "Rejected"."""
    pv = html_report._preview(make_job(), date(2026, 1, 1), is_top=False)
    assert "<dt>Score</dt><dd>-895</dd>" in pv and "title_python" not in pv


def test_html_preview_without_parts_has_plain_number():
    pv = html_report._preview(make_job([]), date(2026, 1, 1), is_top=False)
    assert "<dt>Score</dt><dd>0</dd>" in pv


def test_rejected_table_keeps_parts_on_hover():
    """In "Rejected by filters" the score keeps its breakdown as a tooltip on the number."""
    assert html_report._score_td(make_job()).startswith('<td class="n why" title="Python +3&#10;')
    assert html_report._score_td(make_job([])) == '<td class="n">0</td>'


def test_markdown_score_cell_is_short():
    assert report._score_cell(make_job()) == "**-895** <sub>skills +5, title_python +100, outsourcing_text -1000</sub>"
    assert report._score_cell(make_job([])) == "**0**"


def test_markdown_top_section_shows_parts():
    text = "\n".join(report._top_section([make_job()], []))
    assert "**-895** <sub>skills +5, title_python +100, outsourcing_text -1000</sub>" in text
