"""Meetings and hiring processes (jobhunter/interviews.py): letters about one meeting -> one meeting, rounds, outcome."""
from datetime import UTC, date, datetime

from jobhunter import interviews as iv
from jobhunter.mail import APPLIED, DECLINED, INTERVIEW, OFFER, OTHER, REJECTED, Application, Event

TODAY = date(2026, 12, 8)


def ev(d: date, kind: str, subject: str = "", thread: str = "t1") -> Event:
    """An event at noon UTC; thread="" — your own note from applications_manual.toml."""
    return Event(datetime(d.year, d.month, d.day, 12, tzinfo=UTC), kind, subject, "hr@example.com", thread)


def kinds(app: Application) -> list[tuple[date, str]]:
    return [(m.day, m.kind) for m in iv.meetings(app)]


def test_invite_reminder_and_note_are_one_meeting():
    app = Application("Acme", [
        ev(date(2026, 11, 10), INTERVIEW, "Invitation: HR Interview @ Thu Nov 12, 2026"),
        ev(date(2026, 11, 11), INTERVIEW, "Reminder: HR Interview @ Thu Nov 12, 2026"),
        ev(date(2026, 11, 12), INTERVIEW, "HR interview done", thread=""),
    ])
    assert kinds(app) == [(date(2026, 11, 12), "screening")]


def test_untyped_meeting_after_screening_is_tech():
    app = Application("Acme", [
        ev(date(2026, 11, 2), INTERVIEW, "Invitation: Alex and Bob @ Wed Nov 4, 2026"),
        ev(date(2026, 11, 16), INTERVIEW, "Invitation: Alex and Carol @ Wed Nov 18, 2026"),
    ])
    assert kinds(app) == [(date(2026, 11, 4), "screening"), (date(2026, 11, 18), "technical")]


def test_explicit_screening_stays_screening_later():
    app = Application("Acme", [
        ev(date(2026, 11, 2), INTERVIEW, "Technical interview @ Wed Nov 4, 2026"),
        ev(date(2026, 11, 16), INTERVIEW, "HR screening @ Wed Nov 18, 2026"),
    ])
    assert [k for _, k in kinds(app)] == ["technical", "screening"]


def test_date_far_from_letter_is_ignored():
    """"04.05" in the subject of a December letter is not a meeting in May."""
    app = Application("Acme", [ev(date(2026, 12, 2), INTERVIEW, "HR screening, ref 04.05")])
    assert kinds(app) == [(date(2026, 12, 2), "screening")]


def test_same_day_different_labels_keep_specific():
    app = Application("Acme", [
        ev(date(2026, 9, 28), INTERVIEW, "Invitation: interview @ Wed Sep 30, 2026"),
        ev(date(2026, 9, 30), INTERVIEW, "Live code review with the team done", thread=""),
    ])
    assert kinds(app) == [(date(2026, 9, 30), "code review")]


def test_rescheduled_meeting_counts_once_on_new_day():
    app = Application("Acme", [
        ev(date(2026, 11, 9), INTERVIEW, "Invitation: AI Coding Round @ Mon Nov 16, 2026"),
        ev(date(2026, 11, 16), INTERVIEW, "Updated invitation: AI Coding Round @ Wed Nov 25, 2026"),
    ])
    assert kinds(app) == [(date(2026, 11, 25), "live coding")]


def test_undated_prep_letter_joins_upcoming_meeting():
    app = Application("Acme", [
        ev(date(2026, 11, 9), INTERVIEW, "Invitation: AI Coding Round @ Mon Nov 16, 2026"),
        ev(date(2026, 11, 9), INTERVIEW, "Upcoming Interview: AI Coding Round Details and Setup Instructions"),
    ])
    assert kinds(app) == [(date(2026, 11, 16), "live coding")]


def test_cancel_and_new_invite_moves_meeting():
    app = Application("Acme", [
        ev(date(2026, 12, 2), INTERVIEW, "Invitation: System Design Round @ Mon Dec 7, 2026"),
        ev(date(2026, 12, 7), INTERVIEW, "Canceled event: System Design Round @ Mon Dec 7, 2026"),
        ev(date(2026, 12, 7), INTERVIEW, "Invitation: System Design Round @ Thu Dec 10, 2026"),
    ])
    assert kinds(app) == [(date(2026, 12, 10), "system design")]


