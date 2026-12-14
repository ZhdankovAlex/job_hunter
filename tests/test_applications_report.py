"""Application status and funnel: a repeated process, cancelled meetings, "declined by you", days of silence."""
import re
from datetime import UTC, date, datetime, timedelta

from jobhunter import applications_report as ar, mail
from jobhunter.mail import APPLIED, DECLINED, INTERVIEW, OTHER, PAUSED, REJECTED, Application, Event


def app(*events):
    """app((-30, APPLIED, "subject"), …) — events by day relative to the test's "now"."""
    # thread — as for a letter from mail (events from applications_manual.toml have none)
    return lambda at: Application("Acme", [Event(at(d), k, s, "hr@acme.com", "t1") for d, k, s in events])


def status(make, at, now):
    return ar.effective_status(make(at), "", now)[0]


def test_reapplied_with_new_stages_is_active(at, now):
    """Rejected in summer, applied again, then an HR interview — stages are going on, not "waiting for an answer"."""
    make = app((-130, APPLIED, "Applied"), (-120, REJECTED, "Rejected"),
               (-2, APPLIED, "The recruiter wrote again"), (-1, INTERVIEW, "HR interview"))
    assert status(make, at, now) == ar.ACTIVE
    assert ar.effective_status(make(at), "", now)[1] == "applied again after a rejection"


def test_old_stages_before_reapply_do_not_count(at, now):
    """Stages happened before the new application (for another vacancy) — the new process is still waiting for an answer."""
    make = app((-140, APPLIED, "Applied"), (-137, REJECTED, "Application update"),
               (-128, INTERVIEW, "Select availability for Screen Call"),
               (-120, INTERVIEW, "Interview cancelled - Screen Call"),
               (-17, APPLIED, "Application confirmed"), (-6, APPLIED, "Application confirmed"))
    assert status(make, at, now) == ar.WAITING


def test_cancelled_series_is_not_a_stage(at):
    """Pick a slot → confirmation → reminder → cancellation: the stage did not happen."""
    make = app((-10, APPLIED, "Applied"), (-8, INTERVIEW, "Select availability for Screen Call"),
               (-7, INTERVIEW, "Confirmation - Screen Call"), (-5, INTERVIEW, "Interview cancelled - Screen Call"))
    assert ar.funnel_stage(make(at)) == "applied"


def test_stage_after_cancelled_series_counts(at):
    """One meeting was cancelled, a month later there was a real technical stage — it counts."""
    make = app((-60, APPLIED, "Applied"), (-55, INTERVIEW, "Screen Call"), (-54, INTERVIEW, "Meeting cancelled"),
               (-10, INTERVIEW, "Technical interview"))
    assert ar.funnel_stage(make(at)) == ar.TECH


def test_final_by_word_in_note(at):
    make = app((-20, APPLIED, "Applied"), (-5, INTERVIEW, "Booked the final technical interview"))
    assert ar.funnel_stage(make(at)) == ar.FINAL


def test_declined_by_me(at, now):
    make = app((-40, APPLIED, "Applied"), (-30, INTERVIEW, "Tech"), (-1, DECLINED, "Declined"))
    assert status(make, at, now) == ar.DECLINED


def test_silence_turns_into_rejection(at, now):
    make = app((-(ar.timeout_days() + 1), APPLIED, "Applied"))
    assert status(make, at, now) == ar.REJECTED


def test_future_event_gives_zero_silence(at, now):
    """An event written in advance (a scheduled meeting) is not "-1 day of silence" and not a rejection."""
    make = app((-3, APPLIED, "Applied"), (0.2, INTERVIEW, "Final tomorrow"))
    st, why = ar.effective_status(make(at), "", now)
    assert st == ar.ACTIVE
    assert "-" not in why


def test_other_letters_do_not_change_status(at, now):
    make = app((-5, INTERVIEW, "Screen"), (-1, OTHER, "Just correspondence"))
    assert make(at).status == INTERVIEW
    assert status(make, at, now) == ar.ACTIVE


