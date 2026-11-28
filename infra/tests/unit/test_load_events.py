"""Tests for the pure helpers of the Glue job script (issue #9)."""

import hashlib
import hmac
import importlib.util
from datetime import datetime
from pathlib import Path

import pytest

from infra.catalog import SCHEMA_FIELDS

SCRIPT = Path(__file__).resolve().parents[2] / "glue" / "load_events.py"
_spec = importlib.util.spec_from_file_location("load_events", SCRIPT)
load_events = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(load_events)


def test_one_day_is_24_keys_without_leading_zero():
    keys = load_events.hour_keys("raw/", load_events.parse_hour("2025-12-02-0"), load_events.parse_hour("2025-12-02-23"))
    assert len(keys) == 24
    assert keys[0] == "raw/2025-12-02-0.json.gz"
    assert keys[9] == "raw/2025-12-02-9.json.gz"
    assert keys[-1] == "raw/2025-12-02-23.json.gz"


def test_window_crosses_midnight():
    keys = load_events.hour_keys("raw/", datetime(2025, 12, 31, 23), datetime(2026, 1, 1, 0))
    assert keys == ["raw/2025-12-31-23.json.gz", "raw/2026-01-01-0.json.gz"]


def test_reversed_window_is_rejected():
    with pytest.raises(ValueError):
        load_events.hour_keys("raw/", datetime(2025, 12, 2, 1), datetime(2025, 12, 2, 0))


def test_window_longer_than_a_year_is_rejected():
    with pytest.raises(ValueError):
        load_events.hour_keys("raw/", datetime(2025, 1, 1, 0), datetime(2026, 1, 2, 0))


def test_pseudonymise_is_hmac_sha256_of_the_decimal_id():
    key = b"test-key"
    expected = hmac.new(key, b"583231", hashlib.sha256).hexdigest()
    assert load_events.pseudonymise(key, 583231) == expected
    assert len(expected) == 64


def test_pseudonymise_depends_on_the_key():
    # Without the key, hashing every possible ID does not find the value (ADR-0005).
    assert load_events.pseudonymise(b"a", 1) != load_events.pseudonymise(b"b", 1)
    assert load_events.pseudonymise(b"a", 1) != hashlib.sha256(b"1").hexdigest()


def test_script_columns_match_the_table():
    assert load_events.TABLE_COLUMNS == [name for _, name, _, _ in SCHEMA_FIELDS]
