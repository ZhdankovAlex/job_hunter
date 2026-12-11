"""Rebuilding the base CVs: cvgen.rebuild_base_cvs (the "Rebuild base CVs" button on the CV page calls it).

Chrome is not needed: render is replaced and puts a one-page PDF (pypdf); everything is written to tmp.
"""
from pathlib import Path

import pytest
from pypdf import PdfWriter

from jobhunter import cvgen


@pytest.mark.parametrize(("path", "label", "variant"), [
    ("cv/My_Backend_AI_CV.pdf", "Backend + AI", "ai"),
    ("cv/My_Backend_CV.pdf", "Backend", "backend"),
    ("cv/Jane_CV.pdf", "Backend", "backend"),  # the variant is also found by the label
    ("cv/Jane_CV.pdf", "", None),  # unclear which — left alone
    ("cv/Maintainer_CV.pdf", "", None),  # "ai" inside a word is not AI
])
def test_base_variant(path, label, variant):
    assert cvgen.base_variant(path, label) == variant


@pytest.fixture
def fake_render(tmp_path, monkeypatch):
    built: list[Path] = []

    def render(md_path, pdf=True, style=None, compact=None):
        built.append(md_path)
        writer = PdfWriter()
        writer.add_blank_page(width=595, height=842)
        with md_path.with_suffix(".pdf").open("wb") as f:
            writer.write(f)
        return md_path.with_suffix(".html"), md_path.with_suffix(".pdf")

    monkeypatch.setattr(cvgen, "render", render)
    monkeypatch.setattr(cvgen, "OUT_DIR", tmp_path / "cv_out")
    return built


def test_rebuild_puts_pdfs_in_place_of_cv_files(tmp_path, use_settings, fake_render):
    ai, backend, other = tmp_path / "cv" / "A_Backend_AI_CV.pdf", tmp_path / "cv" / "A_Backend_CV.pdf", tmp_path / "x.pdf"
    other.write_bytes(b"foreign")
    use_settings(cv={"files": [str(ai), str(backend), str(other)], "names": ["Backend + AI", "Backend"]})
    result = cvgen.rebuild_base_cvs()
    assert [(r["label"], r["variant"], r["pages"]) for r in result] == [("Backend + AI", "ai", 1), ("Backend", "backend", 1)]
    assert ai.read_bytes().startswith(b"%PDF") and backend.read_bytes().startswith(b"%PDF")
    assert other.read_bytes() == b"foreign"  # not a base CV — untouched
    assert sorted(p.name for p in fake_render) == sorted(Path(r["pdf"]).with_suffix(".md").name for r in result)


def test_same_variant_is_built_once(tmp_path, use_settings, fake_render):
    use_settings(cv={"files": [str(tmp_path / "Backend_CV.pdf"), str(tmp_path / "copy" / "Backend_CV.pdf")], "names": []})
    assert len(cvgen.rebuild_base_cvs()) == 2
    assert len(fake_render) == 1


def test_nothing_to_rebuild(tmp_path, use_settings, fake_render):
    use_settings(cv={"files": [str(tmp_path / "Jane_CV.pdf")], "names": []})
    assert cvgen.rebuild_base_cvs() == []
    assert not fake_render


def test_locked_pdf_is_reported(tmp_path, use_settings, fake_render, monkeypatch):
    def denied(src, dst):
        raise PermissionError

    use_settings(cv={"files": [str(tmp_path / "A_Backend_CV.pdf")], "names": []})
    monkeypatch.setattr(cvgen.shutil, "copyfile", denied)
    with pytest.raises(RuntimeError, match="open in another program"):
        cvgen.rebuild_base_cvs()


def test_cv_settings_only_from_choices(tmp_path, use_settings, monkeypatch):
    from jobhunter import market_check

    out = tmp_path / "cv_out" / "2026-12-01"
    out.mkdir(parents=True)
    (out / "Acme_Backend.pdf").write_bytes(b"%PDF")
    monkeypatch.setattr(cvgen, "OUT_DIR", tmp_path / "cv_out")
    use_settings(cv={"files": ["cv/A_Backend_CV.pdf", "cv/A_Backend_AI_CV.pdf"], "names": ["Backend", "Backend + AI"]})
    values = [c["value"] for c in market_check.cv_choices()]
    assert values[:2] == ["cv/A_Backend_CV.pdf", "cv/A_Backend_AI_CV.pdf"]
    assert any(v.endswith("Acme_Backend.pdf") for v in values[2:])
    assert market_check.cv_settings("cv/A_Backend_AI_CV.pdf")["files"] == ["cv/A_Backend_AI_CV.pdf"]
    assert market_check.cv_settings("cv/A_Backend_AI_CV.pdf")["names"] == ["Backend + AI"]
    # not from the list — compared with all [cv].files, a foreign path is not read
    assert market_check.cv_settings("../settings.toml")["files"] == ["cv/A_Backend_CV.pdf", "cv/A_Backend_AI_CV.pdf"]
