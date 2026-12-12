"""Search settings from the browser: companies.txt, staffing_blacklist.txt and settings.toml (jobhunter/search_config.py)."""
import tomllib

import pytest

from jobhunter import config, search_config, settings
from jobhunter.companies import load_companies
from jobhunter.staffing import Blacklist

COMPANIES = """# Format: Company | score | note | industries | brands

# --- Score 3 ---
Acme|3|Great team|devtools
Globex|2||fintech
# --- Score 1 ---
Globex|1|second group|fintech|Globex Pay
Beta Corp
"""
STAFFING = """# intermediaries
Hire Fast
# --- patterns ---
re: \\btalent\\b
"""
SETTINGS = """# filters
relocation_countries = ["Spain"]  # the order matters
max_age_days = 30
relocation_enabled = true  # section
banned_companies = []

# boards
[boards]
remotecom_pages = 3  # pages
"""


@pytest.fixture
def files(tmp_path, monkeypatch):
    c, s, t = tmp_path / "companies.txt", tmp_path / "staffing_blacklist.txt", tmp_path / "settings.example.toml"
    c.write_bytes(COMPANIES.replace("\n", "\r\n").encode())  # Windows line endings are kept
    s.write_text(STAFFING, encoding="utf-8")
    t.write_text(SETTINGS, encoding="utf-8")
    monkeypatch.setattr(config, "COMPANIES_FILE", c)
    monkeypatch.setattr(config, "STAFFING_FILE", s)
    monkeypatch.setattr(config, "SETTINGS_FILE", t)
    monkeypatch.setattr(settings, "_current", None)
    return tmp_path


def test_company_edit_keeps_comments_and_merges_duplicates(files):
    row = search_config.save_company({"name": "Globex", "score": 3, "note": "", "industries": ["fintech"],
                                      "brands": ["Globex Pay"], "staffing": False}, old="globex")
    assert row["score"] == 3 and row["brands"] == ["Globex Pay"]
    raw = config.COMPANIES_FILE.read_bytes()
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")
    text = raw.decode().replace("\r\n", "\n")
    assert "# --- Score 1 ---" in text and text.count("Globex") == 2  # the name and the brand
    assert "Globex|3||fintech|Globex Pay\n# --- Score 1 ---" in text  # in place of the first line
    assert [c.name for c in load_companies(config.COMPANIES_FILE)] == ["Acme", "Globex", "Beta Corp"]


def test_company_add_rename_delete(files):
    search_config.save_company({"name": "Gamma", "score": 0, "industries": [], "brands": []})
    assert config.COMPANIES_FILE.read_text(encoding="utf-8").splitlines()[-1] == "Gamma"
    with pytest.raises(FileExistsError):
        search_config.save_company({"name": "gamma", "score": 1})
    with pytest.raises(FileExistsError):  # a rename to an existing name
        search_config.save_company({"name": "Acme"}, old="Gamma")
    with pytest.raises(KeyError):
        search_config.save_company({"name": "X"}, old="Nope")
    with pytest.raises(ValueError, match="separates the fields"):
        search_config.save_company({"name": "A|B"})
    with pytest.raises(ValueError, match="industries"):
        search_config.save_company({"name": "Delta", "industries": ["nope"]})
    search_config.save_company({"name": "Gamma Labs", "score": 2, "note": "VERIFY site"}, old="Gamma")
    assert "Gamma Labs|2|VERIFY site" in config.COMPANIES_FILE.read_text(encoding="utf-8")
    search_config.delete_company("gamma labs")
    assert "Gamma" not in config.COMPANIES_FILE.read_text(encoding="utf-8")
    with pytest.raises(KeyError):
        search_config.delete_company("Gamma Labs")


