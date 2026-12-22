"""Shared helpers for the test suite."""

import contextlib
import json
import logging
import os
import sqlite3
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


class _FullDisk:
    """A database connection whose writes do not get through."""

    def __init__(self, db):
        self._db = db

    def __getattr__(self, name):
        return getattr(self._db, name)

    def commit(self):
        raise sqlite3.OperationalError("database or disk is full")

    def __enter__(self):
        return self

    def __exit__(self, error, *rest):
        if error is None:
            self.commit()
        return self._db.__exit__(error, *rest)


@contextlib.contextmanager
def full_disk(store):
    """There is no room for what ``store`` wants to write."""
    db = store._db
    store._db = _FullDisk(db)
    try:
        yield
    finally:
        store._db = db
