"""Progress charts: events by day (applications, stages, correspondence, rejections), the year activity map (squares) and the rejection-lag histogram."""
import json
import re
from datetime import UTC, date, datetime, timedelta

from jobhunter import gamification as g, progress_charts as pc
from jobhunter.mail import APPLIED, INTERVIEW, OTHER, REJECTED, Application, Event

MON = date(2026, 11, 2)  # a Monday


def ev(d: date, kind: str, thread: str = "t1") -> Event:
    return Event(datetime(d.year, d.month, d.day, 12, tzinfo=UTC), kind, "", "hr@example.com", thread)


def day(n: int) -> date:
    return MON + timedelta(days=n)


def test_daily_counts_each_kind_once_per_company_and_day():
    led = g.ledger([
        Application("Acme", [ev(day(0), APPLIED), ev(day(0), APPLIED), ev(day(2), OTHER), ev(day(4), INTERVIEW)]),
        Application("Globex", [ev(day(0), APPLIED), ev(day(2), OTHER, thread=""), ev(day(3), REJECTED)]),
    ])
    rows = pc.daily(led, day(4), 5)
    assert [r["d"] for r in rows] == [day(i).isoformat() for i in range(5)]
    assert rows[0] == {"d": day(0).isoformat(), "applies": 2, "stages": 0, "messages": 0, "rejects": 0}
    assert rows[2]["messages"] == 2  # a letter in a thread and an own ping — both are correspondence
    assert rows[3]["rejects"] == 1 and rows[4]["stages"] == 1


def test_period_totals_compare_with_previous_period():
    led = g.ledger([Application("Acme", [ev(day(0), APPLIED), ev(day(5), APPLIED), ev(day(6), APPLIED)])])
    rows = pc.daily(led, day(6), 6)  # day(1)..day(6)
    assert pc.period_totals(rows, 3)["applies"] == (2, 0)
    assert pc.period_totals(rows, 3)["rejects"] == (0, 0)


def test_hex_grid_counts_own_actions_only():
    led = g.ledger([
        Application("Acme", [ev(day(1), APPLIED), ev(day(1), OTHER, thread=""), ev(day(1), OTHER)]),
        Application("Globex", [ev(day(1), INTERVIEW), ev(day(2), REJECTED)]),
    ])
    grid = pc.hex_grid(led, day(3), weeks=2)
    assert len(grid) == 2 and grid[0][0] is not None and grid[0][0].day == day(-7)
    cell = grid[1][1]
    assert cell is not None and (cell.applies, cell.stages, cell.pings, cell.n) == (1, 1, 1, 3)  # a letter in a thread — no
    assert grid[1][2] is not None and grid[1][2].n == 0  # a rejection isn't our action
    assert grid[1][4] is None  # Friday hasn't come yet


def test_hex_summary_active_days_and_busiest():
    led = g.ledger([Application("Acme", [ev(day(0), APPLIED), ev(day(2), APPLIED)]),
                    Application("Globex", [ev(day(2), APPLIED)])])
    s = pc.hex_summary(pc.hex_grid(led, day(3), weeks=1))
    assert (s.active, s.elapsed, s.total) == (2, 4, 3)
    assert s.busiest is not None and (s.busiest.day, s.busiest.n) == (day(2), 2)
    assert s.per_active == 1.5
    empty = pc.hex_summary(pc.hex_grid(g.ledger([]), day(3), weeks=1))
    assert (empty.active, empty.busiest, empty.per_active) == (0, None, 0.0)


def test_levels_by_quartiles_of_active_days():
    def grid(*ns: int) -> list[list[pc.HexDay | None]]:
        return [[pc.HexDay(day(i), applies=n) for i, n in enumerate(ns)]]
    bounds = pc.cuts(grid(1, 1, 2, 3, 5))
    assert [pc.level(n, bounds) for n in (0, 1, 2, 3, 5)] == [0, 1, 2, 3, 4]
    busy = pc.cuts(grid(8, 12, 15, 20, 21))  # many actions a day — the map doesn't "burn out" into one level
    assert sorted({pc.level(n, busy) for n in (8, 12, 15, 20, 21)}) == [1, 2, 3, 4]
    assert pc.cuts(grid(0, 0)) == (1, 2, 3)


def test_page_embeds_chart_data_and_hexes(monkeypatch, tmp_path):
    monkeypatch.setattr(g, "CV_DIR", tmp_path)
    monkeypatch.setattr(g, "JOBS_DIR", tmp_path)
    page = g.page(day(3), [(Application("Acme</script>", [ev(day(1), APPLIED)]), "applied")])
    raw = re.search(r'<script type="application/json" id="trend-data">(.*?)</script>', page, re.S)
    assert raw is not None
    data = json.loads(raw.group(1))
    assert data["periods"] == list(pc.PERIODS) and len(data["days"]) == 2 * max(pc.PERIODS)
    assert data["days"][-3]["applies"] == 1
    # one map for a year, the current week goes up to Thursday
    assert page.count('<rect class="sq') == 7 * (pc.YEAR_WEEKS - 1) + 4
    assert "Tue Nov 3: 1 application" in page


def _trend(page: str) -> dict:
    raw = re.search(r'<script type="application/json" id="trend-data">(.*?)</script>', page, re.S)
    assert raw is not None
    return json.loads(raw.group(1))


