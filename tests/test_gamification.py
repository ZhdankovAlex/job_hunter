"""Gamification of applications: streak (weekends don't break it), weekly goal, XP and ranks, next step, wins, badges, the Progress page."""
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from jobhunter import applications_report as ar, gamification as g, progress_charts as pc
from jobhunter.mail import APPLIED, INTERVIEW, OFFER, OTHER, REJECTED, Application, Event

MON = date(2026, 11, 2)  # a Monday
NO_CV = Path("no-such-cv-dir")


def ev(d: date, kind: str, subject: str = "", thread: str = "t1") -> Event:
    """An event at noon UTC; thread="" — a record from applications_manual.toml (our ping, a note)."""
    return Event(datetime(d.year, d.month, d.day, 12, tzinfo=UTC), kind, subject, "hr@example.com", thread)


def staged(*apps: Application) -> list[tuple[Application, str]]:
    return [(a, ar.funnel_stage(a)) for a in apps]


def day(n: int) -> date:
    return MON + timedelta(days=n)


# --- streak ---

def streaks(days, today):
    """(current, best) streak — as the hero block and the "On fire" badge count it."""
    run, records = g._streak_walk(days, today)
    return run, len(records)


def test_weekend_does_not_break_streak():
    days = {day(i) for i in (0, 1, 2, 3, 4, 7)}  # Mon–Fri, empty weekend, Mon
    assert streaks(days, day(7)) == (6, 6)


def test_missed_workday_breaks_streak():
    days = {day(0), day(1), day(3), day(4)}  # Wednesday is empty
    assert streaks(days, day(4)) == (2, 2)


def test_today_without_action_keeps_streak():
    """Today is not over yet: an empty today does not reset the streak."""
    days = {day(0), day(1), day(2)}
    assert streaks(days, day(3)) == (3, 3)
    assert streaks(days, day(4)) == (0, 3)  # but yesterday's gap does


def test_weekend_action_does_not_add_to_streak():
    assert streaks({day(4), day(5), day(7)}, day(7)) == (2, 2)


# --- weekly goal and stars ---

def test_several_letters_from_one_company_a_day_is_one_application():
    acme = Application("Acme", [ev(day(0), APPLIED, "Applied"), ev(day(0), APPLIED, "Application received")])
    globex = Application("Globex", [ev(day(0), APPLIED)])
    led = g.ledger([acme, globex])
    assert g.week_counts(led) == {MON: 2}


def test_goal_weeks_and_five_stars():
    weeks = {MON + timedelta(weeks=i): 8 for i in range(5)} | {MON + timedelta(weeks=5): 3}
    assert g.goal_weeks(weeks, 8, MON + timedelta(weeks=5, days=2)) == (5, 5, 5)
    weeks[MON + timedelta(weeks=2)] = 7
    assert g.goal_weeks(weeks, 8, MON + timedelta(weeks=5, days=2)) == (4, 2, 2)


# --- XP and ranks ---

def test_xp_only_for_own_actions(tmp_path):
    """XP for applications (tailored — double) and pings; stages and rejections are employer decisions, no points."""
    (tmp_path / "2026-11-02").mkdir()
    (tmp_path / "2026-11-02" / "Acme_Python_Developer.md").write_text("cv", encoding="utf-8")
    acme = Application("Acme", [ev(day(0), APPLIED), ev(day(3), INTERVIEW, "Technical interview"),
                                ev(day(4), OFFER, "Offer")])
    globex = Application("Globex", [ev(day(0), APPLIED), ev(day(1), OTHER, "Pinged the recruiter", thread=""),
                                    ev(day(2), REJECTED)])
    parts = g.xp_breakdown(g.ledger([acme, globex]), staged(acme, globex), g.tailored_stems(tmp_path))
    assert parts == {"apply": 1, "apply_tailored": 1, "ping": 1}  # Acme tailored, Globex plain; one ping


def test_mail_letter_is_not_our_ping():
    """A recruiter's letter (other with a thread) is not our action and not a ping."""
    led = g.ledger([Application("Acme", [ev(day(0), OTHER, "Hi there")])])
    assert not led.pings and not led.action_days()


def test_cancelled_meeting_is_not_a_stage():
    led = g.ledger([Application("Acme", [ev(day(0), INTERVIEW, "Interview cancelled - Screen Call")])])
    assert not led.stages


