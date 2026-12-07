"""Shared helpers for the test suite."""

import json
import logging
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# Keep library log output out of the test report.
logging.getLogger("scpanel").addHandler(logging.NullHandler())

FIXTURES = os.path.join(ROOT, "tests", "fixtures")

# A fixed "now" just after the fixture data was captured (2026-12-07T20:30:00Z).
NOW = 1796675400.0


def fixture_text(name):
    with open(os.path.join(FIXTURES, name), "r", encoding="utf-8") as f:
        return f.read()


def fixture_json(name):
    return json.loads(fixture_text(name))