def test_rescheduled_onto_another_meetings_day_is_one():
    app = Application("Acme", [
        ev(date(2026, 10, 30), INTERVIEW, "Technical interview @ Mon Nov 2, 2026"),
        ev(date(2026, 10, 28), INTERVIEW, "Invitation: Alex and Bob @ Thu Oct 29, 2026"),
        ev(date(2026, 10, 29), INTERVIEW, "Updated invitation: Alex and Bob @ Mon Nov 2, 2026"),
    ])
    assert kinds(app) == [(date(2026, 11, 2), "technical")]


def test_cancelled_meeting_is_not_counted():
    app = Application("Acme", [ev(date(2026, 11, 9), INTERVIEW, "Canceled event: Interview @ Mon Nov 16, 2026")])
    assert kinds(app) == []


def test_questionnaire_from_plain_letter():
    app = Application("Acme", [ev(date(2026, 11, 9), OTHER, "Candidate questionnaire from Acme")])
    assert kinds(app) == [(date(2026, 11, 9), "questionnaire")]


def test_process_wait_duration_and_outcome():
    app = Application("Acme", [
        ev(date(2026, 8, 1), APPLIED, "Thanks for applying"),
        ev(date(2026, 11, 1), APPLIED, "Thanks for applying"),
        ev(date(2026, 11, 10), INTERVIEW, "HR screening @ Thu Nov 12, 2026"),
        ev(date(2026, 11, 20), INTERVIEW, "Technical interview @ Mon Nov 23, 2026"),
        ev(date(2026, 11, 30), REJECTED, "Unfortunately"),
    ])
    p = iv.process(app, TODAY)
    assert p is not None
    assert p.outcome == "rejected"
    assert p.wait_days == 11  # from the last application to the first meeting, not from August
    assert p.days == 18  # from the first meeting to the rejection
    assert [m.round for m in p.meetings] == [1, 2]


def test_long_silence_is_silence_not_in_progress():
    app = Application("Acme", [ev(date(2026, 7, 1), INTERVIEW, "HR screening")])
    p = iv.process(app, TODAY)
    assert p is not None and p.outcome == "silent"
    assert p.days == 160  # quiet since 01.07, not "0 days" from the first meeting to the last
    assert iv.process(Application("Acme", [ev(date(2026, 12, 1), INTERVIEW, "HR screening")]), TODAY).outcome == "ongoing"


def test_offer_outcome_and_no_meetings_no_process():
    app = Application("Acme", [ev(date(2026, 11, 1), INTERVIEW, "HR screening"), ev(date(2026, 11, 20), OFFER, "Offer")])
    assert iv.process(app, TODAY).outcome == "offer"
    assert iv.process(Application("Acme", [ev(date(2026, 11, 1), APPLIED, "Thanks")]), TODAY) is None


def test_new_application_after_outcome_starts_new_process():
    """A rejection, then a new application to the same company — a second process with its own rounds and outcome."""
    app = Application("Acme", [
        ev(date(2026, 6, 15), APPLIED, "Thank you for applying"),
        ev(date(2026, 7, 1), INTERVIEW, "Recruiter call", thread=""),
        ev(date(2026, 7, 7), REJECTED, "They chose another candidate", thread=""),
        ev(date(2026, 10, 5), APPLIED, "Thank you for applying"),
        ev(date(2026, 11, 10), INTERVIEW, "HR Interview @ Wed Nov 11, 2026"),
        ev(date(2026, 11, 22), DECLINED, "Declined myself", thread=""),
    ])
    ps = iv.processes(app, TODAY)
    assert [(p.outcome, [m.day for m in p.meetings]) for p in ps] == [
        ("rejected", [date(2026, 7, 1)]), ("declined", [date(2026, 11, 11)])]
    assert [p.meetings[0].round for p in ps] == [1, 1]
    assert ps[1].wait_days == 37  # from the new application, not from June


