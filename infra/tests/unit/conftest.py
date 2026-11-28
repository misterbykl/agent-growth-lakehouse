"""Shared fixtures for the tests that run on a local Spark session (`uv sync --group spark`)."""

import pytest


@pytest.fixture(scope="session")
def spark():
    # One session for all Spark tests: starting one takes seconds, and a second getOrCreate()
    # returns the first anyway, with its configuration. It loads Iceberg so that the merge
    # tests can use it too.
    from dev.local_spark import local_session

    session = local_session()
    yield session
    session.stop()
