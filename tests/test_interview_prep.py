"""interview_prep: the tenure in the pitch comes from dates in cv/base.toml, not hardcoded."""
from __future__ import annotations

import pytest

from jobhunter import interview_prep


@pytest.mark.parametrize(("dates", "want"), [
    ("Nov 2020 – Aug 2024", "almost four years"),
    ("Jan 2019 – May 2022", "over three years"),
    ("Jan 2019 – Feb 2022", "three years"),
    ("Jan 2019 – Jan 2021", "two years"),
    ("Mar 2023 – Sep 2023", "6 months"),
    ("Jan 2023 - Jan 2024", "a year"),
    ("2020 – 2023", ""),
    ("", ""),
])
def test_tenure_from_dates(dates: str, want: str) -> None:
    assert interview_prep._tenure(dates) == want


def test_present_counts_to_today() -> None:
    from datetime import date
    assert interview_prep._tenure("Jan 2020 – Present", today=date(2022, 1, 15)) == "two years"


def test_previous_line_uses_tenure_or_drops_it() -> None:
    job = {"company": "Acme", "title": "Developer", "dates": "Jan 2019 – Jan 2021",
           "bullets": [{"text": "**Built the billing service** in Python"}]}
    assert interview_prep._previous_line(job) == (
        "Before that I spent two years at Acme as a Developer, where I built the billing service.")
    job["dates"] = "somewhen"
    assert interview_prep._previous_line(job) == (
        "Before that I worked at Acme as a Developer, where I built the billing service.")