def test_rejection_without_new_application_keeps_one_process():
    app = Application("Acme", [
        ev(date(2026, 11, 1), INTERVIEW, "HR screening"),
        ev(date(2026, 11, 5), REJECTED, "Unfortunately"),
        ev(date(2026, 11, 20), INTERVIEW, "Technical interview"),
    ])
    assert len(iv.processes(app, TODAY)) == 1


def test_moved_from_date_is_not_meeting_day():
    """"moved from 18.08" in a note of 19.08 — the meeting is on 19.08, not 18.08."""
    app = Application("Acme", [
        ev(date(2026, 8, 19), INTERVIEW, "Recruiter interview (moved from 18.08) + tests", thread=""),
        ev(date(2026, 9, 23), INTERVIEW, "Tech screening, rescheduled from 22.09 — good feedback", thread=""),
    ])
    assert [d for d, _ in kinds(app)] == [date(2026, 8, 19), date(2026, 9, 23)]


def test_new_booking_before_scheduled_meeting_is_reschedule():
    """A meeting is set for 12.11; the same day it is cancelled and 16.11 is booked — one meeting on 16.11."""
    app = Application("Acme", [
        ev(date(2026, 11, 2), INTERVIEW, "Technical Interview @ Mon Nov 2, 2026"),
        ev(date(2026, 11, 3), INTERVIEW, "Appointment booked: Technical Interview @ Thu Nov 12, 2026"),
        ev(date(2026, 11, 3), INTERVIEW, "Booked the final tech interview for 12.11", thread=""),
        ev(date(2026, 11, 11), INTERVIEW, "Reminder: Technical Interview @ Thu Nov 12, 2026"),
        ev(date(2026, 11, 12), INTERVIEW, "Appointment canceled: Technical Interview @ Thu Nov 12, 2026"),
        ev(date(2026, 11, 12), INTERVIEW, "Appointment booked: Technical Interview @ Mon Nov 16, 2026"),
        ev(date(2026, 11, 12), INTERVIEW, "Booked the final tech interview for Mon 16.11", thread=""),
        ev(date(2026, 11, 16), INTERVIEW, "Final tech interview done", thread=""),
    ])
    assert kinds(app) == [(date(2026, 11, 2), "technical"), (date(2026, 11, 16), "final")]


def test_same_kind_booking_before_meeting_moves_it():
    app = Application("Acme", [
        ev(date(2026, 11, 1), INTERVIEW, "Invitation: System Design Round @ Thu Nov 12, 2026"),
        ev(date(2026, 11, 5), INTERVIEW, "Invitation: System Design Round @ Mon Nov 16, 2026"),
    ])
    assert kinds(app) == [(date(2026, 11, 16), "system design")]


def test_next_round_booked_after_meeting_is_new():
    """Live coding is done (a cancellation letter came, but the note says "passed"), the same day a technical was booked."""
    app = Application("Acme", [
        ev(date(2026, 11, 16), INTERVIEW, "Updated invitation: AI Coding Round @ Wed Nov 25, 2026"),
        ev(date(2026, 11, 25), INTERVIEW, "Canceled event: AI Coding Round @ Wed Nov 25, 2026"),
        ev(date(2026, 11, 25), INTERVIEW, "AI Coding round passed", thread=""),
        ev(date(2026, 11, 25), INTERVIEW, "Invitation: Tech Discussion @ Tue Dec 1, 2026"),
    ])
    assert kinds(app) == [(date(2026, 11, 25), "live coding"), (date(2026, 12, 1), "technical")]


def test_notes_on_different_days_are_different_meetings():
    app = Application("Acme", [
        ev(date(2026, 9, 23), INTERVIEW, "Tech screening with a developer", thread=""),
        ev(date(2026, 9, 25), INTERVIEW, "Interview with the PM", thread=""),
    ])
    assert [d for d, _ in kinds(app)] == [date(2026, 9, 23), date(2026, 9, 25)]


def test_two_named_meetings_same_day_are_two():
    app = Application("Acme", [
        ev(date(2026, 11, 30), INTERVIEW, "HR screening with a recruiter", thread=""),
        ev(date(2026, 11, 30), INTERVIEW, "Passed the take-home task", thread=""),
    ])
    assert kinds(app) == [(date(2026, 11, 30), "screening"), (date(2026, 11, 30), "take-home")]