def test_all_time_period_covers_whole_history(monkeypatch, tmp_path):
    """The search is longer than 90 days: the "all time" button starts from the first event; without a long history there is none."""
    monkeypatch.setattr(g, "CV_DIR", tmp_path)
    monkeypatch.setattr(g, "JOBS_DIR", tmp_path)
    first = day(3) - timedelta(days=250)
    page = g.page(day(3), [(Application("Acme", [ev(first, APPLIED), ev(day(1), APPLIED)]), "applied")])
    data = _trend(page)
    assert data["periods"] == [*pc.PERIODS, 251]  # from the first event to today inclusive
    assert len(data["days"]) >= 251 and data["days"][-251]["d"] == first.isoformat()
    assert re.search(r'data-p="251"[^>]*>all time</button>', page)

    short = _trend(g.page(day(3), [(Application("Acme", [ev(day(1), APPLIED)]), "applied")]))
    assert short["periods"] == list(pc.PERIODS)  # a history shorter than 90 days needs no "all time"


def test_applies_tile_shows_distinct_companies(monkeypatch, tmp_path):
    """On Applications one company on different days is several units (205), in the funnel — one company (162).
    Under the number on the tile — how many companies that is for the chosen period."""
    monkeypatch.setattr(g, "CV_DIR", tmp_path)
    monkeypatch.setattr(g, "JOBS_DIR", tmp_path)
    old = day(3) - timedelta(days=60)
    page = g.page(day(3), [
        (Application("Acme", [ev(old, APPLIED), ev(day(1), APPLIED), ev(day(2), APPLIED)]), "applied"),
        (Application("Globex", [ev(day(2), APPLIED)]), "applied"),
    ])
    data = _trend(page)
    assert sum(r["applies"] for r in data["days"][-30:]) == 3  # Acme twice + Globex
    assert data["companies"] == {"30": 2, "90": 2}  # but two companies; Acme 60 days ago is the same company
    assert '<span class="sub"></span>' in page  # room for the "to 2 companies" caption


def test_year_map_summary_and_top_stats(monkeypatch, tmp_path):
    """One map for a year with a year summary line under it; on top — four tiles, like in the prototype."""
    monkeypatch.setattr(g, "CV_DIR", tmp_path)
    monkeypatch.setattr(g, "JOBS_DIR", tmp_path)
    old = day(3) - timedelta(days=200)
    page = g.page(day(3), [
        (Application("Acme", [ev(day(1), APPLIED)]), "applied"),
        (Application("Globex", [ev(old, APPLIED)]), "applied"),
    ])
    year = page[page.index('<section class="game year">'):]
    year = year[:year.index("</section>")]
    assert year.count('aria-label="Activity by day"') == 1
    assert "2 active days" in year and "2 actions" in year
    stats = page[page.index('class="stats4"'):page.index('<section class="game year">')]
    for label in ("Rank", "Workday streak", "Week", "Goal weeks in a row"):
        assert f'<div class="lbl">{label}</div>' in stats


def test_reject_lags_from_last_apply_before_reject():
    """Days from application to rejection: from the last application to the company no later than the rejection; a rejection without one is skipped."""
    led = g.ledger([
        Application("Acme", [ev(day(0), APPLIED), ev(day(5), REJECTED)]),
        Application("Globex", [ev(day(0), APPLIED), ev(day(10), APPLIED), ev(day(12), REJECTED),
                               ev(day(20), APPLIED)]),  # a repeat application after the rejection doesn't count
        Application("Initech", [ev(day(3), REJECTED)]),  # no application in the book
        Application("Hooli", [ev(day(1), APPLIED), ev(day(1), REJECTED)]),  # a rejection on the same day
    ])
    assert sorted(pc.reject_lags(led)) == [0, 2, 5]


def test_lag_buckets_cover_all_lags():
    buckets = pc.lag_buckets([0, 3, 4, 7, 8, 14, 15, 21, 22, 90])
    assert [label for label, _ in buckets] == ["0–3", "4–7", "8–14", "15–21", "22+"]
    assert [n for _, n in buckets] == [2, 2, 2, 2, 2]
    assert [n for _, n in pc.lag_buckets([])] == [0, 0, 0, 0, 0]


def test_page_shows_squares_share_toggle_and_reject_lags(monkeypatch, tmp_path):
    """The map is squares, "Trends" has a "Counts / Shares" toggle, below — the "from application to rejection" histogram."""
    monkeypatch.setattr(g, "CV_DIR", tmp_path)
    monkeypatch.setattr(g, "JOBS_DIR", tmp_path)
    page = g.page(day(10), [
        (Application("Acme", [ev(day(0), APPLIED), ev(day(5), REJECTED)]), "applied"),
        (Application("Globex", [ev(day(1), APPLIED), ev(day(10), REJECTED)]), "applied"),
    ])
    assert '<rect class="sq h' in page and 'href="#hx"' not in page
    assert 'data-m="count"' in page and 'data-m="share"' in page
    # as in the prototype: a collapsed "Search analytics", inside — tiles and columns
    lags = page[page.index('<details class="game more analytics">'):]
    lags = lags[:lags.index("</details>")]
    assert "<summary><b>Search analytics</b>" in lags
    assert re.findall(r'<b class="n">(\d+)</b>', lags) == ["0", "1", "1", "0", "0"]  # 5 and 9 days
    assert re.findall(r'<div class="kpi-v">([^<]+)</div>', lags) == ["7 days", "2", "100%"]  # median, total, within 2 weeks
    empty = g.page(day(10), [(Application("Acme", [ev(day(0), APPLIED)]), "applied")])
    assert 'class="lag-bars"' not in empty  # no rejections — no histogram


def test_trend_is_flat_and_says_difference_in_words():
    """"Trends" has no gradients; the difference from the previous period is "+1 vs previous 30 days", not "↓14"."""
    assert "gradient" not in pc.CSS and "linearGradient" not in pc.SCRIPT
    assert "' vs previous '" in pc.SCRIPT and "↓" not in pc.SCRIPT and "↑" not in pc.SCRIPT
