import json
import shutil
import subprocess

import pytest

from .helpers import CHECKS_JS

CASES = {
    "today": ("2026-09-25", None),
    "last week": ("2026-09-18", None),
    "exactly 60 days ago": ("2026-07-27", None),
    "61 days ago": ("2026-07-26", "more than 60 days"),
    "wrong year": ("2024-09-15", "more than 60 days"),
    "tomorrow": ("2026-09-26", "future"),
    "next year": ("2027-09-15", "future"),
    "missing": ("", "No date"),
    "garbage": ("15.09.2026.", "No date"),
}


@pytest.fixture(scope="module")
def warnings():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = f"""
      const {{ dateWarning }} = require({json.dumps(str(CHECKS_JS))});
      const now = new Date(2026, 8, 25, 23, 30);
      const inputs = {json.dumps({k: v[0] for k, v in CASES.items()})};
      const out = {{}};
      for (const [name, iso] of Object.entries(inputs)) out[name] = dateWarning(iso, now);
      console.log(JSON.stringify(out));
    """
    return json.loads(subprocess.run([node, "-e", script], check=True, capture_output=True, text=True).stdout)


@pytest.mark.parametrize("name", CASES)
def test_future_old_and_missing_dates_are_flagged(warnings, name):
    expected = CASES[name][1]
    if expected is None:
        assert warnings[name] is None
    else:
        assert expected in warnings[name]