def test_ranks_are_neutral_and_grow():
    assert g.rank(0) == ("Scout", "Organizer", 400)
    assert g.rank(2175)[:2] == ("Active candidate", "Strategist")
    assert g.rank(10**6) == ("Search expert", None, 0)
    assert g.rank_progress(800) == 0.5
    assert g.rank_progress(10**6) == 1.0
    names = " ".join(n for _, n in g.RANKS).lower()
    assert not any(w in names for w in ("junior", "middle", "senior", "lead", "offer"))
    assert [t for t, _ in g.RANKS] == sorted(t for t, _ in g.RANKS)


def test_no_offer_goal():
    """An offer is an employer decision, not a goal: there is no badge for it."""
    assert all(b.name != "Offer" for b in g.badges(dict.fromkeys(KEYS, 0)))


def test_xp_block_explains_the_total(tmp_path):
    """"Where XP comes from": a row per rule — weight × times, the total equals the XP in the rank tile."""
    (tmp_path / "2026-11-02").mkdir()
    (tmp_path / "2026-11-02" / "Acme_Python_Developer.md").write_text("cv", encoding="utf-8")
    apps = [Application("Acme", [ev(day(0), APPLIED), ev(day(1), APPLIED)]),
            Application("Globex", [ev(day(0), APPLIED), ev(day(1), OTHER, "Ping", thread="")])]
    game = g.build(day(2), staged(*apps), goal=8, cv_dir=tmp_path, jobs_dir=NO_CV)
    html = g.xp_html(game)
    assert "10 × 1" in html and "20 × 2" in html and "5 × 1" in html
    assert game.xp == 55 and '<td class="n">55</td>' in html and "55 XP" in g.stats_html(game)


def test_top_tiles_are_plain(tmp_path):
    """The tiles have no emoji before the number, the "Week" bar is the accent one; badge dates are short."""
    game = g.build(day(7), staged(Application("Acme", [ev(day(i), APPLIED) for i in range(5)])), goal=3,
                   cv_dir=NO_CV, jobs_dir=NO_CV)
    stats = g.stats_html(game)
    assert not any(icon in stats for icon in ("🎖", "🔥", "⭐")) and "meter goal" not in stats
    badges = g.badges_html(game)
    assert f"✅ {g.short(day(4))}<" in badges and day(4).isoformat() not in badges


def test_plural_and_short_date():
    assert g.plural(1, "application") == "1 application"
    assert g.plural(3, "company", "companies") == "3 companies"
    assert g.short(date(2026, 11, 5)) == "Nov 5"


# --- badge collection ---

KEYS = ["tailored", "screens", "techs", "finals", "best_streak", "goal_run", "rejections", "icebreakers", "rate"]


def badge(game: g.Game, name: str) -> g.Badge:
    return next(b for b in game.badges if b.name == name)


def test_badges_from_history():
    rejects = [Application(f"Co{i}", [ev(day(0), APPLIED), ev(day(1), REJECTED)]) for i in range(10)]
    week = Application("Acme", [ev(day(i), APPLIED) for i in range(5)] + [ev(day(5), INTERVIEW, "Final interview with CTO")])
    game = g.build(day(7), staged(*rejects, week), goal=8, cv_dir=NO_CV, jobs_dir=NO_CV)
    assert badge(game, "Unbreakable").earned and badge(game, "On fire").earned
    assert badge(game, "Finalist").earned and badge(game, "Sniper").earned
    assert not badge(game, "Icebreaker").earned and not badge(game, "Armor").earned
    # the day earned: the 10th rejection — Tue, the final — Sat, the fifth workday of the streak — Fri
    assert badge(game, "Unbreakable").earned_on == day(1)
    assert badge(game, "Finalist").earned_on == day(5) and badge(game, "On fire").earned_on == day(4)


def test_collection_has_three_rarities_per_track():
    game = g.build(day(0), [], goal=8, cv_dir=NO_CV, jobs_dir=NO_CV)
    assert len({b.name for b in game.badges}) == len(game.badges) == 3 * len(g.TRACKS) + len(g.SINGLES)
    assert {b.rarity for b in game.badges} == {0, 1, 2}
    for key, _, _, levels in g.TRACKS:  # within a track the target grows from common to legendary
        assert [t for _, t in levels] == sorted(t for _, t in levels), key


def test_showcase_is_limited_and_mixes_earned_and_nearest():
    stats = dict.fromkeys(KEYS, 0) | {"tailored": 30, "screens": 9, "techs": 2, "rejections": 39, "best_streak": 1}
    all_badges = g.badges(stats)
    shown = g.showcase(all_badges)
    assert len(shown) == g.SHOWCASE == 8
    assert sum(b.earned for b in shown) == 4
    near = [b for b in shown if not b.earned]
    assert near[0].name == "Armor" and near[1].name == "Wanted candidate"  # 39 of 40, 9 of 10
    assert len(g.showcase(all_badges[:3])) == 3


