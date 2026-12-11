"""cv_out layout: the vacancy folder inside the date, the file is <Name>_<Role>_CV (the recruiter sees the name)."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from jobhunter import cover_letter, cvgen, gamification, market_check


@pytest.fixture
def no_chrome(tmp_path, monkeypatch):
    """render without Chrome: empty html and pdf next to the .md; cv_out is in a temp folder."""
    def render(md_path: Path, pdf: bool = True, style=None, compact=None):
        html, out = md_path.with_suffix(".html"), md_path.with_suffix(".pdf")
        html.write_text("<html>", encoding="utf-8")
        out.write_bytes(b"%PDF")
        return html, out

    monkeypatch.setattr(cvgen, "render", render)
    monkeypatch.setattr(cvgen, "pdf_pages", lambda p: 1)
    monkeypatch.setattr(cvgen, "OUT_DIR", tmp_path / "cv_out")
    monkeypatch.setattr(cvgen, "ROOT", tmp_path)
    return tmp_path / "cv_out"


def test_build_cv_puts_files_into_vacancy_folder(no_chrome):
    res = cvgen.build_cv("Acme Corp", "Senior Python Developer", "Python, PostgreSQL")
    folder = no_chrome / date.today().isoformat() / "Acme_Corp_Senior_Python_Developer"
    assert res["pdf"] == f"cv_out/{date.today().isoformat()}/Acme_Corp_Senior_Python_Developer/Jane_Doe_Senior_Python_Developer_CV.pdf"
    assert (folder / "Jane_Doe_Senior_Python_Developer_CV.md").exists()
    # no company in the file name: the recruiter sees it
    assert "Acme" not in Path(res["pdf"]).name


def test_one_page_and_batch_folder(no_chrome):
    res = cvgen.build_cv("Acme", "Backend Engineer", "Python", one_page=True, out_dir=no_chrome / "batch" / "2026-12-03")
    assert res["pdf"] == "cv_out/batch/2026-12-03/Acme_Backend_Engineer/Jane_Doe_Backend_Engineer_CV_1p.pdf"


def test_cover_letter_lands_next_to_cv(no_chrome):
    cvgen.build_cv("Acme", "Backend Engineer", "Python")
    letter = {"company": "Acme", "title": "Backend Engineer", "style": "short", "text": "Hi"}
    path = cover_letter.save(letter)
    assert path == no_chrome / date.today().isoformat() / "Acme_Backend_Engineer" / "Jane_Doe_Backend_Engineer_cover_short.txt"


def test_tailored_cv_found_by_folder_name(no_chrome):
    """XP "tailored to a vacancy": the company is in the folder name, not in the file name."""
    cvgen.build_cv("Acme", "Backend Engineer", "Python")
    stems = gamification.tailored_stems(no_chrome)
    assert gamification.has_tailored_cv("Acme", stems)
    assert not gamification.has_tailored_cv("Beta", stems)


def test_market_check_label_uses_vacancy_folder(no_chrome, use_settings):
    use_settings(cv={"files": [], "names": []})
    cvgen.build_cv("Acme", "Backend Engineer", "Python")
    labels = [c["label"] for c in market_check.cv_choices()]
    assert labels == ["cv_out: Acme Backend Engineer"]
