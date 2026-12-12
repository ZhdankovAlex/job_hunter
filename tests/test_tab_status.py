"""The status of a long action in the browser tab (web/static/pill.js): title prefix, icon dot colour, badge
text. The logic is the pure function tabStatus, run here in node; skipped without node."""
import json
import shutil
import subprocess

import pytest

from jobhunter import config

PILL = config.ROOT / "web" / "static" / "pill.js"
NODE = shutil.which("node")
HOUR = 3600 * 1000
NOW = 1_800_000_000_000  # ms


def status(d, seen="", now=NOW):
    code = (f"const {{ tabStatus }} = require({json.dumps(str(PILL))});"
            f"console.log(JSON.stringify(tabStatus({json.dumps(d)}, {json.dumps(seen)}, {now})));")
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(out.stdout)


def run(status_, stage="fit", done=42, total=100, updated_ms=NOW, percent=4):
    """percent is the run's overall % from the server (run_state), done/total the current stage's progress."""
    from datetime import datetime
    upd = datetime.fromtimestamp(updated_ms / 1000).isoformat(timespec="seconds")
    return {"script": "main", "status": status_, "started": "2026-12-05T10:00:00", "updated": upd, "stage": stage,
            "percent": percent, "stages": [{"key": "fit", "title": "Fit", "done": done, "total": total}]}


pytestmark = pytest.mark.skipif(not NODE, reason="no node")


def test_running_shows_stage_and_overall_percent():
    """% is the run's overall one, as in the strip on Today (4%), not the stage's progress (42 of 100)."""
    s = status(run("running"))
    assert s["state"] == "running" and s["prefix"] == "● 4% Fit — " and s["pill"] == "main.py: Fit 4%"


def test_running_without_percent_or_stage():
    assert status(run("running", percent=None))["prefix"] == "● Fit — "
    s = status(run("running", stage="") | {"next_script": "main.py"})  # between the queue's scripts
    assert s["prefix"] == "● 4% Starting main.py — " and s["pill"] == "main.py: starting 4%"


def test_done_until_seen_then_idle():
    s = status(run("done"))
    assert s["state"] == "done" and s["prefix"] == "✓ Done: Run — " and s["pill"] == "main.py: done"
    assert status(run("done"), seen="2026-12-05T10:00:00")["state"] == "idle"  # already seen
    assert status(run("done", updated_ms=NOW - 7 * HOUR))["state"] == "idle"  # an old run is not news


def test_failed_hangs_until_restart():
    for st in ("failed", "interrupted"):
        s = status(run(st), seen="2026-12-05T10:00:00", now=NOW + 48 * HOUR)
        assert s["state"] == "failed" and s["prefix"] == "✕ Failed: Run — " and s["pill"] == "main.py: failed at “Fit”"


def test_nothing_or_stopped_is_idle():
    assert status(None)["state"] == "idle" and status(None)["prefix"] == ""
    assert status(run("stopped"))["state"] == "idle"


def test_offline_server_is_not_shown_as_running():
    """The server died (the poll did not arrive) and the run with it: not "● 84%" but no connection."""
    s = status(run("running") | {"offline": True})
    assert s["state"] == "failed" and s["prefix"] == "⚠ No connection — " and s["pill"] == "no connection to the server"