def test_render_history_marks_cancelled_and_hides_silence_for_closed(at, now):
    open_app = app((-10, APPLIED, "Applied"), (-8, INTERVIEW, "Screen Call"), (-7, INTERVIEW, "Interview cancelled"))(at)
    closed = Application("Closed Inc", [Event(at(-50), APPLIED, "Applied", "x", ""),
                                        Event(at(-40), REJECTED, "Rejected", "x", "")])
    page = ar.render(now.date(), [open_app, closed], [], "me@example.com")
    assert "cancelled" in page
    row = page[page.index("Closed Inc"):].split("</tr>")[0]
    assert '<td class="n muted" data-sort="-1" title="the process took' in row  # not silence but the process length


def test_cancellation_after_rejection_keeps_rejection(at, now):
    """A rejection letter, 20 minutes later "Meeting cancelled". This is a rejection, not "no answer after a stage"."""
    make = app((-110, APPLIED, "Applied"), (-108, INTERVIEW, "Meeting invite: First stage interview"),
               (-105, REJECTED, "Update on your application"),
               (-105 + 0.01, INTERVIEW, "Meeting cancelled: First stage interview"))
    assert ar.effective_status(make(at), "", now) == (ar.REJECTED, "rejection in the correspondence")


def test_manual_stage_survives_cancelled_series(at):
    """A screening written by hand stays a stage even if the letters about the meeting ended with a cancellation."""
    a = app((-10, APPLIED, "Applied"), (-8, INTERVIEW, "Meeting invite"), (-5, INTERVIEW, "Meeting cancelled"))(at)
    a.events.append(Event(at(-8), INTERVIEW, "Screening scheduled, the interviewer did not show up", "manual", ""))
    for e in a.events[:3]:
        e.thread = "t1"  # letters from mail have a thread, manual events do not
    assert ar.funnel_stage(a) == ar.SCREEN


def test_hr_director_intro_is_screen(at):
    """An intro with an HR director is a screening, not a final: "director" here is about HR."""
    make = app((-3, APPLIED, "Applied"), (2, INTERVIEW, "Intro with the HR director, online 30 min"))
    assert ar.funnel_stage(make(at)) == ar.SCREEN
    assert ar.stage_label("Call with HR director") == "screening"


def test_last_stage_with_engineering_director_is_final(at):
    """"Invited to the last stage: team fit with the director of engineering" is a final."""
    make = app((-30, APPLIED, "Applied"), (-5, INTERVIEW, "System Design passed"),
               (-1, INTERVIEW, "Invited to the last stage: team fit with the director of engineering, 20 min"))
    assert ar.funnel_stage(make(at)) == ar.FINAL


def test_linkedin_reply_after_stages_is_not_new_application(at, now):
    """LinkedIn "Message replied: …" after stages lands in "applications", but does not roll the process back to waiting."""
    make = app((-30, APPLIED, "Recruiter message"), (-10, INTERVIEW, "Technical interview"),
               (-1, INTERVIEW, "Invitation: Culture Fit"), (0, APPLIED, "Message replied: JOB OFFER AT ACME"))
    assert status(make, at, now) == ar.ACTIVE


def test_screening_note_with_team_roles_stays_screen(at):
    """A screening note describes the team ("PM, team lead, analysts") — it is still a screening, not a technical stage."""
    make = app((-3, APPLIED, "Applied"),
               (-1, INTERVIEW, "HR screening went well. Team: 1 backend, PM, team lead, BI analysts. "
                               "Next: technical 90 min"))
    assert ar.funnel_stage(make(at)) == ar.SCREEN


def test_meeting_with_team_lead_is_tech(at):
    make = app((-3, APPLIED, "Applied"), (-1, INTERVIEW, "Interview with the team lead"))
    assert ar.funnel_stage(make(at)) == ar.TECH


def test_paused_is_not_rejection_even_after_long_silence(at, now):
    """On hold (come back later): silence longer than timeout_days() does not turn it into a rejection."""
    make = app((-60, APPLIED, "Applied"), (-50, INTERVIEW, "HR"), (-(ar.timeout_days() + 10), PAUSED, "On hold until Q2"))
    assert status(make, at, now) == ar.PAUSED


def test_new_stage_after_pause_resumes_process(at, now):
    make = app((-60, APPLIED, "Applied"), (-50, PAUSED, "On hold"), (-1, INTERVIEW, "Tech"))
    assert status(make, at, now) == ar.ACTIVE


