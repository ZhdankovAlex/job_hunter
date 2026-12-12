"""Parsing letters: letter kind (applied / stage / rejection / offer) and company.

The letters are made up, but repeat the wording the classification already got wrong.
"""
import time

import pytest

from jobhunter import mail

CASES = [
    # (subject, text, expected kind, test id); the "-ru" cases are letters from Russian-language job sites
    ("Thank you for applying to Acme",
     "We’ve received your application. If your profile matches, we will schedule an interview.",
     mail.APPLIED, "conditional-invite-is-not-invite"),
    ("Thank you for applying for Acme",
     "We’ve received your application. If you don’t hear back from us, it means we’ve moved forward with other "
     "candidates. While this opportunity may not be the right fit, keep an eye on our careers page.",
     mail.APPLIED, "may-not-be-right-fit-is-not-rejection"),
    ("Application Received",
     "Thanks for applying! Unfortunately, this means we can’t respond to you all individually.",
     mail.APPLIED, "cant-respond-disclaimer-curly-apostrophe"),
    ("Acme - Software Engineer Application Update",
     "Thanks so much for your interest. After careful consideration, we won’t be progressing with your application.",
     mail.REJECTED, "rejection-curly-apostrophe"),
    ("Update on your application",
     "Unfortunately, we have decided to move forward with other candidates.",
     mail.REJECTED, "rejection"),
    ("Next steps",
     "We would like to invite you to a call. Please book a time: https://calendly.com/acme/30min",
     mail.INTERVIEW, "calendly-invite"),
    ("Offer letter", "We are pleased to extend an offer to you.", mail.OFFER, "offer"),
    ("Ваш отклик", "К сожалению, мы не готовы пригласить вас на следующий этап.", mail.REJECTED, "rejection-ru"),
    ("Собеседование", "Приглашаем на собеседование, укажите удобное время.", mail.INTERVIEW, "invite-ru"),
    # a letter with hard line breaks: the rejection phrase is torn in the middle, and the subject looks like a confirmation
    ("Re: Your application to Acme",
     "Dear Alex,\n\nThank you for your interest in Acme and for taking the time to\napply for the Backend Engineer "
     "role.\n\nWe genuinely appreciate every application we receive, and each one is\nreviewed by our hiring team. "
     "After careful consideration, we've decided not\nto move forward with your application for this role at this "
     "time.",
     mail.REJECTED, "rejection-with-hard-line-wraps"),
    # a line break inside a conditional phrase: "If ... we will\nschedule an interview" is still a condition
    ("Thank you for applying to Acme",
     "We've received your application. If your profile matches, we will\nschedule an interview.",
     mail.APPLIED, "conditional-invite-with-line-wrap"),
    # a Calendly reschedule: "unfortunately" is in the reason for moving, not a rejection
    ("Updated invitation: Alex and Bob Smith @ Mon Aug 10, 2026 11am - 11:30am (GMT+3)",
     "Join with Google Meet https://calendly.com/events/abc/google_meet\n\nReschedule Reason: I have unfortunately "
     "lost my voice due to illness and\nwould like to reschedule my interview from Thursday.",
     mail.INTERVIEW, "reschedule-reason-is-not-rejection"),
    ("Alex and Bob Smith",
     "https://calendly.com/events/abc/google_meet\n\nReschedule Reason: Unfortunately I need to move our call.",
     mail.INTERVIEW, "reschedule-reason-without-invite-subject"),
    # an application confirmation: "inform you about the next steps" in the text is a promise, not a stage
    ("Your application at Acme",
     "Dear Alex, we would like to take the time to carefully review your application documents. "
     "We will contact you shortly and inform you about the next steps in the process.",
     mail.APPLIED, "application-at-subject-with-next-steps"),
]


@pytest.mark.parametrize("subject,body,kind,why", CASES, ids=[c[3] for c in CASES])
def test_classify(subject, body, kind, why):
    assert mail.classify(subject, body) == kind


def test_quoted_reply_is_ignored():
    """The quote of an old letter had a rejection, while the letter itself is a call invitation."""
    body = ("Hi Jane, let's schedule a call — please book a time: https://calendly.com/acme/30min\n\n"
            "On Mon, 3 Nov 2026 at 10:00 Acme <jobs@acme.com> wrote:\n> Unfortunately, the position has been filled.")
    assert mail.classify("Re: your application", body) == mail.INTERVIEW


def test_drop_sentences_keeps_sentence_boundaries():
    text = "We got it. If you fit, we call! Thanks?"
    assert mail._drop_sentences(text, mail._CONDITIONAL_RX) == "We got it. ! Thanks?"


