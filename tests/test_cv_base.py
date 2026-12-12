"""Editing the Summary and experience in cv/base.toml from the web (tomlkit): only what changed changes, comments stay."""
import copy
import tomllib

import pytest
from fastapi.testclient import TestClient

from jobhunter import config, cv_base, cvgen

EXAMPLE = config.ROOT / "cv" / "base.example.toml"
PROJECTS_COMMENT = "# Pet projects: the Projects section"  # in the example it stands before [[projects]] — hangs on the last experience bullet
STORIES_COMMENT = "# --- Story bank"  # before [[stories]], after [languages]
THESIS = "Thesis: text classification with neural networks"  # thesis_ai in the example


# line endings are set explicitly: git keeps the example as is, a Windows checkout gives CRLF, Linux (CI) — LF;
# writing must keep both
@pytest.fixture(params=[b"\r\n", b"\n"], ids=["crlf", "lf"])
def base(request, tmp_path, monkeypatch):
    path = tmp_path / "cv" / "base.toml"
    path.parent.mkdir()
    path.write_bytes(EXAMPLE.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", request.param))
    monkeypatch.setattr(cvgen, "BASE_FILE", path)
    monkeypatch.setattr(config, "CV_BASE_FILE", path)
    return path


def _same_newlines(before: bytes, after: bytes) -> bool:
    """Line endings after writing are the same as before: the whole file CRLF or the whole file LF."""
    crlf = b"\r\n" in before
    return after.count(b"\n") == after.count(b"\r\n") if crlf else b"\r" not in after


def _save_all(summary, jobs):
    cv_base.save_summary(summary["intro"], summary["closing"], summary["max_achievements"], summary["achievements"])
    cv_base.save_experience(jobs)


def _bullet(text, **kw):
    return {"text": text, "pin": False, "topics": [], "generic": [], "requires": [], "extra": {}, **kw}


def test_save_without_changes_keeps_file_byte_for_byte(base):
    before = base.read_bytes()
    _save_all(cv_base.read_summary(), cv_base.read_experience()["jobs"])
    assert base.read_bytes() == before


def test_add_and_revert_returns_original_file(base):
    before = base.read_bytes()
    summary, jobs = cv_base.read_summary(), cv_base.read_experience()["jobs"]
    edited_summary, edited_jobs = copy.deepcopy(summary), copy.deepcopy(jobs)
    edited_summary["achievements"][-1]["pin"] = True
    edited_summary["achievements"].append({"text": "Shipped X.", "pin": False, "topics": ["api"], "summary_for": ["ai"],
                                           "requires": [], "extra": {}})
    edited_jobs[0]["bullets"][-1]["pin"] = True  # a new key on the bullet the [[projects]] comment hangs on
    edited_jobs[0]["bullets"].append(_bullet("**Did Y** in a week.", topics=["quality"]))
    _save_all(edited_summary, edited_jobs)

    text = base.read_text(encoding="utf-8")
    after = base.read_bytes()
    assert _same_newlines(before, after)
    # the comment before [[projects]] stayed before it and did not move under the new bullet
    assert text.index('text = "**Did Y** in a week."') < text.index(PROJECTS_COMMENT) < text.index("[[projects]]")
    assert text.index("pin = true", text.index("**Cut API p95")) < text.index(PROJECTS_COMMENT)
    data = tomllib.loads(text)
    assert data["summary"]["achievements"][-1] == {"text": "Shipped X.", "summary_for": ["ai"], "topics": ["api"]}
    assert data["headline"] == tomllib.loads(EXAMPLE.read_text(encoding="utf-8"))["headline"]

    _save_all(summary, jobs)
    assert base.read_bytes() == before


def test_delete_last_bullet_keeps_comment_before_next_section(base):
    jobs = cv_base.read_experience()["jobs"]
    jobs[0]["bullets"] = jobs[0]["bullets"][:1]
    cv_base.save_experience(jobs)
    text = base.read_text(encoding="utf-8")
    assert "**Cut API p95" not in text
    assert text.index(PROJECTS_COMMENT) < text.index("[[projects]]")
    assert len(tomllib.loads(text)["experience"][0]["bullets"]) == 1


def test_new_job_and_reorder(base):
    jobs = cv_base.read_experience()["jobs"]
    jobs.insert(0, {"title": "Lead", "company": "Acme", "dates": "2025 – Present", "bullets_max": 3,
                    "intro": ["Small team."], "tech": ["Python"], "tech_always": ["Go"], "extra": {},
                    "bullets": [_bullet("Led things.", pin=True)]})
    cv_base.save_experience(jobs)
    data = tomllib.loads(base.read_text(encoding="utf-8"))
    assert [j["company"] for j in data["experience"]] == ["Acme", "Example Corp"]
    assert data["experience"][0]["tech_always"] == ["Go"] and data["experience"][0]["bullets"][0]["pin"] is True
    assert "projects" in data and data["projects"][0]["name"] == "job-hunter"


def test_extra_keys_survive_and_cannot_override_form_fields(base):
    summary = cv_base.read_summary()
    summary["achievements"][0]["extra"] = {"industries": ["fintech"], "text": "spoofed"}
    cv_base.save_summary(summary["intro"], summary["closing"], 3, summary["achievements"])
    first = cv_base.read_summary()["achievements"][0]
    assert first["extra"] == {"industries": ["fintech"]} and first["text"] != "spoofed"


def test_first_save_creates_base_from_example(tmp_path, monkeypatch):
    example = tmp_path / "cv" / "base.example.toml"
    example.parent.mkdir()
    example.write_bytes(EXAMPLE.read_bytes())
    monkeypatch.setattr(cvgen, "BASE_FILE", example)
    monkeypatch.setattr(config, "CV_BASE_FILE", example)
    summary = cv_base.read_summary()
    cv_base.save_summary("New intro.", summary["closing"], 2, summary["achievements"])
    assert example.read_bytes() == EXAMPLE.read_bytes()
    assert example.with_name("base.toml") == cvgen.BASE_FILE and cvgen.load_base()["summary"]["intro"] == "New intro."


def test_api_edits_reach_generated_cv(base):
    import web.app as web
    http = TestClient(web.app)
    page = http.get("/profile")
    assert page.status_code == 200 and all(f'data-pane="{p}"' in page.text for p in ("head", "summary", "exp", "edu"))

    summary = http.get("/api/cv-base/summary").json()
    summary.pop("file")
    summary["achievements"].insert(0, {"text": "Migrated billing to event sourcing.", "pin": True, "topics": ["distributed"],
                                       "summary_for": [], "requires": [], "extra": {}})
    assert http.put("/api/cv-base/summary", json=summary).status_code == 200

    exp = http.get("/api/cv-base/experience").json()
    exp["jobs"][0]["bullets"].insert(0, _bullet("**Built the payouts API** used by 40 partners.", pin=True))
    assert http.put("/api/cv-base/experience", json={"jobs": exp["jobs"]}).status_code == 200

    md = cvgen.build_markdown(cvgen.load_base(), "Acme", "Python Developer", "Python and PostgreSQL")
    assert "Migrated billing to event sourcing." in md and "**Built the payouts API** used by 40 partners." in md

    bad = http.put("/api/cv-base/experience", json={"jobs": [{**exp["jobs"][0], "bullets": []}]})
    assert bad.status_code == 422  # a workplace without bullets — the CV would not build


def test_topic_hints_use_generator_dictionary(base):
    import web.app as web
    http = TestClient(web.app)
    r = http.post("/api/cv-base/topics", json={"text": "Cut API p95 latency by fixing N+1 queries in PostgreSQL."})
    assert r.status_code == 200 and r.json()["topics"] == ["api", "performance", "sql"]
    assert http.post("/api/cv-base/topics", json={"text": ""}).json()["topics"] == []


def test_other_sections_keep_rest_of_file(base):
    before = base.read_bytes()
    other = cv_base.read_other()
    assert other["education"]["school"] == "Example University" and other["education"]["thesis_ai"] == THESIS
    cv_base.save_other(other["education"], other["languages"], other["publications"])
    assert base.read_bytes() == before  # no changes — byte for byte

    cv_base.save_other({**other["education"], "thesis_ai": "Thesis: retrieval for code search"},
                       "English — C1 · German — B1", "Paper at Example Conf 2024.")
    text = base.read_text(encoding="utf-8")
    data = tomllib.loads(text)
    assert data["education"]["thesis_ai"] == "Thesis: retrieval for code search"
    assert data["languages"]["text"] == "English — C1 · German — B1"
    assert data["publications"]["text"] == "Paper at Example Conf 2024."
    # the comment before the story bank stayed before it, a new key did not land under someone else's header
    assert text.index("thesis_ai") < text.index("[languages]") < text.index(STORIES_COMMENT) < text.index("[[stories]]")

    md = cvgen.build_markdown(cvgen.load_base(), "Acme", "Backend Engineer", "Python, PostgreSQL")
    assert "Thesis: retrieval for code search" in md and "German — B1" in md  # the thesis is in a backend CV too
    assert "## Publications\nPaper at Example Conf 2024." in md

    cv_base.save_other({**other["education"], "thesis_ai": ""}, other["languages"], "")
    data = tomllib.loads(base.read_text(encoding="utf-8"))
    assert "thesis_ai" not in data["education"]  # an empty thesis removes the key
    md = cvgen.build_markdown(cvgen.load_base(), "Acme", "AI Engineer", "LLM, RAG, Python")
    assert "Thesis:" not in md and "## Publications" not in md  # empty publications — no empty header

    cv_base.save_other(other["education"], other["languages"], other["publications"])
    assert cv_base.read_other() == other


def test_parallel_saves_of_different_sections_keep_both(base, monkeypatch):
    """Two tabs save different sections at once (FastAPI runs PUT in a thread pool): both edits end up in the file.
    A delay before writing: without the lock both would read the old file and the second write would wipe the first."""
    import threading
    import time

    from jobhunter import cv_profile

    real_write = cv_base.write_text

    def slow_write(*args, **kwargs):
        time.sleep(0.3)
        return real_write(*args, **kwargs)

    monkeypatch.setattr(cv_base, "write_text", slow_write)
    summary, profile = cv_base.read_summary(), cv_profile.read()
    errors: list[BaseException] = []

    def run(fn):
        try:
            fn()
        except BaseException as e:  # otherwise an error in the thread is lost
            errors.append(e)

    threads = [
        threading.Thread(target=run, args=(lambda: cv_base.save_summary(
            "New intro", summary["closing"], summary["max_achievements"], summary["achievements"]),)),
        threading.Thread(target=run, args=(lambda: cv_profile.save(
            "New Name", profile["email"], profile["phone"], profile["location"], profile["links"]),)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert cv_base.read_summary()["intro"] == "New intro"
    assert cv_profile.read()["name"] == "New Name"


# --- projects and CV skills ----------------------------------------------------------------------------------


def test_projects_and_skills_save_unchanged_byte_for_byte(base):
    before = base.read_bytes()
    cv_base.save_projects(cv_base.read_projects()["projects"])
    cv_base.save_skills(cv_base.read_skills()["groups"])
    assert base.read_bytes() == before


def test_project_edit_and_new_project_without_link(base):
    projects = cv_base.read_projects()["projects"]
    projects[0]["intro"] = "A pipeline that scores vacancies."
    projects.append({"name": "notes", "kind": "", "link": "", "intro": "", "stack": [], "requires": ["llm"],
                     "bullets_max": 2, "extra": {}, "bullets": [_bullet("**Local RAG** over notes.", topics=["llm"])]})
    got = cv_base.save_projects(projects)["projects"]
    assert [p["name"] for p in got] == ["job-hunter", "notes"]
    text = base.read_text(encoding="utf-8")
    assert "# draft = true" in text  # the comment before [[stories]] stays before it
    assert text.index("# draft = true") < text.index("[[stories]]")
    assert tomllib.loads(text)["projects"][1] == {"name": "notes", "kind": "", "link": "", "intro": "", "stack": [],
                                                  "requires": ["llm"], "bullets_max": 2,
                                                  "bullets": [{"text": "**Local RAG** over notes.", "topics": ["llm"]}]}


def test_project_without_link_renders_in_cv(base):
    """Link, kind, intro and stack are optional: the Projects section does not break and prints no empty link."""
    proj = {"name": "notes", "requires": ["llm"], "bullets_max": 2, "bullets": [{"text": "RAG over notes.", "topics": []}]}
    vac = cvgen.Vacancy("LLM engineer", "We build LLM agents")
    md = cvgen._projects({"projects": [proj]}, vac, cvgen.Limits(), None)
    assert "### notes" in md and "- RAG over notes." in md
    assert not any(line.startswith("*[") for line in md)


def test_delete_all_projects_removes_section(base):
    assert cv_base.save_projects([])["projects"] == []
    assert "projects" not in tomllib.loads(base.read_text(encoding="utf-8"))


def test_skills_keep_multiline_style(base):
    groups = cv_base.read_skills()["groups"]
    groups[0]["items"].append({"text": "Flask", "always": False, "extra": {}})
    groups[0]["items"][0]["always"] = False
    groups[1]["items"].append({"text": "  ", "always": False, "extra": {}})  # empty — skipped
    cv_base.save_skills(groups)
    text = base.read_text(encoding="utf-8").replace("\r\n", "\n")
    assert '  { text = "Python" },\n  { text = "FastAPI", always = true },' in text
    assert '  { text = "Flask" },\n]' in text
    assert [i["text"] for i in tomllib.loads(text)["skills"][1]["items"]] == ["PostgreSQL", "Redis", "Kafka"]


def test_skill_group_without_items_rejected(base):
    before = base.read_bytes()
    with pytest.raises(ValueError, match="has no skills"):
        cv_base.save_skills([{"group": "Empty", "items": [{"text": " ", "always": False, "extra": {}}], "extra": {}}])
    assert base.read_bytes() == before


def test_skill_extra_keys_with_odd_characters_are_quoted(base):
    """Group items are written as inline-table text: an extra key with a space, a bracket or a control character
    must be quoted, otherwise the file cannot be read (found by schemathesis)."""
    groups = cv_base.read_skills()["groups"]
    groups[0]["items"][0]["extra"] = {"d\x9d[ x": "v", "note": "ok"}
    got = cv_base.save_skills(groups)["groups"][0]["items"][0]
    assert got["extra"] == {"d\x9d[ x": "v", "note": "ok"}


# --- cover letter template -----------------------------------------------------------------------------------


def _soft(text, **kw):
    return {"text": text, "topics": [], "requires": [], "extra": {}, **kw}


def test_cover_save_unchanged_byte_for_byte(base):
    before = base.read_bytes()
    cover = cv_base.read_cover()
    assert cover["fields"]["greeting"] == "Hi {company} team," and len(cover["soft"]) == 2
    cv_base.save_cover(cover["fields"], cover["soft"])
    assert base.read_bytes() == before


def test_cover_edit_empty_phrase_falls_back_to_default(base):
    cover = cv_base.read_cover()
    cover["fields"]["lead_full"] = "Relevant for {company}:"
    cover["fields"]["missing"] = ""  # empty — the key is removed, the letter takes the default phrase
    cv_base.save_cover(cover["fields"], cover["soft"])
    got = tomllib.loads(base.read_text(encoding="utf-8"))["cover"]
    assert got["lead_full"] == "Relevant for {company}:" and "missing" not in got
    assert len(got["soft"]) == 2  # the phrases stand above [[cover.soft]], not under the last item
    assert cv_base.read_cover()["defaults"]["missing"].startswith("I haven't worked with {missing}")


def test_new_item_at_end_of_file_gets_blank_line(base):
    """[[cover.soft]] is the last section of the file: a new item is separated by a blank line, not stuck to the previous one."""
    cover = cv_base.read_cover()
    cv_base.save_cover(cover["fields"], [*cover["soft"], _soft("I mentor juniors.", topics=["mentoring"])])
    text = base.read_text(encoding="utf-8").replace("\r\n", "\n")
    assert '\n\n[[cover.soft]]\ntext = "I mentor juniors."' in text


@pytest.mark.parametrize(("key", "text", "error"), [
    ("greeting", "Hi {team},", "unknown substitution {team}"),
    ("opening", "Your {title role", "lone curly brace"),
    ("closing", "Thanks, {}", "unknown substitution {}"),
    ("opening", "No {missing} here", "unknown substitution {missing}"),
])
def test_cover_rejects_phrase_that_would_not_build(base, key, text, error):
    before = base.read_bytes()
    cover = cv_base.read_cover()
    cover["fields"][key] = text
    with pytest.raises(ValueError, match=error.replace("{", r"\{").replace("}", r"\}")):
        cv_base.save_cover(cover["fields"], cover["soft"])
    assert base.read_bytes() == before


def test_cover_template_reaches_letter(base):
    from jobhunter import cover_letter
    cover = cv_base.read_cover()
    cover["fields"]["greeting"] = "Hello {company} people,"
    cover["fields"]["intro"] = "Backend engineer applying to {company}."
    cv_base.save_cover(cover["fields"], [_soft("I keep a decision log for the team.", topics=["quality"])])
    text = cover_letter.build("Acme", "Python Developer", "Python, testing and code quality", "short")["text"]
    assert text.startswith("Hello Acme people,") and "Backend engineer applying to Acme." in text
    assert "I keep a decision log for the team." in text


def test_cover_labels_match_keys():
    """One set of phrase names on the page and in errors (COVER_LABELS); every template phrase has a label."""
    assert tuple(cv_base.COVER_LABELS) == cv_base.COVER_KEYS
    with pytest.raises(ValueError, match="\"Signature\": unknown substitution"):
        cv_base.check_template("sign", "{name}")


# --- stories -------------------------------------------------------------------------------------------------


def _story(title, **kw):
    return {"title": title, "questions": [], "topics": [], "draft": False, "source": "", "situation": "", "action": "",
            "result": "", "extra": {}, **kw}


def test_stories_save_unchanged_byte_for_byte(base):
    before = base.read_bytes()
    stories = cv_base.read_stories()
    assert stories["sources"] == ["Example Corp", "job-hunter"] and stories["stories"][0]["draft"] is False
    cv_base.save_stories(stories["stories"])
    assert base.read_bytes() == before


def test_story_with_source_reaches_prep(base):
    from jobhunter import interview_prep
    stories = cv_base.read_stories()["stories"]
    stories.append(_story("Cut deploy time", questions=["initiative"], topics=["devops"], draft=True,
                          source="job-hunter", situation="Deploys took 40 minutes.", action="Cached the Docker layers.",
                          result="Deploys take 6 minutes."))
    cv_base.save_stories(stories)
    got = tomllib.loads(base.read_text(encoding="utf-8"))["stories"][-1]
    assert list(got) == ["title", "questions", "topics", "draft", "source", "situation", "action", "result"]
    prep = interview_prep.build("Acme", "Python Developer", "Python, Docker, CI/CD and devops")
    assert any(s["title"] == "Cut deploy time" for s in prep["stories"])


def test_delete_all_stories_removes_section(base):
    assert cv_base.save_stories([])["stories"] == []
    assert "stories" not in tomllib.loads(base.read_text(encoding="utf-8"))


def test_cover_page_has_field_for_every_phrase(base):
    """Field names are the same on the page and in errors (COVER_LABELS); every template phrase has a field."""
    import web.app as web
    assert tuple(cv_base.COVER_LABELS) == cv_base.COVER_KEYS
    page = TestClient(web.app).get("/cover").text
    assert all(f'<input name="{k}"' in page for k in cv_base.COVER_KEYS)
    assert all(f'data-pane="{p}"' in page for p in ("build", "template"))


def test_prep_pitch_does_not_invent_the_previous_job(base):
    """One job in the base: no "before that" and no made-up length of service."""
    from jobhunter import interview_prep
    pitch = interview_prep.build("Acme", "Python Developer", "Python, Docker")["pitch"]
    assert "Before that" not in pitch
    assert "years at" not in pitch


def test_api_projects_and_skills_reach_generated_cv(base):
    import web.app as web
    http = TestClient(web.app)
    projects = http.get("/api/cv-base/projects").json()["projects"]
    projects[0]["bullets"].insert(0, _bullet("**Scores 3000 vacancies** a day.", pin=True))
    assert http.put("/api/cv-base/projects", json={"projects": projects}).status_code == 200
    groups = http.get("/api/cv-base/skills").json()["groups"]
    groups[0]["items"].append({"text": "Litestar", "always": True, "extra": {}})
    assert http.put("/api/cv-base/skills", json={"groups": groups}).status_code == 200

    md = cvgen.build_markdown(cvgen.load_base(), "Acme", "Python Developer", "Python scraping of job boards")
    assert "**Scores 3000 vacancies** a day." in md and "Litestar" in md

    no_topics = {**projects[0], "requires": []}
    assert http.put("/api/cv-base/projects", json={"projects": [no_topics]}).status_code == 422  # would never reach a CV


def test_api_cover_template_reaches_letter(base):
    import web.app as web
    http = TestClient(web.app)
    cover = http.get("/api/cv-base/cover").json()
    cover["fields"]["greeting"] = "Hello {company} people,"
    cover["fields"]["intro"] = "Backend engineer applying to {company}."
    cover["soft"] = [_soft("I keep a decision log for the team.", topics=["quality"])]
    r = http.put("/api/cv-base/cover", json={"fields": cover["fields"], "soft": cover["soft"]})
    assert r.status_code == 200
    from jobhunter import cover_letter
    text = cover_letter.build("Acme", "Python Developer", "Python, testing and code quality", "short")["text"]
    assert text.startswith("Hello Acme people,") and "Backend engineer applying to Acme." in text
    assert "I keep a decision log for the team." in text
    bad = {**cover["fields"], "sign": "{name}"}
    assert http.put("/api/cv-base/cover", json={"fields": bad, "soft": []}).status_code == 422


def test_api_stories_and_question_keys(base):
    """The question keys in the API schema are those of interview_prep.BEHAVIORAL: otherwise the form offers a question
    that no story is ever matched to."""
    import typing

    import web.app as web
    from jobhunter import interview_prep
    from web import models
    assert set(typing.get_args(models.Question)) == set(interview_prep.BEHAVIORAL) == set(interview_prep.BEHAVIORAL_LABELS)
    http = TestClient(web.app)
    stories = http.get("/api/cv-base/stories").json()["stories"]
    stories[0]["result"] = "Latency p95 dropped from 800 ms to 120 ms."
    assert http.put("/api/cv-base/stories", json={"stories": stories}).status_code == 200
    assert cv_base.read_stories()["stories"][0]["result"] == "Latency p95 dropped from 800 ms to 120 ms."
    bad = [{**stories[0], "questions": ["teamwork"]}]
    assert http.put("/api/cv-base/stories", json={"stories": bad}).status_code == 422
    page = http.get("/prep").text
    assert all(f'data-pane="{p}"' in page for p in ("build", "stories"))
