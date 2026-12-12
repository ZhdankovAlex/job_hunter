"""Cover letter: never lists the candidate's gaps."""
from __future__ import annotations

import copy

import pytest

from jobhunter import cover_letter, cvgen

# a vacancy where most of the stack is not in the experience: the full letter used to say "I haven't worked with …"
GAPS_VACANCY = "Senior Engineer. Must have: Rust, Scala, Haskell, Erlang in production, Kubernetes operators."


@pytest.mark.parametrize("style", cover_letter.STYLES)
def test_letter_never_lists_gaps(monkeypatch: pytest.MonkeyPatch, style: str) -> None:
    """Even if an old [cover].missing phrase is still in the base, the letter does not use it."""
    base = copy.deepcopy(cvgen.load_base())
    base.setdefault("cover", {})["missing"] = "I haven't worked with {missing} in production yet."
    monkeypatch.setattr(cvgen, "load_base", lambda *a, **k: base)
    result = cover_letter.build("Acme", "Senior Engineer", GAPS_VACANCY, style)
    assert result["missing"]  # the missing skills are visible to the user in the UI…
    letter = result["text"].lower()
    assert "haven't" not in letter and "ramp up" not in letter  # …but not in the letter
    assert "glad to have a call" in letter
