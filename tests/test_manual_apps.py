"""Application events written by hand (applications_manual.toml): adding, editing, deleting."""
import shutil
import tomllib
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from jobhunter import config, mail, manual_apps

EXAMPLE = config.ROOT / "applications_manual.example.toml"


@pytest.fixture
def manual(tmp_path, monkeypatch):
    path = tmp_path / "applications_manual.toml"
    shutil.copy(EXAMPLE, path)
    monkeypatch.setattr(config, "MANUAL_APPLICATIONS_FILE", path)
    return path


def test_save_unchanged_byte_for_byte(manual):
    before = manual.read_bytes()
    blocks = manual_apps.read_manual()["blocks"]
    assert blocks[0]["company"] == "Example Corp" and len(blocks[0]["events"]) == 3
    manual_apps.save_manual(blocks)
    assert manual.read_bytes() == before


def test_edit_title_and_delete_event_keep_comments(manual):
    blocks = manual_apps.read_manual()["blocks"]
    blocks[0]["events"][0]["title"] = "Senior Python Developer"
    del blocks[0]["events"][1]
    manual_apps.save_manual(blocks)
    text = manual.read_text(encoding="utf-8")
    assert text.startswith("# Example: application histories")  # the header comment stays
    events = tomllib.loads(text)["application"][0]["events"]
    assert [e["kind"] for e in events] == ["applied", "rejected"] and events[0]["title"] == "Senior Python Developer"
    assert '  { date = 2026-01-10T12:00:00, kind = "applied",' in text  # the event line format is the same


def test_block_without_events_is_removed(manual):
    manual_apps.add_event("Acme", "applied", "Applied", when=datetime(2026, 11, 20, 10))
    blocks = manual_apps.read_manual()["blocks"]
    assert [b["company"] for b in blocks] == ["Example Corp", "Acme"]
    blocks[1]["events"] = []
    manual_apps.save_manual(blocks)
    assert [b["company"] for b in manual_apps.read_manual()["blocks"]] == ["Example Corp"]


def test_title_goes_to_report_before_note(manual):
    """The position tells a company's vacancies apart: in the application history it stands before the note."""
    manual_apps.add_event("Acme", "applied", "Applied on the site", title="Backend Engineer",
                          when=datetime(2026, 11, 20, 10))
    subjects = [e.subject for company, e in mail.manual_events() if company == "Acme"]
    assert subjects == ["Backend Engineer — Applied on the site"]


def test_event_address_for_the_web_ui(manual):
    """A manual event carries its address (company of the block, date as in the file) and its position."""
    manual_apps.add_event("Acme", "paused", "Back in spring", title="Backend Engineer", when=datetime(2026, 11, 20, 10))
    event = next(e for company, e in mail.manual_events() if company == "Acme")
    assert event.manual == ("Acme", "2026-11-20T10:00:00") and event.title == "Backend Engineer"
    assert event.kind == mail.PAUSED
    assert "paused" in manual_apps.KINDS


def test_bad_kind_or_empty_company_leaves_file(manual):
    before = manual.read_bytes()
    blocks = manual_apps.read_manual()["blocks"]
    with pytest.raises(ValueError, match="kind"):
        manual_apps.save_manual([{**blocks[0], "events": [{**blocks[0]["events"][0], "kind": "ghosted"}]}])
    with pytest.raises(ValueError, match="company"):
        manual_apps.save_manual([{**blocks[0], "company": "  "}])
    with pytest.raises(ValueError, match="kind"):
        manual_apps.add_event("Acme", "ghosted")
    assert manual.read_bytes() == before


REF = ("Example Corp", "2026-01-15T14:00:00", "interview")


def test_update_event_in_place(manual):
    got = manual_apps.update_event(*REF, {"company": "Example Corp", "source": "", "date": None, "kind": "interview",
                                          "note": "Technical interview, 2 hours", "title": "Senior Python Developer",
                                          "url": ""})
    assert got["note"] == "Technical interview, 2 hours" and got["date"] == "2026-01-15T14:00:00"
    events = tomllib.loads(manual.read_text(encoding="utf-8"))["application"][0]["events"]
    assert events[1]["title"] == "Senior Python Developer" and len(events) == 3