def test_paused_has_label_and_is_writable():
    from jobhunter import manual_apps
    assert mail.PAUSED == "paused" and "paused" in manual_apps.KINDS
    assert ar.PAUSED in ar.STATUS and mail.PAUSED in ar.KIND_NAMES


def test_render_groups_by_status_then_latest():
    """Sorted by groups: in progress (offer, stages) → waiting → on hold → rejected; the freshest on top inside a group."""
    now = datetime.now(UTC)  # render computes the status from the real "now"
    ago = lambda d: now - timedelta(days=d)
    apps = [Application("Reject Inc", [Event(ago(1), REJECTED, "Rejected", "x", "")]),
            Application("Wait Inc", [Event(ago(2), APPLIED, "Applied", "x", "")]),
            Application("Old Stage", [Event(ago(9), INTERVIEW, "Screen Call", "x", "")]),
            Application("Fresh Stage", [Event(ago(3), INTERVIEW, "Screen Call", "x", "")]),
            Application("Pause Inc", [Event(ago(1), PAUSED, "On hold", "x", "")])]
    page = ar.render(now.date(), apps, [], "me@example.com")
    order = sorted(("Reject Inc", "Wait Inc", "Old Stage", "Fresh Stage", "Pause Inc"), key=lambda c: page.index(f"<b>{c}</b>"))
    assert order == ["Fresh Stage", "Old Stage", "Wait Inc", "Pause Inc", "Reject Inc"]


def test_render_table_one_line_per_company_with_pill():
    """Columns as in the prototype; the status is a pill with no emoji and no row fill, no second explanation line (it is
    in the tooltip and the card); date DD.MM; the letter subject only in the card; "Days" > 7 for "waiting" — yellow."""
    now = datetime.now(UTC)
    waiting = Application("Acme", [Event(now - timedelta(days=9), APPLIED, "Applied to Backend Engineer", "x", "t1")])
    page = ar.render(now.date(), [waiting], [], "me@example.com")
    head = page[page.index('<table id="main">'):].split("</thead>")[0]
    assert re.findall(r"<th[^>]*>([^<]+)</th>", head) == ["Company", "Role", "Status", "Got to", "Last event", "Days"]
    row = page[page.index('<tr data-'):].split("</tr>")[0]
    cells = re.sub(r'<div class="card" hidden>.*?</div>(?=</td>)', "", row, flags=re.S)
    assert '<span class="pill s-waiting">Waiting for an answer</span>' in cells and "🟡" not in cells
    assert "c-yellow" not in row and "<br>" not in cells
    assert f">{(now - timedelta(days=9)):%d.%m}<" in cells and f"{(now - timedelta(days=9)):%d.%m.%y}" not in cells
    assert "Applied to Backend Engineer" not in cells and "Applied to Backend Engineer" in row  # the subject is in the drawer
    assert '<td class="n late"' in cells and ">Backend Engineer<" in cells


def test_render_head_is_short_funnel_tiles():
    """Funnel tiles above the table; no title with the date, no paragraph with the mail address, no colour legend."""
    now = datetime.now(UTC)
    apps = [Application("Acme", [Event(now - timedelta(days=2), APPLIED, "Applied", "x", ""),
                                 Event(now - timedelta(days=1), INTERVIEW, "Technical interview", "x", "")]),
            Application("Globex", [Event(now - timedelta(days=1), APPLIED, "Applied", "x", "")])]
    page = ar.render(now.date(), apps, [], "me@example.com")
    body = page[page.index("<body>"):]
    assert "<h1>" not in body and "legend" not in body and "Mail me@example.com" not in body
    tiles = re.findall(r'<div class="kpi"><small>([^<]+)</small><b>(\d+)</b>(?:<small>(\d+%)</small>)?</div>', body)
    assert tiles == [("Applied", "2", ""), ("Screening", "1", "50%"), ("Technical", "1", "50%"),
                     ("Final", "0", "0%"), ("Offer", "0", "0%")]