def test_page_hides_rest_of_collection():
    """The badges are one list, the showcase first: one row is visible, "All badges" expands the rest."""
    game = g.build(day(0), [], goal=8, cv_dir=NO_CV, jobs_dir=NO_CV)
    html = g.badges_html(game)
    toggle, listed = html.split('<ul class="badges">', 1)  # the toggle is in the heading row, above the list
    assert listed.count('<li class="badge') == 21
    names = [part.split('"', 1)[0] for part in listed.split('data-badge="')[1:]]
    assert names[:8] == [b.name for b in g.showcase(game.badges)]
    assert "All badges (0 of 21)" in toggle and "Collapse" in toggle and "<li" not in toggle


def rate_goal(apps: list[Application]) -> g.Badge:
    return badge(g.build(day(2), staged(*apps), goal=8, cv_dir=NO_CV, jobs_dir=NO_CV), "On target")


def test_conversion_goal_needs_enough_applications():
    few = [Application(f"Co{i}", [ev(day(0), APPLIED), ev(day(1), INTERVIEW, "Screen call")]) for i in range(5)]
    assert rate_goal(few).value == 0  # 5 applications — too few for a percentage
    many = few + [Application(f"Ignored{i}", [ev(day(0), APPLIED)]) for i in range(15)]
    assert (rate_goal(many).value, rate_goal(many).earned) == (25, True)  # 5 screenings of 20 applications


def test_icebreakers_need_our_ping_and_a_reply():
    def icebreakers(apps):
        return sum(g._first_reply_after_ping(a) is not None for a in apps)

    ping = ev(day(0), OTHER, "Wrote to the recruiter", thread="")
    assert icebreakers([Application("Acme", [ping])]) == 0
    assert icebreakers([Application("Acme", [ev(day(0), OTHER, "Recruiter wrote"), ping])]) == 0  # the reply came earlier
    replied = Application("Acme", [ping, ev(day(2), OTHER, "Re: Python role")])
    assert icebreakers([replied, Application("Globex", [ping, ev(day(3), INTERVIEW, "Call")])]) == 2


def test_progress_page_blocks_in_order(monkeypatch, tmp_path):
    monkeypatch.setattr(g, "CV_DIR", tmp_path)
    monkeypatch.setattr(g, "JOBS_DIR", tmp_path)
    page = g.page(day(0), [])
    # as in the prototype: tiles, the year map, Trends, "Where XP comes from" next to the wins, badges, analytics
    order = ['<header class="topbar"><h1>Progress</h1>', 'class="stats4"', "<h2>Activity over a year</h2>", 'id="trend"',
             '<div class="pair">', "<h2>Where XP comes from</h2>", "<h2>Recent wins", 'class="game ach"',
             'class="game more analytics"']
    assert [page.index(x) for x in order] == sorted(page.index(x) for x in order)
    assert "Next step" not in page and "💬" not in page  # it duplicated "Today"
    assert f"as of {g.short(day(0))}</span>" in page
    assert "Offer" not in page and 'href="/progress"' not in page
    assert "jobhunter.progress.badges" in page  # the "new" mark — via localStorage


# --- the next step of the week ---

def test_next_step_prep_link_carries_vacancy_and_stage():
    """"Open interview prep" carries the company and the stage (the prep page shows them) and the vacancy, if known."""
    soon = g.Soon("Acme", day(3), "system design", "https://example.com/jobs/1?a=b")
    step = g.next_step(day(1), soon, [], None, 8, 2)
    assert step.title == f"Prepare for the system design round with Acme on {g.short(day(3))}"
    assert step.link.endswith("/prep?company=Acme&stage=system+design&url=https%3A%2F%2Fexample.com%2Fjobs%2F1%3Fa%3Db")
    assert "architecture" in step.detail
    step = g.next_step(day(1), g.Soon("Acme", day(2), "live coding"), [], None, 8, 2)
    assert step.title == "Prepare for the live coding with Acme tomorrow"
    assert step.link.endswith("/prep?company=Acme&stage=live+coding")


