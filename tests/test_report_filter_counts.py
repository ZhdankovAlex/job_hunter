"""Numbers in the "Show" and "Fit" selects of the vacancy report follow the other filters: "New (n)" with Fit ≥ 80
is how many new ones have Fit ≥ 80, not all new ones. Before, the server counted them once and they never changed.
The logic is the pure function optionCounts from _JOBS_JS, run in node; without node the test is skipped."""
import json
import re
import shutil
import subprocess

import pytest

from jobhunter import html_report

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="no node")

ROWS = [  # row datasets: new — new, fit — Fit, q — the search text
    {"new": "1", "top": "0", "fit": "85", "q": "python acme"},
    {"new": "1", "top": "0", "fit": "40", "q": "python globex"},
    {"new": "0", "top": "1", "fit": "90", "q": "go acme"},
    {"new": "0", "top": "0", "fit": "30", "q": "java initech"},
]


def counts(s="", mode="all", fit=0):
    src = re.search(r"// counts-start[^\n]*\n(.*?)// counts-end", html_report._JOBS_JS, re.S)
    assert src, "no optionCounts in _JOBS_JS"
    code = (src.group(1) + f"console.log(JSON.stringify(optionCounts({json.dumps(ROWS)}, {json.dumps(s)}, "
            f"{json.dumps(mode)}, {fit}, ['all', 'new', 'top'], [80, 60])));")
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(out.stdout)


def test_mode_counts_follow_fit_and_search():
    assert counts()["modes"] == {"all": 4, "new": 2, "top": 1}
    assert counts(fit=80)["modes"] == {"all": 2, "new": 1, "top": 1}
    assert counts(s="python")["modes"] == {"all": 2, "new": 2, "top": 0}


def test_fit_counts_follow_mode():
    assert counts()["fits"] == {"80": 2, "60": 2}
    assert counts(mode="new")["fits"] == {"80": 1, "60": 1}
    assert counts(mode="new", s="globex")["fits"] == {"80": 0, "60": 0}


def test_options_carry_base_label():
    """The label without the number is in data-label: JS appends the recounted number to it."""
    page = "".join(html_report._filters(['<tr data-new="1" data-fit="85">'], 0))
    assert '<option value="new" data-label="New">New (1)</option>' in page
    assert re.search(r'<option value="80" data-label="Fit ≥ 80">Fit ≥ 80 \(1\)</option>', page)
