"""Conclusions of "Search analytics": rejection speed, Fit vs outcome, the funnel — in plain language, with an action."""
import json
from datetime import UTC, date, datetime, timedelta

from jobhunter import search_insights as si
from jobhunter.mail import APPLIED, INTERVIEW, REJECTED, Application, Event

MON = date(2026, 11, 2)


def ev(d: date, kind: str) -> Event:
    return Event(datetime(d.year, d.month, d.day, 12, tzinfo=UTC), kind, "", "hr@example.com", "t")


def day(n: int) -> date:
    return MON + timedelta(days=n)


def rejected(name: str, applied: int, lag: int) -> tuple[Application, str]:
    return Application(name, [ev(day(applied), APPLIED), ev(day(applied + lag), REJECTED)]), "applied"


def test_fit_by_company_takes_best_fit_from_archive(tmp_path):
    (tmp_path / "2026-11-05.json").write_text(json.dumps([
        {"company": "Acme Inc", "fit": 62}, {"company": "Acme", "fit": 85}, {"company": "Globex", "fit": None}]),
        encoding="utf-8")
    (tmp_path / "2026-11-06.json").write_text("not json", encoding="utf-8")  # a broken file is skipped
    assert si.fit_by_company(tmp_path) == {"acme": 85}


def test_outcomes_join_fit_lag_and_silence():
    staged = [
        rejected("Acme", 0, 1),
        (Application("Globex", [ev(day(0), APPLIED), ev(day(3), INTERVIEW)]), "screen"),
        (Application("Initech", [ev(day(0), APPLIED)]), "applied"),
        (Application("Hooli", [ev(day(20), APPLIED)]), "applied"),
    ]
    out = {o.company: o for o in si.outcomes(staged, {"acme": 90, "globex": 70}, today=day(25))}
    assert (out["Acme"].fit, out["Acme"].lag, out["Acme"].rejected) == (90, 1, True)
    assert out["Globex"].reached and out["Globex"].fit == 70 and not out["Globex"].silent
    assert out["Initech"].silent and out["Initech"].fit is None  # 25 days without an answer
    assert not out["Hooli"].silent  # 5 days — too early


def test_fit_rows_by_bucket():
    staged = [rejected(f"Low{i}", 0, 5) for i in range(3)] + [
        (Application("High", [ev(day(0), APPLIED), ev(day(2), INTERVIEW)]), "screen")]
    fits = {"low0": 40, "low1": 55, "low2": 65, "high": 88}
    rows = {r.label: r for r in si.fit_rows(si.outcomes(staged, fits, today=day(30)))}
    assert (rows["under 60%"].applied, rows["under 60%"].rejected) == (2, 2)
    assert (rows["60–79%"].applied, rows["80%+"].reached) == (1, 1)
    assert rows[si.NO_FIT].applied == 0


def _titles(cards: list[si.Insight]) -> list[str]:
    return [c.title for c in cards]


def test_fast_rejects_with_good_fit_point_to_form_filters():
    """A rejection on the same or the next day with a high Fit: the skills match — the form cuts you off (location, permit)."""
    staged = [rejected(f"C{i}", 0, 0 if i < 7 else 6) for i in range(12)]
    fits = {f"c{i}": 85 for i in range(12)}
    cards = si.insights(si.outcomes(staged, fits, today=day(30)), staged)
    fast = next(c for c in cards if c.key == "fast")
    assert "form" in fast.title and "7 of 12" in fast.why and fast.link == "/search"


def test_fast_rejects_with_low_fit_point_to_cv():
    staged = [rejected(f"C{i}", 0, 1) for i in range(10)]
    cards = si.insights(si.outcomes(staged, {f"c{i}": 50 for i in range(10)}, today=day(30)), staged)
    fast = next(c for c in cards if c.key == "fast")
    assert "cv" in fast.title.lower() and fast.link == "/market"


def test_slow_rejects_mean_people_read_cv():
    staged = [rejected(f"C{i}", 0, 7) for i in range(10)]
    cards = si.insights(si.outcomes(staged, {}, today=day(30)), staged)
    assert next(c for c in cards if c.key == "fast").link == "/cv"


def test_fit_insight_when_high_fit_gets_more_stages():
    low = [rejected(f"L{i}", 0, 5) for i in range(6)]
    high = [(Application(f"H{i}", [ev(day(0), APPLIED), ev(day(3), INTERVIEW)]), "screen") for i in range(3)] + [
        rejected(f"H{i}", 0, 5) for i in range(3, 6)]
    fits = {**{f"l{i}": 50 for i in range(6)}, **{f"h{i}": 90 for i in range(6)}}
    staged = low + high
    card = next(c for c in si.insights(si.outcomes(staged, fits, today=day(30)), staged) if c.key == "fit")
    assert "80%+" in card.title and "50%" in card.why and "0%" in card.why


def test_funnel_insight_names_weak_step():
    staged = [rejected(f"C{i}", 0, 5) for i in range(25)] + [
        (Application("S", [ev(day(0), APPLIED), ev(day(3), INTERVIEW)]), "screen")]
    card = next(c for c in si.insights(si.outcomes(staged, {}, today=day(30)), staged) if c.key == "funnel")
    assert "screening" in card.title and "1 of 26" in card.why and card.link == "/market"
    techs = [(Application(f"T{i}", [ev(day(0), APPLIED), ev(day(3), INTERVIEW)]), "screen") for i in range(8)]
    staged2 = [rejected(f"C{i}", 0, 5) for i in range(12)] + techs + [
        (Application("X", [ev(day(0), APPLIED)]), "tech")]
    card = next(c for c in si.insights(si.outcomes(staged2, {}, today=day(30)), staged2) if c.key == "funnel")
    assert "technical" in card.title and card.link == "/prep"


def test_little_data_gives_no_conclusions():
    staged = [rejected("Acme", 0, 0)]
    cards = si.insights(si.outcomes(staged, {}, today=day(30)), staged)
    assert _titles(cards) == ["Too little data for conclusions yet"]


def test_html_escapes_and_links():
    card = si.Insight("fast", "⚡", "A <b>", "why", "do", "/market", "CV vs market")
    html = si.insights_html([card])
    assert "A &lt;b&gt;" in html and 'href="/market" target="_top"' in html


def test_fast_rejects_with_low_fit_point_to_resume():
    staged = [rejected(f"C{i}", 0, 1) for i in range(10)]
    cards = si.insights(si.outcomes(staged, {f"c{i}": 50 for i in range(10)}, today=day(30)), staged)
    fast = next(c for c in cards if c.key == "fast")
    assert "cv" in fast.title.lower() and fast.link == "/market"


def test_slow_rejects_mean_people_read_resume():
    staged = [rejected(f"C{i}", 0, 7) for i in range(10)]
    cards = si.insights(si.outcomes(staged, {}, today=day(30)), staged)
    assert next(c for c in cards if c.key == "fast").link == "/cv"