def test_staffing_flag_and_text(files):
    search_config.save_company({"name": "Beta Corp", "staffing": True}, old="Beta Corp")
    assert Blacklist(config.STAFFING_FILE).reason("Beta Corp", "Python dev") == "blacklist"
    assert next(c for c in search_config.read_companies()["companies"] if c["name"] == "Beta Corp")["staffing"]
    search_config.save_company({"name": "Beta Corp", "staffing": False}, old="Beta Corp")
    assert "Beta Corp" not in config.STAFFING_FILE.read_text(encoding="utf-8")
    assert "# --- patterns ---" in config.STAFFING_FILE.read_text(encoding="utf-8")
    before = config.STAFFING_FILE.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="line 2"):
        search_config.save_staffing("Ok Name\nre: (broken")
    assert config.STAFFING_FILE.read_text(encoding="utf-8") == before
    got = search_config.save_staffing(before + "New Agency\n")
    assert (got["names"], got["patterns"]) == (2, 1)


def test_settings_fields_keep_comments(files):
    got = search_config.save_fields({"relocation_countries": ["Spain", " Cyprus ", "", "Spain"], "max_age_days": 45,
                                     "banned_companies": ["Initech"], "relocation_enabled": False})
    dst = files / "settings.toml"  # the example is not touched: the first edit creates the own file
    assert dst == config.SETTINGS_FILE and got["file"] == "settings.toml"
    text = dst.read_text(encoding="utf-8")
    assert 'relocation_countries = ["Spain", "Cyprus"]  # the order matters' in text
    assert "# boards" in text and "remotecom_pages = 3  # pages" in text
    assert "relocation_enabled = false  # section" in text
    assert settings.get().banned_companies == ["Initech"]  # takes effect at once, no restart
    with pytest.raises(ValueError, match="max_age_days"):
        search_config.save_fields({"max_age_days": "sixty"})
    assert dst.read_text(encoding="utf-8") == text  # an error leaves the file alone
    with pytest.raises(KeyError):
        search_config.save_fields({"cv": {}})


def test_settings_section(files):
    got = search_config.read_settings()
    boards = next(s for s in got["sections"] if s["key"] == "boards")
    assert boards["toml"].startswith("[boards]") and "# pages" in boards["toml"]
    search_config.save_section("boards", "[boards]\nremotecom_pages = 5  # more\nweb3career_pages = 1\n")
    data = tomllib.loads(config.SETTINGS_FILE.read_text(encoding="utf-8"))
    assert data["boards"] == {"remotecom_pages": 5, "web3career_pages": 1} and data["max_age_days"] == 30
    with pytest.raises(ValueError, match="only"):
        search_config.save_section("boards", "[freehire]\nenabled = false\n")
    with pytest.raises(ValueError, match="unknown key"):
        search_config.save_section("boards", "[boards]\nremotecom_pagez = 5\n")
    with pytest.raises(ValueError, match="TOML"):
        search_config.save_section("boards", "[boards\n")
    with pytest.raises(KeyError):
        search_config.save_section("cv", "")
    search_config.save_section("boards", "")
    assert "boards" not in tomllib.loads(config.SETTINGS_FILE.read_text(encoding="utf-8"))


def test_search_page_and_api(files, monkeypatch):
    from fastapi.testclient import TestClient

    import web.app as web

    monkeypatch.setattr(config, "JOBS_ARCHIVE_DIR", files / "jobs")  # skill shares without a report archive
    client = TestClient(web.app)
    page = client.get("/search")
    assert page.status_code == 200 and 'data-tab="companies"' in page.text and "[boards]" in page.text
    r = client.post("/api/search/companies", json={"name": "Zeta", "score": 1, "industries": ["fintech"]})
    assert r.status_code == 201 and r.json()["industries"] == ["fintech"]
    assert client.post("/api/search/companies", json={"name": "zeta"}).status_code == 409
    assert client.put("/api/search/companies/Nope", json={"name": "Nope"}).status_code == 404
    assert client.post("/api/search/companies", json={"name": "Eta", "industries": ["x"]}).status_code == 422
    assert client.delete("/api/search/companies/Zeta").status_code == 204
    assert client.put("/api/search/staffing", json={"text": "re: ("}).status_code == 422
    assert client.put("/api/search/settings", json={"values": {"top_limit": 50}}).json()["file"] == "settings.toml"
    assert client.put("/api/search/settings", json={"values": {"cv": "x"}}).status_code == 422
    assert client.put("/api/search/settings/nope", json={"toml": ""}).status_code == 404
    assert client.put("/api/search/settings/boards", json={"toml": "[boards]\nx = 1\n"}).status_code == 422