def test_classify_long_letter_is_fast():
    """Regexes like "[^.]*…[^.]*" ran in quadratic time: 440 letters took 13 s to parse."""
    body = ("word " * 40_000) + "Unfortunately, we will not be moving forward."
    start = time.perf_counter()
    assert mail.classify("Update", body) == mail.REJECTED
    assert time.perf_counter() - start < 5  # the quadratic version took 13 s; headroom for --cov


def test_company_from_manual_sender_mapping(use_settings):
    """[mail.sender_company]: Acme recruiters write from another domain — the company comes from the setting."""
    use_settings(mail={"sender_company": {"@hr-agency.example": "Acme"}})
    assert mail.company_of("Jane <jane@hr-agency.example>", "Invitation: HR Interview", "") == "Acme"


def test_company_from_subject():
    assert mail.company_of("Hiring Team <no-reply@ashbyhq.com>", "Thank you for applying to Acme", "") == "Acme"


def test_event_date_before_1970_does_not_break_page(tmp_path, monkeypatch, use_settings):
    """A typo date (0001-01-01) used to break the Applications page on every build: on Windows
    datetime.astimezone() raises OSError before 1970, on Linux it shifts 1 January of year 1 into year 0
    (ValueError)."""
    from jobhunter import config

    f = tmp_path / "applications_manual.toml"
    f.write_text('[[application]]\ncompany = "Acme"\nevents = [{date = 0001-01-01T00:00:00, kind = "applied"}]\n',
                 encoding="utf-8")
    monkeypatch.setattr(config, "MANUAL_APPLICATIONS_FILE", f)
    use_settings(mail={"utc_offset_hours": None})
    [(company, event)] = mail.manual_events()
    assert company == "Acme"
    assert event.when.year == 1
    assert event.when.tzinfo is not None


@pytest.mark.parametrize("filler", ["\n" * 50_000, " " * 100_000, "\n" + " " * 100_000], ids=["newlines", "spaces", "nl-spaces"])
def test_classify_long_whitespace_is_fast(filler):
    """"^\\s*" with re.M at the start of a quote swallowed all the line breaks from every line: 50k "\\n" took 52 s."""
    start = time.perf_counter()
    assert mail.classify("Update", filler + "Unfortunately, we will not be moving forward.") == mail.REJECTED
    assert time.perf_counter() - start < 5


def test_company_from_interview_confirmed_subject():
    """"Your interview with Acme is confirmed — Fri, Dec 4": the company without "is confirmed"."""
    sender = "Hiring Team <no-reply@ashbyhq.com>"
    assert mail.company_of(sender, "Your interview with Acme is confirmed — Fri, Dec 4, 2026", "") == "Acme"
    assert mail.company_of(sender, "Your interview with Acme Labs has been scheduled", "") == "Acme Labs"


def test_company_not_taken_from_work_format_after_dash():
    """"Python Developer at Acme Robotics — Remote": a work format follows the dash, the company is after "at"."""
    sender = "Recruiter <recruiter@staff.example.com>"
    assert mail.company_of(sender, "Python Developer at Acme Robotics — Remote", "") == "Acme Robotics"
    # "- Remote at Acme": a company follows "at", the tail is not cut
    assert mail.company_of(sender, "Your application to Backend Engineer - Remote at Acme", "") == "Acme"


@pytest.mark.parametrize("subject", ["x - remote" + " " * 100_000 + "at", " - remote" * 10_000 + "x at y"])
def test_drop_format_tail_is_fast(subject):
    """A regex with nested repeats over the subject tail was quadratic: 34 s on 100 KB."""
    start = time.perf_counter()
    mail._drop_format_tail(subject)
    assert time.perf_counter() - start < 1


def test_company_not_taken_from_sentence_after_dash():
    """"Acme Team. Great to meet you — your application's with us.": the tail after the dash is not a company."""
    sender = "Acme Hire Team <no-reply.hire@acme.io>"
    subject = "Acme Team. Great to meet you — your application's with us."
    assert mail.company_of(sender, subject, "") == "Acme"


def test_recruitee_inbox_domain_is_ats():
    """Recruitee writes from recruitee-inbox.com: the company is in the sender name, not "Inbox" from the domain."""
    sender = '"Acme/Python Developer (ML)" <job.abc12.acme@recruitee-inbox.com>'
    assert mail.company_of(sender, "Python Developer (ML) - Confirmation of your application", "") == "Acme"
