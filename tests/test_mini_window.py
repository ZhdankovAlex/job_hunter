"""The mini run window and the end-of-run notification (web/static/mini.js): what to show and when to notify
are pure functions, run here in node; skipped without node."""
import json
import shutil
import subprocess
from datetime import datetime
from typing import Any

import pytest

from jobhunter import config

MINI = config.ROOT / "web" / "static" / "mini.js"
NODE = shutil.which("node")
NOW = 1_800_000_000_000  # ms
MINUTE = 60 * 1000

pytestmark = pytest.mark.skipif(not NODE, reason="no node")


def js(call: str) -> Any:
    assert NODE
    code = f"const m = require({json.dumps(str(MINI))}); console.log(JSON.stringify(m.{call}));"
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(out.stdout)


def run(status: str, script: str = "main", queue: list[str] | None = None, updated: int = NOW, **extra: Any) -> str:
    data = {"script": script, "status": status, "started": "2026-12-05T10:00:00", "stage": "", "queue": queue or [],
            "updated": datetime.fromtimestamp(updated / 1000).isoformat(timespec="seconds"),
            "stages": [{"key": "fit", "title": "Fit", "status": "failed" if status == "failed" else "done"}], **extra}
    return json.dumps(data)


def test_running_shows_stage_percent_and_eta() -> None:
    v = js(f"miniView({run('running', stage='fit', percent=42, eta_total=125)})")
    assert (v["state"], v["title"], v["percent"], v["eta"]) == ("running", "Fit", 42, "until the end ≈ 2:05")
    assert v["status"] == "main.py · running"


def test_done_counts_report_and_telegram_vacancies() -> None:
    v = js(f"miniView({run('done', counters={'new': 599, 'telegram': 246, 'new_today': 57})})")
    assert v["state"] == "done" and v["title"] == "Done: 845 vacancies, 57 new"
    assert js(f"runResult({run('done', script='applications', counters={'companies': 3})})") == "Done: mail processed"


def test_failed_names_stage_and_exception() -> None:
    errors = [{"level": "ERROR", "message": "Run interrupted", "trace": "Traceback …\nValueError: bad response\n"},
              {"level": "WARNING", "message": "HTTP 429"}]
    assert js(f"runResult({run('failed', errors=errors)})") == "Failed: at “Fit”: ValueError: bad response"
    assert js(f"runResult({run('interrupted', stage='fit')})") == "Failed: process interrupted at “Fit”"
    assert js(f"runResult({run('failed', stages=[])})") == "Failed: details on Pipeline"


def test_ended_only_when_whole_queue_is_over() -> None:
    assert js(f"runEnded({run('done')})")
    assert js(f"runEnded({run('done', queue=['main.py --no-telegram'])})")  # the process is not yet removed from the queue
    # mail failed but vacancies are still to come: notify once, at the end of the queue
    assert not js(f"runEnded({run('failed', script='applications', queue=['applications.py', 'main.py'])})")
    for status in ("running", "stopped"):
        assert not js(f"runEnded({run(status)})")


def test_notify_once_per_run_and_only_fresh() -> None:
    assert js(f"shouldNotify({run('done')}, '', {NOW})")
    assert js(f"shouldNotify({run('failed')}, '2026-12-04T10:00:00', {NOW})")
    assert not js(f"shouldNotify({run('done')}, '2026-12-05T10:00:00', {NOW})")
    assert not js(f"shouldNotify({run('done', updated=NOW - 11 * MINUTE)}, '', {NOW})")
    assert not js(f"shouldNotify(null, '', {NOW})")


def test_offline_server_replaces_stale_progress() -> None:
    """The server died mid-run: the window shows no connection, not a frozen 84%; no "done" notification."""
    v = js(f"miniView({run('running', stage='fit', percent=84, offline=True)})")
    assert (v["state"], v["status"], v["percent"]) == ("offline", "no connection to the server", None)
    assert "python -m web" in v["title"]
    assert js(f"shouldNotify({run('running', offline=True)}, '', {NOW})") is False