def test_vacancy_url_from_manual_log(tmp_path, monkeypatch):
    """The link is from the latest event with a url in applications_manual.toml; the company by key, like in the report."""
    path = tmp_path / "apps.toml"
    path.write_text('[[application]]\ncompany = "Acme Inc"\nevents = [\n'
                    '  { date = 2026-11-01T12:00:00, kind = "applied", url = "https://example.com/old" },\n'
                    '  { date = 2026-11-05T12:00:00, kind = "applied", url = "https://example.com/new" },\n'
                    '  { date = 2026-11-06T12:00:00, kind = "interview", note = "technical" },\n]\n', encoding="utf-8")
    monkeypatch.setattr(g.config, "MANUAL_APPLICATIONS_FILE", path)
    assert g.vacancy_url("acme", NO_CV) == "https://example.com/new"
    assert g.vacancy_url("Globex", NO_CV) == ""
    # no link in the log — from the report archive, if the company has exactly one vacancy there; two — we don't guess
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    (jobs / "2026-11-02.json").write_text(json.dumps([
        {"company": "Globex", "url": "https://example.com/g1"}, {"company": "Initech", "url": "https://example.com/i1"},
        {"company": "Initech", "url": "https://example.com/i2"}]), encoding="utf-8")
    (jobs / "2026-11-03.json").write_text(json.dumps([{"company": "Globex Corp", "url": "https://example.com/g1"}]),
                                          encoding="utf-8")
    assert g.vacancy_url("Globex", jobs) == "https://example.com/g1"
    assert g.vacancy_url("Initech", jobs) == ""
    # the company's vacancies to pick from on the prep page: no repeats, fresh first
    assert [v["url"] for v in g.company_vacancies("Initech", jobs)] == ["https://example.com/i1", "https://example.com/i2"]
    assert g.company_vacancies("Globex", jobs) == [{"url": "https://example.com/g1", "title": "", "day": "2026-11-03",
                                                    "fit": None}]


def test_next_step_prep_without_link_hints_where_to_add_it():
    step = g.next_step(day(1), g.Soon("Acme", day(3), "technical"), [], None, 8, 2)
    assert "url=" not in step.link and "pick a vacancy" in step.detail


def test_next_step_rules_by_priority():
    soon = g.Soon("Acme", day(3), "technical")
    leads = ("2026-11-02", ["Globex", "Initech"])
    step = g.next_step(day(1), soon, ["Globex"], leads, 8, 2)
    assert step.kind == "interview" and "Acme" in step.title and "/prep?company=Acme&stage=" in step.link
    step = g.next_step(day(1), None, ["Co1", "Co2", "Co3", "Co4"], leads, 8, 2)
    assert step.kind == "ping" and "3 companies" in step.title and "Co1, Co2, Co3" in step.detail
    step = g.next_step(day(1), None, [], leads, 8, 2)
    assert step.kind == "leads" and "Globex, Initech" in step.detail and step.link.endswith("jobs_2026-11-02.html")
    assert "Nov 2" in step.title
    step = g.next_step(day(1), None, [], None, 8, 2)
    assert step.kind == "goal" and "6 applications" in step.title
    assert g.next_step(day(1), None, [], None, 8, 9).title.startswith("Weekly goal met")


def test_waiting_long_only_waiting_and_silent_over_week():
    old = Application("Old", [ev(day(0), APPLIED)])
    fresh = Application("Fresh", [ev(day(6), APPLIED)])
    pinged = Application("Pinged", [ev(day(0), APPLIED), ev(day(6), OTHER, "Ping", thread="")])
    staged_ = Application("Stage", [ev(day(0), APPLIED), ev(day(1), INTERVIEW, "Screen call")])
    rejected = Application("No", [ev(day(0), APPLIED), ev(day(1), REJECTED)])
    assert g.waiting_long([old, fresh, pinged, staged_, rejected], day(10)) == ["Old"]
    assert g.waiting_long([old], day(20)) == []  # longer than timeout_days() — already counts as a rejection


def test_fit_leads_skip_applied_and_weak(tmp_path):
    jobs = [{"company": "Acme Inc", "fit": 90}, {"company": "Globex", "fit": 85}, {"company": "Globex", "fit": 81},
            {"company": "Initech", "fit": 95}, {"company": "Weak", "fit": 60}]
    (tmp_path / "2026-11-01.json").write_text("[]", encoding="utf-8")
    (tmp_path / "2026-11-02.json").write_text(json.dumps(jobs), encoding="utf-8")
    applied = [Application("Acme", [ev(day(0), APPLIED)])]
    assert g.fit_leads(applied, tmp_path) == ("2026-11-02", ["Initech", "Globex"])
    assert g.fit_leads(applied, tmp_path / "missing") is None


