"""Today -> "Upcoming calls": a row like "Upcoming" on Calendar — a stage pill or "task", "Company — stage",
the date on the right. The logic is the pure function callView from today.js, run in node; without node the test is skipped."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="no node")
JS = Path(__file__).parents[1] / "web" / "static" / "today.js"


def view(item: dict) -> dict:
    src = re.search(r"// view-start[^\n]*\n(.*?)// view-end", JS.read_text(encoding="utf-8"), re.S)
    assert src, "no callView in today.js"
    code = src.group(1) + f"console.log(JSON.stringify(callView({json.dumps(item)})));"
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(out.stdout)


def test_stage_call_is_pill_company_and_stage():
    v = view({"when": "2026-12-14T10:00:00", "title": "Tech & Culture Fit | Software Engineer | Alex", "company": "Acme",
              "stage": "technical", "kind": ""})
    assert v == {"pill": "stage", "cls": "s-active", "name": "Acme — technical", "when": "Mon 14.12 10:00"}


def test_note_is_task_and_unknown_keeps_title():
    note = view({"when": "2026-12-15T09:00:00", "title": "Follow up", "company": "Globex", "stage": "", "kind": "other"})
    assert note == {"pill": "task", "cls": "s-paused", "name": "Globex — Follow up", "when": "Tue 15.12 09:00"}
    raw = view({"when": "2026-12-16T12:00:00", "title": "HR interview: Alex & Nat", "company": "", "stage": "screening", "kind": ""})
    assert raw == {"pill": "stage", "cls": "s-active", "name": "HR interview: Alex & Nat", "when": "Wed 16.12 12:00"}
    plain = view({"when": "2026-12-16T13:00:00", "title": "Call", "company": "", "stage": "", "kind": ""})
    assert plain["pill"] == "" and plain["name"] == "Call"