def test_role_from_manual_title_or_letter():
    """Role: the position from your own event (the freshest), else from the letter subject — only if it looks like a job title."""
    at = lambda d: datetime(2026, 11, 1, tzinfo=UTC) + timedelta(days=d)
    letter = Event(at(0), APPLIED, "Thank you for applying for Senior Backend Engineer (Platform)", "x", "t1")
    assert ar.role_of(Application("Acme", [letter])) == "Senior Backend Engineer (Platform)"
    manual = Event(at(1), INTERVIEW, "Python Developer — screening", "manual", "", ("Acme", "2026-11-02"), "Python Developer")
    assert ar.role_of(Application("Acme", [letter, manual])) == "Python Developer"
    assert ar.subject_role("Thank you for applying to Acme") == ""
    assert ar.subject_role("Invitation: Acme_Interview Jane Doe / Python Developer @ Thu Dec 3, 2026 3pm") == "Python Developer"
    assert ar.subject_role("Your application for Data Engineer at Acme has been received") == "Data Engineer"
    assert ar.subject_role("Backend Django Engineer | Assessment") == "Backend Django Engineer"
    assert ar.subject_role("Update on your application") == ""
    assert ar.subject_role("Message replied: Senior AI Engineer (Python") == "Senior AI Engineer"
    note = Event(at(2), APPLIED, "Platform Engineer (Python): fintech, found on Telegram", "manual", "", ("Acme", "x"))
    assert ar.role_of(Application("Acme", [note])) == "Platform Engineer (Python)"
    assert ar.subject_role("Jane, apply now to ‘Engineering Team Lead - Remote’") == "Engineering Team Lead - Remote"


def test_manual_kind_declined_is_known():
    assert mail.DECLINED == "declined"
    from jobhunter import manual_apps
    assert "declined" in manual_apps.KINDS


def test_manual_events_are_editable_in_history(tmp_path, monkeypatch, now):
    """Events from applications_manual.toml in "History" carry their address in the file (company of the block, date, kind):
    on a click the web UI opens them in a form. Letters do not: their source is mail. Hand-written notes are visible too."""
    from jobhunter import config, manual_apps
    monkeypatch.setattr(config, "MANUAL_APPLICATIONS_FILE", tmp_path / "m.toml")
    manual_apps.add_event("Acme Inc", "applied", "Applied", title="Backend Engineer", when=datetime(2026, 11, 20, 10))
    manual_apps.add_event("Acme Inc", "other", "Wrote to the recruiter", when=datetime(2026, 11, 21, 9, 30))
    events = [e for _, e in mail.manual_events()]
    assert events[0].manual == ("Acme Inc", "2026-11-20T10:00:00")
    letter = Event(events[0].when + timedelta(days=2), INTERVIEW, "Interview invite", "hr@acme.com", "t1")
    page = ar.render(now.date(), [Application("Acme", [*events, letter])], [], "me@example.com")
    row = page[page.index("<b>Acme</b>"):].split("</tr>")[0]
    assert row.count('class="ev-edit"') == 2  # the application and the note; the letter — no
    assert 'data-company="Acme Inc" data-date="2026-11-20T10:00:00" data-kind="applied"' in row


def test_calendar_link_for_upcoming_manual_events(now):
    """A future hand-written event (a call, a reminder) gets a "📅" link to a Google Calendar template: the hour in UTC,
    the company and the note in the title. Past events and letters have no link."""
    soon = datetime(2030, 1, 15, 14, 30, tzinfo=UTC)
    events = [
        Event(now - timedelta(days=3), APPLIED, "Applied", "site", "", manual=("Acme", "x")),
        Event(soon, INTERVIEW, "System design with the HM", "Telegram", "", manual=("Acme", "y")),
        Event(now - timedelta(days=1), INTERVIEW, "Interview invite", "hr@acme.com", "t1"),
    ]
    page = ar.render(now.date(), [Application("Acme", events)], [], "me@example.com")
    row = page[page.index("<b>Acme</b>"):].split("</tr>")[0]
    assert row.count("calendar.google.com") == 1
    import html
    from urllib.parse import parse_qs, urlsplit
    link = html.unescape(re.search(r'href="(https://calendar\.google\.com/[^"]+)"', row).group(1))
    q = {k: v[0] for k, v in parse_qs(urlsplit(link).query).items()}
    assert q["action"] == "TEMPLATE" and q["dates"] == "20300115T143000Z/20300115T153000Z"
    assert q["text"] == "Acme: System design with the HM"


