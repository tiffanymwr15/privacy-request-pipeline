import pytest

from dsr_pipeline.db import open_db


@pytest.fixture
def conn():
    connection = open_db(":memory:")
    yield connection
    connection.close()