def test_update_event_to_other_company_moves_it(manual):
    manual_apps.update_event(*REF, {"company": "Acme", "source": "LinkedIn", "date": datetime(2026, 1, 16, 9),
                                    "kind": "interview", "note": "Wrong company", "title": "", "url": ""})
    blocks = manual_apps.read_manual()["blocks"]
    assert [(b["company"], len(b["events"])) for b in blocks] == [("Example Corp", 2), ("Acme", 1)]
    assert blocks[1]["source"] == "LinkedIn" and blocks[1]["events"][0]["date"] == "2026-01-16T09:00:00"


def test_delete_event_and_missing_event(manual):
    manual_apps.delete_event(*REF)
    assert [e["kind"] for e in manual_apps.read_manual()["blocks"][0]["events"]] == ["applied", "rejected"]
    with pytest.raises(LookupError, match="not found"):
        manual_apps.delete_event(*REF)
    with pytest.raises(LookupError):
        manual_apps.get_event(*REF)


def test_own_keys_survive_an_edit(manual):
    """Keys the form does not show (a hand-made "contact" in the block, "salary" in an event) stay in the file."""
    manual.write_text(manual.read_text(encoding="utf-8").replace(
        'source = "Telegram, recruiter"', 'source = "Telegram, recruiter"\ncontact = "Kim"').replace(
        'kind = "applied", note', 'kind = "applied", salary = 4000, note'), encoding="utf-8")
    blocks = manual_apps.read_manual()["blocks"]
    assert blocks[0]["extra"] == {"contact": "Kim"} and blocks[0]["events"][0]["extra"] == {"salary": 4000}
    manual_apps.update_event("Example Corp", "2026-01-10T12:00:00", "applied",
                             {"company": "Example Corp", "source": "", "date": None, "kind": "applied",
                              "note": "edited", "title": "", "url": ""})
    data = tomllib.loads(manual.read_text(encoding="utf-8"))["application"][0]
    assert data["contact"] == "Kim" and data["events"][0]["salary"] == 4000 and data["events"][0]["note"] == "edited"


def test_crlf_file_stays_crlf(manual):
    manual.write_bytes(manual.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    manual_apps.delete_event(*REF)
    raw = manual.read_bytes()
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")


def test_blank_company_rejected_by_schema():
    """Spaces instead of a name are an empty company too, and the schema must say so: otherwise schemathesis (ST202)
    fails when it gets an unexplained 422 from the handler on valid data."""
    from pydantic import ValidationError

    from web.models import ApplicationEvent, EventRef

    with pytest.raises(ValidationError, match="company"):
        ApplicationEvent(company=" \t", kind="offer")
    with pytest.raises(ValidationError, match="company"):
        EventRef(company=" ", date="2026-01-15T14:00:00", kind="interview")
    assert ApplicationEvent(company=" Acme ", kind="offer").company == " Acme "


def test_api_edit_and_delete_rebuild_page(manual, monkeypatch):
    import applications
    import web.app as web
    built = []
    monkeypatch.setattr(applications, "build_page", lambda: built.append(1))
    http = TestClient(web.app)
    ref = dict(zip(("company", "date", "kind"), REF, strict=True))
    got = http.get("/api/applications/events", params=ref).json()
    assert got["note"] and got["source"]
    event = {**{k: got[k] for k in ("company", "kind", "note", "url", "source")}, "title": "Backend Engineer"}
    r = http.put("/api/applications/events", json={"ref": ref, "event": event})
    assert r.status_code == 200 and r.json()["title"] == "Backend Engineer"
    assert http.delete("/api/applications/events", params=ref).status_code == 204
    assert http.delete("/api/applications/events", params=ref).status_code == 404
    assert http.get("/api/applications/events", params=ref).status_code == 404
    assert built == [1, 1]
    r = http.post("/api/applications/events", json={"company": "Acme", "kind": "applied", "title": "Platform Engineer"})
    assert r.status_code == 201 and r.json()["title"] == "Platform Engineer"
