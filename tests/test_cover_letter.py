"""Cover letter: no topic repeated, nothing extra in "Stack overlap", never the candidate's gaps."""
from __future__ import annotations

import copy

import pytest

from jobhunter import cover_letter, cvgen

AI_ACHIEVEMENT = "Uses AI coding agents daily with guardrails for generated code."
AI_SOFT = "I use AI coding tools daily and introduced them to my team with guardrails."

# a vacancy about an SDK that mentions AI tools, and one where an LLM is only what writes the code
SDK_VACANCY = (
    "Senior Python Developer. Own our Python SDK and HTTP APIs, Git, CI/CD, Linux. "
    "Nice to have: hands-on use of AI-assisted development tools, Claude Code or Copilot, in daily work."
)
LLM_VACANCY = (
    "Software Developer. A venue needs code in C++ and Python; an LLM writes much of it, "
    "you specify, review and test all of it. AI-assisted coding is expected. Linux internals."
)


@pytest.fixture
def base_with_ai(monkeypatch: pytest.MonkeyPatch) -> dict:
    """The example base + an AI achievement in Summary and an AI item in soft skills."""
    base = copy.deepcopy(cvgen.load_base())
    base["summary"]["achievements"].append(
        {"text": AI_ACHIEVEMENT, "requires": ["ai_tools", "llm"], "topics": ["ai_tools", "llm"]})
    base.setdefault("cover", {}).setdefault("soft", []).append(
        {"text": AI_SOFT, "requires": ["ai_tools", "llm"], "topics": ["ai_tools", "llm", "quality"]})
    monkeypatch.setattr(cvgen, "load_base", lambda *a, **k: base)
    return base


@pytest.mark.parametrize("text", [SDK_VACANCY, LLM_VACANCY])
def test_ai_topic_appears_once(base_with_ai: dict, text: str) -> None:
    letter = cover_letter.build("Acme", "Senior Python Developer", text)["text"]
    assert AI_SOFT in letter
    assert AI_ACHIEVEMENT not in letter  # the same topic as the soft item — not repeated


@pytest.mark.parametrize("text", [SDK_VACANCY, LLM_VACANCY])
def test_stack_overlap_skips_ai_tools_already_covered(base_with_ai: dict, text: str) -> None:
    letter = cover_letter.build("Acme", "Software Developer", text)["text"]
    stack = next((line for line in letter.splitlines() if line.startswith("- Stack overlap")), "")
    assert stack, letter
    assert "LLM" not in stack and "AI coding agents" not in stack
    assert "Python" in stack


@pytest.mark.parametrize("style", cover_letter.STYLES)
def test_no_duplicate_lines(base_with_ai: dict, style: str) -> None:
    lines = [ln for ln in cover_letter.build("Acme", "Dev", SDK_VACANCY, style)["text"].splitlines()
             if ln.startswith("- ")]
    assert len(lines) == len(set(lines))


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