def test_undated_untyped_letter_alone_is_not_meeting():
    """"Business Opportunity", "Shortlisted": no date, no kind — not a meeting; next to a meeting — joins it."""
    assert kinds(Application("Acme", [ev(date(2026, 8, 18), INTERVIEW, "Shortlisted - Backend Engineer")])) == []
    app = Application("Acme", [
        ev(date(2026, 8, 3), INTERVIEW, "Message replied: Backend Engineer"),
        ev(date(2026, 8, 3), INTERVIEW, "Invitation: Alex and Bob @ Thu Aug 6, 2026"),
        ev(date(2026, 8, 21), INTERVIEW, "Message replied: Backend Engineer"),
    ])
    assert kinds(app) == [(date(2026, 8, 6), "screening")]
    # your own note without a date and a kind is a meeting: you write it when the meeting happened
    assert kinds(Application("Acme", [ev(date(2026, 7, 1), INTERVIEW, "Call", thread="")])) == [
        (date(2026, 7, 1), "screening")]


def test_undated_letters_of_one_invite_are_one_meeting():
    """An invitation with no date, a cancellation, a repeated invitation and "Time confirmed" with the same topic — one
    meeting, on the day of the last letter, though there are more than two weeks between letters."""
    app = Application("Acme", [
        ev(date(2026, 6, 19), INTERVIEW, "Meeting invite: Invitation: HR interview at Acme"),
        ev(date(2026, 6, 26), INTERVIEW, "Meeting cancelled: Invitation: HR interview at Acme"),
        ev(date(2026, 6, 26), INTERVIEW, "Re: Meeting invite: Invitation: HR interview at Acme"),
        ev(date(2026, 7, 6), INTERVIEW, "Meeting invite: Invitation: HR interview at Acme"),
        ev(date(2026, 7, 7), INTERVIEW, "Time confirmed: Invitation: HR interview at Acme"),
    ])
    assert kinds(app) == [(date(2026, 7, 7), "screening")]


def test_undated_same_subject_after_dated_meeting_is_new():
    """"Interview with Acme" for every round: for a meeting with a date or a note the topic does not glue the next ones."""
    app = Application("Acme", [
        ev(date(2026, 8, 19), INTERVIEW, "Technical interview with Acme"),
        ev(date(2026, 8, 19), INTERVIEW, "Technical interview no. 1", thread=""),
        ev(date(2026, 9, 9), INTERVIEW, "Technical interview with Acme"),
    ])
    assert [d for d, _ in kinds(app)] == [date(2026, 8, 19), date(2026, 9, 9)]


def test_summary_counts():
    a = Application("A", [ev(date(2026, 11, 1), INTERVIEW, "HR screening"), ev(date(2026, 11, 20), REJECTED, "No")])
    b = Application("B", [ev(date(2026, 11, 1), INTERVIEW, "HR screening @ Mon Nov 2, 2026"),
                          ev(date(2026, 11, 10), INTERVIEW, "Technical interview @ Wed Nov 11, 2026"),
                          ev(date(2026, 11, 20), INTERVIEW, "System design @ Mon Nov 23, 2026")])
    s = iv.summary([p for p in (iv.process(a, TODAY), iv.process(b, TODAY)) if p])
    assert s.meetings == 4 and s.companies == 2 and s.processes == 2
    assert s.by_kind == {"screening": 2, "technical": 1, "system design": 1}
    assert s.by_rounds == {"1": 1, "2": 0, "3": 1, "4+": 0}
    assert s.median_days == {"rejected": 19, "ongoing": 36}  # "ongoing" — from the first meeting to today


def test_html_section():
    a = Application("Acme", [ev(date(2026, 11, 1), APPLIED, "Thanks"),
                             ev(date(2026, 11, 10), INTERVIEW, "HR screening @ Thu Nov 12, 2026"),
                             ev(date(2026, 11, 30), REJECTED, "Unfortunately")])
    page = iv.html([p for p in [iv.process(a, TODAY)] if p])
    assert "<h2>Interviews</h2>" in page and "Acme" in page and "rejected" in page and "How it ended" in page
    assert iv.html([]) == ""