def test_waiting_days_longest_first():
    """"Silent for over 7 days" on Today: the company and the days of silence, the longest first."""
    a = Application("A", [ev(day(2), APPLIED)])
    b = Application("B", [ev(day(0), APPLIED)])
    assert g.waiting_days([a, b], day(10)) == [("B", 10), ("A", 8)]
    assert g.waiting_long([a, b], day(10)) == ["B", "A"]


def test_reply_due_waiting_and_stalled_stages():
    """"Reply due" on Today: "waiting for an answer" longer than PING_AFTER_DAYS and stages without movement for
    NUDGE_AFTER_DAYS — longest first; a rejection, a fresh application and a future "Remind" note are left out."""
    nudge = ar.StatusIndex.NUDGE_AFTER_DAYS
    waiting = Application("Acme", [ev(day(0), APPLIED)])  # 10 days of silence
    stage = Application("Globex", [ev(day(0), APPLIED), ev(day(10 - nudge), INTERVIEW, "Interview invite")])
    fresh_stage = Application("Initech", [ev(day(9), INTERVIEW)])
    fresh = Application("Umbrella", [ev(day(8), APPLIED)])
    rejected = Application("Hooli", [ev(day(0), APPLIED), ev(day(1), REJECTED)])
    reminded = Application("Wayne", [ev(day(0), APPLIED), ev(day(14), OTHER, "Follow up", thread="")])
    due = g.reply_due([waiting, stage, fresh_stage, fresh, rejected, reminded], day(10))
    assert [(d.company, d.days, d.kind) for d in due] == [("Acme", 10, "waiting"), ("Globex", nudge, "active")]
    assert due[0].why == "follow up" and "next step" in due[1].why


def test_report_leads_lists_strong_jobs_without_application(tmp_path):
    """Strong vacancies of the latest report for Today: Fit ≥ LEAD_FIT, no application to the company, the best first;
    the counters — all in the report and strong ones (applied ones too)."""
    jobs = [{"company": "Acme Inc", "fit": 90, "title": "Backend", "url": "https://example.com/1", "location": "Remote"},
            {"company": "Globex", "fit": 85, "title": "Python Dev", "url": "https://example.com/2", "location": ""},
            {"company": "Globex", "fit": 81, "title": "Platform", "url": "https://example.com/3", "location": "Berlin"},
            {"company": "Weak", "fit": 60, "title": "Junior", "url": "https://example.com/4"}]
    (tmp_path / "2026-11-02.json").write_text(json.dumps(jobs), encoding="utf-8")
    leads = g.report_leads([Application("Acme", [ev(day(0), APPLIED)])], tmp_path)
    assert leads is not None
    assert (leads.day, leads.total, leads.strong) == ("2026-11-02", 4, 3)
    assert [(j["fit"], j["title"], j["company"]) for j in leads.jobs] == [(85, "Python Dev", "Globex"),
                                                                       (81, "Platform", "Globex")]
    assert leads.jobs[0]["where"] == "Remote" and leads.jobs[1]["where"] == "Berlin"
    assert g.report_leads([], tmp_path / "missing") is None


# --- recent wins ---

def test_wins_by_significance_and_limit():
    apps = [
        Application("Scr1", [ev(day(0), APPLIED), ev(day(8), INTERVIEW, "Screen call")]),
        Application("Scr2", [ev(day(0), APPLIED), ev(day(9), INTERVIEW, "Screen call")]),
        Application("Fin", [ev(day(0), APPLIED), ev(day(2), INTERVIEW, "Final interview")]),
        Application("Offerco", [ev(day(0), APPLIED), ev(day(3), OFFER, "Offer letter")]),
        Application("Tech", [ev(day(0), APPLIED), ev(day(4), INTERVIEW, "Technical interview")]),
        Application("Old", [ev(day(-60), APPLIED), ev(day(-50), INTERVIEW, "Final interview")]),
    ]
    game = g.build(day(10), staged(*apps), goal=5, cv_dir=NO_CV, jobs_dir=NO_CV)
    texts = [w.text for w in game.wins]
    assert len(texts) == g.WINS_LIMIT
    assert texts[:4] == ["Offer from Offerco", "Final with Fin", "Technical round with Tech",
                         "Screening with Scr2"]  # one screening — the freshest
    assert all("Old" not in t for t in texts)  # older than 30 days
    assert texts[4].startswith("Badge")


