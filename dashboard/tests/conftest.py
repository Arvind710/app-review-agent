import pytest
import sqlite3
from dashboard.tests.fixtures.make_db import create_fixture_db

@pytest.fixture(scope="session")
def fixture_db(tmp_path_factory):
    """Provides a fresh fixture database for the test session."""
    db_path = str(tmp_path_factory.mktemp("data") / "test_fixture.db")
    create_fixture_db(db_path)
    return db_path

@pytest.fixture
def db_connection(fixture_db):
    """Provides a new connection to the fixture DB per test."""
    conn = sqlite3.connect(fixture_db)
    conn.row_factory = sqlite3.Row
    yield conn
    conn.close()