def again(make, at, now, in_applied=""):
    a = make(at)
    st, why = ar.effective_status(a, in_applied, now)
    return ar.reapply_label(ar.reapply_from(a, st, why), now.date())


def test_reapply_right_away_after_silence(at, now):
    """A rejection by timer (silence longer than timeout_days()) is not a company rejection: you can apply at once."""
    assert again(app((-40, APPLIED, "Applied")), at, now) == "yes"


def test_reapply_half_year_after_real_rejection(at, now):
    """A real rejection (a letter or "Rejected" in the log) — again in 6 months from the application it belongs to."""
    make = app((-30, APPLIED, "Applied"), (-20, REJECTED, "Unfortunately"))
    a = make(at)
    st, why = ar.effective_status(a, "", now)
    assert ar.reapply_from(a, st, why) == ar.add_months(at(-30).date(), 6)
    assert again(make, at, now) == f"from {ar.add_months(at(-30).date(), 6):%d.%m}"
    assert again(app((-30, APPLIED, "Applied")), at, now, in_applied="Rejected").startswith("from ")
    assert again(app((-200, APPLIED, "Applied"), (-190, REJECTED, "Unfortunately")), at, now) == "yes"


def test_no_reapply_while_in_progress(at, now):
    assert again(app((-3, APPLIED, "Applied")), at, now) == "—"
    assert again(app((-5, APPLIED, "Applied"), (-2, INTERVIEW, "Screen Call")), at, now) == "—"
    assert again(app((-90, APPLIED, "Applied"), (-80, PAUSED, "on hold")), at, now) == "—"


def test_add_months_clamps_day():
    from datetime import date
    assert ar.add_months(date(2026, 8, 31), 6) == date(2027, 2, 28)
    assert ar.add_months(date(2026, 5, 15), 6) == date(2026, 11, 15)


def test_stage_label_by_words():
    """The meeting label in the timeline uses the same words as the funnel stage; the plan "next …" does not count."""
    assert ar.stage_label("Screen Call with recruiter") == "screening"
    assert ar.stage_label("Live coding session") == "live coding"
    assert ar.stage_label("System Design interview") == "system design"
    assert ar.stage_label("Code review round") == "code review"
    assert ar.stage_label("Take-home assignment") == "take-home"
    assert ar.stage_label("Final interview with CTO") == "final"
    assert ar.stage_label("Technical interview") == "technical"
    assert ar.stage_label("HR screening; next: live coding") == "screening"


def test_render_reapply_column_filter_and_drawer(tmp_path, at, now):
    """The "Can reapply" filter (there is no column — it is in the card); a row has a hidden card for the drawer: the
    timeline from the freshest event with a stage label, and files from cv_out/ with the company name."""
    out = tmp_path / "cv_out"
    (out / "2026-11-20").mkdir(parents=True)
    (out / "2026-11-20" / "Acme_Corp_Backend.pdf").write_bytes(b"")
    (out / "2026-11-20" / "Other_Backend.pdf").write_bytes(b"")
    silent = Application("Acme Corp", [Event(at(-40), APPLIED, "Applied", "x", "t0"),
                                       Event(at(-35), INTERVIEW, "Live coding session", "x", "t1")])
    page = ar.render(now.date(), [silent], [], "me@example.com", cv_dir=out)
    assert "<th>Can reapply</th>" not in page and "<th>History</th>" not in page
    assert 'data-mode="again"' in page
    row = page[page.index("<b>Acme Corp</b>"):].split("</tr>")[0]
    assert 'data-again="1"' in page[:page.index("<b>Acme Corp</b>")].rsplit("<tr", 1)[1]
    tl = row[row.index('class="tl"'):]
    assert tl.index("Live coding") < tl.index("Applied")  # the freshest on top
    assert "live coding" in tl
    assert 'href="/files/cv_out/2026-11-20/Acme_Corp_Backend.pdf"' in row and "Other_Backend" not in row


def test_table_fits_without_horizontal_scroll():
    """A long role is cut with an ellipsis (in full — in the tooltip and the card); letter subjects live in the card."""
    css = re.sub(r"\s+", " ", ar._CSS_COLORS)
    assert "#main td.role" in css and "text-overflow: ellipsis" in css