def test_wins_empty_page_has_hint():
    html = g.wins_html(g.build(day(0), [], goal=8, cv_dir=NO_CV, jobs_dir=NO_CV))
    assert "No events in 30 days yet" in html


def test_wins_always_shown_not_folding():
    """"Recent wins" is a plain block next to "Where XP comes from": it doesn't collapse. It used to be a <details>
    remembered in localStorage — once collapsed, it stayed hidden."""
    html = g.wins_html(g.build(day(0), [], goal=8, cv_dir=NO_CV, jobs_dir=NO_CV))
    assert html.startswith('<section class="game"><h2>Recent wins')
    assert "<details" not in html and 'data-fold="wins"' not in html


# --- an interview soon ---


def test_upcoming_interview_from_note_and_calendar_subject():
    note = Application("Acme", [ev(day(0), APPLIED), ev(day(1), INTERVIEW, "Tech round moved from 03.11 to 12.11", thread="")])
    cal = Application("Globex", [ev(day(1), INTERVIEW, "Invitation: Interview @ Wed Nov 11, 2026 2pm")])
    assert g.upcoming_interview([note, cal], day(7)) == ("Globex", date(2026, 11, 11), "screening", "")
    gone = Application("Globex", [*cal.events, ev(day(2), REJECTED)])
    assert g.upcoming_interview([note, gone], day(7)) == ("Acme", date(2026, 11, 12), "technical", "")
    sd = Application("Initech", [ev(day(8), INTERVIEW, "System design interview @ Fri Nov 13, 2026")])
    assert g.upcoming_interview([sd], day(9)).stage == "system design"


def test_heatmap_covers_a_year_and_future_is_empty():
    game = g.build(day(2), staged(Application("Acme", [ev(day(1), APPLIED)])), goal=8, cv_dir=NO_CV, jobs_dir=NO_CV)
    # the map is for a year: YEAR_WEEKS weeks, the last one is the current
    assert len(game.heat) == pc.YEAR_WEEKS == 53 and all(len(w) == 7 for w in game.heat)
    cell = game.heat[-1][1]
    assert cell is not None and (cell.day, cell.n) == (day(1), 1) and game.heat[-1][3] is None


def test_applications_page_has_no_game_block_and_funnel_on_top(monkeypatch, tmp_path):
    """Progress lives only on its own page; Applications has the conversion (funnel) on top, no duplicates."""
    monkeypatch.setattr(g, "CV_DIR", tmp_path)
    apps = [Application("Acme", [ev(day(0), APPLIED)])]
    page = ar.render(day(1), apps, [], "me@example.com")
    assert 'class="game"' not in page and "Week:" not in page
    body = page[page.index("<body>"):]
    assert body.index('class="tiles"') < body.index('class="views"') < body.index('class="bar"')


def test_typo_date_does_not_break_page():
    """A typo date 0001-01-01 from applications_manual.toml: Windows can't convert it to the local zone."""
    old = Event(datetime(1, 1, 1, 12, tzinfo=UTC), APPLIED, "", "manual", "")
    game = g.build(day(0), staged(Application("Acme", [old])), goal=8, cv_dir=NO_CV, jobs_dir=NO_CV)
    assert game.week_n == 0


def test_rejections_count_like_trend_chart():
    """Rejections in badges are as in "Trends": one company per day is one rejection. Three rejections of one company
    for different vacancies on different days — three."""
    many = Application("Payco", [ev(day(i), REJECTED, f"Role {i}") for i in range(3)] + [ev(day(2), REJECTED, "Again")])
    others = [Application(f"Co{i}", [ev(day(3), REJECTED)]) for i in range(7)]
    game = g.build(day(5), staged(many, *others), goal=8, cv_dir=NO_CV, jobs_dir=NO_CV)
    assert badge(game, "Unbreakable").earned  # 3 days of Payco + 7 companies = 10; two Payco rejections in a day — one
    assert badge(game, "Unbreakable").earned_on == day(3)


def test_heatmap_covers_longest_period_and_future_is_empty():
    game = g.build(day(2), staged(Application("Acme", [ev(day(1), APPLIED)])), goal=8, cv_dir=NO_CV, jobs_dir=NO_CV)
    # the map is a year: YEAR_WEEKS weeks, the last one is the current week
    assert len(game.heat) == pc.YEAR_WEEKS == 53 and all(len(w) == 7 for w in game.heat)
    cell = game.heat[-1][1]
    assert cell is not None and (cell.day, cell.n) == (day(1), 1) and game.heat[-1][3] is None