def note(make, at, now):
    a = make(at)
    st, why = ar.effective_status(a, "", now)
    return ar.reapply_note(a, st, why, now.date())


def test_reapply_note_only_for_rejections(at, now):
    """The card says whether you can apply again only after a rejection, with an explanation; a live process has no line."""
    assert note(app((-3, APPLIED, "Applied")), at, now) == ""
    assert note(app((-5, APPLIED, "Applied"), (-2, INTERVIEW, "Screen Call")), at, now) == ""
    silent = note(app((-40, APPLIED, "Applied")), at, now)
    assert silent.startswith("You can apply again right away") and "no answer for 40 days" in silent
    real = note(app((-30, APPLIED, "Applied"), (-20, REJECTED, "Unfortunately")), at, now)
    since = ar.add_months(at(-30).date(), 6)
    assert real == (f"Apply again from {since:%d.%m.%Y}: a 6-month pause after the rejection "
                    f"counted from the application of {at(-30):%d.%m.%Y}")
    old = note(app((-200, APPLIED, "Applied"), (-190, REJECTED, "Unfortunately")), at, now)
    assert old == f"You can apply again: 6 months have passed since the application of {at(-200):%d.%m.%Y}"


def test_declined_note_and_status_name(at, now):
    assert note(app((-40, APPLIED, "Applied"), (-1, DECLINED, "Declined myself")), at, now) == (
        "You can apply again: you declined yourself")
    assert ar.status_name(ar.WAITING) == "Waiting for an answer" and ar.pill(ar.PAUSED) == (
        '<span class="pill s-paused">On hold</span>')


def test_render_kanban_from_table_rows(at, now):
    """The board is built in JS from the table rows (a row has the status and the company), there is no second copy of the
    timeline in the HTML; columns — offer, stages, waiting, on hold, declined, rejected; "Rejected" is folded by default;
    a card can be dropped only into a column that has an event kind (not into "Waiting": the status is computed)."""
    waiting = Application("Acme Corp", [Event(at(-3), APPLIED, "Applied", "x", "t0")])
    page = ar.render(now.date(), [waiting], [], "me@example.com")
    assert '<div class="views"' in page and 'data-view="table"' in page and 'data-view="board"' in page
    assert re.search(r'<tr [^>]*data-st="(waiting|rejected)" data-company="Acme Corp"', page)  # render — from the real "now"
    assert page.count('class="tl"') == 1
    assert [s for s, _ in ar.KANBAN] == [ar.OFFER, ar.ACTIVE, ar.WAITING, ar.PAUSED, ar.DECLINED, ar.REJECTED]
    assert [label for _, label in ar.KANBAN][:2] == ["Offer", "In stages"]  # no emoji — the pill gives the colour
    assert '<div class="kanban fill" id="kb" hidden></div>' in page
    assert ar.KANBAN_COLLAPSED == [ar.REJECTED]
    assert ar.WAITING not in ar.KANBAN_DROP and set(ar.KANBAN_DROP.values()) <= set(__import__(
        "jobhunter.manual_apps", fromlist=["KINDS"]).KINDS)
    assert "host.add(" in ar._KANBAN_JS and "localStorage" in ar._KANBAN_JS
    assert ar._KANBAN_JS in page


def test_board_hides_status_filters():
    """On the board the status is a column: the status filter buttons are redundant there. They are hidden ("All",
    "Can reapply" and search stay), and a chosen status is reset to "All" on switching to the board."""
    now = datetime.now(UTC)
    page = ar.render(now.date(), [Application("Acme", [Event(now - timedelta(days=1), APPLIED, "Applied", "x", "")])],
                     [], "me@example.com")
    assert '<button data-mode="waiting" class="st">' in page
    assert '<button data-mode="all" class=on>' in page and '<button data-mode="again">' in page
    assert "body.kb-on .bar button.st { display: none; }" in re.sub(r"\s+", " ", ar._CSS_COLORS)
    assert "document.querySelector('.bar button.st.on')" in page


def test_kanban_column_folds_back_from_its_header():
    """A shown column folds back with the button in its own header: a click on the strip unfolded it, and folding was only
    possible in a "Columns" menu — inconvenient."""
    js = ar._KANBAN_JS
    assert 'data-fold="${s}"' in js  # a button in the header of every visible column
    assert "closest('[data-fold]')" in js and "fold(f.dataset.fold, true)" in js


def test_render_days_for_closed_process_is_its_length():
    """"Days" of a closed process (rejection, pause, offer) used to be empty: silence counts only for live ones. Now it
    is the process length — from the first event to the last, grey, with a hint; never highlighted as late."""
    now = datetime.now(UTC)
    closed = Application("Closed Inc", [Event(now - timedelta(days=30), APPLIED, "Applied", "x", ""),
                                        Event(now - timedelta(days=18), REJECTED, "Rejected", "x", "")])
    page = ar.render(now.date(), [closed], [], "me@example.com")
    row = page[page.index("<b>Closed Inc</b>"):].split("</tr>")[0]
    days = re.findall(r'<td class="n[^"]*"[^>]*>([^<]*)</td>', row)[-1]
    assert days == "12"
    assert 'title="the process took 12 days"' in row and "late" not in row
    # a repeat application is a new process: the old series doesn't count
    again = Application("Again Inc", [Event(now - timedelta(days=200), APPLIED, "Applied", "x", ""),
                                      Event(now - timedelta(days=190), REJECTED, "Rejected", "x", ""),
                                      Event(now - timedelta(days=20), APPLIED, "Applied", "x", ""),
                                      Event(now - timedelta(days=15), REJECTED, "Rejected", "x", "")])
    page = ar.render(now.date(), [again], [], "me@example.com")
    assert 'title="the process took 5 days"' in page


def test_drawer_card_has_note_stage_remind_buttons():
    """The drawer card has "Note / Stage / Remind" buttons: in the frame they open the "＋ Event" form with the company,
    kind and position (the row's role); "Remind" is a note a week ahead. From disk the buttons are hidden (html.in-app)."""
    now = datetime.now(UTC)
    a = Application("Acme", [Event(now - timedelta(days=3), APPLIED, "Applied to Backend Engineer", "x", "t1")])
    page = ar.render(now.date(), [a], [], "me@example.com")
    card = page[page.index('<div class="card" hidden>'):].split("</tr>")[0]
    acts = re.findall(r'<button class="act" data-kind="(\w+)"(?: data-days="(\d+)")?[^>]*>([^<]+)</button>', card)
    assert acts == [("other", "", "Note"), ("interview", "", "Stage"), ("other", "7", "Remind")]
    assert 'data-company="Acme" data-title="Backend Engineer"' in card
    assert "html.in-app .acts" in ar._CSS_COLORS and ".acts { display: none" in re.sub(r"\s+", " ", ar._CSS_COLORS)
    assert "closest('.act')" in ar._EDIT_JS


def test_unknown_letters_dates_like_elsewhere():
    """"Company not identified": the date as elsewhere — "07.12", the year only for past years ("07.12.25"), not "07.12.26"."""
    today = date(2026, 12, 13)
    letters = [{"date": datetime(2026, 12, 7, 12, tzinfo=UTC).timestamp(), "kind": mail.OTHER, "from": "hr@example.com",
                "subject": "Hello", "thread": "t1"},
               {"date": datetime(2025, 12, 7, 12, tzinfo=UTC).timestamp(), "kind": mail.OTHER, "from": "hr@example.com",
                "subject": "Old", "thread": "t2"}]
    page = ar.render(today, [], letters, "me@example.com")
    assert "<td>07.12</td>" in page and "<td>07.12.25</td>" in page and "07.12.26" not in page


def test_status_index_lookup_exact_match_for_short_names(at):
    """A name shorter than 3 letters matches exactly only (by prefix it would stick to other companies)."""
    idx = ar.StatusIndex.__new__(ar.StatusIndex)
    idx._key = lambda c: c.lower()
    idx.items = [("42", Application("42", [Event(at(-3), APPLIED, "Applied", "x", "")]), ar.WAITING, "")]
    assert "Waiting" in idx.lookup("42") and idx.lookup("420") == "" and idx.lookup("") == ""
